"""Local Met art viewer.  Run:  python3 server.py  then open http://localhost:8765"""
import difflib
import errno
import functools
import gzip
import hashlib
import html
import io
import json
import math
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
import urllib.error
import urllib.request
from array import array
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
from zoneinfo import ZoneInfo

import build_db
import users_db
from words import word_of
from explain import NOBODY, explain
from french import in_english, phrases_in_english

PORT = int(os.environ.get("PORT", 8765))
# only this computer by default. The lab's attacker VM needs HOST=0.0.0.0 (every network card): then the
# audit log shows its real address, not 127.0.0.1. Use HTTPS then (README), passwords cross the network.
HOST = os.environ.get("HOST", "127.0.0.1")
# a copy of every account, poem and picture each day, next to the project. BACKUPS=/media/usb: there instead. BACKUPS= : none
BACKUPS = os.environ.get("BACKUPS", str(build_db.ROOT.with_name(build_db.ROOT.name + "-backups")))
PAGE = 40
MAX_IDS = 60  # most works one /api/images request may ask for
FEW = 2  # a search with this many works or less may be a typo ("portait" is on 2)
# words that say nothing about the art: "the cat" is a search for cat (alone, "a" still searches for a)
LITTLE_WORDS = set("the a an of and in on to with by for from at s le la les l un une du des de d et en au aux avec dans sur".split())
ALSO = {"african": "africa", "armour": "armor", "jewellery": "jewelry", "colour": "color", "grey": "gray"}  # as the Met says it
# "ancient greece", "suit of armor": hardly any work has these words, so where the Met keeps them (or the words)
KEPT_IN = {r"\b((ancient )?gree(ce|k) and rom(e|an)|grece et rome)\b": 'department : "greek and roman"',
           r"\b(ancient gree(ce|ks?)|grece a(ntique|ncienne))\b": 'department : "greek and roman" AND culture : greek',
           r"\b(ancient rom(e|ans?)|rome antique)\b": 'department : "greek and roman" AND culture : roman',
           r"\b(ancient egypt(ians?)?|egypte a(ntique|ncienne))\b": 'department : egyptian',
           r"\bsuits? of armou?r\b": 'department : "arms and armor" AND title : armor'}
MAX_WORDS = 10  # most words one search looks for: more than anyone types. 200 cost the server 3 s
# the feed doesn't look at the department: a taste for "Prints" isn't one for all of Drawings and Prints
ABOUT_THE_ART = "{title artist culture medium kind classification tags}"
FEED_TERMS = 8  # how many of your favourite artists/tags/cultures the feed looks for
FEED_FIELDS = (("artist", 3), ("culture", 2), ("tags", 2), ("classification", 1))  # an artist says most
TASTE_PER_PAGE = 32  # feed page = 32 works matching your taste...
MADE_PER_PAGE = 8  # things people made (poems, pictures, collections), put into each feed page on top of those 40: 1 in 6
EXPLORE_PER_PAGE = 8  # ...+ 8 random highlights outside it, so you don't get stuck in a bubble
API = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{}"
# the only files the browser may ask for
FILES = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/night.js": ("actions/night.js", "text/javascript"),
    "/french.js": ("actions/french.js", "text/javascript"),
    "/app.js": ("actions/app.js", "text/javascript"),
    "/zoom.js": ("actions/zoom.js", "text/javascript"),
    "/icon.png": ("icon.png", "image/png"),
    "/manifest.json": ("manifest.json", "application/manifest+json"),
    **{f"/fonts/{font.name}": (f"fonts/{font.name}", "font/woff2") for font in (build_db.ROOT / "fonts").glob("*.woff2")},
}
PUBLIC = r"/api/(search|images|suggest|departments|work/\d+)$"  # answers with nothing about you in them
squeeze = functools.lru_cache(8)(functools.partial(gzip.compress, mtime=0))  # mtime=0: same file, same bytes, same ETag
pool = ThreadPoolExecutor(10)  # asks the Met about 10 works at once, not more: stay polite
MAX_LOOKUPS = 100  # works one address may have waiting for the Met: the pool is everyone's (a page asks for ~40)
lookups = Counter()  # "1.2.3.4" -> how many it has waiting now
lookups_lock = threading.Lock()
fails = {}  # "ip:1.2.3.4" or "user@*:alice" -> times of recent failed logins
signups = {}  # "1.2.3.4" -> times of recent signup tries
fails_lock = threading.Lock()  # guards both
MAX_FAILS = 5  # per minute, per address AND per username (so many addresses can't hammer one account)
MAX_SIGNUPS = 10  # per hour, per address: no account farms, no guessing usernames through "already taken"
MAX_LINE = 4000  # characters of a request's first line; the page's longest is 2,000: a search of 200 Chinese letters
MAX_FORM = 256 * 1024  # bytes of JSON; the longest honest one is the new order of 10,000 works, 140 KB. Unpacked, it can take 30 times that
# What the page may load. Blocks injected scripts, and other sites framing us (clickjacking).
# blob: = a picture you picked, previewed before it's uploaded; data: = the small SVG icons in style.css
CSP = ("default-src 'self'; img-src 'self' blob: data: https://*.metmuseum.org; "
       "style-src 'self'; font-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
# HTTPS when cert.pem and key.pem are next to this file (see README); then cookies are Secure too
CERT, KEY = build_db.ROOT / "cert.pem", build_db.ROOT / "key.pem"
HTTPS = CERT.exists() and KEY.exists()
SECURE = "; Secure" if HTTPS else ""  # the browser never sends the cookie over plain HTTP
LOGGED_OUT = "sid=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict" + SECURE
SENT = object()  # a route returns this when it already sent its own answer (files, pictures)


def connect():
    con = sqlite3.connect(build_db.DB, timeout=10)
    con.row_factory = sqlite3.Row
    # read the file as memory: without it, all threads wait for one lock inside SQLite (16 searches at once: 8 s, not 2)
    con.execute("PRAGMA mmap_size = 268435456")
    return con


def param(p, k):
    return p.get(k, [""])[0]


def zone_of(name):
    """Their time zone, like "Europe/Paris": the page says it. One nobody knows: London's winter clock."""
    with suppress(ValueError, KeyError, OSError):  # not a name, unknown, a folder of zones
        return ZoneInfo(name if isinstance(name, str) and len(name) < 60 else "")
    return timezone.utc


def num(p, k):
    return int(param(p, k)) if re.fullmatch(r"-?\d{1,9}", param(p, k)) else 0


CENTURY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)[\s-]+century\b(\s*b\.?c\b\.?(?:e\b\.?)?)?")
SIECLE = re.compile(r"\b(\d{1,2}|[ivx]{1,5})(?:er|e|ème|eme)\s+si[eè]cle\b(\s*av(?:ant|\.)?\s*j\.?\s*-?\s*c\b\.?)?")  # "XIXe siècle"


def century_of(text):
    """The century in a search, as its first and last year, and the rest of the search:
    "19th century vase" -> (1800, 1900, " vase"). None, None when there is none."""
    found = CENTURY.search(text) or SIECLE.search(unicodedata.normalize("NFC", text))
    if not found or found[1].strip("0") == "":
        return None, None, text
    text = found.string
    if found[1].isdecimal():
        n = int(found[1])
    else:  # Roman: a smaller letter before a bigger one counts against it (XIX = 10 - 1 + 10)
        digits = [{"i": 1, "v": 5, "x": 10}[letter] for letter in found[1]]
        n = sum(-d if d < max(digits[i:]) else d for i, d in enumerate(digits))
    rest = text[:found.start()] + " " + text[found.end():]
    return (-n * 100, -n * 100 + 100, rest) if found[2] else (n * 100 - 100, n * 100, rest)


WORD = re.compile(r"[\w\u0300-\u036f]+")  # with accents that are a character of their own: "Ẹ́rọ̀nwwọ̀n" is one word


def words_of(text):
    """The words to look for: each once, without the little ones (unless there's nothing else)."""
    typed = list(dict.fromkeys(WORD.findall(text)))
    return ([w for w in typed if w not in LITTLE_WORDS] or typed)[:MAX_WORDS]


@functools.lru_cache(maxsize=512)
def singular(word):
    """ "cats" -> "cat", or "" when the s belongs to the word: "dress", or a name ("degas" is no "dega", a razor in Egypt)."""
    if len(word) < 4 or not word.endswith("s") or word.endswith("ss"):
        return ""
    with closing(connect()) as con:
        count = lambda query: con.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", (query,)).fetchone()[0]
        artists = count(f'artist : "{word}"')
        return "" if artists * 3 > count(f'"{word}"') * 2 else word[:-1]  # two thirds: "pears" and "cars" are makers too


@functools.lru_cache(maxsize=64)
def in_rounds(query, args, museum):
    """The ids of a feed, best first, at most 2 works per artist in each "round", so one artist can't fill the page.
    query gives (id, artist, score). Kept for the next pages: the works only change with the file (museum = which one)."""
    # shortcut: first 18 letters = same artist ("Katsushika Hokusai" = "Katsushika Hokusai 葛飾北斎"); an artist id column would be exact
    with closing(connect()) as con:
        works = sorted((score, oid, (artist or "")[:18] or oid) for oid, artist, score in con.execute(query, args))
    before, rounds = Counter(), []
    for score, oid, maker in works:
        rounds.append((before[maker] // 2, score, oid))
        before[maker] += 1
    return array("i", (oid for *_, oid in sorted(rounds)))  # 4 bytes each: 64 long lists stay small


def search(p, match=None, skip=(), boost=(), limit=PAGE, offset=None, only=None, just_ids=False):
    """match = extra FTS query (the feed's taste), skip = art ids to leave out, only = art ids to choose from,
    boost = departments to push up (feed only), limit = works per page,
    offset = instead of the page's, just_ids = only the ids, all of them."""
    get = lambda k: param(p, k)
    where, args, source = [], [], "art"
    start, end, text = century_of(get("q").lower())
    if (english := phrases_in_english(plain(text))) != plain(text).replace("\u2019", "'"):
        text = english
    kept_in = []
    for named, query in KEPT_IN.items():
        if found := re.search(named, plain(text)):
            text = re.sub(named, " ", plain(text))
            typed = " AND ".join(f'"{w}"*' for w in words_of(found[0]))
            kept_in.append(f"({query}) OR ({typed})")  # a print of "Ancient Rome" is kept elsewhere
    words = words_of(text)
    # "cats" finds "cat" too, "armour" finds "armor", and "épée" finds swords
    also = lambda w: "".join(f' OR "{other}"' for other in (singular(w), ALSO.get(w),
                                                            *(form for e in in_english(plain(w)) for form in (e, e + "s"))) if other)
    fts = [" AND ".join(f'("{w}"*{also(w)})' for w in words)] if words else []
    fts += kept_in
    if match:
        fts.append(match)
    if fts:  # one MATCH per query: the typed words AND the feed's taste
        # CROSS: the words first, then the filters. Left to choose, SQLite went through the 1,559 highlights
        # and looked up the words again for each: 40 s for "a"
        source = "fts CROSS JOIN art ON art.id = fts.rowid"
        where.append("fts MATCH ?")
        args.append(" AND ".join(f"({q})" for q in fts))
    if skip:
        where.append(f"art.id NOT IN ({','.join('?' * len(skip))})")
        args.extend(skip)
    if only is not None:
        where.append(f"art.id IN ({','.join('?' * len(only))})")
        args.extend(only)
    if get("dept"):
        where.append("art.department = ?")  # the search index has one too
        args.append(get("dept"))

    def since(year):  # a work that ended as the period began isn't in it: "1700–1800" isn't 19th century. Dated 1800 is
        where.append("(y1 > ? OR y0 >= ?)")
        args.extend([year, year or 1])  # there's no year 0: the Met writes it on undated works

    if get("from"):
        since(num(p, "from"))
    if get("to"):
        where.append("y0 < ?")
        args.append(num(p, "to"))
    if end is not None:
        since(start)
        where.append("y0 < ?")
        args.append(end)
    if get("hl") == "1":
        where.append("highlight = 1")
    cond = "WHERE " + " AND ".join(where) if where else ""

    sort, order_args = get("sort"), []
    if sort == "old":
        order = "y0 IS NULL, y0, art.id"
    elif sort == "new":
        order = "min(y0, y1) DESC, art.id"  # when it was begun: "1800–1999" isn't newer than 1990 (no year: last)
    elif (sort == "best" and words) or match:
        # title and artist count most, the department least
        order = "bm25(fts, 8, 8, 3, 1, 3, 1, 2, .5, 2) - highlight * 4, art.id"
        if words and not match:
            # whole words first: "cat" also finds Catherine and catalogues, but cats (or a cat) go before them
            # and the masterpieces before the rest
            order = "art.id NOT IN (SELECT rowid FROM fts WHERE fts MATCH ?), highlight DESC, " + order
            order_args = [" AND ".join(f'("{w}" OR "{w}s"{also(w)})' for w in words)]
    elif sort == "best" and kept_in:  # all as good as each other, except the masterpieces
        order, order_args = "highlight DESC, (art.id * ?) % 999983, art.id", [max(1, num(p, "seed"))]
    else:  # shuffle: same seed = same order, so paging works
        order, order_args = "(art.id * ?) % 999983, art.id", [max(1, num(p, "seed"))]

    with closing(connect()) as con:
        if just_ids:
            return {r[0] for r in con.execute(f"SELECT art.id FROM {source} {cond}", args)}
        query = f"SELECT art.* FROM {source} {cond} ORDER BY {order} LIMIT ? OFFSET ?"
        score_args = []
        if match:
            score = order.removesuffix(", art.id")
            if boost:  # your favourite departments come a bit earlier
                score += f" - (art.department IN ({','.join('?' * len(boost))})) * 3"
                score_args = list(boost)
            ids = in_rounds(f"SELECT art.id, art.artist, {score} FROM {source} {cond}", (*score_args, *args), build_db.DB.stat().st_ino)
            start = max(0, num(p, "offset") if offset is None else offset)
            return {"total": len(ids), "page": PAGE, "items": arts(ids[start:start + limit])}
        total = con.execute(f"SELECT count(*) FROM {source} {cond}", args).fetchone()[0]
        found = con.execute(query, [*args, *order_args, limit, max(0, num(p, "offset") if offset is None else offset)]).fetchall()
    return {"total": total, "page": PAGE, "items": [as_work(r) for r in found]}


def wider(p):
    """For a search that found nothing: how many works it finds without "Highlights only" ({"hl": 10}),
    else without any filter ({"all": 10}), else {}: the button on the page never leads to nothing again."""
    for name, dropped in ("hl", ["hl"]), ("all", ["hl", "dept", "from", "to"]):
        if total := search({k: v for k, v in p.items() if k not in dropped}, limit=1)["total"]:
            return {name: total}
    return {}


def departments():
    with closing(connect()) as con:
        return [list(r) for r in con.execute("SELECT department, count(*) FROM art GROUP BY 1 ORDER BY 1")]


def image(oid):
    con = connect()
    try:
        row = con.execute("SELECT small, large, extra FROM images WHERE id = ?", (oid,)).fetchone()
        if row is None:
            if not con.execute("SELECT 1 FROM art WHERE id = ?", (oid,)).fetchone():
                # not a work here: don't ask the Met (a script could get us blocked) and don't store it
                return {"small": "", "large": "", "extra": []}
            o = {}
            try:
                req = urllib.request.Request(API.format(oid), headers={"User-Agent": "art-viewer/1.0"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    o = json.load(r)
                if o.get("objectID") != oid:  # "try later" sent as a 200: stored, it would mean "no picture" for good
                    raise ValueError("not an answer about this work")
            except urllib.error.HTTPError as e:
                if e.code != 404:  # 404 = gone for good; anything else may work later
                    raise
            row = {"small": o.get("primaryImageSmall") or "", "large": o.get("primaryImage") or "",
                   "extra": json.dumps(o.get("additionalImages") or [])}
            try:
                con.execute("INSERT OR REPLACE INTO images VALUES (?,?,?,?)",
                            (oid, row["small"], row["large"], row["extra"]))
                con.commit()
            except sqlite3.DatabaseError as e:  # disk full: show the picture anyway, ask the Met again next time
                print("error: can't save the image links of", oid, e, file=sys.stderr)
        return {"small": row["small"], "large": row["large"], "extra": json.loads(row["extra"])}
    finally:
        con.close()#important


def as_work(row):
    """A row of art for the page. The Met writes 7,857 titles as "original|English": the English one
    becomes the title, the other goes to "original". ("Nativity | Adoration", with spaces, is a pair.) "about" is the paragraph that explains it."""
    work = dict(row)
    for key in ("title", "date", "medium", "dimensions"):  # 800 have codes for italics: "(&lt;i&gt;Tsuba&lt;/i&gt;)"
        work[key] = re.sub(r"</?(i|em)>", "", html.unescape(work.get(key) or ""), flags=re.I)
    work["date"] = re.sub(r"\bca\.(?=\w)", "ca. ", work["date"])  # "ca.1796", on 130 works
    parts = [p.strip() for p in re.split(r"\|(?!\s)", work["title"]) if p.strip()]
    if len(parts) > 1:
        title = next((p for p in parts if re.match(r"[ -\u024f]", p)), parts[-1])  # starts in the Latin alphabet
        original = " · ".join(p for p in parts if p != title)
        work["title"] = title.removesuffix(original).strip() or title  # some repeat the original at the end
        work["original"] = original
    work["makers"] = [name for name in (work.get("artist") or "").split("|") if name]
    work["artist"] = ", ".join(work["makers"])
    work["about"] = explain(work)
    return work


def arts(ids):
    """Met works by id, in the order given. Ids no longer in met.db are skipped."""
    if not ids:
        return []
    with closing(connect()) as con:
        rows = con.execute(f"SELECT * FROM art WHERE id IN ({','.join('?' * len(ids))})", ids)
        found = {r["id"]: as_work(r) for r in rows}
    return [found[i] for i in ids if i in found]


@contextmanager
def denials_logged(uid, ip, path):
    """A 404 inside: the collection, picture or poem is missing or someone else's (the answer doesn't say
    which). Logged, because many in a row means someone is trying other people's ids (IDOR)."""
    try:
        yield
    except users_db.Bad as e:
        if e.code == 404:
            users_db.audit("not_owner_or_missing", users_db.username_of(uid), ip, path=path)
        raise


@contextmanager
def refusal_logged(event, name, ip, path, **extra):
    """A wrong password or code inside goes to the audit log: maybe a stolen session, guessing."""
    try:
        yield
    except users_db.Bad as e:
        if e.code == 429:  # MAX_CODES
            users_db.audit("login_throttled", name, ip, path=path)
        else:
            users_db.audit(event, name, ip, **extra)
        raise


def audited_upload(save, uid, ip, *args):
    """save(uid, *args), the picture last. A refused picture goes to the audit log with its first
    bytes, so a script dressed up as a picture shows up there (3c3f706870 = "<?php")."""
    try:
        return save(uid, *args)
    except users_db.Bad as e:
        if e.code in (413, 415, 507):  # 507: the disk is nearly full, maybe someone is filling it
            data = args[-1]
            if not isinstance(data, bytes):  # a sound: an open file
                data.seek(0)
                data = data.read(8)
            users_db.audit("upload_rejected", users_db.username_of(uid), ip, reason=str(e), head=data[:8].hex())
        raise


plain = functools.lru_cache(maxsize=512)(users_db.plain)


def suggest(text):
    """Up to 8 artists whose name has these words (the last one may be half typed), most works first
    (a highlight counts for 20: Leonardo da Vinci has 7 works, 3 of them highlights, and goes before Leonardo Marini's 35).
    Then the ones the Met keeps to itself (Pablo Picasso): you can love them, and a search says why they aren't here.
    Name variants ("Katsushika Hokusai" and "Katsushika Hokusai 葛飾北斎") are offered once."""
    words = WORD.findall(text.lower())[:5]
    if not words or len(" ".join(words)) < 2:
        return []
    query = "artist : (" + " AND ".join([phrase(w) for w in words[:-1]] + [phrase(words[-1]) + "*"]) + ")"
    with closing(connect()) as con:
        rows = con.execute("""SELECT a.artist, count(*) + 20 * sum(a.highlight) AS n FROM fts JOIN art a ON a.id = fts.rowid
                              WHERE fts MATCH ? AND a.artist <> ''
                              GROUP BY a.artist ORDER BY n DESC LIMIT 30""", (query,)).fetchall()
    typed = [plain(w) for w in words]

    def is_meant(name):
        parts = WORD.findall(plain(name))
        return all(w in parts for w in typed[:-1]) and any(p.startswith(typed[-1]) for p in parts)

    names, seen = [], set()
    # from a joint credit ("Winslow Homer, Harper's Weekly") only the one you're typing
    public = [name for credit, _ in rows for name in credit.split("|") if is_meant(name)]
    kept = [] if len(public) >= 30 else [name for parts, _, name, _ in withheld_names()
                                         if set(typed[:-1]) <= set(parts) and any(p.startswith(typed[-1]) for p in parts)]
    # the word whole goes before a longer one: "miro" is Joan Miró, not Denis Miroglio
    whole = lambda name: typed[-1] in WORD.findall(plain(name))
    for artist in sorted(public + sorted(kept, key=whole, reverse=True)[:30], key=whole, reverse=True):
        # "Teisai Hokuba 蹄斎北馬" -> "Teisai Hokuba": the name in another script at the end goes (search finds both)
        name = re.sub(r"\s+[^\u0000-\u024f\s]+$", "", artist) or artist  # like plainName() in app.js
        if NOBODY.match(name):
            continue  # "no name" isn't an artist to suggest (searching for it still works)
        if name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names[:8]


def museum_spelling(name):
    """ "eugene delacroix" -> "Eugène Delacroix": the same name as the museum writes it, if it has it."""
    if not isinstance(name, str) or len(name) > 100:
        return name  # add_artist() refuses it
    return next((known for known in suggest(name) if plain(known) == plain(name.strip())), name)


def people(text, viewer=None):
    """Up to 5 accounts whose username or name has all these words (each may be half typed), with their public things."""
    typed = WORD.findall(plain(text))[:5]
    if len("".join(typed)) < 2:
        return []

    def is_meant(*names):
        parts = [part for name in map(plain, names) for part in [name, *re.findall(r"[^\W_]+", name)]]
        return all(any(part.startswith(word) for part in parts) for word in typed)

    # shortcut: reads every name at each search, fine up to some 10,000 accounts; then an FTS table like met.db's
    everyone = users_db.names(viewer)
    found = [uid for uid, *names in everyone if is_meant(*names)]
    exact = {uid for uid, *names in everyone if plain(text).strip() in map(plain, names)}
    found.sort(key=lambda uid: uid not in exact)  # "lina" before lina1, however old their accounts
    return [p for p in map(users_db.person, found[:5]) if p]


def people_to_meet(uid):
    found = users_db.people_for(uid)
    titles = {w["id"]: w["title"] for w in arts([p["what"] for p in found if p["why"] == "work"])}
    for p in found:
        if p["why"] == "work" and not (title := titles.get(p["what"])):  # it left met.db
            p["why"] = None
        elif p["why"] == "work":
            p["what"] = title
    return found


@functools.lru_cache(maxsize=2048)  # met.db doesn't change while we run
def artist_card(name):
    """A favorite artist on a profile: how many works are here, and one to show (a highlight, by them alone if possible)."""
    match = (f"artist : {phrase(name)}",)
    with closing(connect()) as con:
        works = con.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", match).fetchone()[0]
        cover = con.execute("""SELECT a.id FROM fts JOIN art a ON a.id = fts.rowid WHERE fts MATCH ?
                               ORDER BY a.highlight DESC, length(a.artist), a.id LIMIT 1""", match).fetchone()
    return {"name": name, "works": works, "cover": cover and cover[0]}


def artist_room(name, uid):
    """The page of an artist: their best known works, and what people here made of them."""
    name = museum_spelling(name.replace("\0", " ").strip()[:500])  # the longest: 131 letters
    match = (f"artist : {phrase(name)}",)
    if not words_of(name) or NOBODY.match(name):
        raise users_db.Bad(404, "No such artist")
    with closing(connect()) as con:
        ids = [r[0] for r in con.execute("SELECT rowid FROM fts WHERE fts MATCH ?", match)]
        best = [r[0] for r in con.execute("""SELECT a.id FROM fts JOIN art a ON a.id = fts.rowid LEFT JOIN images i ON i.id = a.id WHERE fts MATCH ? AND coalesce(i.small, 'not asked') <> ''
                                             ORDER BY a.highlight DESC, length(a.artist), a.id LIMIT 12""", match)]
    if not ids:
        raise users_db.Bad(404, "No such artist")
    return {"name": name, "count": len(ids), "works": arts(best), **users_db.artist_here(name, ids, uid)}


def century_number(year):
    return (year - 1) // 100 + 1 if year > 0 else -((-year - 1) // 100 + 1)


def centuries():
    """A masterpiece for each century that has one, the oldest first. Others tomorrow."""
    today = users_db.days_back(0)[0]
    with closing(connect()) as con:
        found = con.execute("""SELECT a.id, a.y0, a.y1 FROM art a LEFT JOIN images i ON i.id = a.id
                               WHERE a.highlight = 1 AND a.y0 <> 0 AND a.y1 BETWEEN a.y0 AND a.y0 + 100 AND coalesce(i.small, 'not asked') <> ''""").fetchall()
    best = {}
    for r in sorted(found, key=lambda r: hashlib.sha256(f"{today} {r['id']}".encode()).digest()):
        best.setdefault(century_number((r["y0"] + r["y1"]) // 2 or 1), r["id"])
    works = {w["id"]: w for w in arts(list(best.values()))}
    return [{"century": c, "work": works[best[c]]} for c in sorted(best)]


def made_in(year, uid, skip=0):
    """What was made in a year (-300 = 300 BC), the best known first, then the surest dates. And what people here wrote about all of it."""
    with closing(connect()) as con:
        found = con.execute("""SELECT a.id FROM art a LEFT JOIN images i ON i.id = a.id WHERE a.y0 <> 0 AND a.y0 <= ? AND a.y1 >= ? AND a.y1 - a.y0 <= ? AND coalesce(i.small, 'not asked') <> ''
                               ORDER BY a.highlight DESC, a.y1 - a.y0, a.id""", (year, year, 20 if year > 1400 else 100)).fetchall()
    ids = [r["id"] for r in found]
    return {"year": year, "count": len(ids), "works": arts(ids[max(0, skip):][:24]), "poems": users_db.written_about(ids, uid)}


def works_named(word):
    """Three works with this English word in their title, the masterpieces first."""
    with closing(connect()) as con:
        return arts([r["id"] for r in con.execute("""
            SELECT art.id FROM fts CROSS JOIN art ON art.id = fts.rowid LEFT JOIN images i ON i.id = art.id
            WHERE fts MATCH ? AND coalesce(i.small, 'not asked') <> ''
            GROUP BY art.title ORDER BY max(art.highlight) DESC, length(art.title), art.id LIMIT 3""", (f'title : "{word}"',))])


def two_works(m):
    """The works of /api/pair/1/2, in that order."""
    found = arts([int(m[1]), int(m[2])])
    if len({w["id"] for w in found}) < 2:
        raise users_db.Bad(404, "No such artwork")
    return sorted(found, key=lambda w: w["id"] != int(m[1]))


def elsewhere(art_id):
    """Up to 4 masterpieces made in the same years, each in another room of the museum. Always the same ones for a work. [] when its date is vague."""
    with closing(connect()) as con:
        work = con.execute("SELECT y0, y1, department FROM art WHERE id = ?", (art_id,)).fetchone()
        if not work or not work["y0"] or not work["y1"] or not 0 <= work["y1"] - work["y0"] <= 50:
            return []
        near = 10 if work["y0"] > 1400 else 50  # older dates are rounder
        found = con.execute("""SELECT a.id, a.department FROM art a LEFT JOIN images i ON i.id = a.id
                               WHERE a.highlight = 1 AND a.department <> ? AND a.y0 <> 0 AND a.y1 BETWEEN a.y0 AND a.y0 + 50 AND a.y0 <= ? AND a.y1 >= ?
                               AND coalesce(i.small, 'not asked') <> ''""", (work["department"], work["y1"] + near, work["y0"] - near)).fetchall()
    rooms = {}
    for r in sorted(found, key=lambda r: hashlib.sha256(f"{art_id} {r['id']}".encode()).digest()):
        rooms.setdefault(r["department"], r["id"])
    return arts(list(rooms.values())[:4]) if len(rooms) > 1 else []


def with_art(poems):
    """Each poem with the work it's about: {"id", "title"}, or None."""
    found = {w["id"]: {"id": w["id"], "title": w["title"]} for w in arts([p["art_id"] for p in poems if p["art_id"]])}
    return [{**p, "art": found.get(p["art_id"])} for p in poems]


@functools.lru_cache(maxsize=1)
def known_words():
    """Every word on 5 works or more -> on how many. A rarer one may be a typo itself."""
    with closing(connect()) as con:
        con.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab('main', 'fts', 'row')")
        return dict(con.execute("SELECT term, doc FROM temp.words WHERE doc >= 5 AND length(term) > 3").fetchall())


def sound(word):
    """How a word sounds, roughly, for spelling by ear: any vowels are alike, "elefant" = "elephant"."""
    word = re.sub("c(?=[eiy])", "s", word)  # lace, but cat
    word = re.sub("(?<=..)e(?=s?$)", "", word)  # a silent e: boat, bote
    for spelled, heard in (("ph", "f"), ("gh", ""), ("c", "k"), ("q", "k"), ("z", "s")):
        word = word.replace(spelled, heard)
    return re.sub(r"(.)\1+", r"\1", re.sub("[aeiouy]+w?", "a", word))  # the w of crown is a vowel too


@functools.lru_cache(maxsize=1)
def known_sounds():
    """A sound -> the known words that have it."""
    sounds = {}
    for word in known_words():
        sounds.setdefault(sound(word), []).append(word)
    return sounds


def unglued(word):
    """Two words typed as one: "vangogh" -> "van gogh". "" when no cut gives words found side by side."""
    cuts = [f"{word[:i]} {word[i:]}" for i in range(2, min(len(word), 30) - 1)]
    with closing(connect()) as con:
        works = {cut: con.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", (phrase(cut),)).fetchone()[0] for cut in cuts}
    best = max(works, key=works.get, default="")
    return best if works.get(best, 0) > FEW else ""


@functools.lru_cache(maxsize=1)
def withheld_names():
    """[(the words of an artist's name, their last name, the name, how many works the Met doesn't share)], the most first.
    "Picasso, Pablo": the last name is before the comma. Written the same both ways, it's a
    company ("Roullier Galleries", "Taller de Gráfica Popular, Mexico City"), or "Le Corbusier"."""
    with closing(connect()) as con:
        rows = con.execute("SELECT artist, sorted_as, works FROM withheld ORDER BY works DESC, artist").fetchall()
    found = []
    for artist, sorted_as, works in rows:
        words = words_of(plain(artist))
        last = words_of(plain(sorted_as.split(",")[0])) if "," in sorted_as and sorted_as != artist else words if artist.startswith("Le ") else []
        found.append((words, last[-1] if last else None, artist, works))
    return found


def withheld(p):
    """You searched for an artist, and the Met keeps more of their works to itself than there are here: {"artist", "works"}.
    A last name alone will do ("picasso"), a first name won't. With filters, they may be why there is so little: None."""
    words = words_of(plain(param(p, "q")))
    if not words or any(param(p, key) for key in ("dept", "from", "to")):
        return None
    total = search({"q": p["q"]}, limit=1)["total"]  # not only the highlights: 6 of Degas' 222 works are
    for name, last, artist, works in withheld_names():
        if works <= total:
            return None
        if set(words) <= set(name) if len(words) > 1 else words[0] == last:
            return {"artist": artist, "works": works}


@functools.lru_cache(maxsize=512)
def withheld_meant(text, other):
    """Nothing was found: is it a famous name with a mistake, which the Met keeps to itself? "picaso" -> "picasso".
    other = what did_you_mean() says: it stays if it's as close ("matise" is Matisse, not Mattie)."""
    words = words_of(plain(text))
    typed = " ".join(words)
    if len(typed) < 4 or search({"q": [text]}, limit=1)["total"]:  # only the filters hide it
        return other
    # the most withheld first. Under 20 works it's a name few people look for, and may be an everyday word
    names = dict.fromkeys(last if len(words) == 1 else " ".join(name) for name, last, _, works in withheld_names() if works >= 20 and last)
    alike = lambda name: difflib.SequenceMatcher(None, name, typed).ratio()
    found = {*difflib.get_close_matches(typed, names, 3, 0.82), *(name for name in names if len(words) == 1 and sound(name) == sound(typed))}
    # an everyday word isn't an artist: "trousseaux" is no Rousseau, but "shagall" is Chagall
    found = [name for name in found if alike(name) >= 0.82 and (name[0] == typed[0] or len(name) == len(typed))]
    return max([name for name in (other, *sorted(found)) if name], key=alike, default="")


@functools.lru_cache(maxsize=512)
def did_you_mean(text):
    """A search that found (nearly) nothing, with its misspelled words put right ("rembrant" -> "rembrandt").
    "" when there is nothing better to offer."""
    words = words_of(plain(text))
    known, fixed = known_words(), []
    for word in words:
        if search({"q": [word]}, limit=1)["total"] > FEW:
            fixed.append(word)
            continue
        if two := unglued(word):
            fixed.append(two)
            continue
        if not word.isalpha():
            return ""
        near = difflib.get_close_matches(word, [w for w in known if abs(len(w) - len(word)) <= 1], 5, 0.8)
        alike = [w for w in known_sounds().get(sound(word), []) if abs(len(w) - len(word)) <= 2]
        # how close it is; the same sound counts too ("elefant" is an elephant, not elegant)
        close = {w: difflib.SequenceMatcher(None, w, word).ratio() + (w in alike) * 0.12 for w in {*near, *alike}}
        # nearly as close: the one on more works ("renior" is Renoir, not senior)
        best = max(close, key=lambda w: close[w] + math.log10(known[w]) * 0.02, default="")
        if close.get(best, 0) < 0.8:
            return ""
        fixed.append(best)
    count = lambda some: search({"q": [" ".join(some)]}, limit=1)["total"]
    if fixed != words and count(fixed):
        return " ".join(fixed)
    # every word is right, but no work has them all ("ancient greek vase"): the best search with one word less
    fewer = [fixed[:i] + fixed[i + 1:] for i in range(len(fixed))] if len(fixed) > 2 and not count(fixed) else []
    best = max(fewer, key=count, default=[])
    return " ".join(best) if best and count(best) else ""


def poem_form(f, public=True):
    """public = when the form doesn't say. An edit that doesn't say mustn't show a private poem to everyone."""
    return (f.get("title"), f.get("body"), f.get("public", public) is True,
            art_id_of(f) if f.get("art_id") is not None else None, f.get("kind", "free"))


def thing_form(f, public=True):
    """A song or a book. public: like poem_form()."""
    return (f.get("kind"), f.get("title"), f.get("maker"), f.get("link"), f.get("note"), art_id_of(f) if f.get("art_id") is not None else None,
            museum_spelling(f.get("artist")), f.get("public", public) is True)


POEM_START = users_db.POEM_START


def poem_view(p, kind):
    """The works people wrote about, the last one first. kind = only that type of poem, "" = all."""
    # shortcut: the last 500 works written about, all read for each page. More poems than that: order them in SQL
    ids = users_db.works_with_poems(kind)
    out = search({**p, "sort": ["old"]}, limit=len(ids), offset=0, only=ids)
    match = {}  # the poems with these words: the card shows one of them
    if words := plain(param(p, "q")).split():  # the words of the poem count too, not only the work's
        match = users_db.poems_saying(words, ids, kind)
        said = list(set(match.values()) - {w["id"] for w in out["items"]})
        more = search({**p, "q": [""], "sort": ["old"]}, limit=len(said), offset=0, only=said)
        out = {**out, "total": out["total"] + more["total"], "items": out["items"] + more["items"]}
    out["items"].sort(key=lambda w: ids.index(w["id"]))
    start = max(0, num(p, "offset"))
    return {**out, "items": with_poems(out["items"][start:start + PAGE], kind, list(match))}


# words that say nothing about a picture
EMPTY_WORDS = set("""the and for with from into onto over under this that these those there here then than when where what who whom whose which while
    not nor but yet are was were been being have has had does did done will would shall should can could may might must our your his her its their them they
    she him you all any some each every only just very too also how why out off one two upon again still never ever more most much many such own same other
    like let say says said come comes came goes went gone get got make made nothing something everything someone again away back down
    les des une est sont etait dans pour par sur sous avec sans mais donc car que qui quoi dont ses son mes mon tes ton leur leurs nos notre vos votre
    cette ces cet elle elles ils nous vous lui moi toi soi pas plus tout tous toute toutes rien comme quand encore jamais toujours fait faire dit dire etre
    avoir ont avait aux chez vers entre puis alors ici bien peu tres meme autre autres deux""".split())
MAX_HUNG = 8  # lines of a poem that get a work


def hang(poem):
    """Each line of a poem with the works that answer its words, the best first: a small exhibition."""
    lines, kept = [], users_db.hung(poem["id"])
    used = {i for ids in kept.values() for i in ids}
    whole = [x.strip() for part in (poem["body"], *(turn["body"] for turn in poem.get("turns", ()))) for x in part.split("\n") if x.strip()]  # with those who went on from it
    for n, line in enumerate(whole[:MAX_HUNG]):
        words = [w for w in WORD.findall(plain(line)) if len(w) > 2 and w not in EMPTY_WORDS][:MAX_WORDS]
        terms = {form for w in words for term in in_english(w) or [w, singular(w)] if term for form in (term, term + "s")}
        found = []
        for column in ("tags", "title") if terms else ():  # what's in the picture, then what it's called
            if not found:
                found = search({"hl": ["0"]}, f"{column} : (" + " OR ".join(map(phrase, sorted(terms))) + ")", limit=12)["items"]
        # words the museum doesn't know: a masterpiece, always the same one
        found = [w for w in found if w["id"] not in used] or search({"hl": ["1"], "seed": [str(poem["id"] * 7 + n + 1)]}, limit=12)["items"]
        works = [w for w in found if w["id"] not in used][:6]
        works = [*arts([kept[line].pop(0)] if kept.get(line) else []), *works][:6]
        used.update(w["id"] for w in works[:1])
        lines.append({"text": line, "works": works})
    return {**{key: poem[key] for key in ("id", "title", "public", "username", "display_name")}, "mine": bool(poem["mine"]), "lines": lines, "more": max(0, len(whole) - MAX_HUNG)}


def waking(art_id, add):
    """Add something about a work. Was it a highlight nobody had answered? Then it wakes up: {"id", "woke": the work}."""
    slept = art_id and any(w["highlight"] for w in arts([art_id])) and not users_db.is_answered(art_id)
    out = {"id": add()}
    if slept and users_db.is_answered(art_id):  # not with something private
        out["woke"] = {key: arts([art_id])[0][key] for key in ("id", "title")}
    return out


def with_poems(works, kind="", first=()):
    """Each work someone wrote about, with its newest public poem (its start; one of `first` goes before) and how many there are."""
    about = users_db.poems_about([w["id"] for w in works], kind=kind, first=first)
    for w in works:
        if found := about.get(w["id"]):
            w["poem"] = {**found["poems"][0], "count": found["count"]}
    return works


def art_id_of(f):
    """The form's art_id, if it's a work in met.db."""
    art_id = f.get("art_id")
    if type(art_id) is not int or not 0 < art_id < 2**31 or not arts([art_id]):
        raise users_db.Bad(400, "No such artwork")
    return art_id


def recent_times(store, key, window):
    """store[key]'s times from the last `window` seconds. Forgets keys with nothing that recent,
    so the dict can't grow forever. Call it holding the store's lock."""
    cutoff = time.time() - window
    for k in [k for k, times in store.items() if times[-1] < cutoff]:
        del store[k]
    return [t for t in store.get(key, []) if t > cutoff]


def phrase(term):
    """A term as an FTS5 phrase, with " doubled so a name can't break the query."""
    return '"' + term.replace('"', '""') + '"'


@functools.lru_cache(maxsize=1)
def art_count():
    with closing(connect()) as con:
        return con.execute("SELECT count(*) FROM art").fetchone()[0]


@functools.lru_cache(maxsize=4096)
def rarity(term):
    """How much a term says about taste: rare ("Hokusai") says more than common ("Men").
    0 for a term on 1 work or less: nothing else to recommend with it."""
    with closing(connect()) as con:
        n = con.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", (f"{ABOUT_THE_ART} : {phrase(term)}",)).fetchone()[0]
    return math.log((art_count() + 1) / (n + 1)) if n > 1 else 0


def inside(term, text):
    """Is it there as whole words? "Men" isn't in "Women"."""
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I)


NEXT_PLACE = re.compile(r", (?![^(]*\)|[a-z\d])")  # "Greek, Attic" is two places, "India (Rajasthan, Sirohi)" one. Like app.js


def taste(weighted, artists=()):
    """Your favourite things, from [(work, weight)] and your favorite artists: artists, cultures, tags and kinds
    that come back most in what you like, rare ones first. Disliked ones (weight < 0) drop out."""
    score = Counter(dict.fromkeys(artists, users_db.SAVE_WEIGHT * dict(FEED_FIELDS)["artist"]))  # like one saved work each
    for work, weight in weighted:
        for field, field_weight in FEED_FIELDS:
            text = work[field] or ""
            for term in (work["makers"] if field == "artist" else NEXT_PLACE.split(text) if field == "culture"
                         else text.split(", ")):
                if re.search(r"\w", term) and not NOBODY.match(term):  # nobody likes "Unknown"
                    score[term.strip()] += weight * field_weight
    candidates = [t for t, s in score.most_common(30) if s > 0]  # only check rarity of the top ones
    ranked = sorted(candidates, key=lambda t: score[t] * rarity(t), reverse=True)
    chosen = []
    for term in ranked:
        if rarity(term) <= 0:
            continue
        # name variants ("Katsushika Hokusai 葛飾北斎") take one slot: keep the shorter, it matches both
        same = next((c for c in chosen if inside(c, term) or inside(term, c)), None)
        if same is None:
            chosen.append(term)
        elif len(term) < len(same):
            chosen[chosen.index(same)] = term
    return chosen[:FEED_TERMS]


def try_keys(name, ip):
    """What a password try counts against: the address, and the username. From an address that user has
    logged in from, the username's count is separate: strangers' tries can't lock the owner out.
    The name goes last: it's whatever was typed, and must not read as someone else's key."""
    known = users_db.known_address(name, ip)
    return ["ip:" + ip, f"user@{ip if known else '*'}:{name.lower()}"]


def take_try(keys):
    """Count one password try for each key ("ip:…", "user@…"). False when a key already had
    MAX_FAILS this minute. Counted before the password is checked, in one locked step, so tries
    sent all at once can't slip in while the first ones are still hashing."""
    with fails_lock:
        recent = {k: recent_times(fails, k, 60) for k in keys}
        if any(len(r) >= MAX_FAILS for r in recent.values()):
            return False
        for k in keys:
            fails[k] = recent[k] + [time.time()]
        return True


def forget_tries(keys):
    """The right password: the tries at this account no longer count. For the address only this one is taken
    back: its others may be guesses at other people, and logging in to your own account mustn't erase those."""
    with fails_lock:
        for k in keys:
            left = fails.get(k, [])[:-1] if k.startswith("ip:") else []
            if left:
                fails[k] = left
            else:
                fails.pop(k, None)


def same_work(w):
    """(artist, title up to its first "(", "," or ";"): the same for two prints of one work, whose
    full titles often differ ("..., or The Great Wave" / "..., also known as The Great Wave").
    None without an artist, so a hundred anonymous "Bowl"s don't count as one."""
    if not w["artist"]:
        return None
    return w["artist"], re.split(r"[(,;]", w["title"], maxsplit=1)[0].strip().lower()


def favourite_departments(weighted):
    score = Counter()
    for work, weight in weighted:
        score[work["department"]] += weight
    return [d for d, s in score.most_common(2) if d and s > 0]


def reason(work, terms):
    """Which of your taste terms this work matched (the first one), or None."""
    text = " | ".join(str(work[f] or "") for f, _ in FEED_FIELDS)
    return next((t for t in terms if inside(t, text)), None)


def my_taste(uid):
    """(taste terms, [(work, weight)], art ids to skip) for a user: what the feed knows about them."""
    weights, skip = users_db.signals(uid) if uid else ({}, [])
    strongest = sorted(weights, key=lambda art: -abs(weights[art]))[:500]  # all 10,000 took a second per page
    weighted = [(w, weights[w["id"]]) for w in arts(strongest)]
    return taste(weighted, users_db.favorite_artists(uid) if uid else ()), weighted, skip


def is_feed(p):
    """For you, and the wall as you find it. Not when you look for something, nor when the works are in order of date."""
    sort = param(p, "sort") or "best"
    return sort == "foryou" or sort in ("best", "mix") and not any(param(p, key).strip() for key in ("q", "dept", "from", "to"))


def feed(p, uid):
    """The works, and at least 1 in 6 is something people made, spread over each page, as long as there is some.
    "items" are works (one with a poem counts); "made" the rest, each with "at": it comes before that work."""
    if param(p, "sort") == "foryou":
        out = taste_feed(p, uid)
    else:
        out, uid = search(p), None  # the wall is the same for everyone
    pool = made_that_fits(p, uid)
    page = max(0, num(p, "offset")) // PAGE
    here = pool[page * MADE_PER_PAGE:(page + 1) * MADE_PER_PAGE]
    mixed = [w for w in out["items"] if w["id"] not in {m["art_id"] for m in here}]
    for i, m in enumerate(with_works(here, whole=param(p, "q").strip())):
        mixed.insert(2 + i * (PAGE // MADE_PER_PAGE + 1), m)
    out["items"], out["made"] = side_by_side(mixed)
    return out


def never_answered():
    """The work of the day, the same for everyone: a highlight nobody here had said anything about (UTC, like the database).
    With "first": who did since. And a poem about it, if there is one."""
    day = time.strftime("%Y-%m-%d", time.gmtime())

    def choose():
        done = users_db.answered()
        with closing(connect()) as con:
            ids = [r[0] for r in con.execute("""SELECT id FROM art WHERE highlight = 1
                                                AND id NOT IN (SELECT id FROM images WHERE coalesce(small, '') = '')""") if r[0] not in done]
        return min(ids, key=lambda i: hashlib.sha256(f"{day} {i}".encode()).digest(), default=None)

    chosen = users_db.work_of_day(day, choose)
    found = chosen and with_poems(arts([chosen]))
    return {**found[0], "first": users_db.first_answer(chosen, day)} if found else None


# the theme of the week: everyone's, a word with a few hundred works at least. In English and in French
THEMES = (("Cats", "Chats"), ("Snow", "Neige"), ("Musicians", "Musiciens"), ("Boats", "Bateaux"), ("Night", "Nuit"), ("Dragons", "Dragons"), ("Flowers", "Fleurs"),
          ("Monkeys", "Singes"), ("Bridges", "Ponts"), ("Angels", "Anges"), ("Horses", "Chevaux"), ("Rain", "Pluie"), ("Mirrors", "Miroirs"), ("Birds", "Oiseaux"),
          ("Kings", "Rois"), ("Gardens", "Jardins"), ("Lions", "Lions"), ("Moon", "Lune"), ("Hats", "Chapeaux"), ("Fish", "Poissons"), ("Children", "Enfants"),
          ("Mountains", "Montagnes"), ("Rabbits", "Lapins"), ("Battles", "Batailles"), ("Dogs", "Chiens"), ("Trees", "Arbres"), ("Deer", "Cerfs"), ("Elephants", "Éléphants"))


def theme_of_the_week(today=None):
    """{"en", "fr", "days": how many are left, today included}. It changes on Monday (UTC)."""
    today = today or datetime.now(timezone.utc).date()
    en, fr = THEMES[(today.toordinal() - 1) // 7 % len(THEMES)]
    return {"en": en, "fr": fr, "days": 7 - today.weekday()}


def todays_works(day):
    """The five works of "Guess the year", the same for everyone: highlights made in a few years, between 1400 and 1950."""
    with closing(connect()) as con:
        years = {r["id"]: [r["y0"], r["y1"]] for r in con.execute("""SELECT id, y0, y1 FROM art WHERE highlight = 1 AND y1 BETWEEN y0 AND y0 + 5 AND y0 >= 1400 AND y1 <= 1950""")}
        bare = {r["id"] for r in con.execute("SELECT id FROM images WHERE coalesce(small, '') = ''")}
    # not one from the last 60 days, unless there's nothing else
    choose = lambda lately: sorted(years.keys() - bare, key=lambda i: (i in lately, hashlib.sha256(f"guess {day} {i}".encode()).digest()))[:5]
    chosen = [i for i in users_db.works_of_game(day, choose) if i in years]  # no picture since this morning: still these five
    return [{**w, "years": years[w["id"]]} for w in arts(chosen)]


def points(guess, years):
    """100, and one less for every 2 years off. app.js counts the same way."""
    return max(0, 100 - max(years[0] - guess, guess - years[1], 0) // 2)


def guess_game(uid, f=None):
    """Today's game, with yours if you played. f = your guesses."""
    day = time.strftime("%Y-%m-%d", time.gmtime())
    works = todays_works(day)
    if f is not None:
        guesses = f.get("guesses")
        if f.get("day") != day:
            raise users_db.Bad(409, "A new day began, with five other works")
        if not isinstance(guesses, list) or len(guesses) != len(works) or not all(type(g) is int and 1400 <= g <= 1950 for g in guesses):
            raise users_db.Bad(400, "Five years, from 1400 to 1950")
        users_db.play(uid, day, guesses, sum(points(g, w["years"]) for g, w in zip(guesses, works)))
    out = {"day": day, "works": works, "played": users_db.played(uid, day) if uid else None, "rivals": users_db.rivals(uid, day) if uid else []}
    if out["played"]:
        out.update(days=users_db.days_played(uid, day), middles=users_db.middle_guesses(uid, day))
    return out


def challenge(uid, f, what):
    """Ask someone to play your game of today, or show yours to who asked you. Returns who you play against."""
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if f.get("day") != day:
        raise users_db.Bad(409, "A new day began, with five other works")
    (users_db.challenge if what == "challenge" else users_db.show_game)(uid, f.get("to"), day)
    return {"rivals": users_db.rivals(uid, day)}


def awake(uid):
    """The highlights, department by department, and which ones someone here answered: the museum wakes up."""
    with closing(connect()) as con:
        works = con.execute("SELECT id, title, department FROM art WHERE highlight = 1 ORDER BY department, id").fetchall()
    ids = {w["id"] for w in works}
    return {"works": [list(w) for w in works], "awake": sorted(users_db.answered() & ids), "yours": sorted(users_db.answered(uid) & ids) if uid else []}


def year_of(uid, year, zone=timezone.utc):
    """users_db.year_of(), with the names of the works, and the artist and department you came back to most."""
    out = users_db.year_of(uid, year, zone)
    ids = out.pop("works")
    with closing(connect()) as con:  # in one go: as many as you like
        rows = con.execute("SELECT department, artist FROM art WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)).fetchall()
    for key in ("department", "artist"):
        best = Counter(name for r in rows for name in set((r[key] or "").split("|")) if name and not NOBODY.search(name)).most_common(1)
        out[key] = best[0][0] if best and best[0][1] > 1 else None  # once is no habit
    found = {w["id"]: w for w in arts([stop["art_id"] for stop in out["walk"]])}
    walk = [{**stop, "work": found[stop["art_id"]]} for stop in out["walk"] if stop["art_id"] in found]
    return {**out, "top": arts(out["top"]), "walk": walk}


def museum_card(uid):
    """Your museum card: your numbers, the rooms (departments) you went to, and your stamps."""
    opened, earned = users_db.card_facts(uid)
    with closing(connect()) as con:
        works = con.execute("SELECT department, y0, y1 FROM art WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(opened),)).fetchall()
    been = Counter(w["department"] for w in works)
    rooms = [{"name": name, "opened": been[name]} for name, _ in departments()]
    centuries = {(w["y0"] - (w["y0"] > 0)) // 100 for w in works if w["y0"]}  # 1801 to 1900 is one. No year 0: the Met writes it on undated works
    earned |= {name: "" for name, yes in {
        "work": works, "hundred": len(works) >= 100, "rooms": len(been) >= 10, "all rooms": len(been) == len(rooms),
        "old": any(w["y0"] and w["y1"] is not None and w["y1"] < 0 for w in works), "centuries": len(centuries) >= 20}.items() if yes}
    return {"works": len(works), "rooms": rooms, "centuries": len(centuries), "stamps": users_db.stamps_of(uid, earned)}


exporting, exporting_lock = set(), threading.Lock()  # who is downloading their data now


def following_feed(p, uid):
    """What the people you follow made, the newest first. "items" and "made" like feed()."""
    pool = made_that_fits(p, uid, follower=uid) if uid else []
    start = max(0, num(p, "offset"))
    seen = set()
    for m in pool:  # a work is there once, by the newest poem about it: the others come as poems alone
        if m["art_id"] in seen:
            m["art_id"] = None
        seen.add(m["art_id"])
    here = pool[start:start + PAGE]
    items, made = side_by_side(with_works(here, whole=param(p, "q").strip()))
    for w in items:
        w["reason"] = None  # not "It inspired a poem": the poem is right there
    return {"total": len(pool), "page": PAGE, "items": with_poems(items, first=[m["id"] for m in here if m["art_id"]]), "made": made}


def made_that_fits(p, uid, follower=None):
    """What people made that answers the search and the filters."""
    words = plain(param(p, "q")).split()
    pool = users_db.made_by_people(texts=bool(words), follower=follower)  # words to look for: the whole poems. Else with_works() adds their start
    about = {m["art_id"] for m in pool if m["art_id"]}
    fits = search({**p, "sort": ["best"], "hl": ["0"]}, None, users_db.hidden_works(uid) if uid else (), only=about, just_ids=True)
    filtered = any(param(p, key) for key in ("dept", "from", "to"))  # only works have a department and a date
    return [m for m in pool if (m["art_id"] in fits if m["art_id"] else
                                not filtered and all(word in plain(f"{m['title']} {m['text']} {m['maker']} {m['display_name']}") for word in words))]


def with_works(here, whole):
    """A page of made things: a poem about a work becomes that work, the others get their text. whole = they have it already."""
    works = {w["id"]: w for w in arts([m["art_id"] for m in here if m["art_id"]])}
    starts = {} if whole else users_db.poem_starts([m["id"] for m in here if m["what"] == "poem"])
    for m in here:
        if m["art_id"]:
            yield {**works[m["art_id"]], "reason": "It inspired a story" if m["kind"] == "story" else "It inspired a poem"}
        else:
            text = m["text"] or starts.get(m["id"] if m["what"] == "poem" else None, "")
            yield {**m, "text": text[:POEM_START], "cut": len(text) > POEM_START}


def side_by_side(mixed):
    """(the works, what people made): each made thing knows which work it comes before."""
    items, made = [], []
    for thing in mixed:
        if "what" in thing:
            made.append({**thing, "at": len(items)})
        else:
            items.append(thing)
    return items, made


def taste_feed(p, uid):
    """Works like the ones you save and open, 1 in 5 a surprise outside your taste."""
    terms, weighted, skip = my_taste(uid)
    if not terms:  # logged out or nothing saved/opened yet: a shuffle, or the best matches for the typed words
        return search({**p, "sort": ["best"]})

    page = max(0, num(p, "offset")) // PAGE
    mine = search(p, f"{ABOUT_THE_ART} : ({' OR '.join(map(phrase, terms))})", skip, favourite_departments(weighted),
                  TASTE_PER_PAGE, page * TASTE_PER_PAGE)
    pages = math.ceil(mine["total"] / TASTE_PER_PAGE)
    # the surprises are masterpieces: shuffling all 260,000 works for 8 took 0.15 s. When the matches run out (few teapots
    # match your taste), go on with everything the search finds. "best" is a shuffle when no word is typed
    if page < pages:
        surprise = search({**p, "sort": ["best"], "hl": ["1"]}, None, skip, limit=EXPLORE_PER_PAGE, offset=page * EXPLORE_PER_PAGE)
    else:
        surprise = search({**p, "sort": ["best"]}, None, skip, limit=PAGE, offset=(page - pages) * PAGE)
    last_page = len(mine["items"]) < TASTE_PER_PAGE
    # another print of a work you saved or hid (the Met has several Great Waves) is the same work to you
    # shortcut: dropped after the query, so a page can have a few less; a "work group" column would be exact
    known = set(skip)
    twins = {same_work(w) for w, _ in weighted if w["id"] in known} - {None}
    for result in (mine, surprise):
        result["items"] = [w for w in result["items"] if same_work(w) not in twins]
    for w in mine["items"]:
        r = reason(w, terms)
        w["reason"] = f"Because you like {r}" if r else None
    seen = {w["id"] for w in mine["items"]}
    extra = [w for w in surprise["items"] if w["id"] not in seen]
    for w in extra:
        w["reason"] = None if param(p, "q").strip() else "Something different"  # you asked for these

    items = []
    for i, w in enumerate(mine["items"]):  # a surprise after every 4 matches
        items.append(w)
        if i % 4 == 3 and extra:
            items.append(extra.pop(0))
    if last_page:
        items += extra  # last page of matches: keep the surprises, then stop
    # the page counts in steps of PAGE, so "total" is in the same unit: PAGE per page with matches, then the rest
    rest = surprise["total"] if page >= pages else PAGE  # not counted before you get there: "more" is enough
    return {"total": pages * PAGE + rest, "page": PAGE, "items": items, "taste": terms}


def images(ids, ip=None):
    """Image links of many works: {"id": {...}}, or {"id": None} if that one failed, or if this address
    already has MAX_LOOKUPS waiting (the page asks again a few seconds later)."""
    def one(oid):
        try:
            return image(oid)
        except Exception as e:  # one failed work must not lose the others
            print("error: image", oid, e, file=sys.stderr)
            return None
    with closing(connect()) as con:
        rows = con.execute(f"SELECT * FROM images WHERE id IN ({','.join('?' * len(ids))})", ids)
        found = {r["id"]: {"small": r["small"], "large": r["large"], "extra": json.loads(r["extra"])} for r in rows}
    # the pool is only for works to ask the Met about: when the Met hangs, saved ones still come at once.
    new = [i for i in ids if i not in found]
    with lookups_lock:
        new = new[:max(0, MAX_LOOKUPS - lookups[ip])]
        lookups[ip] += len(new)
    try:
        # pool.map runs one() on every id at the same time, and gives the answers back in order
        found.update(zip(new, pool.map(one, new)))
    finally:
        with lookups_lock:
            lookups[ip] -= len(new)
            if not lookups[ip]:
                del lookups[ip]  # only addresses with something waiting
    return {str(i): found.get(i) for i in ids}


MAX_CONNECTIONS = 32  # open at once per address (a browser uses ~6): one slowloris can't take every thread
connections = {}      # "1.2.3.4" -> connections open now
connections_lock = threading.Lock()


GONE = (ConnectionError, socket.timeout, ssl.SSLError)  # tab closed, phone asleep: normal, not our error


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # Python's 5 is too few: the browser of whoever comes sixth in the same instant waits 1 s, then 3

    def server_bind(self):
        # macOS lets 0.0.0.0 and 127.0.0.1 share a port: two servers, and which one answers depends on where you ask from
        with socket.socket() as knock:
            knock.settimeout(1)  # HOST may be another computer's address: bind says so
            if knock.connect_ex(self.server_address) == 0:
                raise OSError(errno.EADDRINUSE, os.strerror(errno.EADDRINUSE))
        super().server_bind()

    def process_request(self, request, client_address):
        ip = client_address[0]
        with connections_lock:
            full = connections.get(ip, 0) >= MAX_CONNECTIONS
            if not full:
                connections[ip] = connections.get(ip, 0) + 1
        if full:
            users_db.audit("too_many_connections", None, ip, open=MAX_CONNECTIONS)
            self.shutdown_request(request)  # closed at once: no thread for it
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with connections_lock:
                connections[client_address[0]] -= 1
                if not connections[client_address[0]]:
                    del connections[client_address[0]]  # the dict only holds addresses connected now

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], GONE):  # no traceback for that
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    # a connection that goes quiet for 30 s is closed: open-and-wait clients (slowloris) can't pile up threads
    timeout = 30
    # keep-alive: a page's many small requests share a few connections (one TLS handshake each, not one per
    # request). Safe because every answer says its Content-Length.
    protocol_version = "HTTP/1.1"

    def send(self, code, body, kind="application/json", headers=(), size=None):
        """body: bytes, or an open file and how much of it to send (size), from where it is."""
        if size is None:
            body, size = io.BytesIO(body), len(body)
        self.send_response(code)
        self.send_header("Content-Type", kind if kind.startswith(("image/", "audio/", "font/", "application/zip")) else kind + "; charset=utf-8")
        self.send_header("Content-Length", str(size))
        if kind == "application/json":
            self.send_header("Cache-Control", "no-store")  # answers can hold private data
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            while size and (piece := body.read(min(size, 65536))):  # the 30 s are for each piece: a big picture on a slow line arrives
                self.wfile.write(piece)
                size -= len(piece)

    def end_headers(self):
        # a request that may have a body we didn't read (a refused POST, a GET with a body): close after it,
        # or those bytes would be read as the next request on this connection (request smuggling)
        headers = getattr(self, "headers", None)
        if not self.close_connection and (self.command not in ("GET", "HEAD") or not headers
                                          or "Content-Length" in headers or "Transfer-Encoding" in headers):
            self.send_header("Connection", "close")  # also sets close_connection
        # on every answer: ours, the 304s, and Python's own error pages (400, 414, 501…)
        self.send_header("X-Content-Type-Options", "nosniff")  # browser must not guess another type
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")  # never needed
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")  # a page we open (the Met) can't reach back
        if HTTPS:
            self.send_header("Strict-Transport-Security", "max-age=31536000")  # this browser: HTTPS only from now on
        super().end_headers()

    def handle_expect_100(self):
        # curl asks before sending a big picture. A bare "go on": end_headers would add Connection: close to it
        self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        return True

    def version_string(self):
        return "bleu-museum"  # not "BaseHTTP Python/3.x": no free hint about which exploits to try

    def send_error(self, code, message=None, explain=None):
        if code == 501:  # PUT, DELETE, TRACE…: the app only uses GET, HEAD and POST, so someone is probing
            users_db.audit("bad_method", None, self.client_address[0], method=self.command[:20], path=self.path[:200])
        super().send_error(code, message, explain)

    def handle_one_request(self):
        users_db.request.ua = None  # this thread's last request is over: its User-Agent mustn't leak into the next
        users_db.request.used_recovery = False
        self.headers = None  # same connection, next request: a garbled one mustn't be logged with the last one's
        users_db.request.ip = self.client_address[0]
        super().handle_one_request()

    def parse_request(self):
        ok = super().parse_request()
        if ok:
            users_db.request.ua = (self.headers.get("User-Agent") or "")[:200] or None  # for the audit log
        if ok and len(self.requestline) > MAX_LINE:  # its end isn't in access.log: refused, or an attack could hide there
            self.send_error(414)
            return False
        return ok

    def send_revalidated(self, body, kind, tag, headers=()):
        """The browser keeps a copy but asks every time ("no-cache"); unchanged = a tiny 304, no body."""
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
        else:
            self.send(200, body, kind, [("ETag", tag), ("Cache-Control", "no-cache"), *headers])

    def send_export(self, uid, name):
        """Everything of yours in one zip: the JSON, and the files it names."""
        with exporting_lock:
            if uid in exporting:  # each one can take 700 MB of disk while it's sent
                raise users_db.Bad(429, "Your data is already on its way")
            exporting.add(uid)
        try:
            with tempfile.TemporaryFile(dir=users_db.UPLOADS) as box:  # on the disk: /tmp may be in memory
                with zipfile.ZipFile(box, "w") as pack:
                    files = users_db.files_to_export(uid)
                    data = {**users_db.export_data(uid), "files_in_this_zip": {file.name: inside for inside, file in files}}
                    pack.writestr(f"bleu-museum-{name}.json", json.dumps(data, indent=1, ensure_ascii=False), zipfile.ZIP_DEFLATED)
                    for inside, file in files:
                        with suppress(FileNotFoundError):  # deleted meanwhile
                            pack.write(file, inside)  # not pressed: a JPEG or an MP3 is already
                size = box.tell()
                box.seek(0)
                self.send(200, box, "application/zip", [("Content-Disposition", f'attachment; filename="bleu-museum-{name}.zip"')], size)
        finally:
            exporting.discard(uid)

    def send_sound(self, file, kind):
        """A recording, or the piece the player asks for ("Range: bytes=1000-"): Safari plays nothing without it,
        and nobody could jump to the middle."""
        tag = f'"{file.stem}"'  # its name: the file never changes
        size, headers = file.stat().st_size, [("Accept-Ranges", "bytes"), ("ETag", tag), ("Cache-Control", "no-cache")]  # like a picture: private at once
        if self.headers.get("If-None-Match") == tag:
            return self.send_revalidated(b"", kind, tag)
        asked = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", self.headers.get("Range", ""))
        if self.headers.get("If-Range", tag) != tag:  # the rest of another file: all of this one
            asked = None
        if not asked or not (asked[1] or asked[2]):
            with file.open("rb") as sound:  # not read whole: 30 slow listeners took 600 MB
                return self.send(200, sound, kind, headers, size)
        first = int(asked[1]) if asked[1] else max(0, size - int(asked[2]))  # "-500": the last 500
        last = min(size - 1, int(asked[2])) if asked[1] and asked[2] else size - 1
        if first > last:
            return self.send(416, b"", kind, [("Content-Range", f"bytes */{size}")])
        with file.open("rb") as sound:
            sound.seek(first)
            self.send(206, sound, kind, [("Content-Range", f"bytes {first}-{last}/{size}"), *headers], last - first + 1)

    def do_GET(self):
        self.answer(self.get)

    def do_HEAD(self):  # GET without the body (curl -I, uptime checks, link previews): HTTP says every server has it
        self.answer(self.get)

    def do_POST(self):
        # a page on another site must not post here (SameSite cookies stop most of it, this stops the rest)
        origin = self.headers.get("Origin")
        # with HTTPS on, our http:// address isn't us: someone on the network could fake that page. Without it both
        # are fine: a reverse proxy (nginx) may do the HTTPS. Not urlparse: it crashes on a broken Origin, unlogged
        ours = [f"{scheme}://{self.headers.get('Host')}" for scheme in (("https",) if HTTPS else ("https", "http"))]
        if origin and origin not in ours:
            users_db.audit("blocked_origin", None, self.client_address[0], origin=origin[:200], path=self.path[:200])
            return self.send(403, b'{"error":"bad origin"}')
        self.answer(self.post)

    def answer(self, route):
        """Run get() or post(), and turn what it returns (or raises) into the HTTP answer."""
        try:
            u = urlparse(self.path)
        except ValueError:  # "http://[bad/": no browser sends that. Answered, so it's in access.log
            return self.send(400, b'{"error":"bad address"}')
        self.cookie = None  # a route sets this to log someone in or out
        try:
            uid = None if u.path in FILES else users_db.user_of(self.token())  # app files are the same for everyone
            out = route(u, uid)
            if out is not SENT:
                headers = [("Set-Cookie", self.cookie)] if self.cookie else []
                body = json.dumps(out).encode()
                # the Met's data, the same for everyone: 5 to 10 times smaller, felt on a phone. "For you" and "Following" are private: not those
                if re.match(PUBLIC, u.path) and parse_qs(u.query).get("sort") not in (["foryou"], ["following"]) \
                        and "gzip" in self.headers.get("Accept-Encoding", ""):
                    body = gzip.compress(body, 5)
                    headers += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
                self.send(200, body, headers=headers)
        except users_db.Bad as e:
            self.send(e.code, json.dumps({"error": str(e), **e.extra}).encode())
        except GONE:
            self.close_connection = True
        except Exception as e:
            print("error:", u.path, e, file=sys.stderr)  # details stay in the terminal, not the browser
            users_db.audit("server_error", None, self.client_address[0], path=self.path[:200], error=type(e).__name__)
            self.send(502, b'{"error":"Something went wrong on the server"}')

    def token(self):
        """The session token from the browser's cookie, or None."""
        # not SimpleCookie: one cookie it can't read (another program on localhost, any port) and it drops them all
        found = re.search(r"(?:^|;\s*)sid=([\w-]+)", self.headers.get("Cookie", ""))
        return found and found[1]

    def get(self, u, uid):
        if u.path in FILES:
            name, kind = FILES[u.path]
            body = (build_db.ROOT / name).read_bytes()
            if kind == "font/woff2":  # packed already, and a new version would get a new name
                self.send(200, body, kind, [("Cache-Control", "public, max-age=31536000")])
                return SENT
            headers = [("Vary", "Accept-Encoding")]
            # only public things (see PUBLIC too): compressed answers with private data can leak it through their size (BREACH)
            if "gzip" in self.headers.get("Accept-Encoding", ""):
                body = squeeze(body)
                headers.append(("Content-Encoding", "gzip"))
            # an update to app.js or style.css shows at the next reload, never a stale copy
            self.send_revalidated(body, kind, '"' + hashlib.sha256(body).hexdigest()[:16] + '"', headers)
            return SENT
        # only names we made ourselves (32 hex + .jpg/.png): no "../" tricks possible
        if m := re.fullmatch(r"/uploads/([0-9a-f]{32})\.(jpg|png)", u.path):
            file = users_db.UPLOADS / f"{m[1]}.{m[2]}"
            small = users_db.UPLOADS / users_db.small_name(file.name)
            if not file.exists() or not users_db.can_see_file(file.name, uid):  # 404 either way: nothing revealed
                raise users_db.Bad(404, "not found")
            # asked again every time (a 304 costs almost nothing): a picture made private stops showing,
            # even in the browser of someone who saw it while it was public
            if u.query == "small" and small.exists():  # its copy for the wall. The picture itself decides who may see it
                self.send_revalidated(small.read_bytes(), "image/jpeg", f'"{m[1]}-small"')
            else:
                self.send_revalidated(file.read_bytes(), "image/jpeg" if m[2] == "jpg" else "image/png", f'"{m[1]}"')
            return SENT
        if m := re.fullmatch(r"/uploads/([0-9a-f]{32}\.(mp3|m4a))", u.path):
            file = users_db.UPLOADS / m[1]
            if not file.exists() or not users_db.can_see_file(m[1], uid):
                raise users_db.Bad(404, "not found")
            self.send_sound(file, "audio/mpeg" if m[2] == "mp3" else "audio/mp4")
            return SENT
        if u.path == "/api/search":
            p = parse_qs(u.query)
            if view := re.fullmatch(r"poems(?::(\w+))?", param(p, "sort")):  # "poems", "poems:haiku"
                return poem_view(p, view[1] or "")
            if param(p, "sort") == "following":
                return following_feed(p, uid)
            found = feed(p, uid) if is_feed(p) else search(p)
            if found["total"] <= 20 and p.get("sort") != ["foryou"]:
                found["withheld"] = withheld(p)
            if found["total"] <= FEW and param(p, "q") and (not found.get("withheld") or found["withheld"]["works"] < 20):  # 20 works: a name, no typo
                found["meant"] = did_you_mean(param(p, "q"))
                if not found["total"] and not found.get("withheld"):
                    found["meant"] = withheld_meant(param(p, "q"), found["meant"])
            # (also with no words: a department and an era with nothing in common)
            if not found["total"] and not found.get("meant"):
                found["wider"] = wider(p)
            with_poems(found["items"])
            if not num(p, "offset"):
                theme = theme_of_the_week()
                if is_feed(p) or plain(param(p, "q")).strip() in (plain(theme["en"]), plain(theme["fr"])):
                    found["theme"] = theme
            if is_feed(p) and param(p, "sort") in ("", "best") and not num(p, "offset"):
                if (detail := users_db.detail_of_the_day(uid, time.strftime("%Y-%m-%d", time.gmtime()))) and (work := arts([detail["art_id"]])):
                    found["detail"] = {**detail, "work": work[0]}
                if day := never_answered():  # once at the top is enough
                    found["day"] = day
                    found["items"] = [w for w in found["items"] if w["id"] != day["id"]]
            return found
        if u.path == "/api/images":
            ids = [int(x) for x in param(parse_qs(u.query), "ids").split(",") if re.fullmatch(r"\d{1,9}", x)]
            return images(list(dict.fromkeys(ids))[:MAX_IDS], self.client_address[0])
        if m := re.fullmatch(r"/api/word(?:/(\d{4}-\d\d-\d\d))?", u.path):
            today = users_db.days_back(0)[0]
            day = m[1] or today
            try:
                word = word_of(day)
            except ValueError:  # 2027-02-31
                word = None
            if not word or day > today or day < "2026-01-01":
                raise users_db.Bad(404, "No word for that day")
            out = users_db.poems_of_word(day, uid, num(parse_qs(u.query), "before"))
            return {**out, "day": day, "word": word, "works": works_named(word["en"]), "poems": with_art(out["poems"]), "days": [{**d, "word": word_of(d["day"])} for d in out["days"]]}
        if u.path == "/api/day":
            return never_answered()
        if u.path == "/api/suggest":
            return suggest(param(parse_qs(u.query), "q")[:60])
        if u.path == "/api/people":
            return people(param(parse_qs(u.query), "q")[:60], uid)
        if u.path == "/api/departments":
            return departments()
        if m := re.fullmatch(r"/api/work/(\d{1,9})", u.path):
            if found := arts([int(m[1])]):
                return found[0]
            raise users_db.Bad(404, "No such artwork")
        if u.path == "/api/time":
            return centuries()
        if m := re.fullmatch(r"/api/time/(-?\d{1,4})", u.path):
            if not int(m[1]) or int(m[1]) > datetime.now().year:
                raise users_db.Bad(404, "No such year")
            return made_in(int(m[1]), uid, num(parse_qs(u.query), "skip"))
        if m := re.fullmatch(r"/api/pair/(\d{1,9})/(\d{1,9})", u.path):
            return {"works": (two := two_works(m)), **users_db.preferred(uid, *(w["id"] for w in two))}
        if u.path == "/api/me":
            return uid and users_db.me(uid)  # null when logged out
        if u.path in ("/api/hidden", "/api/activity", "/api/sessions", "/api/export", "/api/people/for-me", "/api/notes") and not uid:
            raise users_db.Bad(401, "Log in first")
        if u.path == "/api/notes":
            return with_art(users_db.notes(uid))
        if m := re.fullmatch(r"/api/work/(\d{1,9})/note", u.path):
            return {"body": users_db.note(uid, int(m[1])) if uid else ""}
        if u.path == "/api/people/for-me":
            return people_to_meet(uid)
        if u.path == "/api/hidden":  # your "Not interested" works (only yours)
            return arts(users_db.hidden_works(uid))
        if u.path == "/api/activity":  # your account's recent logins, failed tries, changes
            return users_db.activity(uid)
        if u.path == "/api/sessions":  # your devices logged in now
            return users_db.sessions(uid, self.token())
        if u.path == "/api/export/ready":  # a download can't say no on the page
            if not uid:
                raise users_db.Bad(401, "Log in first")
            if uid in exporting:
                raise users_db.Bad(429, "Your data is already on its way")
            return {"ok": True}
        if u.path == "/api/export":  # "Download my data": a file, not a page
            name = users_db.username_of(uid)
            if self.command == "GET":  # a HEAD gets no data
                users_db.audit("data_exported", name, self.client_address[0])  # a stolen session's first move, too
            self.send_export(uid, name)
            return SENT
        if m := re.fullmatch(r"/api/year/(20\d\d)", u.path):
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return year_of(uid, int(m[1]), zone_of(param(parse_qs(u.query), "zone")))
        if u.path == "/api/card":
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return museum_card(uid)
        if u.path == "/api/guess":
            return guess_game(uid)
        if u.path == "/api/awake":
            return awake(uid)
        if m := re.fullmatch(r"/api/profile/(\w{3,20})", u.path):
            out = users_db.profile(m[1], uid)
            out["artists"] = [artist_card(name) for name in out["artists"]]
            out["poems"] = with_art(out["poems"])
            out["shelf"] = with_art(out["shelf"])
            out["common"]["works"] = arts(out["common"]["works"])
            if out["mine"]:  # only you see what the feed thinks you like, and what you opened
                out["taste"] = my_taste(uid)[0]
                out["memories"] = with_art(users_db.memories(uid, zone=zone_of(param(parse_qs(u.query), "zone"))))
                out["meet"] = people_to_meet(uid)
                out["recent"] = arts(users_db.recent_views(uid))
                titles = {w["id"]: w["title"] for w in arts(list({n["art_id"] for n in out["news"] if n.get("art_id")}))}
                out["news"] = [{**n, "title": n.get("title") or titles.get(n.get("art_id"))} for n in out["news"]]
            return out
        if m := re.fullmatch(r"/api/poems/(\d{1,9})/hang", u.path):
            return hang(users_db.poem(int(m[1]), uid))
        if m := re.fullmatch(r"/api/work/(\d{1,9})/poems", u.path):  # everyone's public ones, the newest first, 20 at a time
            return users_db.poems_about([int(m[1])], 20, param(parse_qs(u.query), "kind"), uid, before=num(parse_qs(u.query), "before")).get(int(m[1]), {"poems": [], "count": 0})
        if m := re.fullmatch(r"/api/work/(\d{1,9})/spots", u.path):  # where people point
            return users_db.spots(uid, int(m[1]))
        if u.path == "/api/artist":
            return artist_room(param(parse_qs(u.query), "name"), uid)
        if m := re.fullmatch(r"/api/work/(\d{1,9})/elsewhere", u.path):
            return elsewhere(int(m[1]))
        if m := re.fullmatch(r"/api/work/(\d{1,9})/collections", u.path):
            return users_db.hung_in(uid, int(m[1]))
        if m := re.fullmatch(r"/api/work/(\d{1,9})/shelf", u.path):
            work = arts([int(m[1])])
            return users_db.things_about(int(m[1]), work[0]["makers"] if work else [], uid)
        if m := re.fullmatch(r"/api/(work|poems)/(\d{1,9})/comments", u.path):
            said = users_db.comments(uid, **{"art_id" if m[1] == "work" else "poem_id": int(m[2])}, before=num(p := parse_qs(u.query), "before"), limit=min(max(num(p, "last"), 0) or 20, 20), only=max(num(p, "only"), 0))
            if m[1] == "work" and "last" in p:  # the work opens
                said["spots"] = len(users_db.spots(uid, int(m[2])))
                said["woken"] = users_db.woken(uid, int(m[2])) if any(w["highlight"] for w in arts([int(m[2])])) else None
            return said
        if m := re.fullmatch(r"/api/postcards/(\d{1,9})", u.path):
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return with_art([users_db.postcard(uid, int(m[1]))])[0]
        if u.path == "/api/postcards/sent":
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return with_art(users_db.sent_postcards(uid, num(parse_qs(u.query), "before")))
        if u.path == "/api/postcards":
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return users_db.more_postcards(uid, num(parse_qs(u.query), "before"))
        if m := re.fullmatch(r"/api/booklets/(\d{1,9})", u.path):
            out = users_db.booklet(int(m[1]), uid)
            return {**out, "poems": with_art(out["poems"])}
        if m := re.fullmatch(r"/api/poems/(\d{1,9})", u.path):
            poem = with_art([users_db.poem(int(m[1]), uid)])[0]
            return {**poem, "word": poem["word"] and {"day": poem["word"], **word_of(poem["word"])}}
        if m := re.fullmatch(r"/api/collections/(\d{1,9})", u.path):
            c = users_db.collection(int(m[1]), uid)
            found = {w["id"]: w for w in arts([i["art_id"] for i in c["items"] if i["type"] == "art"])}
            # a work that left met.db is skipped; the art row is attached to its item
            c["items"] = [{**i, "art": found[i["art_id"]]} if i["type"] == "art" else i
                          for i in c["items"] if i["type"] == "pic" or i["art_id"] in found]
            return c
        self.unknown_path(uid)
        raise users_db.Bad(404, "not found")

    def unknown_path(self, uid):
        """No such page: logged, because scanners (gobuster, nikto) try hundreds: /.env, /wp-admin, /phpmyadmin…"""
        users_db.audit("unknown_path", users_db.username_of(uid) if uid else None, self.client_address[0],
                       method=self.command, path=self.path[:200])

    def receive(self, size):
        users_db.UPLOADS.mkdir(exist_ok=True)
        file = tempfile.TemporaryFile(dir=users_db.UPLOADS)  # not /tmp: often that is the memory
        while size and (piece := self.rfile.read(min(size, 65536))):
            file.write(piece)
            size -= len(piece)
        return file

    def too_heavy(self, uid, reason):
        """The answer to a file refused before it is read. In the audit log too, without its first bytes."""
        users_db.audit("upload_rejected", users_db.username_of(uid) if uid else None, self.client_address[0], reason=reason)
        return users_db.Bad(413, reason)

    def post(self, u, uid):
        size = self.headers.get("Content-Length", "0")
        if not re.fullmatch(r"[0-9]{1,15}", size):  # isdigit() says yes to "²", and int() then crashes
            raise users_db.Bad(400, "bad Content-Length")
        size = int(size)
        picture = u.path.endswith(("/pics", "/avatar", "/small"))
        if sound := u.path == "/api/recordings":
            if not uid:  # before reading 20 MB from a stranger
                raise users_db.Bad(401, "Log in first")
            if size > users_db.MAX_SOUND:
                raise self.too_heavy(uid, "Recordings must be under 20 MB")
        elif size > (users_db.MAX_UPLOAD if picture else MAX_FORM):
            raise self.too_heavy(uid, "Pictures must be under 5 MB") if picture else users_db.Bad(413, "Request too big")
        # a sound waits on the disk, not in the memory: 32 of 20 MB may come at once. The file has no name, and goes with this request
        body = self.receive(size) if sound else self.rfile.read(size)
        if (body.tell() if sound else len(body)) < size:  # the tab was closed halfway: not half a picture
            raise users_db.Bad(400, "Only part of it arrived")

        def form(body=body):
            try:
                f = json.loads(body or b"{}")
                json.dumps(f, ensure_ascii=False).encode()  # half a character ("\ud800") can't be stored or hashed
            except (ValueError, RecursionError):  # RecursionError: [[[[… thousands deep
                f = None
            if not isinstance(f, dict):
                raise users_db.Bad(400, "bad JSON")
            return f

        ip = self.client_address[0]
        if u.path == "/api/signup":
            f = form()
            with fails_lock:
                tries = recent_times(signups, ip, 3600)
                if len(tries) < MAX_SIGNUPS:
                    signups[ip] = tries + [time.time()]
            if len(tries) >= MAX_SIGNUPS:
                users_db.audit("signup_throttled", str(f.get("username") or "")[:40], ip)
                raise users_db.Bad(429, "Too many new accounts from here: try again in an hour")
            token = users_db.signup(f.get("username"), f.get("password"))
            self.log_in(token)
            users_db.note_login(users_db.user_of(token))  # so the next login can say where this one was
            users_db.audit("signup", f["username"], ip)
            return {"ok": True}
        if u.path == "/api/login":
            f = form()
            name = str(f.get("username") or "")[:40]  # missing: "", not the name "None"
            keys = try_keys(name, ip)
            if not take_try(keys):
                users_db.audit("login_throttled", name, ip)
                raise users_db.Bad(429, "Too many tries: wait a minute")
            try:
                token = users_db.login(f.get("username"), f.get("password"), f.get("code"))
            except users_db.Bad as e:
                if e.code == 429:  # MAX_CODES
                    users_db.audit("login_throttled", name, ip)
                elif e.extra.get("wrong_code"):  # the password was right: someone may have it
                    users_db.audit("mfa_failed", name, ip)
                else:  # mfa_asked and no login after it: someone has the password, not the phone
                    users_db.audit("mfa_asked" if e.extra.get("mfa") else "login_failed", name, ip)
                raise
            self.log_in(token)
            forget_tries(keys)
            if getattr(users_db.request, "used_recovery", False):  # the phone is lost, or someone has the codes
                users_db.audit("recovery_code_used", name, ip)
            last = users_db.note_login(users_db.user_of(token))
            users_db.audit("login", name, ip, new_ip=bool(last and last["ip"] != ip))  # not where they were last time
            return {"ok": True, "last": last}  # the page shows it: "Last login: …" (wasn't me?)
        if u.path == "/api/logout":
            users_db.logout(self.token())
            self.cookie = LOGGED_OUT
            if uid:
                users_db.audit("logout", users_db.username_of(uid), ip)
            return {"ok": True}

        if not u.path.startswith("/api/"):  # /wp-login.php, /xmlrpc.php: a scanner, logged in or not
            self.unknown_path(uid)
            raise users_db.Bad(404, "not found")
        if not uid:  # everything below needs an account
            raise users_db.Bad(401, "Log in first")
        # a tab left open while another account logged in from a second one: it must not write to that account
        if self.headers.get("X-Account") not in (None, users_db.username_of(uid)):
            raise users_db.Bad(409, "Another account logged in from another tab: reload this page")
        if m := re.fullmatch(r"/api/sessions/(\d{1,9})/end", u.path):  # log out one device
            with denials_logged(uid, ip, u.path):  # trying other people's session ids: IDOR
                users_db.end_session(uid, int(m[1]))
            users_db.audit("session_ended", users_db.username_of(uid), ip, session=int(m[1]))
            return {"ok": True}
        if u.path == "/api/logout/all":
            users_db.logout_everywhere(uid)
            self.cookie = LOGGED_OUT
            users_db.audit("logout_everywhere", users_db.username_of(uid), ip)
            return {"ok": True}
        if u.path == "/api/profile":
            f = form()
            users_db.update_profile(uid, f.get("display_name"), f.get("bio"))
            return {"ok": True}
        if u.path == "/api/avatar/remove":
            users_db.set_avatar(uid, None)
            return {"ok": True}
        if u.path == "/api/avatar":
            return {"avatar": audited_upload(users_db.set_avatar, uid, ip, body)}
        if u.path in ("/api/password", "/api/account/delete", "/api/mfa/start", "/api/mfa/confirm", "/api/mfa/disable", "/api/mfa/codes"):
            # these check your password or a code too: a stolen session mustn't be a way to guess it without limit
            name = users_db.username_of(uid)
            if u.path == "/api/password":
                users_db.check_new_password(form().get("new"), name)  # a too-easy new one isn't a guess: no try used
            tries = try_keys(name, ip)
            if not take_try(tries):
                users_db.audit("login_throttled", name, ip, path=u.path)
                raise users_db.Bad(429, "Too many tries: wait a minute")
        if u.path == "/api/password":
            f = form()
            with refusal_logged("password_change_failed", name, ip, u.path):
                self.log_in(users_db.change_password(uid, f.get("old"), f.get("new")))
            forget_tries(tries)
            users_db.audit("password_changed", name, ip)
            return {"ok": True}
        if u.path == "/api/mfa/start":
            with refusal_logged("mfa_change_failed", name, ip, u.path, action="on"):
                secret = users_db.mfa_start(uid, form().get("password"))
            forget_tries(tries)
            return {"secret": secret, "uri": f"otpauth://totp/{quote('Bleu Museum:' + name)}?secret={secret}&issuer=Bleu%20Museum"}
        if u.path == "/api/mfa/confirm":
            with refusal_logged("mfa_change_failed", name, ip, u.path, action="on"):
                codes = users_db.mfa_confirm(uid, form().get("code"))
            forget_tries(tries)
            users_db.audit("mfa_enabled", name, ip)
            return {"recovery": codes}
        if u.path == "/api/mfa/disable":
            f = form()
            with refusal_logged("mfa_change_failed", name, ip, u.path, action="off"):
                users_db.mfa_disable(uid, f.get("password"), f.get("code"))
            forget_tries(tries)
            users_db.audit("mfa_disabled", name, ip)
            return {"ok": True}
        if u.path == "/api/mfa/codes":
            f = form()
            with refusal_logged("recovery_codes_failed", name, ip, u.path):
                codes = users_db.mfa_new_codes(uid, f.get("password"), f.get("code"))
            forget_tries(tries)
            users_db.audit("recovery_codes_renewed", name, ip)
            return {"recovery": codes}
        if u.path == "/api/account/delete":
            with refusal_logged("account_delete_failed", name, ip, u.path):
                users_db.delete_account(uid, form().get("password"))
            users_db.audit("account_deleted", name, ip)
            self.cookie = LOGGED_OUT
            return {"ok": True}
        if u.path in ("/api/view", "/api/hide", "/api/unhide"):
            f = form()
            art_id = art_id_of(f)
            {"/api/view": lambda *who: users_db.record_view(*who, zone_of(f.get("zone"))), "/api/hide": users_db.hide,
             "/api/unhide": users_db.unhide}[u.path](uid, art_id)
            return {"ok": True}
        if u.path == "/api/postcards":
            f = form()
            return {"id": users_db.send_postcard(uid, f.get("to"), art_id_of(f), f.get("text"), f.get("spot"), f.get("hunt"), f.get("day"), zone_of(f.get("zone")))}
        if m := re.fullmatch(r"/api/pair/(\d{1,9})/(\d{1,9})", u.path):
            two = [w["id"] for w in two_works(m)]
            users_db.prefer(uid, *two, form().get("art_id"))
            return users_db.preferred(uid, *two)
        if u.path == "/api/notes":
            f = form()
            return {"body": users_db.write_note(uid, art_id_of(f), f.get("text"), f.get("was"), f.get("sent"))}
        if u.path == "/api/guess":
            return guess_game(uid, form())
        if m := re.fullmatch(r"/api/guess/(challenge|show)", u.path):
            return challenge(uid, form(), m[1])
        if u.path == "/api/card":
            users_db.show_stamps(uid, form().get("show"))
            return {"ok": True}
        if u.path == "/api/seen":
            users_db.seen(uid, form().get("what"))
            return {"ok": True}
        if u.path == "/api/report":
            f = form()
            owner, thing = users_db.report(uid, f.get("kind"), f.get("thing"), f.get("reason"))
            users_db.audit("reported", users_db.username_of(uid), ip, kind=f["kind"], thing=thing, owner=owner, reason=f["reason"])
            return {"ok": True}
        if m := re.fullmatch(r"/api/people/(\w{3,20})/(block|unblock)", u.path):
            users_db.block(uid, m[1], m[2] == "block")
            return {"ok": True}
        if m := re.fullmatch(r"/api/people/(\w{3,20})/(follow|unfollow)", u.path):
            return {"followers": users_db.follow(uid, m[1], m[2] == "follow")}
        if u.path == "/api/feed/reset":
            users_db.reset_feed(uid)
            return {"ok": True}
        if u.path == "/api/collections":
            f = form()
            return {"id": users_db.create_collection(uid, f.get("name"), f.get("description"),
                                                     f.get("public", True))}
        if m := re.fullmatch(r"/api/booklets(?:/(\d{1,9}))?", u.path):
            f = form()
            return {"id": users_db.save_booklet(uid, int(m[1]) if m[1] else None, f.get("title"), f.get("poems"))}
        if m := re.fullmatch(r"/api/booklets/(\d{1,9})/delete", u.path):
            users_db.delete_booklet(uid, int(m[1]))
            return {"ok": True}
        if u.path == "/api/artists":
            return artist_card(users_db.add_artist(uid, museum_spelling(form().get("name"))))
        if u.path == "/api/artists/order":
            users_db.reorder_artists(uid, form().get("names"))
            return {"ok": True}
        if u.path == "/api/artists/remove":
            users_db.remove_artist(uid, form().get("name"))
            return {"ok": True}
        if u.path == "/api/poems":
            f = form()
            fields = poem_form(f)
            out = waking(fields[3], lambda: users_db.add_poem(uid, *fields, word=f.get("word")))
            if f.get("answers") is not None:  # it's saved all the same: the page says why it answers nothing
                try:
                    users_db.answer_poem(uid, out["id"], f["answers"])
                except users_db.Bad as problem:
                    out["refused"] = str(problem)
            return out
        if sound:
            fields = thing_form(form(unquote(self.headers.get("X-Fields", ""))))
            return waking(fields[-3], lambda: audited_upload(users_db.add_recording, uid, ip, fields, body))
        if u.path == "/api/shelf":
            f = form()
            fields = thing_form(f)
            return waking(fields[-3], lambda: users_db.add_thing(uid, *fields, back=f.get("back")))
        with denials_logged(uid, ip, u.path):  # someone else's collection, picture or poem answers 404
            if m := re.fullmatch(r"/api/shelf/(\d{1,9})/(edit|delete)", u.path):
                if m[2] == "delete":
                    users_db.delete_thing(uid, int(m[1]))
                else:
                    fields = thing_form(form(), public=False)
                    return waking(fields[-3], lambda: users_db.edit_thing(uid, int(m[1]), *fields))
                return {"ok": True}
            if m := re.fullmatch(r"/api/(work|poems)/(\d{1,9})/comments", u.path):
                about = {"art_id": art_id_of({"art_id": int(m[2])})} if m[1] == "work" else {"poem_id": int(m[2])}
                f = form()
                return waking(about.get("art_id"), lambda: users_db.add_comment(uid, f.get("body"), **about, spot=f.get("spot"), answers=f.get("answers")))
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/hang", u.path):  # "Keep these works"
                f, poem = form(), users_db.poem(int(m[1]), uid)
                ids, lines = f.get("works"), hang(poem)["lines"]
                if f.get("lines") != [line["text"] for line in lines]:  # in another tab
                    raise users_db.Bad(409, "The poem changed: open this page again")
                if not (isinstance(ids, list) and len(ids) == len(lines) and all(type(i) is int and 0 < i < 2**31 for i in ids) and len(arts(ids)) == len(ids)):
                    raise users_db.Bad(400, "No such artwork")
                users_db.keep_hung(uid, int(m[1]), [[line["text"], i] for line, i in zip(lines, ids)])
                return {"ok": True}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/turns", u.path):
                f = form()
                return {"id": users_db.add_turn(uid, int(m[1]), f.get("body"), f.get("after"))}
            if m := re.fullmatch(r"/api/turns/(\d{1,9})/delete", u.path):
                users_db.delete_turn(uid, int(m[1]))
                return {"ok": True}
            if m := re.fullmatch(r"/api/postcards/(\d{1,9})/(delete|found|back)", u.path):
                {"delete": users_db.throw_postcard, "found": users_db.found_postcard, "back": users_db.take_back}[m[2]](uid, int(m[1]))
                return {"ok": True}
            if m := re.fullmatch(r"/api/shelf/(\d{1,9})/(like|unlike)", u.path):
                return {"likes": users_db.like_thing(uid, int(m[1]), m[2] == "like")}
            if m := re.fullmatch(r"/api/collections/(\d{1,9})/(like|unlike)", u.path):
                return {"likes": users_db.like_collection(uid, int(m[1]), m[2] == "like")}
            if m := re.fullmatch(r"/api/comments/(\d{1,9})/(like|unlike)", u.path):
                return {"likes": users_db.like_comment(uid, int(m[1]), m[2] == "like")}
            if m := re.fullmatch(r"/api/comments/(\d{1,9})/edit", u.path):
                users_db.edit_comment(uid, int(m[1]), form().get("body"))
                return {"ok": True}
            if m := re.fullmatch(r"/api/comments/(\d{1,9})/delete", u.path):
                users_db.delete_comment(uid, int(m[1]))
                return {"ok": True}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/(like|unlike)", u.path):
                return {"likes": users_db.like_poem(uid, int(m[1]), m[2] == "like")}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/voice", u.path):
                f = form()
                whole = lambda k: f.get(k) if type(f.get(k)) is int and 0 < f[k] < 2**31 else 0
                users_db.lend_voice(uid, int(m[1]), whole("recording"), None if f.get("turn") is None else whole("turn"))
                return {"ok": True}
            if m := re.fullmatch(r"/api/guests/(\d{1,9})/delete", u.path):
                users_db.tear_out(uid, int(m[1]))
                return {"ok": True}
            if m := re.fullmatch(r"/api/readings/(\d{1,9})/delete", u.path):
                users_db.stop_reading(uid, int(m[1]))
                return {"ok": True}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/(answer|for|line|untie)", u.path):
                {"untie": lambda f: users_db.untie(uid, int(m[1]), f.get("poem")), "answer": lambda f: users_db.answer_poem(uid, int(m[1]), f.get("poem")), "for": lambda f: users_db.dedicate(uid, int(m[1]), f.get("to")),
                 "line": lambda f: users_db.love_line(uid, int(m[1]), f.get("line"))}[m[2]](form())
                return {"ok": True}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/(pin|unpin)", u.path):
                users_db.pin_poem(uid, int(m[1]), m[2] == "pin")
                return {"ok": True}
            if m := re.fullmatch(r"/api/poems/(\d{1,9})/(edit|delete)", u.path):
                if m[2] == "delete":
                    users_db.delete_poem(uid, int(m[1]))
                    return {"ok": True}
                fields = poem_form(form(), public=False)
                return waking(fields[3], lambda: users_db.edit_poem(uid, int(m[1]), *fields))
            if m := re.fullmatch(r"/api/collections/(\d{1,9})/(delete|edit|pics|art|unart|words|room|guest|order|invite|join|leave)", u.path):
                cid, action = int(m[1]), m[2]
                if action == "delete":
                    users_db.delete_collection(uid, cid)
                elif action == "edit":
                    f = form()
                    users_db.update_collection(uid, cid, f.get("name"), f.get("description"), f.get("public"))
                elif action == "pics":
                    # the small copy comes after the picture, in the same body: X-Small says how long it is
                    small = int(self.headers["X-Small"]) if re.fullmatch(r"[1-9]\d{0,6}", self.headers.get("X-Small", "")) else 0
                    cut = max(0, size - small)
                    audited_upload(lambda uid, cid, data: users_db.add_pic(uid, cid, data, body[cut:]), uid, ip, cid, body[:cut])
                elif action == "invite":
                    users_db.invite(uid, cid, form().get("username"))
                elif action == "join":
                    users_db.join(uid, cid)
                elif action == "leave":
                    users_db.leave(uid, cid, form().get("username"))
                elif action == "room":
                    f = form()
                    users_db.set_room(uid, cid, f.get("item"), f.get("title"))
                elif action == "guest":
                    users_db.write_in(uid, cid, form().get("text"))
                elif action == "order":
                    f = form()
                    users_db.reorder(uid, cid, f.get("order"), f.get("rooms"))
                else:
                    f = form()
                    art_id = art_id_of(f)
                    if action == "art":
                        same_person = users_db.add_art(uid, cid, art_id, f.get("position"), f.get("by"))
                        if f.get("words") and same_person:  # Undo: your words come back too, not someone else's
                            with suppress(users_db.Bad):
                                users_db.set_words(uid, cid, art_id, f["words"])
                        if f.get("room"):  # Undo by the owner, and the room it started (add_art() remembers it for the others)
                            with suppress(users_db.Bad):
                                users_db.set_room(uid, cid, f"art:{art_id}", f["room"])
                    elif action == "words":
                        users_db.set_words(uid, cid, art_id, f.get("words"))
                    else:
                        users_db.remove_art(uid, cid, art_id)
                return {"ok": True}
            if m := re.fullmatch(r"/api/pics/(\d{1,9})/(delete|caption|small)", u.path):
                if m[2] == "delete":
                    users_db.delete_pic(uid, int(m[1]))
                elif m[2] == "small":
                    users_db.add_small(uid, int(m[1]), body)
                else:
                    users_db.caption_pic(uid, int(m[1]), form().get("title"))
                return {"ok": True}
        self.unknown_path(uid)
        raise users_db.Bad(404, "not found")

    def log_in(self, token):
        # HttpOnly: page JavaScript can't read it. SameSite=Strict: other sites can't send it.
        self.cookie = f"sid={token}; Max-Age={users_db.SESSION_DAYS * 86400}; Path=/; HttpOnly; SameSite=Strict{SECURE}"

    def log_message(self, *a):
        pass  # not stderr: every request goes to logs/access.log instead (log_request)

    def log_request(self, code="-", size="-"):
        """Every answer, one line in Apache's "combined" format: Wazuh's built-in web rules (SQL injection,
        XSS, scanners, floods of 400s) read it as it is. Quotes and control characters come escaped (\\" and \\n),
        so a request can't fake a line. Next to auth.log, so the tests write theirs to a temp folder."""
        # cut, or 21 requests of 1 MB push all the others out of the log. The end stays: Wazuh wants its " HTTP/1.1"
        esc = lambda text, most=500: json.dumps(text[:most] + text[most:][-9:] if text else "-")[1:-1]
        headers = getattr(self, "headers", None) or {}  # a garbled request line has none
        when = datetime.now(timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
        users_db.append_log(users_db.AUDIT_LOG.with_name("access.log"),
                            f'{self.client_address[0]} - - [{when}] "{esc(self.requestline, MAX_LINE)}" {int(code)} - '
                            f'"{esc(headers.get("Referer"))}" "{esc(headers.get("User-Agent"))}"')


def trial():
    """The whole start of the code on disk, on another port and with a copy of users.db: "import server" alone would miss
    a mistake at the end of this file, and a refused version mustn't change your data. Returns what went wrong, or ""."""
    with tempfile.TemporaryDirectory() as folder:  # only yours to read, and gone after it
        try:
            check = subprocess.run([sys.executable, "server.py"], cwd=build_db.ROOT, capture_output=True, text=True, timeout=180,
                                   env={**os.environ, "PORT": "0", "TRIAL": folder})
        except subprocess.TimeoutExpired:  # met.db takes 30 s to build
            return "It didn't start in 3 minutes."
    return "" if check.returncode == 0 else check.stderr or "It stopped without a word."


def use_copies(folder):
    """For trial(): users.db, uploads/, logs/ and a met.db to build are in that folder, not here."""
    with closing(sqlite3.connect(users_db.DB_PATH)) as con, closing(sqlite3.connect(folder / "users.db")) as copy:
        con.backup(copy)
    users_db.DB_PATH, users_db.UPLOADS, users_db.AUDIT_LOG = folder / "users.db", folder / "uploads", folder / "logs" / "auth.log"
    if not build_db.up_to_date():
        build_db.DB = folder / "met.db"


def restart_when_changed(every=2):
    """The code changed: start again with it, in the same terminal. Not in the middle of an edit (the files must stay
    still for one round), and not with code that doesn't start: then this version stays up. Logins are in users.db: kept."""
    stamps = lambda: {file.name: file.stat().st_mtime_ns for file in build_db.ROOT.glob("*.py")}
    running = before = stamps()
    while True:
        time.sleep(every)
        try:
            now = stamps()
        except OSError:  # an editor swaps the file at this moment
            continue
        if now != running and now == before:
            problem = trial()
            if stamps() != now:  # saved again meanwhile: that version needs its own trial
                before = None
                continue
            if not problem:
                print("The code changed: restarting", flush=True)
                os.execv(sys.executable, [sys.executable, "-u", *sys.argv])
            print("The code changed but doesn't start, so the version before stays up:\n" + problem, file=sys.stderr, flush=True)
            running = now  # said once, until the next change
        before = now


def backup_every_day():
    """Looks every hour, so a computer that sleeps at night gets its backup too, and a USB stick may be plugged in later."""
    said = None
    while True:
        try:
            if "BACKUPS" not in os.environ:  # a folder you chose isn't made: its disk may not be plugged in
                os.makedirs(BACKUPS, mode=0o700, exist_ok=True)
            if made := users_db.daily_backup(BACKUPS):
                print(f"Backup made: {made}", flush=True)
                if "BACKUPS" in os.environ and users_db.on_this_disk(BACKUPS):
                    print("Careful: that folder is on the same disk as the site. Is the USB stick plugged in?", flush=True)
            said = None
        except Exception as e:  # never the end of the site, nor of the backups to come
            if str(e) != said:  # once, not every hour
                said = str(e)
                with suppress(OSError):  # a full disk: even saying it fails
                    print(f"No backup made. {e}", file=sys.stderr, flush=True)
                    users_db.audit("backup_failed", None, "server", reason=said)
        time.sleep(3600)


if __name__ == "__main__":
    if "TRIAL" in os.environ:
        use_copies(Path(os.environ["TRIAL"]))
    if not build_db.up_to_date():
        print("Building the database (about 30 s, only once)...")
        build_db.build()
    users_db.init()
    try:
        server = Server((HOST, PORT), Handler)
    except OSError as e:
        busy = e.errno == errno.EADDRINUSE
        sys.exit(f"Can't listen on {HOST}:{PORT} ({e.strerror})." +
                 (" Is server.py already running in another terminal?" if busy else " Is HOST this computer's address?"))
    if HTTPS:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(CERT, KEY)
        # the handshake happens in each request's own thread: a slow one can't stall the others
        server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    here = "localhost" if HOST in ("127.0.0.1", "0.0.0.0") else HOST  # one address only: localhost doesn't answer then
    print(f"Open {'https' if HTTPS else 'http'}://{here}:{PORT}   (Ctrl+C to stop)")
    if HOST != "127.0.0.1":
        print(f"Listening on {HOST}: other computers on the network can reach it" + ("" if HTTPS else ", over plain HTTP"))
    jobs = [threading.Thread(target=job, daemon=True) for job in (restart_when_changed, *([backup_every_day] if BACKUPS else []))]
    if "TRIAL" in os.environ:  # it starts: that's all we wanted to know
        sys.exit()
    # the word lists, now: built by the first search, everyone who comes at that moment builds them again (10 s and more)
    known_sounds()
    withheld_names()
    for job in jobs:
        job.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass

"""Local Met art viewer.  Run:  python3 server.py  then open http://localhost:8765"""
import difflib
import errno
import functools
import gzip
import hashlib
import html
import json
import math
import os
import re
import sqlite3
import ssl
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import build_db
import users_db
from explain import explain
from french import in_english

PORT = int(os.environ.get("PORT", 8765))
# only this computer by default. The lab's attacker VM needs HOST=0.0.0.0 (every network card): then the
# audit log shows its real address, not 127.0.0.1. Use HTTPS then (README), passwords cross the network.
HOST = os.environ.get("HOST", "127.0.0.1")
PAGE = 40
MAX_IDS = 60  # most works one /api/images request may ask for
FEW = 2  # a search with this many works or less may be a typo ("portait" is on 2)
# words that say nothing about the art: "the cat" is a search for cat (alone, "a" still searches for a)
LITTLE_WORDS = set("the a an of and in on to with by for from at s le la les l un une du des de d et en au aux avec dans sur".split())
ALSO = {"african": "africa", "armour": "armor", "jewellery": "jewelry", "colour": "color", "grey": "gray"}  # as the Met says it
MAX_WORDS = 10  # most words one search looks for
# the feed doesn't look at the department: a taste for "Prints" isn't one for all of Drawings and Prints
ABOUT_THE_ART = "{title artist culture medium kind classification tags}"
FEED_TERMS = 8  # how many of your favourite artists/tags/cultures the feed looks for
FEED_FIELDS = (("artist", 3), ("culture", 2), ("tags", 2), ("classification", 1))  # an artist says most
TASTE_PER_PAGE = 32  # feed page = 32 works matching your taste...
EXPLORE_PER_PAGE = 8  # ...+ 8 random highlights outside it, so you don't get stuck in a bubble
API = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{}"
# the only files the browser may ask for
FILES = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("actions/app.js", "text/javascript"),
    "/zoom.js": ("actions/zoom.js", "text/javascript"),
    "/icon.png": ("icon.png", "image/png"),
    "/manifest.json": ("manifest.json", "application/manifest+json"),
}
PUBLIC = r"/api/(search|images|suggest|departments|work/\d+|image/\d+)$"  # answers with nothing about you in them
squeeze = functools.lru_cache(8)(functools.partial(gzip.compress, mtime=0))  # mtime=0: same file, same bytes, same ETag
slots = threading.Semaphore(10)  # stay polite with the Met API
pool = ThreadPoolExecutor(10)    # looks up the works of one /api/images request side by side
fails = {}  # "ip:1.2.3.4" or "user:alice" -> times of recent failed logins
signups = {}  # "1.2.3.4" -> times of recent signup tries
fails_lock = threading.Lock()  # guards both
MAX_FAILS = 5  # per minute, per address AND per username (so many addresses can't hammer one account)
MAX_SIGNUPS = 10  # per hour, per address: no account farms, no guessing usernames through "already taken"
# What the page may load. Blocks injected scripts, and other sites framing us (clickjacking).
# blob: = a picture you picked, previewed before it's uploaded; data: = the small SVG icons in style.css
CSP = ("default-src 'self'; img-src 'self' blob: data: https://*.metmuseum.org; "
       "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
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
    return con


def param(p, k):
    return p.get(k, [""])[0]


def num(p, k, default=0):
    return int(param(p, k)) if re.fullmatch(r"-?\d{1,9}", param(p, k)) else default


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


def search(p, match=None, skip=(), boost=(), limit=PAGE, offset=None):
    """match = extra FTS query (the feed's taste), skip = art ids to leave out,
    boost = departments to push up (feed only), limit = works per page,
    offset = instead of the page's."""
    get = lambda k: param(p, k)
    where, args, join = [], [], ""
    # 10 different words is more than anyone types; 200 cost the server 3 s a search
    start, end, text = century_of(get("q").lower())
    words = words_of(text)
    # "cats" finds "cat" too, "armour" finds "armor", and "épée" finds swords
    also = lambda w: "".join(f' OR "{other}"' for other in (w[:-1] if len(w) > 3 and w.endswith("s") else "", ALSO.get(w),
                                                            *(form for e in in_english(plain(w)) for form in (e, e + "s"))) if other)
    fts = [" AND ".join(f'("{w}"*{also(w)})' for w in words)] if words else []
    if match:
        fts.append(match)
    if fts:  # one MATCH per query: the typed words AND the feed's taste
        join = "JOIN fts ON fts.rowid = art.id"
        where.append("fts MATCH ?")
        args.append(" AND ".join(f"({q})" for q in fts))
    if skip:
        where.append(f"art.id NOT IN ({','.join('?' * len(skip))})")
        args.extend(skip)
    if get("dept"):
        where.append("art.department = ?")  # the search index has one too
        args.append(get("dept"))
    if get("from"):
        where.append("y1 >= ?")
        args.append(num(p, "from"))
    if get("to"):
        where.append("y0 < ?")
        args.append(num(p, "to"))
    if end is not None:
        where.append("y1 > ? AND y0 < ?")  # "1700–1800" isn't 19th century
        args += [start, end]
    if get("hl") == "1":
        where.append("highlight = 1")
    cond = "WHERE " + " AND ".join(where) if where else ""

    sort, order_args = get("sort"), []
    if sort == "old":
        order = "y0 IS NULL, y0, art.id"
    elif sort == "new":
        order = "y1 IS NULL, y1 DESC, art.id"
    elif (sort == "best" and words) or match:
        # title and artist count most, the department least
        order = "bm25(fts, 8, 8, 3, 1, 3, 1, 2, .5, 2) - highlight * 4, art.id"
        if words and not match:
            # whole words first: "cat" also finds Catherine and catalogues, but cats (or a cat) go before them
            order = "art.id NOT IN (SELECT rowid FROM fts WHERE fts MATCH ?), " + order
            order_args = [" AND ".join(f'("{w}" OR "{w}s"{also(w)})' for w in words)]
    else:  # shuffle: same seed = same order, so paging works
        order, order_args = "(art.id * ?) % 999983, art.id", [max(1, num(p, "seed", 1))]

    with_con = connect()
    try:
        total = with_con.execute(f"SELECT count(*) FROM art {join} {cond}", args).fetchone()[0]
        query = f"SELECT art.* FROM art {join} {cond} ORDER BY {order} LIMIT ? OFFSET ?"
        score_args = []
        if match:
            # feed: at most 2 works per artist in each "round", so one artist can't fill the page.
            # bm25 can't go inside a window function, so score first, then rank in an outer query.
            # shortcut: first 18 letters = same artist ("Katsushika Hokusai" = "Katsushika Hokusai 葛飾北斎"); an artist id column would be exact
            score = order.removesuffix(", art.id")
            if boost:  # your favourite departments come a bit earlier
                score += f" - (art.department IN ({','.join('?' * len(boost))})) * 3"
                score_args = list(boost)
            query = f"""SELECT * FROM (SELECT art.*, {score} AS score
                                        FROM art {join} {cond})
                        ORDER BY (row_number() OVER (PARTITION BY coalesce(substr(nullif(artist, ''), 1, 18), id)
                                                     ORDER BY score, id) - 1) / 2, score, id
                        LIMIT ? OFFSET ?"""
        # placeholders in SELECT come before the ones in WHERE, so score_args go first
        found = with_con.execute(query, [*score_args, *args, *order_args, limit, max(0, num(p, "offset") if offset is None else offset)]).fetchall()
    finally:
        with_con.close()
    items = [as_work(r) for r in found]
    for item in items:
        item.pop("score", None)
    return {"total": total, "page": PAGE, "items": items}


def wider(p):
    """For a search that found nothing: how many works it finds without "Highlights only" ({"hl": 10}),
    else without any filter ({"all": 10}), else {}: the button on the page never leads to nothing again."""
    for name, dropped in ("hl", ["hl"]), ("all", ["hl", "dept", "from", "to"]):
        if total := search({k: v for k, v in p.items() if k not in dropped}, limit=1)["total"]:
            return {name: total}
    return {}


def departments():
    con = connect()
    try:
        return [list(r) for r in con.execute(
            "SELECT department, count(*) FROM art GROUP BY 1 ORDER BY 1")]
    finally:
        con.close()


def image(oid):
    con = connect()
    try:
        row = con.execute("SELECT small, large, extra FROM images WHERE id = ?", (oid,)).fetchone()
        if row is None:
            if not con.execute("SELECT 1 FROM art WHERE id = ?", (oid,)).fetchone():
                # not a work here: don't ask the Met (a script could get us blocked) and don't store it
                return {"small": "", "large": "", "extra": []}
            o = {}
            with slots:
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
    """A 404 inside: the collection or picture is missing or someone else's (the answer doesn't say
    which). Logged, because many in a row means someone is trying other people's ids (IDOR)."""
    try:
        yield
    except users_db.Bad as e:
        if e.code == 404:
            users_db.audit("not_owner_or_missing", users_db.username_of(uid), ip, path=path)
        raise


def audited_upload(save, uid, ip, *args):
    """save(uid, *args), the picture last. A refused picture goes to the audit log with its first
    bytes, so a script dressed up as a picture shows up there (3c3f706870 = "<?php")."""
    try:
        return save(uid, *args)
    except users_db.Bad as e:
        if e.code in (413, 415):
            users_db.audit("upload_rejected", users_db.username_of(uid), ip, reason=str(e), head=args[-1][:8].hex())
        raise


@functools.lru_cache(maxsize=512)
def plain(text):
    """Small letters without accents, like the search index."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def suggest(text):
    """Up to 8 artists whose name has these words (the last one may be half typed), most works first
    (a highlight counts for 20: Leonardo da Vinci has 7 works, 3 of them highlights, and goes before Leonardo Marini's 35).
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
    for artist in (name for credit, _ in rows for name in credit.split(", ") if is_meant(name)):
        # "Teisai Hokuba 蹄斎北馬" -> "Teisai Hokuba": the name in another script at the end goes (search finds both)
        name = re.sub(r"\s+[^\u0000-\u024f\s]+$", "", artist) or artist
        if re.match(r"(unknown|unidentified|anonymous)\b", name, re.I):
            continue  # "no name" isn't an artist to suggest (searching for it still works)
        if name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names[:8]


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


def art_id_of(f):
    """The form's art_id, if it's a work in met.db."""
    art_id = f.get("art_id")
    if type(art_id) is not int or not arts([art_id]):
        raise users_db.Bad(400, "No such artwork")
    return art_id


def recent_times(store, key, window):
    """store[key]'s times from the last `window` seconds. Forgets keys with nothing that recent,
    so the dict can't grow forever. Call it holding fails_lock."""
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


def taste(weighted):
    """Your favourite things, from [(work, weight)]: artists, cultures, tags and kinds
    that come back most in what you like, rare ones first. Disliked ones (weight < 0) drop out."""
    score = Counter()
    for work, weight in weighted:
        for field, field_weight in FEED_FIELDS:
            for term in (work[field] or "").split(", "):
                if re.search(r"\w", term):
                    score[term.strip()] += weight * field_weight
    candidates = [t for t, s in score.most_common(30) if s > 0]  # only check rarity of the top ones
    ranked = sorted(candidates, key=lambda t: score[t] * rarity(t), reverse=True)
    chosen = []
    for term in ranked:
        if rarity(term) <= 0:
            continue
        # name variants ("Katsushika Hokusai 葛飾北斎") take one slot: keep the shorter, it matches both
        same = next((c for c in chosen if c.lower() in term.lower() or term.lower() in c.lower()), None)
        if same is None:
            chosen.append(term)
        elif len(term) < len(same):
            chosen[chosen.index(same)] = term
    return chosen[:FEED_TERMS]


def try_keys(name, ip):
    """What a password try counts against: the address, and the username. From an address that user has
    logged in from, the username's count is separate: strangers' tries can't lock the owner out."""
    known = users_db.known_address(name, ip)
    return ["ip:" + ip, "user:" + name.lower() + (" from " + ip if known else "")]


def take_try(keys):
    """Count one password try for each key ("ip:…", "user:…"). False when a key already had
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


def favourite_departments(weighted, top=2):
    score = Counter()
    for work, weight in weighted:
        score[work["department"]] += weight
    return [d for d, s in score.most_common(top) if d and s > 0]


def reason(work, terms):
    """Which of your taste terms this work matched (the first one), or None."""
    text = " | ".join(str(work[f] or "") for f, _ in FEED_FIELDS).lower()
    return next((t for t in terms if t.lower() in text), None)


def my_taste(uid):
    """(taste terms, [(work, weight)], art ids to skip) for a user: what the feed knows about them."""
    weights, skip = users_db.signals(uid) if uid else ({}, [])
    weighted = [(w, weights[w["id"]]) for w in arts(list(weights))]
    return taste(weighted), weighted, skip


def feed(p, uid):
    """For you: works like the ones you save and open, 1 in 5 a surprise outside your taste."""
    terms, weighted, skip = my_taste(uid)
    if not terms:  # logged out or nothing saved/opened yet: a shuffle, or the best matches for the typed words
        return search({**p, "sort": ["best"]})

    page = max(0, num(p, "offset")) // PAGE
    mine = search(p, f"{ABOUT_THE_ART} : ({' OR '.join(map(phrase, terms))})", skip, favourite_departments(weighted),
                  TASTE_PER_PAGE, page * TASTE_PER_PAGE)
    pages = math.ceil(mine["total"] / TASTE_PER_PAGE)
    # when the matches run out (few teapots match your taste), go on with everything else the search finds.
    # "best" is a shuffle when no word is typed
    limit, offset = ((EXPLORE_PER_PAGE, page * EXPLORE_PER_PAGE) if page < pages
                     else (PAGE, pages * EXPLORE_PER_PAGE + (page - pages) * PAGE))
    surprise = search({**p, "sort": ["best"]}, None, skip, limit=limit, offset=offset)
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
    rest = max(0, surprise["total"] - pages * EXPLORE_PER_PAGE)
    return {"total": pages * PAGE + rest, "page": PAGE, "items": items, "taste": terms}


def images(ids):
    """Image links of many works: {"id": {...}}, or {"id": None} if that one failed."""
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
    # pool.map runs one() on every id at the same time, and gives the answers back in order
    new = [i for i in ids if i not in found]
    found.update(zip(new, pool.map(one, new)))
    return {str(i): found[i] for i in ids}


MAX_CONNECTIONS = 32  # open at once per address (a browser uses ~6): one slowloris can't take every thread
connections = {}      # "1.2.3.4" -> connections open now
refused_logged = {}   # "1.2.3.4" -> when its last refusal was logged
connections_lock = threading.Lock()


class Server(ThreadingHTTPServer):
    def process_request(self, request, client_address):
        ip = client_address[0]
        with connections_lock:
            full = connections.get(ip, 0) >= MAX_CONNECTIONS
            if not full:
                connections[ip] = connections.get(ip, 0) + 1
            log_it = full and time.time() - refused_logged.get(ip, 0) > 10  # once per 10 s: no log flood
            if log_it:
                refused_logged[ip] = time.time()
        if full:
            if log_it:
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
        # a browser dropping a connection (tab closed, phone asleep) is normal: no traceback for that
        if not isinstance(sys.exc_info()[1], (ConnectionError, ssl.SSLError)):
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    # a connection that goes quiet for 30 s is closed: open-and-wait clients (slowloris) can't pile up threads
    timeout = 30
    # keep-alive: a page's many small requests share a few connections (one TLS handshake each, not one per
    # request). Safe because every answer says its Content-Length.
    protocol_version = "HTTP/1.1"

    def send(self, code, body, kind="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", kind if kind.startswith("image/") else kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if kind == "application/json":
            self.send_header("Cache-Control", "no-store")  # answers can hold private data
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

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
                # the Met's data, the same for everyone: 5 to 10 times smaller, felt on a phone. "For you" is private: not that one
                if re.match(PUBLIC, u.path) and parse_qs(u.query).get("sort") != ["foryou"] \
                        and "gzip" in self.headers.get("Accept-Encoding", ""):
                    body = gzip.compress(body, 5)
                    headers += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
                self.send(200, body, headers=headers)
        except users_db.Bad as e:
            self.send(e.code, json.dumps({"error": str(e), **e.extra}).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            print("error:", u.path, e, file=sys.stderr)  # details stay in the terminal, not the browser
            users_db.audit("server_error", None, self.client_address[0], path=self.path[:200], error=type(e).__name__)
            self.send(502, b'{"error":"Something went wrong on the server"}')

    def token(self):
        """The session token from the browser's cookie, or None."""
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        return jar["sid"].value if "sid" in jar else None

    def get(self, u, uid):
        if u.path in FILES:
            name, kind = FILES[u.path]
            body = (build_db.ROOT / name).read_bytes()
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
            if not file.exists() or not users_db.can_see_file(file.name, uid):  # 404 either way: nothing revealed
                raise users_db.Bad(404, "not found")
            # asked again every time (a 304 costs almost nothing): a picture made private stops showing,
            # even in the browser of someone who saw it while it was public
            self.send_revalidated(file.read_bytes(), "image/jpeg" if m[2] == "jpg" else "image/png", f'"{m[1]}"')
            return SENT
        if u.path == "/api/search":
            p = parse_qs(u.query)
            found = feed(p, uid) if p.get("sort") == ["foryou"] else search(p)
            if found["total"] <= FEW and param(p, "q"):
                found["meant"] = did_you_mean(param(p, "q")[:200])
            # (also with no words: a department and an era with nothing in common)
            if not found["total"] and not found.get("meant"):
                found["wider"] = wider(p)
            return found
        if u.path == "/api/images":
            text = parse_qs(u.query).get("ids", [""])[0]
            ids = [int(x) for x in text.split(",") if re.fullmatch(r"\d{1,9}", x)]
            return images(list(dict.fromkeys(ids))[:MAX_IDS])
        if u.path == "/api/suggest":
            return suggest(parse_qs(u.query).get("q", [""])[0][:60])
        if u.path == "/api/departments":
            return departments()
        if m := re.fullmatch(r"/api/work/(\d{1,9})", u.path):
            if found := arts([int(m[1])]):
                return found[0]
            raise users_db.Bad(404, "No such artwork")
        if m := re.fullmatch(r"/api/image/(\d{1,9})", u.path):
            return image(int(m[1]))
        if u.path == "/api/me":
            return uid and users_db.me(uid)  # null when logged out
        if u.path == "/api/hidden":  # your "Not interested" works (only yours)
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return arts(users_db.hidden_works(uid))
        if u.path == "/api/activity":  # your account's recent logins, failed tries, changes
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return users_db.activity(uid)
        if u.path == "/api/sessions":  # your devices logged in now
            if not uid:
                raise users_db.Bad(401, "Log in first")
            return users_db.sessions(uid, self.token())
        if u.path == "/api/export":  # "Download my data": a file, not a page
            if not uid:
                raise users_db.Bad(401, "Log in first")
            name = users_db.username_of(uid)
            users_db.audit("data_exported", name, self.client_address[0])  # a stolen session's first move, too
            self.send(200, json.dumps(users_db.export_data(uid), indent=1).encode(),
                      headers=[("Content-Disposition", f'attachment; filename="bleu-museum-{name}.json"')])
            return SENT
        if m := re.fullmatch(r"/api/profile/(\w{3,20})", u.path):
            out = users_db.profile(m[1], uid)
            if out["mine"]:  # only you see what the feed thinks you like, and what you opened
                out["taste"] = my_taste(uid)[0]
                out["recent"] = arts(users_db.recent_views(uid))
            return out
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

    def post(self, u, uid):
        size = self.headers.get("Content-Length", "0")
        if not re.fullmatch(r"[0-9]{1,15}", size):  # isdigit() says yes to "²", and int() then crashes
            raise users_db.Bad(400, "bad Content-Length")
        size = int(size)
        if size > users_db.MAX_UPLOAD:
            raise users_db.Bad(413, "Pictures must be under 5 MB" if u.path.endswith(("/pics", "/avatar"))
                               else "Request too big")
        body = self.rfile.read(size)

        def form():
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
                if e.extra.get("wrong_code"):  # the password was right: someone may have it
                    users_db.audit("mfa_failed", name, ip)
                elif not e.extra.get("mfa"):  # (asking for the code isn't a failure)
                    users_db.audit("login_failed", name, ip)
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

        if not uid:  # everything below needs an account
            raise users_db.Bad(401, "Log in first")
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
            users_db.remove_avatar(uid)
            return {"ok": True}
        if u.path == "/api/avatar":
            return {"avatar": audited_upload(users_db.set_avatar, uid, ip, body)}
        if u.path == "/api/mfa/confirm":
            codes = users_db.mfa_confirm(uid, form().get("code"))
            users_db.audit("mfa_enabled", users_db.username_of(uid), ip)
            return {"recovery": codes}
        if u.path in ("/api/password", "/api/account/delete", "/api/mfa/start", "/api/mfa/disable", "/api/mfa/codes"):
            # these check your password too: a stolen session mustn't be a way to guess it without limit
            name = users_db.username_of(uid)
            if u.path == "/api/password":
                users_db.check_new_password(form().get("new"), name)  # a too-easy new one isn't a guess: no try used
            tries = try_keys(name, ip)
            if not take_try(tries):
                users_db.audit("login_throttled", name, ip, path=u.path)
                raise users_db.Bad(429, "Too many tries: wait a minute")
        if u.path == "/api/password":
            f = form()
            try:
                self.log_in(users_db.change_password(uid, f.get("old"), f.get("new")))
            except users_db.Bad:
                users_db.audit("password_change_failed", name, ip)
                raise
            forget_tries(tries)
            users_db.audit("password_changed", name, ip)
            return {"ok": True}
        if u.path == "/api/mfa/start":
            f = form()
            try:
                secret = users_db.mfa_start(uid, f.get("password"))
            except users_db.Bad:
                users_db.audit("mfa_change_failed", name, ip, action="on")
                raise
            forget_tries(tries)
            return {"secret": secret, "uri": f"otpauth://totp/{quote('Bleu Museum:' + name)}?secret={secret}&issuer=Bleu%20Museum"}
        if u.path == "/api/mfa/disable":
            f = form()
            try:
                users_db.mfa_disable(uid, f.get("password"), f.get("code"))
            except users_db.Bad:  # a stolen session guessing the password, or trying to take the second step off
                users_db.audit("mfa_change_failed", name, ip, action="off")
                raise
            forget_tries(tries)
            users_db.audit("mfa_disabled", name, ip)
            return {"ok": True}
        if u.path == "/api/mfa/codes":
            f = form()
            try:
                codes = users_db.mfa_new_codes(uid, f.get("password"), f.get("code"))
            except users_db.Bad:
                users_db.audit("recovery_codes_failed", name, ip)  # the right session but not the right secrets
                raise
            forget_tries(tries)
            users_db.audit("recovery_codes_renewed", name, ip)
            return {"recovery": codes}
        if u.path == "/api/account/delete":
            try:
                users_db.delete_account(uid, form().get("password"))
            except users_db.Bad:
                users_db.audit("account_delete_failed", name, ip)
                raise
            users_db.audit("account_deleted", name, ip)
            self.cookie = LOGGED_OUT
            return {"ok": True}
        if u.path in ("/api/view", "/api/hide", "/api/unhide"):
            art_id = art_id_of(form())
            {"/api/view": users_db.record_view, "/api/hide": users_db.hide,
             "/api/unhide": users_db.unhide}[u.path](uid, art_id)
            return {"ok": True}
        if u.path == "/api/feed/reset":
            users_db.reset_feed(uid)
            return {"ok": True}
        if u.path == "/api/collections":
            f = form()
            return {"id": users_db.create_collection(uid, f.get("name"), f.get("description"),
                                                     f.get("public", True))}
        with denials_logged(uid, ip, u.path):  # someone else's collection or picture answers 404
            if m := re.fullmatch(r"/api/collections/(\d{1,9})/(delete|edit|pics|art|unart|order)", u.path):
                cid, action = int(m[1]), m[2]
                if action == "delete":
                    users_db.delete_collection(uid, cid)
                elif action == "edit":
                    f = form()
                    users_db.update_collection(uid, cid, f.get("name"), f.get("description"), f.get("public"))
                elif action == "pics":
                    audited_upload(users_db.add_pic, uid, ip, cid, body)
                elif action == "order":
                    users_db.reorder(uid, cid, form().get("order"))
                else:
                    f = form()
                    art_id = art_id_of(f)
                    if action == "art":
                        users_db.add_art(uid, cid, art_id, f.get("position"))
                    else:
                        users_db.remove_art(uid, cid, art_id)
                return {"ok": True}
            if m := re.fullmatch(r"/api/pics/(\d{1,9})/(delete|caption)", u.path):
                if m[2] == "delete":
                    users_db.delete_pic(uid, int(m[1]))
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
        esc = lambda text: json.dumps(text or "-")[1:-1]
        headers = getattr(self, "headers", None) or {}  # a garbled request line has none
        when = datetime.now(timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
        users_db.append_log(users_db.AUDIT_LOG.with_name("access.log"),
                            f'{self.client_address[0]} - - [{when}] "{esc(self.requestline)}" {int(code)} - '
                            f'"{esc(headers.get("Referer"))}" "{esc(headers.get("User-Agent"))}"')


if __name__ == "__main__":
    if not build_db.DB.exists():
        print("First run: building the database (about 30 s)...")
        build_db.build()
    with closing(connect()) as con:
        if "date" not in [column["name"] for column in con.execute("PRAGMA table_info(fts)")]:
            print("Updating the search (a few seconds, only once)...")  # a met.db made before it had them
            build_db.index(con)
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
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass

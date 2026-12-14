"""Local Met art viewer.  Run:  python3 server.py  then open http://localhost:8765"""
import functools
import json
import math
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import build_db
import users_db

PORT = 8765
PAGE = 40
MAX_IDS = 60  # most works one /api/images request may ask for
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
}
slots = threading.Semaphore(10)  # stay polite with the Met API
pool = ThreadPoolExecutor(10)    # looks up the works of one /api/images request side by side
fails = {}  # "ip:1.2.3.4" or "user:alice" -> times of recent failed logins
fails_lock = threading.Lock()
MAX_FAILS = 5  # per minute, per address AND per username (so many addresses can't hammer one account)
# What the page may load. Blocks injected scripts, and other sites framing us (clickjacking).
# blob: = a picture you picked, previewed before it's uploaded
CSP = ("default-src 'self'; img-src 'self' blob: https://*.metmuseum.org; "
       "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
LOGGED_OUT = "sid=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"
SENT = object()  # a route returns this when it already sent its own answer (files, pictures)


def connect():
    con = sqlite3.connect(build_db.DB, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def param(p, k):
    return p.get(k, [""])[0]


def num(p, k, default=0):
    return int(param(p, k)) if re.fullmatch(r"-?\d{1,9}", param(p, k)) else default


def search(p, match=None, skip=(), boost=(), limit=PAGE, offset=None, count=True):
    """match = extra FTS query (the feed's taste), skip = art ids to leave out,
    boost = departments to push up (feed only), limit = works per page,
    offset = instead of the page's, count = False skips counting the matches."""
    get = lambda k: param(p, k)
    where, args, join = [], [], ""
    words = re.findall(r"\w+", get("q"))
    fts = [" ".join(f'"{w}"*' for w in words)] if words else []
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
        where.append("department = ?")
        args.append(get("dept"))
    if get("from"):
        where.append("y1 >= ?")
        args.append(num(p, "from"))
    if get("to"):
        where.append("y0 < ?")
        args.append(num(p, "to"))
    if get("hl") == "1":
        where.append("highlight = 1")
    cond = "WHERE " + " AND ".join(where) if where else ""

    sort, order_args = get("sort"), []
    if sort == "old":
        order = "y0 IS NULL, y0, art.id"
    elif sort == "new":
        order = "y1 IS NULL, y1 DESC, art.id"
    elif (sort == "best" and words) or match:
        # title and artist count most
        order = "bm25(fts, 8, 8, 3, 1, 3, 1, 2) - highlight * 4, art.id"

    else:  # shuffle: same seed = same order, so paging works
        order, order_args = "(art.id * ?) % 999983, art.id", [max(1, num(p, "seed", 1))]

    with_con = connect()
    try:
        total = with_con.execute(f"SELECT count(*) FROM art {join} {cond}", args).fetchone()[0] if count else None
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
    items = [dict(r) for r in found]
    for item in items:
        item.pop("score", None)
    return {"total": total, "page": PAGE, "items": items}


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
            o = {}
            with slots:
                try:
                    req = urllib.request.Request(API.format(oid), headers={"User-Agent": "art-viewer/1.0"})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        o = json.load(r)
                except urllib.error.HTTPError as e:
                    if e.code != 404:  # 404 = gone for good; anything else may work later
                        raise
            row = {"small": o.get("primaryImageSmall") or "", "large": o.get("primaryImage") or "",
                   "extra": json.dumps(o.get("additionalImages") or [])}
            con.execute("INSERT OR REPLACE INTO images VALUES (?,?,?,?)",
                        (oid, row["small"], row["large"], row["extra"]))
            con.commit()
        return {"small": row["small"], "large": row["large"], "extra": json.loads(row["extra"])}
    finally:
        con.close()#important


def arts(ids):
    """Met works by id, in the order given. Ids no longer in met.db are skipped."""
    if not ids:
        return []
    with closing(connect()) as con:
        rows = con.execute(f"SELECT * FROM art WHERE id IN ({','.join('?' * len(ids))})", ids)
        found = {r["id"]: dict(r) for r in rows}
    return [found[i] for i in ids if i in found]


def art_id_of(f):
    """The form's art_id, if it's a work in met.db."""
    art_id = f.get("art_id")
    if type(art_id) is not int or not arts([art_id]):
        raise users_db.Bad(400, "No such artwork")
    return art_id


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
        n = con.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", (phrase(term),)).fetchone()[0]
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
    if not terms:  # logged out or nothing saved/opened yet: a shuffle, like the Shuffle button
        return search(p)

    page = max(0, num(p, "offset")) // PAGE
    mine = search(p, " OR ".join(map(phrase, terms)), skip, favourite_departments(weighted),
                  TASTE_PER_PAGE, page * TASTE_PER_PAGE)
    surprise = search({**p, "sort": ["mix"]}, None, skip, limit=EXPLORE_PER_PAGE,
                      offset=page * EXPLORE_PER_PAGE, count=False)
    for w in mine["items"]:
        r = reason(w, terms)
        w["reason"] = f"Because you like {r}" if r else None
    seen = {w["id"] for w in mine["items"]}
    extra = [w for w in surprise["items"] if w["id"] not in seen]
    for w in extra:
        w["reason"] = "Something different"

    items = []
    for i, w in enumerate(mine["items"]):  # a surprise after every 4 matches
        items.append(w)
        if i % 4 == 3 and extra:
            items.append(extra.pop(0))
    if len(mine["items"]) < TASTE_PER_PAGE:
        items += extra  # last page of matches: keep the surprises, then stop
    # the page counts in steps of PAGE, so "total" is in the same unit (number of pages x PAGE)
    pages = math.ceil(mine["total"] / TASTE_PER_PAGE)
    return {"total": pages * PAGE, "page": PAGE, "items": items, "taste": terms}


def images(ids):
    """Image links of many works: {"id": {...}}, or {"id": None} if that one failed."""
    def one(oid):
        try:
            return image(oid)
        except Exception as e:  # one failed work must not lose the others
            print("error: image", oid, e, file=sys.stderr)
            return None
    # pool.map runs one() on every id at the same time, and gives the answers back in order
    return dict(zip(map(str, ids), pool.map(one, ids)))


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, kind="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", kind if kind.startswith("image/") else kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")  # browser must not guess another type
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "same-origin")
        if kind == "application/json":
            self.send_header("Cache-Control", "no-store")  # answers can hold private data
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        # a page on another site must not post here (SameSite cookies stop most of it, this stops the rest)
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            users_db.audit("blocked_origin", None, self.client_address[0], origin=origin, path=self.path)
            return self.send(403, b'{"error":"bad origin"}')
        self.answer(self.post)

    def answer(self, route):
        """Run get() or post(), and turn what it returns (or raises) into the HTTP answer."""
        u = urlparse(self.path)
        self.cookie = None  # a route sets this to log someone in or out
        try:
            uid = users_db.user_of(self.token()) if u.path.startswith("/api/") else None  # files are the same for everyone
            out = route(u, uid)
            if out is not SENT:
                headers = [("Set-Cookie", self.cookie)] if self.cookie else []
                self.send(200, json.dumps(out).encode(), headers=headers)
        except users_db.Bad as e:
            self.send(e.code, json.dumps({"error": str(e)}).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            print("error:", u.path, e, file=sys.stderr)  # details stay in the terminal, not the browser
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
            self.send(200, (build_db.ROOT / name).read_bytes(), kind)
            return SENT
        # only names we made ourselves (32 hex + .jpg/.png): no "../" tricks possible
        if m := re.fullmatch(r"/uploads/([0-9a-f]{32})\.(jpg|png)", u.path):
            file = users_db.UPLOADS / f"{m[1]}.{m[2]}"
            if not file.exists():
                raise users_db.Bad(404, "not found")
            self.send(200, file.read_bytes(), "image/jpeg" if m[2] == "jpg" else "image/png")
            return SENT
        if u.path == "/api/search":
            p = parse_qs(u.query)
            return feed(p, uid) if p.get("sort") == ["foryou"] else search(p)
        if u.path == "/api/images":
            text = parse_qs(u.query).get("ids", [""])[0]
            ids = [int(x) for x in text.split(",") if re.fullmatch(r"\d{1,9}", x)]
            return images(list(dict.fromkeys(ids))[:MAX_IDS])
        if u.path == "/api/departments":
            return departments()
        if m := re.fullmatch(r"/api/image/(\d{1,9})", u.path):
            return image(int(m[1]))
        if u.path == "/api/me":
            return uid and users_db.me(uid)  # null when logged out
        if m := re.fullmatch(r"/api/profile/(\w{3,20})", u.path):
            out = users_db.profile(m[1], uid)
            if out["mine"]:  # only you see what the feed thinks you like
                out["taste"] = my_taste(uid)[0]
            return out
        if m := re.fullmatch(r"/api/collections/(\d{1,9})", u.path):
            c = users_db.collection(int(m[1]), uid)
            found = {w["id"]: w for w in arts([i["art_id"] for i in c["items"] if i["type"] == "art"])}
            # a work that left met.db is skipped; the art row is attached to its item
            c["items"] = [{**i, "art": found[i["art_id"]]} if i["type"] == "art" else i
                          for i in c["items"] if i["type"] == "pic" or i["art_id"] in found]
            return c
        raise users_db.Bad(404, "not found")

    def post(self, u, uid):
        size = self.headers.get("Content-Length", "0")
        size = int(size) if size.isdigit() else 0
        if size > users_db.MAX_UPLOAD:
            raise users_db.Bad(413, "Pictures must be under 5 MB")
        body = self.rfile.read(size)

        def form():
            try:
                f = json.loads(body or b"{}")
            except ValueError:
                f = None
            if not isinstance(f, dict):
                raise users_db.Bad(400, "bad JSON")
            return f

        ip = self.client_address[0]
        if u.path == "/api/signup":
            f = form()
            self.log_in(users_db.signup(f.get("username"), f.get("password")))
            users_db.audit("signup", f["username"], ip)
            return {"ok": True}
        if u.path == "/api/login":
            f = form()
            name = str(f.get("username"))[:40]
            keys = ["ip:" + ip, "user:" + name.lower()]
            with fails_lock:
                for k in [k for k, times in fails.items() if times[-1] < time.time() - 60]:
                    del fails[k]  # all older than a minute: forget it, so the dict can't grow forever
                recent = {k: [t for t in fails.get(k, []) if t > time.time() - 60] for k in keys}
            if any(len(r) >= MAX_FAILS for r in recent.values()):
                users_db.audit("login_throttled", name, ip)
                raise users_db.Bad(429, "Too many tries: wait a minute")
            try:
                self.log_in(users_db.login(f.get("username"), f.get("password")))
            except users_db.Bad:
                with fails_lock:
                    for k in keys:
                        fails[k] = recent[k] + [time.time()]
                users_db.audit("login_failed", name, ip)
                raise
            with fails_lock:
                for k in keys:
                    fails.pop(k, None)
            users_db.audit("login", name, ip)
            return {"ok": True}
        if u.path == "/api/logout":
            users_db.logout(self.token())
            self.cookie = LOGGED_OUT
            if uid:
                users_db.audit("logout", users_db.username_of(uid), ip)
            return {"ok": True}

        if not uid:  # everything below needs an account
            raise users_db.Bad(401, "Log in first")
        if u.path == "/api/profile":
            f = form()
            users_db.update_profile(uid, f.get("display_name"), f.get("bio"))
            return {"ok": True}
        if u.path == "/api/avatar":
            return {"avatar": users_db.set_avatar(uid, body)}
        if u.path == "/api/password":
            f = form()
            name = users_db.username_of(uid)
            try:
                self.log_in(users_db.change_password(uid, f.get("old"), f.get("new")))
            except users_db.Bad:
                users_db.audit("password_change_failed", name, ip)
                raise
            users_db.audit("password_changed", name, ip)
            return {"ok": True}
        if u.path == "/api/account/delete":
            name = users_db.username_of(uid)
            try:
                users_db.delete_account(uid, form().get("password"))
            except users_db.Bad:
                users_db.audit("account_delete_failed", name, ip)
                raise
            users_db.audit("account_deleted", name, ip)
            self.cookie = LOGGED_OUT
            return {"ok": True}
        if u.path in ("/api/view", "/api/hide"):
            art_id = art_id_of(form())
            (users_db.record_view if u.path == "/api/view" else users_db.hide)(uid, art_id)
            return {"ok": True}
        if u.path == "/api/feed/reset":
            users_db.reset_feed(uid)
            return {"ok": True}
        if u.path == "/api/collections":
            f = form()
            return {"id": users_db.create_collection(uid, f.get("name"), f.get("description"),
                                                     f.get("public", True))}
        if m := re.fullmatch(r"/api/collections/(\d{1,9})/(delete|edit|pics|art|unart|order)", u.path):
            cid, action = int(m[1]), m[2]
            if action == "delete":
                users_db.delete_collection(uid, cid)
            elif action == "edit":
                f = form()
                users_db.update_collection(uid, cid, f.get("name"), f.get("description"), f.get("public"))
            elif action == "pics":
                users_db.add_pic(uid, cid, body)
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
        raise users_db.Bad(404, "not found")

    def log_in(self, token):
        # HttpOnly: page JavaScript can't read it. SameSite=Strict: other sites can't send it.
        self.cookie = f"sid={token}; Max-Age={users_db.SESSION_DAYS * 86400}; Path=/; HttpOnly; SameSite=Strict"

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if not build_db.DB.exists():
        print("First run: building the database (about 30 s)...")
        build_db.build()
    users_db.init()
    print(f"Open http://localhost:{PORT}   (Ctrl+C to stop)")
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass

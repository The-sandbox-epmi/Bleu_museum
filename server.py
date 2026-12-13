"""Local Met art viewer.  Run:  python3 server.py  then open http://localhost:8765"""
import json
import re
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import build_db

PORT = 8765
PAGE = 40
MAX_IDS = 60  # most works one /api/images request may ask for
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


def connect():
    con = sqlite3.connect(build_db.DB, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def search(p):
    get = lambda k: p.get(k, [""])[0]
    num = lambda k, default=0: int(get(k)) if re.fullmatch(r"-?\d{1,9}", get(k)) else default
    where, args, join = [], [], ""
    words = re.findall(r"\w+", get("q"))
    if words:
        join = "JOIN fts ON fts.rowid = art.id"
        where.append("fts MATCH ?")
        args.append(" ".join(f'"{w}"*' for w in words))
    if get("dept"):
        where.append("department = ?")
        args.append(get("dept"))
    if get("from"):
        where.append("y1 >= ?")
        args.append(num("from"))
    if get("to"):
        where.append("y0 < ?")
        args.append(num("to"))
    if get("hl") == "1":
        where.append("highlight = 1")
    cond = "WHERE " + " AND ".join(where) if where else ""

    sort, order_args = get("sort"), []
    if sort == "old":
        order = "y0 IS NULL, y0, art.id"
    elif sort == "new":
        order = "y1 IS NULL, y1 DESC, art.id"
    elif sort == "best" and words:
        # title and artist count most
        order = "bm25(fts, 8, 8, 3, 1, 3, 1, 2) - highlight * 4, art.id"
    else:  # shuffle: same seed = same order, so paging works
        order, order_args = "(art.id * ?) % 999983, art.id", [max(1, num("seed", 1))]

    with_con = connect()
    try:
        total = with_con.execute(f"SELECT count(*) FROM art {join} {cond}", args).fetchone()[0]
        found = with_con.execute(
            f"SELECT art.* FROM art {join} {cond} ORDER BY {order} LIMIT ? OFFSET ?",
            [*args, *order_args, PAGE, max(0, num("offset"))]).fetchall()
    finally:
        with_con.close()
    return {"total": total, "page": PAGE, "items": [dict(r) for r in found]}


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
    def send(self, code, body, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path in FILES:
                name, kind = FILES[u.path]
                return self.send(200, (build_db.ROOT / name).read_bytes(), kind)
            if u.path == "/api/search":
                out = search(parse_qs(u.query))
            elif u.path == "/api/images":
                text = parse_qs(u.query).get("ids", [""])[0]
                ids = [int(x) for x in text.split(",") if re.fullmatch(r"\d{1,9}", x)]
                out = images(list(dict.fromkeys(ids))[:MAX_IDS])
            elif u.path == "/api/departments":
                out = departments()
            elif m := re.fullmatch(r"/api/image/(\d{1,9})", u.path):
                out = image(int(m[1]))
            else:
                return self.send(404, b'{"error":"not found"}')
            self.send(200, json.dumps(out).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            print("error:", u.path, e, file=sys.stderr)
            self.send(502, json.dumps({"error": str(e)}).encode())

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if not build_db.DB.exists():
        print("First run: building the database (about 30 s)...")
        build_db.build()
    print(f"Open http://localhost:{PORT}   (Ctrl+C to stop)")
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass

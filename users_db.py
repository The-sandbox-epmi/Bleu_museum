import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "users.db"
UPLOADS = ROOT / "uploads"
AUDIT_LOG = ROOT / "logs" / "auth.log"  # one JSON object per line: easy to feed to Wazuh / any SIEM
SESSION_DAYS = 30
MAX_UPLOAD = 5 * 1024 * 1024  # 5 MB
# feed: how much each signal says about your taste
SAVE_WEIGHT = 3     # you saved it in a collection
VIEW_WEIGHT = 1     # you opened it (counted up to 3 times)
HIDE_WEIGHT = 1     # you said "not interested": pushes its artist/tags away (less than a save)
HALF_LIFE = 30      # days: a save from a month ago counts half as much as one from today
MAX_VIEWS = 500     # only the most recent views are kept
# first bytes of a real JPEG / PNG file: we trust these, not the file name
KINDS = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png"}

#the Users database is a simple SQLite database 

schema = """
CREATE TABLE IF NOT EXISTS users (
    id       INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash  BLOB NOT NULL,
    salt     BLOB NOT NULL,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sessions (
    id       INTEGER PRIMARY KEY,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token    TEXT NOT NULL UNIQUE ,
    expires  TEXT NOT NULL,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS profiles (
    user_id     INTEGER PRIMARY KEY NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    avatar      TEXT,
    display_name TEXT NOT NULL,
    bio          TEXT,
    created      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CReatE TABLE IF NOT EXISTS collections (
    id       INTEGER PRIMARY KEY not null unique,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL ,
    description TEXT,
    public      INTEGER NOT NULL DEFAULT 1,
    created     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, name)
);
create TABLE if not exists collection_items (
    id       INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    art_id   INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,  -- place in the collection (shared with pics): 1, 2, 3...
    UNIQUE(collection_id, art_id)
);
create TABLE if not exists pics (
    id       INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    filename TEXT NOT NULL UNIQUE,
    title    TEXT,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pics_collection ON pics(collection_id);
-- feed signals: works you opened, and works you said "not interested" to
CREATE TABLE IF NOT EXISTS views (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    art_id  INTEGER NOT NULL,
    count   INTEGER NOT NULL DEFAULT 1,
    seen    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, art_id)
);
CREATE TABLE IF NOT EXISTS hidden (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    art_id  INTEGER NOT NULL,
    added   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, art_id)
);





"""

def connect():
    """Open users.db with foreign keys ON (SQLite leaves them OFF on every new connection)."""
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init():
    """Create the tables if they don't exist yet. Safe to run every time the server starts."""
    con = connect()
    con.executescript(schema)
    # IF NOT EXISTS never changes an old table, so new columns are added by hand
    columns = lambda table: {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    if "public" not in columns("collections"):
        con.execute("ALTER TABLE collections ADD COLUMN public INTEGER NOT NULL DEFAULT 1")
    pics = columns("pics")
    if "title" not in pics:
        con.execute("ALTER TABLE pics ADD COLUMN title TEXT")  # a caption for an uploaded picture
    if "position" not in pics:
        con.execute("ALTER TABLE collection_items ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE pics ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        for (cid,) in con.execute("SELECT id FROM collections").fetchall():
            renumber(con, cid, "created")  # old collections keep the order they were made in
    con.commit()
    con.close()


def ordered(con, cid, by="position"):
    """Everything in a collection, in order: [("art", art_id, position), ("pic", pic_id, position)]."""
    return con.execute(f"""SELECT 'art', art_id, position, created, id FROM collection_items WHERE collection_id = ?
                           UNION ALL
                           SELECT 'pic', id, position, created, id FROM pics WHERE collection_id = ?
                           ORDER BY {by}, 5""", (cid, cid)).fetchall()


def renumber(con, cid, by="position"):
    """Give a collection's items the places 1, 2, 3... (no gaps, no ties)."""
    for place, (kind, key, *_) in enumerate(ordered(con, cid, by), 1):
        set_position(con, cid, kind, key, place)


def set_position(con, cid, kind, key, place):
    if kind == "art":
        con.execute("UPDATE collection_items SET position = ? WHERE collection_id = ? AND art_id = ?",
                    (place, cid, key))
    else:
        con.execute("UPDATE pics SET position = ? WHERE id = ? AND collection_id = ?", (place, key, cid))


def next_position(con, cid):
    return 1 + con.execute("""SELECT coalesce(max(m), 0) FROM
                              (SELECT max(position) AS m FROM collection_items WHERE collection_id = ?
                               UNION ALL SELECT max(position) FROM pics WHERE collection_id = ?)""",
                           (cid, cid)).fetchone()[0]


class Bad(Exception):
    """A request we refuse. code = HTTP status, the message is shown to the user."""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def text(value, name, low, high):
    """Check a text field from the browser: must be a string of low..high characters."""
    if not isinstance(value, str) or not low <= len(value.strip()) <= high:
        raise Bad(400, f"{name}: {low} to {high} characters")
    return value.strip()


def audit(event, username, ip, **extra):
    """Write one security event to logs/auth.log (who, what, from where, when)."""
    AUDIT_LOG.parent.mkdir(exist_ok=True)
    line = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event, "user": username, "ip": ip, **extra}
    with open(AUDIT_LOG, "a") as f:
        f.write(json.dumps(line) + "\n")


# ---------- 2. Sign up, log in ----------

def hash_pw(password, salt):
    # scrypt is slow on purpose: guessing millions of passwords from a stolen db takes years
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


DUMMY_SALT = os.urandom(16)


def check_new_password(password):
    if not isinstance(password, str) or not 8 <= len(password) <= 200:
        raise Bad(400, "Password: 8 to 200 characters")


def password_ok(con, uid, password):
    row = con.execute("SELECT pw_hash, salt FROM users WHERE id = ?", (uid,)).fetchone()
    return (isinstance(password, str) and len(password) <= 200
            and hmac.compare_digest(hash_pw(password, row["salt"]), row["pw_hash"]))


def signup(username, password):
    """Make an account + its profile. Returns a session token."""
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        raise Bad(400, "Username: 3 to 20 letters, numbers or _")
    check_new_password(password)
    salt = os.urandom(16)
    with closing(connect()) as con, con:
        try:
            uid = con.execute("INSERT INTO users (username, pw_hash, salt) VALUES (?, ?, ?)",
                              (username, hash_pw(password, salt), salt)).lastrowid
        except sqlite3.IntegrityError:
            raise Bad(409, "That username is taken")
        con.execute("INSERT INTO profiles (user_id, display_name) VALUES (?, ?)", (uid, username))
        return new_session(con, uid)


def login(username, password):
    """Check the password. Returns a session token."""
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 200:
        raise Bad(401, "Wrong username or password")
    with closing(connect()) as con, con:
        row = con.execute("SELECT id, pw_hash, salt FROM users WHERE username = ?", (username,)).fetchone()
        # hash even when the user doesn't exist: same wait, so the timing doesn't reveal usernames
        given = hash_pw(password, row["salt"] if row else DUMMY_SALT)
        if not row or not hmac.compare_digest(given, row["pw_hash"]):
            raise Bad(401, "Wrong username or password")
        return new_session(con, row["id"])


# ---------- 3. Sessions ----------

def token_hash(token):
    # the db keeps only a hash: a stolen users.db gives no working sessions
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(con, uid):
    con.execute("DELETE FROM sessions WHERE expires <= datetime('now')")  # tidy old ones
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions (user_id, token, expires) VALUES (?, ?, datetime('now', ?))",
                (uid, token_hash(token), f"+{SESSION_DAYS} days"))
    return token


def user_of(token):
    """The user id a session token belongs to, or None if it's unknown or expired."""
    if not token:
        return None
    with closing(connect()) as con:
        row = con.execute("SELECT user_id FROM sessions WHERE token = ? AND expires > datetime('now')",
                          (token_hash(token),)).fetchone()
    return row["user_id"] if row else None


def logout(token):
    if token:
        with closing(connect()) as con, con:
            con.execute("DELETE FROM sessions WHERE token = ?", (token_hash(token),))


def username_of(uid):
    with closing(connect()) as con:
        row = con.execute("SELECT username FROM users WHERE id = ?", (uid,)).fetchone()
    return row["username"] if row else None


def change_password(uid, old, new):
    """New password. Logs out every other device. Returns a fresh session token for this one."""
    check_new_password(new)
    salt = os.urandom(16)
    with closing(connect()) as con, con:
        if not password_ok(con, uid, old):
            raise Bad(403, "Current password is wrong")
        con.execute("UPDATE users SET pw_hash = ?, salt = ? WHERE id = ?", (hash_pw(new, salt), salt, uid))
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        return new_session(con, uid)


def delete_account(uid, password):
    """Delete the user, everything they own (cascade), and their files on disk."""
    with closing(connect()) as con, con:
        if not password_ok(con, uid, password):
            raise Bad(403, "Password is wrong")
        files = [r[0] for r in con.execute("""SELECT p.filename FROM pics p
                                              JOIN collections c ON c.id = p.collection_id
                                              WHERE c.user_id = ?
                                              UNION SELECT avatar FROM profiles WHERE user_id = ?""", (uid, uid))]
        con.execute("DELETE FROM users WHERE id = ?", (uid,))
    for f in files:
        remove_file(f)


# ---------- 4. Profiles ----------

def profile(username, viewer):
    """A user's profile + their collections. viewer = id of who is looking (or None)."""
    with closing(connect()) as con:
        p = con.execute("""SELECT u.id, u.username, u.created AS joined, p.display_name, p.bio, p.avatar
                           FROM users u JOIN profiles p ON p.user_id = u.id
                           WHERE u.username = ?""", (username,)).fetchone()
        if not p:
            raise Bad(404, "No such user")
        mine = p["id"] == viewer
        # cover = the first thing in the collection (drag a work to the front to make it the cover)
        cols = con.execute("""SELECT id, name, description, public,
                                (SELECT count(*) FROM collection_items WHERE collection_id = c.id) AS art_count,
                                (SELECT count(*) FROM pics WHERE collection_id = c.id) AS pic_count,
                                (SELECT kind || ':' || value FROM
                                   (SELECT 'art' AS kind, art_id AS value, position, id FROM collection_items
                                    WHERE collection_id = c.id
                                    UNION ALL
                                    SELECT 'pic', filename, position, id FROM pics WHERE collection_id = c.id)
                                 ORDER BY position, id LIMIT 1) AS cover
                              FROM collections c WHERE user_id = ? AND (public = 1 OR ?)
                              ORDER BY created, id""", (p["id"], mine))
        out = dict(p)
        out["collections"] = [dict(c) for c in cols]
        for c in out["collections"]:
            kind, _, value = (c.pop("cover") or ":").partition(":")
            c["cover_art"] = int(value) if kind == "art" else None
            c["cover_pic"] = value if kind == "pic" else None
    del out["id"]
    out["mine"] = mine
    return out


def me(uid):
    """Your profile + saved: {art id: [ids of your collections it's in]} (the viewer's Save button uses it)."""
    username = username_of(uid)
    with closing(connect()) as con:
        saved = {}
        for art, cid in con.execute("""SELECT i.art_id, i.collection_id FROM collection_items i
                                       JOIN collections c ON c.id = i.collection_id WHERE c.user_id = ?""", (uid,)):
            saved.setdefault(str(art), []).append(cid)
    out = profile(username, uid)
    out["saved"] = saved
    return out


def update_profile(uid, display_name, bio):
    display_name = text(display_name, "Display name", 1, 50)
    bio = text(bio or "", "Bio", 0, 500)
    with closing(connect()) as con, con:
        con.execute("UPDATE profiles SET display_name = ?, bio = ? WHERE user_id = ?", (display_name, bio, uid))


def save_upload(data):
    """Check a picture and save it under a random name. Returns that name."""
    if len(data) > MAX_UPLOAD:
        raise Bad(413, "Pictures must be under 5 MB")
    ext = next((e for magic, e in KINDS.items() if data.startswith(magic)), None)
    if not ext:
        raise Bad(415, "Only JPEG or PNG pictures")
    UPLOADS.mkdir(exist_ok=True)
    name = secrets.token_hex(16) + ext  # random: users never choose a path on our disk
    (UPLOADS / name).write_bytes(data)
    return name


def remove_file(name):
    if name:
        (UPLOADS / name).unlink(missing_ok=True)


def set_avatar(uid, data):
    name = save_upload(data)
    with closing(connect()) as con, con:
        old = con.execute("SELECT avatar FROM profiles WHERE user_id = ?", (uid,)).fetchone()["avatar"]
        con.execute("UPDATE profiles SET avatar = ? WHERE user_id = ?", (name, uid))
    remove_file(old)
    return name


# ---------- 5. Collections ----------

def owned(con, uid, cid):
    """Stop here unless collection cid belongs to user uid."""
    if not con.execute("SELECT 1 FROM collections WHERE id = ? AND user_id = ?", (cid, uid)).fetchone():
        raise Bad(404, "Collection not found")


def create_collection(uid, name, description, public=True):
    name = text(name, "Name", 1, 60)
    description = text(description or "", "Description", 0, 300)
    with closing(connect()) as con, con:
        try:
            return con.execute("INSERT INTO collections (user_id, name, description, public) VALUES (?, ?, ?, ?)",
                               (uid, name, description, int(bool(public)))).lastrowid
        except sqlite3.IntegrityError:
            raise Bad(409, "You already have a collection with that name")


def update_collection(uid, cid, name, description, public):
    name = text(name, "Name", 1, 60)
    description = text(description or "", "Description", 0, 300)
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        try:
            con.execute("UPDATE collections SET name = ?, description = ?, public = ? WHERE id = ?",
                        (name, description, int(bool(public)), cid))
        except sqlite3.IntegrityError:
            raise Bad(409, "You already have a collection with that name")


def delete_collection(uid, cid):
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        files = [r["filename"] for r in con.execute("SELECT filename FROM pics WHERE collection_id = ?", (cid,))]
        con.execute("DELETE FROM collections WHERE id = ?", (cid,))  # cascade removes items + pics rows
    for f in files:  # ...but not the files on disk
        remove_file(f)


def collection(cid, viewer):
    """One collection: its art ids (server.py looks them up in met.db) and pictures."""
    with closing(connect()) as con:
        c = con.execute("""SELECT c.id, c.name, c.description, c.public, c.user_id, u.username,
                                  p.display_name, p.avatar
                           FROM collections c JOIN users u ON u.id = c.user_id
                           JOIN profiles p ON p.user_id = u.id WHERE c.id = ?""", (cid,)).fetchone()
        # private looks exactly like missing to others: no hint that it exists
        if not c or (not c["public"] and c["user_id"] != viewer):
            raise Bad(404, "Collection not found")
        out = dict(c)
        pics = {r["id"]: dict(r) for r in con.execute(
            "SELECT id, filename, title FROM pics WHERE collection_id = ?", (cid,))}
        # one list in the owner's order: {"type": "art", "art_id", "position"} or {"type": "pic", ...picture}
        out["items"] = [{"type": "art", "art_id": key, "position": place} if kind == "art"
                        else {"type": "pic", **pics[key], "position": place}
                        for kind, key, place, *_ in ordered(con, cid)]
    out["mine"] = out.pop("user_id") == viewer
    return out


# ---------- 6. Saved art ----------

def add_art(uid, cid, art_id, position=None):
    """Save a work at the end, or back at `position` (Undo puts it where it was)."""
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        if type(position) is not int or position < 1:
            position = next_position(con, cid)
        con.execute("INSERT OR IGNORE INTO collection_items (collection_id, art_id, position) VALUES (?, ?, ?)",
                    (cid, art_id, position))


def reorder(uid, cid, order):
    """New order from drag and drop: ["art:436535", "pic:7", ...], every item exactly once."""
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        current = [f"{kind}:{key}" for kind, key, *_ in ordered(con, cid)]
        if not isinstance(order, list) or sorted(map(str, order)) != sorted(current):
            raise Bad(409, "The collection changed: reload it and try again")
        for place, item in enumerate(order, 1):
            kind, key = item.split(":")
            set_position(con, cid, kind, int(key), place)


# ---------- Feed signals ----------

def record_view(uid, art_id):
    with closing(connect()) as con, con:
        con.execute("""INSERT INTO views (user_id, art_id) VALUES (?, ?)
                       ON CONFLICT DO UPDATE SET count = count + 1, seen = CURRENT_TIMESTAMP""", (uid, art_id))
        if con.execute("SELECT count(*) FROM views WHERE user_id = ?", (uid,)).fetchone()[0] > MAX_VIEWS:
            con.execute("""DELETE FROM views WHERE user_id = ? AND art_id NOT IN
                           (SELECT art_id FROM views WHERE user_id = ? ORDER BY seen DESC LIMIT ?)""",
                        (uid, uid, MAX_VIEWS))


def hide(uid, art_id):
    with closing(connect()) as con, con:
        con.execute("INSERT OR IGNORE INTO hidden (user_id, art_id) VALUES (?, ?)", (uid, art_id))


def reset_feed(uid):
    """Forget what this user opened and hid (saves stay: they're in the collections)."""
    with closing(connect()) as con, con:
        con.execute("DELETE FROM views WHERE user_id = ?", (uid,))
        con.execute("DELETE FROM hidden WHERE user_id = ?", (uid,))


def signals(uid):
    """What the feed knows about you: ({art_id: weight}, art ids to leave out of the feed).
    Saves count most, opens a little, hidden is negative. Recent counts more (half-life)."""
    weights = {}

    def add(art, amount, days=0):
        weights[art] = weights.get(art, 0) + amount * 0.5 ** (max(days, 0) / HALF_LIFE)

    with closing(connect()) as con:
        saved = con.execute("""SELECT i.art_id, julianday('now') - julianday(i.created)
                               FROM collection_items i JOIN collections c ON c.id = i.collection_id
                               WHERE c.user_id = ?""", (uid,)).fetchall()
        views = con.execute("SELECT art_id, count, julianday('now') - julianday(seen) FROM views WHERE user_id = ?",
                            (uid,)).fetchall()
        hidden = [r[0] for r in con.execute("SELECT art_id FROM hidden WHERE user_id = ?", (uid,))]
    for art, days in saved:
        add(art, SAVE_WEIGHT, days)
    for art, count, days in views:
        add(art, VIEW_WEIGHT * min(count, 3), days)
    for art in hidden:
        add(art, -HIDE_WEIGHT)
    skip = sorted({art for art, _ in saved} | set(hidden))  # already yours, or you said no
    return weights, skip


def remove_art(uid, cid, art_id):
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        con.execute("DELETE FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id))


# ---------- 7. Pictures ----------

def add_pic(uid, cid, data):
    with closing(connect()) as con, con:
        owned(con, uid, cid)  # check before writing anything to disk
    name = save_upload(data)
    try:
        with closing(connect()) as con, con:
            return con.execute("INSERT INTO pics (collection_id, filename, position) VALUES (?, ?, ?)",
                               (cid, name, next_position(con, cid))).lastrowid
    except Exception:
        remove_file(name)  # no row = nobody would ever delete this file
        raise


def owned_pic(con, uid, pic_id):
    """The picture's filename, or 404 unless it's in one of this user's collections."""
    row = con.execute("""SELECT p.filename FROM pics p JOIN collections c ON c.id = p.collection_id
                         WHERE p.id = ? AND c.user_id = ?""", (pic_id, uid)).fetchone()
    if not row:
        raise Bad(404, "Picture not found")
    return row["filename"]


def caption_pic(uid, pic_id, title):
    title = text(title or "", "Caption", 0, 120)
    with closing(connect()) as con, con:
        owned_pic(con, uid, pic_id)
        con.execute("UPDATE pics SET title = ? WHERE id = ?", (title, pic_id))


def delete_pic(uid, pic_id):
    with closing(connect()) as con, con:
        filename = owned_pic(con, uid, pic_id)
        con.execute("DELETE FROM pics WHERE id = ?", (pic_id,))
    remove_file(filename)


if __name__ == "__main__":
    init()
    print("users.db ready")

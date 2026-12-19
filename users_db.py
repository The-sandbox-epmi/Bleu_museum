import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "users.db"
UPLOADS = ROOT / "uploads"
AUDIT_LOG = ROOT / "logs" / "auth.log"  # one JSON object per line: easy to feed to Wazuh / any SIEM
AUDIT_MAX = 10 * 1024 * 1024  # then auth.log becomes auth.log.1 (one old file kept): a flood can't fill the disk
audit_lock = threading.Lock()
upload_lock = threading.Lock()  # one upload (or delete of files) at a time: see add_pic, set_avatar
request = threading.local()  # the HTTP request this thread is answering: server.py puts its ip and User-Agent here
SESSION_DAYS = 30
MAX_SESSIONS = 20  # devices logged in at once, per account: the oldest is logged out
MAX_UPLOAD = 5 * 1024 * 1024  # 5 MB
MAX_PIXELS = 25_000_000  # per picture; the page shrinks uploads to 2400 px a side (5.8 million)
MAX_PICS = 500         # per account: with 5 MB each, one account can't fill the disk
MAX_COLLECTIONS = 200  # per account
MAX_SAVES = 10_000     # saved works per account (200 collections x every work would be 52 million rows)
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
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login TEXT,  -- the last login: shown at the next one ("wasn't me?")
    last_ip    TEXT,
    last_ua    TEXT,
    totp_secret  TEXT,     -- two-step login: the authenticator app's key (base32), NULL = off
    totp_pending TEXT,     -- a key being set up, until the first code proves the app has it
    totp_last    INTEGER   -- the last 30-second step whose code was used: no code works twice
);

CREATE TABLE IF NOT EXISTS sessions (
    id       INTEGER PRIMARY KEY,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token    TEXT NOT NULL UNIQUE ,
    expires  TEXT NOT NULL,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ip       TEXT,  -- where it logged in from, and with what (Settings lists them: spot a stranger)
    ua       TEXT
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
-- two-step login backups: lost the phone? each of these works once instead of the app's code
CREATE TABLE IF NOT EXISTS recovery_codes (
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,  -- SHA-256 only: a leaked users.db holds no usable code
    PRIMARY KEY (user_id, code_hash)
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
    con.execute("PRAGMA journal_mode = WAL")  # reads don't wait for writes (every opened work is a write); kept in the file
    con.executescript(schema)
    # IF NOT EXISTS never changes an old table, so new columns are added by hand
    columns = lambda table: {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    if "public" not in columns("collections"):
        con.execute("ALTER TABLE collections ADD COLUMN public INTEGER NOT NULL DEFAULT 1")
    if "last_login" not in columns("users"):
        for column in ("last_login", "last_ip", "last_ua"):
            con.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
    if "totp_secret" not in columns("users"):
        for column, kind in (("totp_secret", "TEXT"), ("totp_pending", "TEXT"), ("totp_last", "INTEGER")):
            con.execute(f"ALTER TABLE users ADD COLUMN {column} {kind}")
    if "ip" not in columns("sessions"):
        con.execute("ALTER TABLE sessions ADD COLUMN ip TEXT")
        con.execute("ALTER TABLE sessions ADD COLUMN ua TEXT")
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
    def __init__(self, code, message, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra  # more for the page, e.g. mfa=True: "ask for the app's code"


def text(value, name, low, high):
    """Check a text field from the browser: must be a string of low..high characters."""
    if not isinstance(value, str) or not low <= len(value.strip()) <= high:
        raise Bad(400, f"{name}: {low} to {high} characters")
    return value.strip()


def append_log(path, line):
    """One line to a log in logs/. At AUDIT_MAX it becomes name.1 (one old file kept)."""
    path.parent.mkdir(exist_ok=True)
    with audit_lock:
        if path.exists() and path.stat().st_size > AUDIT_MAX:
            path.replace(path.with_name(path.name + ".1"))
        with open(path, "a") as f:
            f.write(line + "\n")


def audit(event, username, ip, **extra):
    """Write one security event to logs/auth.log (who, what, from where, when)."""
    line = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event, "user": username, "ip": ip, **extra}
    if ua := getattr(request, "ua", None):
        line["ua"] = ua  # "curl/8.7.1", "python-requests/2.32": scripts, not browsers
    append_log(AUDIT_LOG, json.dumps(line))  # JSON escapes newlines: a username can't fake a log line


# ---------- 2. Sign up, log in ----------

def hash_pw(password, salt):
    # scrypt is slow on purpose: guessing millions of passwords from a stolen db takes years
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


DUMMY_SALT = os.urandom(16)


# what credential-stuffing lists try first (all 8+ characters, so the length rule alone lets them in)
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "passw0rd", "12345678", "123456789",
    "1234567890", "87654321", "11111111", "00000000", "qwertyuiop", "qwerty123", "qwerty12",
    "azertyuiop", "azerty123", "motdepasse", "1q2w3e4r", "1qaz2wsx", "abcdefgh", "abc12345",
    "iloveyou", "sunshine", "princess", "football", "baseball", "welcome1", "admin123", "letmein1",
}


def check_new_password(password, username=""):
    if not isinstance(password, str) or not 8 <= len(password) <= 200:
        raise Bad(400, "Password: 8 to 200 characters")
    if password.lower() in COMMON_PASSWORDS:
        raise Bad(400, "That password is too easy to guess: pick another")
    # "alice2024", "Alice_123!": the username is the first thing a guesser tries, so the rest must stand alone
    if username and len(password.lower().replace(username.lower(), "")) < 8:
        raise Bad(400, "Too close to your username: pick something else")


def password_ok(con, uid, password):
    row = con.execute("SELECT pw_hash, salt FROM users WHERE id = ?", (uid,)).fetchone()
    return (isinstance(password, str) and len(password) <= 200
            and hmac.compare_digest(hash_pw(password, row["salt"]), row["pw_hash"]))


def signup(username, password):
    """Make an account + its profile. Returns a session token."""
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        raise Bad(400, "Username: 3 to 20 letters, numbers or _")
    check_new_password(password, username)
    salt = os.urandom(16)
    with closing(connect()) as con, con:
        try:
            uid = con.execute("INSERT INTO users (username, pw_hash, salt) VALUES (?, ?, ?)",
                              (username, hash_pw(password, salt), salt)).lastrowid
        except sqlite3.IntegrityError:
            raise Bad(409, "That username is taken")
        con.execute("INSERT INTO profiles (user_id, display_name) VALUES (?, ?)", (uid, username))
        return new_session(con, uid)


def login(username, password, code=None):
    """Check the password (and the app's code, if two-step login is on). Returns a session token."""
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 200:
        raise Bad(401, "Wrong username or password")
    with closing(connect()) as con, con:
        row = con.execute("SELECT id, pw_hash, salt, totp_secret FROM users WHERE username = ?", (username,)).fetchone()
        # hash even when the user doesn't exist: same wait, so the timing doesn't reveal usernames
        given = hash_pw(password, row["salt"] if row else DUMMY_SALT)
        if not row or not hmac.compare_digest(given, row["pw_hash"]):
            raise Bad(401, "Wrong username or password")
        if row["totp_secret"]:
            if not code:
                raise Bad(401, "Enter the 6-digit code from your authenticator app", mfa=True)
            if not (totp_ok(con, row["id"], row["totp_secret"], code) or recovery_ok(con, row["id"], code)):
                raise Bad(401, "Wrong code: use the newest one in your app", mfa=True, wrong_code=True)
        return new_session(con, row["id"])


# ---------- Two-step login (TOTP, RFC 6238: what authenticator apps use) ----------

TOTP_STEP = 30  # seconds a code lasts


def totp_code(secret, step):
    """The 6-digit code for one 30-second step: HMAC-SHA1 of the step number, cut down (RFC 4226)."""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    return f"{(int.from_bytes(digest[start:start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_ok(con, uid, secret, code):
    """Is it the code of now (or 30 s either side: phone clocks drift)? A code that worked once never works
    again, so a code someone saw over your shoulder is useless after you used it."""
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code.replace(" ", "")):
        return False
    code, now = code.replace(" ", ""), int(time.time()) // TOTP_STEP
    last = con.execute("SELECT totp_last FROM users WHERE id = ?", (uid,)).fetchone()["totp_last"] or 0
    for step in (now - 1, now, now + 1):
        if step > last and hmac.compare_digest(totp_code(secret, step), code):
            con.execute("UPDATE users SET totp_last = ? WHERE id = ?", (step, uid))
            return True
    return False


RECOVERY_CODES = 8


def recovery_hash(code):
    return hashlib.sha256(re.sub(r"[^a-z0-9]", "", code.lower()).encode()).hexdigest()  # "AbCd-…" = "abcd…"


def recovery_ok(con, uid, code):
    """A recovery code instead of the app's: right ones work once (they're deleted)."""
    if not isinstance(code, str) or len(code) > 40:
        return False
    used = con.execute("DELETE FROM recovery_codes WHERE user_id = ? AND code_hash = ?",
                       (uid, recovery_hash(code))).rowcount == 1
    if used:
        request.used_recovery = True  # server.py logs it: the phone is lost, or someone has the codes
    return used


def mfa_start(uid, password):
    """A new key for the app. Nothing changes until mfa_confirm gets a right code. Needs the password:
    otherwise a stolen session could turn it on with the thief's phone and lock the owner out."""
    secret = base64.b32encode(os.urandom(20)).decode()  # 160 bits, as RFC 4226 advises
    with closing(connect()) as con, con:
        if not password_ok(con, uid, password):
            raise Bad(403, "Password is wrong")
        con.execute("UPDATE users SET totp_pending = ? WHERE id = ?", (secret, uid))
    return secret


def mfa_confirm(uid, code):
    """The app shows the right code: two-step login is on from now. Returns the recovery codes (shown once)."""
    with closing(connect()) as con, con:
        pending = con.execute("SELECT totp_pending FROM users WHERE id = ?", (uid,)).fetchone()["totp_pending"]
        if not pending:
            raise Bad(409, "Start again: no key is being set up")
        if not totp_ok(con, uid, pending, code):
            raise Bad(400, "Wrong code: check the key in your app and use the newest code")
        con.execute("UPDATE users SET totp_secret = totp_pending, totp_pending = NULL WHERE id = ?", (uid,))
        # shown once, kept only as hashes: "k3j9-x2pq-…", 60 random bits each
        codes = ["-".join(re.findall("....", base64.b32encode(os.urandom(8)).decode()[:12].lower()))
                 for _ in range(RECOVERY_CODES)]
        con.execute("DELETE FROM recovery_codes WHERE user_id = ?", (uid,))
        con.executemany("INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)",
                        [(uid, recovery_hash(c)) for c in codes])
        return codes


def mfa_disable(uid, password, code):
    """Off again. Needs the password AND a code: a stolen session alone can't turn it off."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT totp_secret FROM users WHERE id = ?", (uid,)).fetchone()
        if not password_ok(con, uid, password):
            raise Bad(403, "Password is wrong")
        if row["totp_secret"] and not (totp_ok(con, uid, row["totp_secret"], code) or recovery_ok(con, uid, code)):
            raise Bad(403, "Wrong code")
        con.execute("UPDATE users SET totp_secret = NULL, totp_pending = NULL WHERE id = ?", (uid,))
        con.execute("DELETE FROM recovery_codes WHERE user_id = ?", (uid,))


# ---------- 3. Sessions ----------

def token_hash(token):
    # the db keeps only a hash: a stolen users.db gives no working sessions
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(con, uid):
    con.execute("DELETE FROM sessions WHERE expires <= datetime('now')")  # tidy old ones
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions (user_id, token, expires, ip, ua) VALUES (?, ?, datetime('now', ?), ?, ?)",
                (uid, token_hash(token), f"+{SESSION_DAYS} days", getattr(request, "ip", None), getattr(request, "ua", None)))
    # the newest MAX_SESSIONS stay: a script logging in again and again can't grow the table
    con.execute("""DELETE FROM sessions WHERE user_id = ? AND id NOT IN
                   (SELECT id FROM sessions WHERE user_id = ? ORDER BY id DESC LIMIT ?)""", (uid, uid, MAX_SESSIONS))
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


def logout_everywhere(uid):
    """End every session of this user: every device, this one too."""
    with closing(connect()) as con, con:
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))


def note_login(uid):
    """Remember this login (when, from where, which browser). Returns the one before, or None the first time."""
    with closing(connect()) as con, con:
        before = con.execute("SELECT last_login AS time, last_ip AS ip, last_ua AS ua FROM users WHERE id = ?",
                             (uid,)).fetchone()
        con.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP, last_ip = ?, last_ua = ? WHERE id = ?",
                    (getattr(request, "ip", None), getattr(request, "ua", None), uid))
    return dict(before) if before and before["time"] else None


def sessions(uid, token):
    """Your devices logged in now, newest first. current = the one asking."""
    with closing(connect()) as con:
        return [{"id": r["id"], "created": r["created"], "ip": r["ip"], "ua": r["ua"],
                 "current": r["token"] == token_hash(token or "")}
                for r in con.execute("""SELECT id, created, ip, ua, token FROM sessions
                                        WHERE user_id = ? AND expires > datetime('now') ORDER BY id DESC""", (uid,))]


def end_session(uid, sid):
    """Log out one of your devices. Someone else's session id: 404, like a missing one."""
    with closing(connect()) as con, con:
        if not con.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (sid, uid)).rowcount:
            raise Bad(404, "No such session")


def username_of(uid):
    with closing(connect()) as con:
        row = con.execute("SELECT username FROM users WHERE id = ?", (uid,)).fetchone()
    return row["username"] if row else None


def change_password(uid, old, new):
    """New password. Logs out every other device. Returns a fresh session token for this one."""
    check_new_password(new, username_of(uid))
    salt = os.urandom(16)
    with closing(connect()) as con, con:
        if not password_ok(con, uid, old):
            raise Bad(403, "Current password is wrong")
        con.execute("UPDATE users SET pw_hash = ?, salt = ? WHERE id = ?", (hash_pw(new, salt), salt, uid))
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        return new_session(con, uid)


def delete_account(uid, password):
    """Delete the user, everything they own (cascade), and their files on disk."""
    with closing(connect()) as con:
        if not password_ok(con, uid, password):  # outside the lock: scrypt is slow, uploads needn't wait
            raise Bad(403, "Password is wrong")
    with upload_lock, closing(connect()) as con, con:  # an upload landing mid-delete would leave a file nobody owns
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
    """Just what the page keeps about you: names, avatar, your collections (for the Save menu)
    and saved: {art id: [ids of your collections it's in]}. Asked often, so no covers or counts."""
    with closing(connect()) as con:
        out = dict(con.execute("""SELECT u.username, p.display_name, p.avatar, u.totp_secret IS NOT NULL AS mfa FROM users u
                                  JOIN profiles p ON p.user_id = u.id WHERE u.id = ?""", (uid,)).fetchone())
        out["mfa"] = bool(out["mfa"])
        if out["mfa"]:  # Settings says how many are left
            out["recovery_left"] = con.execute("SELECT count(*) FROM recovery_codes WHERE user_id = ?", (uid,)).fetchone()[0]
        out["collections"] = [dict(c) for c in con.execute(
            "SELECT id, name FROM collections WHERE user_id = ? ORDER BY created, id", (uid,))]
        out["saved"] = {}
        for art, cid in con.execute("""SELECT i.art_id, i.collection_id FROM collection_items i
                                       JOIN collections c ON c.id = i.collection_id WHERE c.user_id = ?""", (uid,)):
            out["saved"].setdefault(str(art), []).append(cid)
    return out


def export_data(uid):
    """Everything stored about you, as plain data: your copy (GDPR art. 20). No password hash, no session tokens."""
    with closing(connect()) as con:
        def rows(sql, key=uid):
            return [dict(r) for r in con.execute(sql, (key,))]
        collections = rows("SELECT id, name, description, public, created FROM collections WHERE user_id = ? ORDER BY id")
        for c in collections:
            c["works"] = rows("SELECT art_id, position, created FROM collection_items WHERE collection_id = ? ORDER BY position", c["id"])
            c["pictures"] = rows("SELECT filename, title, position, created FROM pics WHERE collection_id = ? ORDER BY position", c["id"])
        return {
            "account": rows("""SELECT username, created, last_login, last_ip, last_ua,
                               totp_secret IS NOT NULL AS two_step_login FROM users WHERE id = ?""")[0],  # on/off, never the key
            "profile": rows("SELECT display_name, bio, avatar, created FROM profiles WHERE user_id = ?")[0],
            "sessions": rows("SELECT created, expires, ip, ua FROM sessions WHERE user_id = ? ORDER BY id"),
            "collections": collections,
            "opened": rows("SELECT art_id, count, seen FROM views WHERE user_id = ? ORDER BY seen DESC"),
            "not_interested": rows("SELECT art_id, added FROM hidden WHERE user_id = ? ORDER BY added DESC"),
        }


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
    width, height = picture_size(data)
    if width * height > MAX_PIXELS:  # 5 MB can hold 50000 x 50000 px of one colour: it'd freeze every viewer's tab
        raise Bad(413, f"That picture is too big: at most {MAX_PIXELS // 1_000_000} million pixels")
    data = (strip_jpeg if ext == ".jpg" else strip_png)(data)
    UPLOADS.mkdir(exist_ok=True)
    name = secrets.token_hex(16) + ext  # random: users never choose a path on our disk
    (UPLOADS / name).write_bytes(data)
    return name


# Photos carry hidden data (EXIF: the GPS place, the camera, the time) that anyone viewing
# the picture could read. The page already redraws pictures without it; this is the backstop.
# A block we can't read ends the cleaning and the rest is kept as it is (nothing gets lost).

def strip_jpeg(data):
    """Drop APP1 (EXIF, XMP), APP13 (IPTC) and comment blocks, up to where the pixels start."""
    out, i = bytearray(data[:2]), 2
    while i + 4 <= len(data) and data[i] == 0xFF and data[i + 1] != 0xDA:  # DA = start of pixels
        size = 2 + int.from_bytes(data[i + 2:i + 4], "big")
        if data[i + 1] not in (0xE1, 0xED, 0xFE):
            out += data[i:i + size]
        i += size
    return bytes(out + data[i:])


def picture_size(data):
    """(width, height) from the header, or (0, 0) if it isn't there (then no browser can draw it either)."""
    if data.startswith(b"\x89PNG") and data[12:16] == b"IHDR":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    i = 2
    while i + 9 <= len(data) and data[i] == 0xFF and data[i + 1] != 0xDA:
        if 0xC0 <= data[i + 1] <= 0xCF and data[i + 1] not in (0xC4, 0xC8, 0xCC):  # SOF: the frame's size
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 0, 0


def strip_png(data):
    """Drop the eXIf, text and time chunks."""
    out, i = bytearray(data[:8]), 8
    while i + 12 <= len(data):
        size = 12 + int.from_bytes(data[i:i + 4], "big")  # length + type + data + crc
        if data[i + 4:i + 8] not in (b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME"):
            out += data[i:i + size]
        i += size
    return bytes(out + data[i:])


def can_see_file(name, viewer):
    """A picture in a private collection is only for its owner, like the collection itself.
    Avatars and pictures in public collections are for everyone."""
    with closing(connect()) as con:
        row = con.execute("""SELECT c.public, c.user_id FROM pics p JOIN collections c ON c.id = p.collection_id
                             WHERE p.filename = ?""", (name,)).fetchone()
    return not row or row["public"] or row["user_id"] == viewer


def remove_file(name):
    if name:
        (UPLOADS / name).unlink(missing_ok=True)


def set_avatar(uid, data):
    with upload_lock:  # two at once would both read the same "old" and leave a file nobody deletes
        name = save_upload(data)
        with closing(connect()) as con, con:
            old = con.execute("SELECT avatar FROM profiles WHERE user_id = ?", (uid,)).fetchone()["avatar"]
            con.execute("UPDATE profiles SET avatar = ? WHERE user_id = ?", (name, uid))
        remove_file(old)
    return name


def remove_avatar(uid):
    """Back to no picture: the file goes from the disk too."""
    with upload_lock:
        with closing(connect()) as con, con:
            old = con.execute("SELECT avatar FROM profiles WHERE user_id = ?", (uid,)).fetchone()["avatar"]
            con.execute("UPDATE profiles SET avatar = NULL WHERE user_id = ?", (uid,))
        remove_file(old)


# ---------- 5. Collections ----------

def owned(con, uid, cid):
    """Stop here unless collection cid belongs to user uid."""
    if not con.execute("SELECT 1 FROM collections WHERE id = ? AND user_id = ?", (cid, uid)).fetchone():
        raise Bad(404, "Collection not found")


def create_collection(uid, name, description, public=True):
    name = text(name, "Name", 1, 60)
    description = text(description or "", "Description", 0, 300)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # count and insert in one locked step: parallel requests can't pass the limit together
        if con.execute("SELECT count(*) FROM collections WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_COLLECTIONS:
            raise Bad(403, f"You have {MAX_COLLECTIONS} collections, the most there can be: delete one first")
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
    with upload_lock:  # an upload into it right now would hit a gone collection halfway (a 500)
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
        con.execute("BEGIN IMMEDIATE")  # count and insert in one locked step (see create_collection)
        owned(con, uid, cid)
        there = con.execute("SELECT 1 FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id)).fetchone()
        if not there and con.execute("""SELECT count(*) FROM collection_items i JOIN collections c
                                        ON c.id = i.collection_id WHERE c.user_id = ?""", (uid,)).fetchone()[0] >= MAX_SAVES:
            raise Bad(403, f"You have {MAX_SAVES:,} saved works, the most there can be: remove some first")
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


def recent_views(uid, limit=12):
    """The works you opened last, newest first (your profile shows them; only you)."""
    with closing(connect()) as con:
        return [r[0] for r in con.execute("SELECT art_id FROM views WHERE user_id = ? ORDER BY seen DESC LIMIT ?",
                                          (uid, limit))]


def hide(uid, art_id):
    with closing(connect()) as con, con:
        con.execute("INSERT OR IGNORE INTO hidden (user_id, art_id) VALUES (?, ?)", (uid, art_id))


def hidden_works(uid):
    """Art ids you marked "Not interested", newest first."""
    with closing(connect()) as con:
        return [r[0] for r in con.execute("SELECT art_id FROM hidden WHERE user_id = ? ORDER BY added DESC, rowid DESC",
                                          (uid,))]


def unhide(uid, art_id):
    with closing(connect()) as con, con:
        con.execute("DELETE FROM hidden WHERE user_id = ? AND art_id = ?", (uid, art_id))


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
    # already yours, already seen, or you said no: the feed shows you new things
    skip = sorted({art for art, _ in saved} | {art for art, *_ in views} | set(hidden))
    return weights, skip


def remove_art(uid, cid, art_id):
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        con.execute("DELETE FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id))


# ---------- 7. Pictures ----------

def add_pic(uid, cid, data):
    # one upload at a time: 10 sent at once would all pass the count before any row exists
    with upload_lock:
        with closing(connect()) as con, con:
            owned(con, uid, cid)  # check before writing anything to disk
            mine = con.execute("""SELECT count(*) FROM pics p JOIN collections c ON c.id = p.collection_id
                                  WHERE c.user_id = ?""", (uid,)).fetchone()[0]
            if mine >= MAX_PICS:
                raise Bad(403, f"You have {MAX_PICS} pictures, the most there can be: delete some first")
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


def admin_reset(username, what, new_password=None):
    """For whoever runs the server, when a user is locked out: turn off two-step login, or set a new
    password. Either way every session of theirs ends, and it goes to the audit log."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            raise Bad(404, f"No user called {username}")
        if what == "2fa":
            con.execute("UPDATE users SET totp_secret = NULL, totp_pending = NULL WHERE id = ?", (row["id"],))
            con.execute("DELETE FROM recovery_codes WHERE user_id = ?", (row["id"],))
        else:
            check_new_password(new_password, username)
            salt = os.urandom(16)
            con.execute("UPDATE users SET pw_hash = ?, salt = ? WHERE id = ?", (hash_pw(new_password, salt), salt, row["id"]))
        con.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
    audit(f"admin_reset_{what}", username, "console")


if __name__ == "__main__":
    # python3 users_db.py                         create the tables
    # python3 users_db.py reset-2fa alice         alice lost her phone and her recovery codes
    # python3 users_db.py reset-password alice    alice forgot her password (asks for the new one)
    import getpass
    init()
    if len(sys.argv) == 3 and sys.argv[1] in ("reset-2fa", "reset-password"):
        what = sys.argv[1].removeprefix("reset-")
        try:
            admin_reset(sys.argv[2], what, getpass.getpass("New password: ") if what == "password" else None)
        except Bad as e:
            sys.exit(str(e))
        print(f"Done: {sys.argv[2]} is logged out everywhere.")
    else:
        print("users.db ready")

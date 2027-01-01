import base64
import hashlib
import hmac
import json
import mmap
import os
import re
import secrets
import shutil
import sqlite3
import struct
import sys
import threading
import time
import unicodedata
from collections import Counter
from contextlib import closing, suppress
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median_low

if not hasattr(hashlib, "scrypt"):  # else the site opens, and every signup and login fails
    sys.exit("This Python can't hash passwords (macOS's own python3 lacks scrypt).\n"
             "Install one from python.org or with: brew install python")

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "users.db"
UPLOADS = ROOT / "uploads"
AUDIT_LOG = ROOT / "logs" / "auth.log"  # one JSON object per line: easy to feed to Wazuh / any SIEM
AUDIT_MAX = 10 * 1024 * 1024  # then auth.log becomes auth.log.1 (one old file kept): a flood can't fill the disk
MAX_SAME = 60  # lines a minute in auth.log about one event, address and account: the 61st says nothing new
same_lines = {}  # this minute -> how many of each
audit_lock = threading.Lock()  # guards the logs and same_lines
upload_lock = threading.Lock()  # one upload (or delete of files) at a time: see add_pic, set_avatar
request = threading.local()  # the HTTP request this thread is answering: server.py puts its ip and User-Agent here
SESSION_DAYS = 30
MAX_SESSIONS = 20  # devices logged in at once, per account: the oldest is logged out
MAX_UPLOAD = 5 * 1024 * 1024  # 5 MB, with its small copy
MAX_SMALL = 400 * 1024        # that small copy
MAX_PIXELS = 25_000_000  # per picture; the page shrinks uploads to 2400 px a side (5.8 million)
MAX_PICS = 500         # per account: with 5 MB each, one account can't fill the disk
MIN_FREE = 5 * 1024**3  # bytes: ten accounts can (25 GB). Under 5 GB free, no more pictures: the computer needs the rest
MAX_COLLECTIONS = 200  # per account
MAX_BOOKLETS = 50
MAX_IN_BOOKLET = 100  # poems
MAX_SAVES = 10_000     # saved works per account (200 collections x every work would be 52 million rows); and hidden ones
KEEP_BACKUPS = 7       # in the backup folder; older ones go
MAX_ARTISTS = 50       # favorite artists on a profile
MAX_THINGS = 200      # songs, books and recordings on a profile
MAX_SOUND = 20 * 1024 * 1024  # 20 MB: about 20 minutes of music
MAX_SOUNDS = 30       # recordings per account: 600 MB
MAX_TURNS = 4           # after the first lines of a haiku
MAX_MEMBERS = 20        # people invited to one collection
MAX_COMMENTS = 5000     # per account, and 30 in 10 minutes
MAX_FOLLOWS = 1000     # people one account may follow
MAX_POEMS = 100        # poems and stories per account
POEM_KINDS = ("free", "haiku", "tanka", "quatrain", "cinquain", "limerick", "sonnet", "acrostic", "story")  # like KINDS in app.js
POEM_START = 800       # characters of a poem on the wall or beside its work: a whole sonnet. The rest is one click away
MAX_STORY = 30_000     # characters: about ten pages. A poem: 5,000
# feed: how much each signal says about your taste
SAVE_WEIGHT = 3     # you saved it in a collection
VIEW_WEIGHT = 1     # you opened it (counted up to 3 times)
HIDE_WEIGHT = 1     # you said "not interested": pushes its artist/tags away (less than a save)
HALF_LIFE = 30      # days: a save from a month ago counts half as much as one from today
MAX_VIEWS = 500     # only the most recent views are kept
# for a SELECT from poems m: how many like it, and does this viewer (or None)? Who they are is never sent
LIKES = """(SELECT count(*) FROM poem_likes WHERE poem_id = m.id) AS likes,
           EXISTS (SELECT 1 FROM poem_likes WHERE poem_id = m.id AND user_id = ?) AS liked"""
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
    ua       TEXT,
    seen     TEXT,  -- last used (to 5 minutes), and from where: a new address may be a stolen cookie
    seen_ip  TEXT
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
-- how often you opened a work in each year, for "Your year". views only knows the last time
CREATE TABLE IF NOT EXISTS opened (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year    INTEGER NOT NULL,
    art_id  INTEGER NOT NULL,
    count   INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (user_id, year, art_id)
) WITHOUT ROWID;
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
-- on your profile, for everyone: the artists you like, and your own poems
CREATE TABLE IF NOT EXISTS favorite_artists (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name    TEXT NOT NULL COLLATE NOCASE,
    added   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, name)
);
CREATE TABLE IF NOT EXISTS poems (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title   TEXT NOT NULL,
    body    TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    public  INTEGER NOT NULL DEFAULT 1,
    art_id  INTEGER,  -- the work it's about, if any
    kind    TEXT NOT NULL DEFAULT 'free',  -- one of POEM_KINDS
    pinned  INTEGER NOT NULL DEFAULT 0,  -- 1 = first on the profile, one per person
    plain   TEXT  -- its title and words in small letters without accents, to search in
);
CREATE INDEX IF NOT EXISTS poems_user ON poems(user_id);
CREATE TABLE IF NOT EXISTS poem_likes (
    poem_id INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (poem_id, user_id)
);
CREATE INDEX IF NOT EXISTS likes_user ON poem_likes(user_id);
-- "Report": for whoever runs the server, see reports()
CREATE TABLE IF NOT EXISTS reports (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind    TEXT NOT NULL,     -- one of REPORTABLE
    thing   INTEGER NOT NULL,  -- its id
    owner   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason  TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, kind, thing)
);
-- neither hears from the other: see apart_from()
CREATE TABLE IF NOT EXISTS blocks (
    blocker INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (blocker, blocked)
);
CREATE INDEX IF NOT EXISTS blocks_blocked ON blocks(blocked);
-- what people say under a poem or a story, or about a work: one of the two
CREATE TABLE IF NOT EXISTS comments (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    poem_id INTEGER REFERENCES poems(id) ON DELETE CASCADE,
    art_id  INTEGER,
    body    TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((poem_id IS NULL) <> (art_id IS NULL))
);
-- the highest id a comment ever had: SQLite gives the last one again once it's deleted, and an answer would go under someone else's
CREATE TABLE IF NOT EXISTS last_comment (one INTEGER PRIMARY KEY CHECK (one = 1), id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS comments_poem ON comments(poem_id);
CREATE INDEX IF NOT EXISTS comments_art ON comments(art_id);
CREATE INDEX IF NOT EXISTS comments_user ON comments(user_id, created);
CREATE TABLE IF NOT EXISTS comment_hearts (
    comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (comment_id, user_id)
);
CREATE INDEX IF NOT EXISTS comment_hearts_user ON comment_hearts(user_id);
-- "@lina" in a comment: her news says so
CREATE TABLE IF NOT EXISTS mentions (
    comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (comment_id, user_id)
);
CREATE INDEX IF NOT EXISTS mentions_user ON mentions(user_id);
-- the work of the day, once chosen
CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, art_id INTEGER NOT NULL);
-- the five works of "Guess the year", once chosen
CREATE TABLE IF NOT EXISTS game_days (day TEXT PRIMARY KEY, works TEXT NOT NULL);
-- a work sent to someone, with a few words. user_id wrote it. gone: thrown away by who got it. It still counts for the limits, and stays in the data of who wrote it
CREATE TABLE IF NOT EXISTS postcards (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    art_id  INTEGER NOT NULL,
    body    TEXT NOT NULL,
    spot    TEXT,  -- "x,y" like a comment's: the detail on its front
    gone    INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS postcards_to ON postcards(to_user, id);
CREATE INDEX IF NOT EXISTS postcards_user ON postcards(user_id, id);
CREATE TRIGGER IF NOT EXISTS postcard_gone AFTER DELETE ON postcards BEGIN DELETE FROM reports WHERE kind = 'postcard' AND thing = old.id; END;
CREATE TABLE IF NOT EXISTS thing_hearts (
    thing_id INTEGER NOT NULL REFERENCES shelf(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (thing_id, user_id)
);
CREATE INDEX IF NOT EXISTS thing_hearts_user ON thing_hearts(user_id);
-- and on collections
CREATE TABLE IF NOT EXISTS collection_hearts (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (collection_id, user_id)
);
CREATE INDEX IF NOT EXISTS collection_hearts_user ON collection_hearts(user_id);
-- what its owner took off: it can't come back to the same place. kind = 'guest' (thing = the collection) or 'reading' (the poem)
CREATE TABLE IF NOT EXISTS turned_away (
    kind    TEXT NOT NULL,
    thing   INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (kind, thing, user_id)
);
CREATE INDEX IF NOT EXISTS turned_away_user ON turned_away(user_id);
-- booklets: your poems, in an order you chose
CREATE TABLE IF NOT EXISTS booklets (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title   TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS booklets_user ON booklets(user_id);
CREATE TRIGGER IF NOT EXISTS booklet_gone AFTER DELETE ON booklets BEGIN DELETE FROM reports WHERE kind = 'booklet' AND thing = old.id; END;
CREATE TABLE IF NOT EXISTS booklet_poems (
    booklet_id INTEGER NOT NULL REFERENCES booklets(id) ON DELETE CASCADE,
    poem_id    INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    PRIMARY KEY (booklet_id, poem_id)
);
CREATE INDEX IF NOT EXISTS booklet_poems_poem ON booklet_poems(poem_id);
CREATE TRIGGER IF NOT EXISTS booklet_empty AFTER DELETE ON booklet_poems BEGIN
    DELETE FROM booklets WHERE id = old.booklet_id AND NOT EXISTS (SELECT 1 FROM booklet_poems WHERE booklet_id = old.booklet_id);
END;
-- the stamps on your museum card. Once yours, always yours. shown = on your profile
CREATE TABLE IF NOT EXISTS stamps (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name    TEXT NOT NULL,
    shown   INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, name)
);
-- who took their name, or their poem, off this one: it can't be for them, nor answer them, any more
CREATE TABLE IF NOT EXISTS kept_off (
    poem_id INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (poem_id, user_id)
);
CREATE INDEX IF NOT EXISTS kept_off_user ON kept_off(user_id);
-- someone reads a poem, or their own lines after a haiku, with one of the recordings of their profile. One each
CREATE TABLE IF NOT EXISTS readings (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    poem_id  INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    turn_id  INTEGER REFERENCES turns(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    thing_id INTEGER NOT NULL REFERENCES shelf(id) ON DELETE CASCADE,
    created  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS readings_one ON readings(poem_id, user_id, coalesce(turn_id, 0));
CREATE INDEX IF NOT EXISTS readings_thing ON readings(thing_id);
CREATE INDEX IF NOT EXISTS readings_turn ON readings(turn_id);
CREATE INDEX IF NOT EXISTS readings_user ON readings(user_id);
-- the guest book of a collection: a page each
CREATE TABLE IF NOT EXISTS guests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body          TEXT NOT NULL,
    created       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (collection_id, user_id)
);
CREATE INDEX IF NOT EXISTS guests_user ON guests(user_id);
CREATE TRIGGER IF NOT EXISTS guest_gone AFTER DELETE ON guests BEGIN DELETE FROM reports WHERE kind = 'guest' AND thing = old.id; END;
-- the line someone loves most in a poem, one each. Kept as it was written: rewritten, it doesn't count any more
CREATE TABLE IF NOT EXISTS line_hearts (
    poem_id INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    line    TEXT NOT NULL,
    added   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (poem_id, user_id)
);
CREATE INDEX IF NOT EXISTS line_hearts_user ON line_hearts(user_id);
-- "Guess the year": five works a day, played once
CREATE TABLE IF NOT EXISTS games (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day     TEXT NOT NULL,
    guesses TEXT NOT NULL,  -- five years, as JSON
    score   INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
);
CREATE INDEX IF NOT EXISTS games_day ON games(day, score);
CREATE TABLE IF NOT EXISTS preferred (  -- of two works side by side (the smaller number first), the one you prefer
    one     INTEGER NOT NULL,
    other   INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    art_id  INTEGER NOT NULL,
    PRIMARY KEY (one, other, user_id)
);
CREATE INDEX IF NOT EXISTS preferred_user ON preferred(user_id);
CREATE TABLE IF NOT EXISTS notes (  -- about a work, for yourself: nobody else ever reads them
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    art_id  INTEGER NOT NULL,
    body    TEXT NOT NULL,
    changed TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, art_id)
);
-- "Beat me": who you asked to play the same five works
CREATE TABLE IF NOT EXISTS challenges (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day     TEXT NOT NULL,
    shown   TEXT,  -- when the one you asked let you see their game
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, to_user, day)
);
CREATE INDEX IF NOT EXISTS challenges_to ON challenges(to_user, day);
-- whose new things you want to see. Everyone sees how many follow someone, never who
CREATE TABLE IF NOT EXISTS follows (
    follower INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    followed INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (follower, followed)
);
CREATE INDEX IF NOT EXISTS follows_followed ON follows(followed);
-- songs and books you like, and your own recordings, on your profile. With art_id or artist: also next to that work, or that artist's works
CREATE TABLE IF NOT EXISTS shelf (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind    TEXT NOT NULL,  -- song, book or recording
    title   TEXT NOT NULL,
    maker   TEXT NOT NULL DEFAULT '',  -- who sings or wrote it
    link    TEXT NOT NULL DEFAULT '',
    note    TEXT NOT NULL DEFAULT '',  -- why you like it
    art_id  INTEGER,
    artist  TEXT COLLATE NOCASE,
    public  INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    file    TEXT,  -- a recording's sound, in uploads/
    seconds REAL   -- how long it is
);
CREATE INDEX IF NOT EXISTS shelf_user ON shelf(user_id);
CREATE INDEX IF NOT EXISTS shelf_art ON shelf(art_id);
CREATE INDEX IF NOT EXISTS shelf_artist ON shelf(artist);
-- "Your turn": other people go on from a haiku, 2 lines then 3 and so on. The poem itself is the first
CREATE TABLE IF NOT EXISTS turns (
    id      INTEGER PRIMARY KEY,
    poem_id INTEGER NOT NULL REFERENCES poems(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body    TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- who said no to an invitation, or left: not asked again for a month (a day, if the owner took them out)
CREATE TABLE IF NOT EXISTS refusals (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    said          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (collection_id, user_id)
);
CREATE INDEX IF NOT EXISTS turns_poem ON turns(poem_id);
CREATE INDEX IF NOT EXISTS turns_user ON turns(user_id);
CREATE TRIGGER IF NOT EXISTS turn_gone AFTER DELETE ON turns BEGIN DELETE FROM reports WHERE kind = 'turn' AND thing = old.id; END;
-- people who fill a collection with its owner. joined = 0: invited, no answer yet
CREATE TABLE IF NOT EXISTS members (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    joined        INTEGER NOT NULL DEFAULT 0,
    added         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (collection_id, user_id)
);
CREATE INDEX IF NOT EXISTS members_user ON members(user_id);
-- SQLite gives a deleted one's number to the next: its reports must not go to an innocent one
CREATE TRIGGER IF NOT EXISTS poem_gone AFTER DELETE ON poems BEGIN DELETE FROM reports WHERE kind = 'poem' AND thing = old.id; END;
CREATE TRIGGER IF NOT EXISTS comment_gone AFTER DELETE ON comments BEGIN DELETE FROM reports WHERE kind = 'comment' AND thing = old.id; END;
CREATE TRIGGER IF NOT EXISTS thing_gone AFTER DELETE ON shelf BEGIN DELETE FROM reports WHERE kind = 'thing' AND thing = old.id; END;
CREATE TRIGGER IF NOT EXISTS collection_gone AFTER DELETE ON collections BEGIN DELETE FROM reports WHERE kind = 'collection' AND thing = old.id; END;
"""

def connect():
    """Open users.db with foreign keys ON (SQLite leaves them OFF on every new connection)."""
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init():
    """Create the tables if they don't exist yet. Safe to run every time the server starts."""
    # only the account running the server: the db holds the two-step keys, uploads/ the private pictures, and
    # logs/ people's IPs and whatever they typed as a username (sometimes their password). Wazuh's agent is root: it still reads
    DB_PATH.touch()
    UPLOADS.mkdir(exist_ok=True)
    for path, mode in ((DB_PATH, 0o600), (UPLOADS, 0o700)):
        path.chmod(mode)
    try:
        AUDIT_LOG.parent.mkdir(exist_ok=True)
        AUDIT_LOG.parent.chmod(0o700)
    except OSError as e:  # someone else's folder: a log problem never stops the site (see append_log)
        print(f"warning: can't make {AUDIT_LOG.parent.name}/ private ({e.strerror})", file=sys.stderr)
    for extra in ("-wal", "-shm"):  # SQLite gives new ones the db's mode; these may be left from before
        side = DB_PATH.with_name(DB_PATH.name + extra)
        if side.exists():
            side.chmod(0o600)
    with closing(connect()) as con, con:
        con.execute("PRAGMA journal_mode = WAL")  # reads don't wait for writes (every opened work is a write); kept in the file
        con.executescript(schema)
        con.execute("BEGIN IMMEDIATE")  # all the changes below or none: stopped halfway, the next start does them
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
        if "seen" not in columns("sessions"):
            con.execute("ALTER TABLE sessions ADD COLUMN seen TEXT")
            con.execute("ALTER TABLE sessions ADD COLUMN seen_ip TEXT")
        if "public" not in columns("poems"):
            con.execute("ALTER TABLE poems ADD COLUMN public INTEGER NOT NULL DEFAULT 1")
            con.execute("ALTER TABLE poems ADD COLUMN art_id INTEGER")
        if "kind" not in columns("poems"):
            con.execute("ALTER TABLE poems ADD COLUMN kind TEXT NOT NULL DEFAULT 'free'")
        if "word" not in columns("poems"):  # written from the word of that day ("2027-01-01")
            con.execute("ALTER TABLE poems ADD COLUMN word TEXT")
        con.execute("CREATE INDEX IF NOT EXISTS poems_word ON poems(word) WHERE word IS NOT NULL")
        if "pinned" not in columns("poems"):
            con.execute("ALTER TABLE poems ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
        if "plain" not in columns("poems"):
            con.execute("ALTER TABLE poems ADD COLUMN plain TEXT")
        for row in con.execute("SELECT id, title, body FROM poems WHERE plain IS NULL").fetchall():
            con.execute("UPDATE poems SET plain = ? WHERE id = ?", (plain(f"{row['title']} {row['body']}"), row["id"]))
        # everything the feed asks about poems, except their words
        con.execute("CREATE INDEX IF NOT EXISTS poems_made ON poems(public, art_id, user_id, created, kind, title)")
        if "by_user" not in columns("collection_items"):  # who saved it, in a shared collection. Empty: the owner
            con.execute("ALTER TABLE collection_items ADD COLUMN by_user INTEGER REFERENCES users(id) ON DELETE SET NULL")
            con.execute("CREATE INDEX IF NOT EXISTS items_by ON collection_items(by_user)")
        if "words" not in columns("collection_items"):  # a few words under it, by who saved it
            con.execute("ALTER TABLE collection_items ADD COLUMN words TEXT NOT NULL DEFAULT ''")
            con.execute("""CREATE TRIGGER IF NOT EXISTS words_gone AFTER UPDATE OF by_user ON collection_items WHEN old.by_user IS NOT NULL AND new.by_user IS NULL
                           BEGIN UPDATE collection_items SET words = '' WHERE id = new.id; END""")  # their account is deleted: not the owner's words
            con.execute("CREATE INDEX IF NOT EXISTS items_art ON collection_items(art_id)")
        if "news_seen" not in columns("profiles"):  # what's new for you, since when: see news()
            for column in ("news_seen", "wall_seen"):
                con.execute(f"ALTER TABLE profiles ADD COLUMN {column} TEXT")
                con.execute(f"UPDATE profiles SET {column} = datetime('now')")  # not everything from before at once
        if "spot" not in columns("comments"):  # "x,y" in thousandths of the work's first picture: what the comment points at
            con.execute("ALTER TABLE comments ADD COLUMN spot TEXT")
        con.execute("CREATE INDEX IF NOT EXISTS comments_spot ON comments(id) WHERE spot IS NOT NULL")
        if not con.execute("SELECT 1 FROM opened LIMIT 1").fetchone():  # begins with what we know: the last time you opened each work
            con.execute("INSERT INTO opened (user_id, year, art_id, count) SELECT user_id, strftime('%Y', seen), art_id, count FROM views")
        if "answers" not in columns("comments"):  # the comment it answers: one level deep
            con.execute("ALTER TABLE comments ADD COLUMN answers INTEGER REFERENCES comments(id) ON DELETE CASCADE")
            con.execute("ALTER TABLE comments ADD COLUMN edited INTEGER NOT NULL DEFAULT 0")
            con.execute("CREATE INDEX comments_answers ON comments(answers)")
        if "replied" not in columns("comments"):  # an answer to an answer: that one. Its "answers" is the first of the talk
            con.execute("ALTER TABLE comments ADD COLUMN replied INTEGER REFERENCES comments(id) ON DELETE SET NULL")
            con.execute("CREATE INDEX comments_replied ON comments(replied)")
        if "hung" not in columns("poems"):  # the works its writer chose for its lines: [[line, art id], …]
            con.execute("ALTER TABLE poems ADD COLUMN hung TEXT")
        for table in ("collection_items", "pics"):  # the title of the room that starts with it
            if "room" not in columns(table):
                con.execute(f"ALTER TABLE {table} ADD COLUMN room TEXT NOT NULL DEFAULT ''")
        if "hunt" not in columns("postcards"):
            con.execute("ALTER TABLE postcards ADD COLUMN hunt INTEGER NOT NULL DEFAULT 0")  # 1 = its detail is to find before you read it, 2 = found
            con.execute("ALTER TABLE postcards ADD COLUMN sent TEXT")  # when it was written. created = when it arrives
            con.execute("UPDATE postcards SET sent = created")
        if "answers" not in columns("poems"):  # the poem it answers, and who it's for, since when: nothing until it's public
            con.execute("ALTER TABLE poems ADD COLUMN answers INTEGER REFERENCES poems(id) ON DELETE SET NULL")
            con.execute("ALTER TABLE poems ADD COLUMN answered TEXT")
            con.execute("ALTER TABLE poems ADD COLUMN for_user INTEGER REFERENCES users(id) ON DELETE SET NULL")
            con.execute("ALTER TABLE poems ADD COLUMN for_since TEXT")
            con.execute("CREATE INDEX IF NOT EXISTS poems_answers ON poems(answers)")
            con.execute("CREATE INDEX IF NOT EXISTS poems_for ON poems(for_user)")
        if "file" not in columns("shelf"):
            con.execute("ALTER TABLE shelf ADD COLUMN file TEXT")
        if "seconds" not in columns("shelf"):
            con.execute("ALTER TABLE shelf ADD COLUMN seconds REAL")
            for row in con.execute("SELECT id, file FROM shelf WHERE file IS NOT NULL").fetchall():
                with suppress(OSError):  # gone, or not readable: the browser finds the length itself
                    con.execute("UPDATE shelf SET seconds = ? WHERE id = ?", (seconds_of((UPLOADS / row["file"]).read_bytes()), row["id"]))
        con.execute("CREATE INDEX IF NOT EXISTS poems_art ON poems(art_id)")  # here: an old table has no art_id before
        pics = columns("pics")
        if "title" not in pics:
            con.execute("ALTER TABLE pics ADD COLUMN title TEXT")  # a caption for an uploaded picture
        if "position" not in pics:
            con.execute("ALTER TABLE collection_items ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            con.execute("ALTER TABLE pics ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            for (cid,) in con.execute("SELECT id FROM collections").fetchall():  # old ones keep the order they were made in
                for place, (kind, key, *_) in enumerate(ordered(con, cid, "created"), 1):
                    set_position(con, cid, kind, key, place)


def ordered(con, cid, by="position"):
    """Everything in a collection, in order: [("art", art_id, position), ("pic", pic_id, position)]."""
    return con.execute(f"""SELECT 'art', art_id, position, created, id FROM collection_items WHERE collection_id = ?
                           UNION ALL
                           SELECT 'pic', id, position, created, id FROM pics WHERE collection_id = ?
                           ORDER BY {by}, 5""", (cid, cid)).fetchall()


def set_position(con, cid, kind, key, place):
    if kind == "art":
        con.execute("UPDATE collection_items SET position = ? WHERE collection_id = ? AND art_id = ?",
                    (place, cid, key))
    else:
        con.execute("UPDATE pics SET position = ? WHERE id = ? AND collection_id = ?", (place, key, cid))


def rooms_of(con, cid):
    """{("art", art id) or ("pic", picture id): the title of the room that starts there}."""
    return {(kind, key): room for kind, key, room in con.execute("""SELECT 'art', art_id, room FROM collection_items WHERE collection_id = :cid AND room <> ''
                                                                    UNION ALL SELECT 'pic', id, room FROM pics WHERE collection_id = :cid AND room <> ''""", {"cid": cid})}


def put_room(con, cid, kind, key, title):
    table, column = ("collection_items", "art_id") if kind == "art" else ("pics", "id")
    return con.execute(f"UPDATE {table} SET room = ? WHERE collection_id = ? AND {column} = ?", (title, cid, key)).rowcount


def after_it(con, cid, kind, key):
    """(kind, key) of what hangs after it, or None."""
    wall = [(k, n) for k, n, *_ in ordered(con, cid)]
    at = wall.index((kind, key)) + 1 if (kind, key) in wall else len(wall)
    return wall[at] if at < len(wall) else None


def hand_over(con, cid, kind, key):
    """It goes away: the room it started starts with the next one, if that one doesn't start another."""
    rooms = rooms_of(con, cid)
    if (title := rooms.get((kind, key))) and (after := after_it(con, cid, kind, key)) and after not in rooms:
        put_room(con, cid, *after, title)


def start_room(con, cid, kind, key, title):
    """False: no such thing in it."""
    if not put_room(con, cid, kind, key, title):
        return False
    after = after_it(con, cid, kind, key)
    if title and after and rooms_of(con, cid).get(after) == title:  # Undo: hand_over() had given it to the next
        put_room(con, cid, *after, "")
    return True


def set_room(uid, cid, item, title):
    """A room of your collection starts with this work or picture ("art:436535", "pic:7"). Empty: not any more."""
    title = text(title or "", "A title", 0, 60)
    kind, _, key = str(item).partition(":")
    if kind not in ("art", "pic") or not re.fullmatch(r"[0-9]{1,9}", key):
        raise Bad(404, "No such work in it")
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        if not start_room(con, cid, kind, int(key), title):
            raise Bad(404, "No such work in it")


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


# control characters (not the new line, for bios) and the ones that flip the direction of what follows: "exe.png" shown
# for "gnp.exe". The invisible joiners stay: Persian and family emojis need them
UNWANTED = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
BLANK_LETTERS = "\u115f\u1160\u2800\u3164\uffa0"  # letters and symbols to Unicode, but nothing to see


def text(value, name, low, high):
    """Check a text field from the browser: must be a string of low..high characters. Returns it cleaned."""
    value = UNWANTED.sub("", value.replace("\r\n", "\n").replace("\t", " ")).strip() if isinstance(value, str) else None
    if value is None or not low <= len(value) <= high:
        raise Bad(400, f"{name}: {low} to {high} characters")
    # Z = spaces, C = invisible: a name made only of those would be a blank line, or a button with no text
    if low and not any(unicodedata.category(c)[0] not in "ZC" and c not in BLANK_LETTERS for c in value):
        raise Bad(400, f"{name}: use characters people can see")
    return value


def without_gaps(body):
    """One empty line in a row at most: 300 of them are ten screens."""
    return re.sub(r"\n(\s*\n){2,}", "\n\n", body)


def append_log(path, line):
    """One line to a log in logs/. At AUDIT_MAX it becomes name.1 (one old file kept)."""
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with audit_lock:
            if path.exists() and path.stat().st_size > AUDIT_MAX:
                path.replace(path.with_name(path.name + ".1"))
            with open(path, "a") as f:
                f.write(line + "\n")
    except OSError as e:  # disk full, no permission: every request logs, so the site would go down with the log
        print(f"error: can't write {path.name} ({e.strerror}): {line}", file=sys.stderr)


def audit(event, username, ip, **extra):
    """Write one security event to logs/auth.log (who, what, from where, when)."""
    # a scan must show, not push everyone's logins out of the log (access.log still has each of its requests).
    # "…_throttled" has any name a script types: a new one each time isn't a new thing
    same = event, ip, None if event.endswith("_throttled") else (username or "").lower()
    minute = int(time.time()) // 60
    with audit_lock:
        if minute not in same_lines:
            same_lines.clear()
            same_lines[minute] = Counter()
        same_lines[minute][same] += 1
        if same_lines[minute][same] > MAX_SAME:
            return
    line = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event, "user": username, "ip": ip, **extra}
    if ua := getattr(request, "ua", None):
        line["ua"] = ua  # "curl/8.7.1", "python-requests/2.32": scripts, not browsers
    append_log(AUDIT_LOG, json.dumps(line))  # JSON escapes newlines: a username can't fake a log line


# what Settings shows you under "Recent activity": your own account's events, not other people's
ACTIVITY = {"signup", "login", "login_failed", "mfa_failed", "login_throttled", "recovery_code_used", "password_changed",
            "password_change_failed", "account_delete_failed", "mfa_enabled", "mfa_disabled", "mfa_change_failed", "session_ended", "logout_everywhere",
            "data_exported", "admin_reset_2fa", "admin_reset_password", "admin_reset_sessions", "recovery_codes_renewed",
            "recovery_codes_failed", "session_new_ip"}


def lines_about(username, path):
    """The lines of a log with this username, newest first ([] if there's no such file). The whole file:
    a scan writes 1 MB in a second, and would hide the login before it. Read line by line, 20 MB take 20 ms."""
    name = f'"user": "{username}"'.lower().encode()  # login_failed logs the name as typed: "ALICE" is a try at alice too
    try:
        with open(path, "rb") as f:
            return [line for line in f if name in line.lower()][::-1]
    except FileNotFoundError:
        return []


def activity(uid, limit=20):
    """Your last security events, newest first. A wrong password you didn't type is someone else trying."""
    with closing(connect()) as con:
        username, created = con.execute("SELECT username, created FROM users WHERE id = ?", (uid,)).fetchone()
    found = []
    # auth.log.1 too: a flood (a scan) can rotate the log, and your history mustn't vanish with it
    for line in lines_about(username, AUDIT_LOG) + lines_about(username, AUDIT_LOG.with_name(AUDIT_LOG.name + ".1")):
        try:
            e = json.loads(line)
        except ValueError:
            continue  # cut in half: the disk was full
        if e.get("event") not in ACTIVITY:
            continue
        time = e["time"][:19].replace("T", " ")  # SQLite's form: the page reads it, and it compares with created
        if time < created:
            break  # an older account with the same name (deleted since): its events aren't yours
        found.append({"time": time, "event": e["event"], "ip": e.get("ip"), "ua": e.get("ua"),
                      "new_ip": bool(e.get("new_ip"))})  # a login from an address not seen last time
        if len(found) == limit:
            break
    return found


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


def check_new_password(password, username):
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
        # hashing took a while: did the password change meanwhile? Then everyone was just logged out, and this
        # login must not come in behind it. From here on nobody else can write until we're done.
        con.execute("BEGIN IMMEDIATE")
        checked = row["pw_hash"]
        row = con.execute("SELECT id, pw_hash, totp_secret FROM users WHERE id = ?", (row["id"],)).fetchone()
        if not row or row["pw_hash"] != checked:
            raise Bad(401, "Wrong username or password")
        if row["totp_secret"]:
            if not code:
                raise Bad(401, "Enter the 6-digit code from your authenticator app", mfa=True)
            if not (totp_ok(con, row["id"], row["totp_secret"], code) or recovery_ok(con, row["id"], code)):
                raise Bad(401, refused(code), mfa=True, wrong_code=True)
        return new_session(con, row["id"])


# ---------- Two-step login (TOTP, RFC 6238: what authenticator apps use) ----------

TOTP_STEP = 30  # seconds a code lasts
MAX_CODES = 20  # wrong ones a day. At 5 a minute all day, a patient thief with the password was in within weeks
wrong_codes = {}  # (user id, address, or "*" for all the unknown ones) -> times. Like the keys of try_keys() in server.py
codes_lock = threading.Lock()


def totp_code(secret, step):
    """The 6-digit code for one 30-second step: HMAC-SHA1 of the step number, cut down (RFC 4226)."""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    return f"{(int.from_bytes(digest[start:start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_ok(con, uid, secret, code, spare=True):
    """Is it the code of now (or 30 s either side: phone clocks drift)? A code that worked once never works
    again, so a code someone saw over your shoulder is useless after you used it. spare = a recovery code does here too."""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code.replace(" ", "")):
        return False
    ip, today = getattr(request, "ip", None), time.time() - 86400
    key = uid, ip if known_address(username_of(uid), ip) else "*"  # a thief elsewhere can't use up the owner's tries
    with codes_lock:  # counted before the check, like take_try() in server.py
        for old in [k for k, times in wrong_codes.items() if not times or times[-1] < today]:
            del wrong_codes[old]
        times = [t for t in wrong_codes.get(key, []) if t > today]
        if len(times) >= MAX_CODES:
            raise Bad(429, "Too many wrong codes: wait a day, or use a recovery code" if spare else "Too many wrong codes: wait a day", mfa=True)
        wrong_codes[key] = times + [time.time()]
    code, now = code.replace(" ", ""), int(time.time()) // TOTP_STEP
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(totp_code(secret, step), code):
            with codes_lock:
                wrong_codes[key].pop()  # it wasn't a wrong one (nor is a double click)
            # check and mark as used in one step, or the same code sent 8 times at once gets in several times
            return con.execute("UPDATE users SET totp_last = ? WHERE id = ? AND coalesce(totp_last, 0) < ?", (step, uid, step)).rowcount == 1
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
        # already on: a new key would replace the owner's phone with the thief's, without the code that turning it off needs
        if not con.execute("UPDATE users SET totp_pending = ? WHERE id = ? AND totp_secret IS NULL", (secret, uid)).rowcount:
            raise Bad(409, "Two-step login is already on: turn it off first")
    return secret


def mfa_confirm(uid, code):
    """The app shows the right code: two-step login is on from now. Returns the recovery codes (shown once)."""
    with closing(connect()) as con, con:
        pending = con.execute("SELECT totp_pending FROM users WHERE id = ?", (uid,)).fetchone()["totp_pending"]
        if not pending:
            raise Bad(409, "Start again: no key is being set up")
        if not totp_ok(con, uid, pending, code, spare=False):
            raise Bad(400, "Wrong code: check the key in your app and use the newest code")
        if not con.execute("""UPDATE users SET totp_secret = totp_pending, totp_pending = NULL
                              WHERE id = ? AND totp_secret IS NULL""", (uid,)).rowcount:  # turned on meanwhile
            raise Bad(409, "Two-step login is already on: turn it off first")
        return fresh_recovery_codes(con, uid)


def fresh_recovery_codes(con, uid):
    """New recovery codes; the old ones stop working. Shown once, kept only as hashes."""
    # "k3j9-x2pq-…", 60 random bits each
    codes = ["-".join(re.findall("....", base64.b32encode(os.urandom(8)).decode()[:12].lower()))
             for _ in range(RECOVERY_CODES)]
    con.execute("DELETE FROM recovery_codes WHERE user_id = ?", (uid,))
    con.executemany("INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)",
                    [(uid, recovery_hash(c)) for c in codes])
    return codes


def mfa_new_codes(uid, password, code):
    """Running out of recovery codes (or they leaked): 8 new ones. Needs the password AND the app's code,
    not a recovery code: whoever found one mustn't be able to swap them all for their own."""
    with closing(connect()) as con, con:
        secret = con.execute("SELECT totp_secret FROM users WHERE id = ?", (uid,)).fetchone()["totp_secret"]
        if not secret:
            raise Bad(409, "Two-step login is off")
        if not password_ok(con, uid, password):
            raise Bad(403, "Password is wrong")
        if not totp_ok(con, uid, secret, code, spare=False):
            raise Bad(403, "Wrong code: use the newest one in your app")
        return fresh_recovery_codes(con, uid)


def refused(code):
    """Why a code doesn't work, for the kind that was typed: the app's has digits only, a recovery code has letters."""
    if re.search("[a-z]", str(code or "").lower()):
        return "Wrong recovery code, or already used: each one works once"
    return "Wrong code: use the newest one in your app"


def mfa_off(con, uid):
    con.execute("UPDATE users SET totp_secret = NULL, totp_pending = NULL WHERE id = ?", (uid,))
    con.execute("DELETE FROM recovery_codes WHERE user_id = ?", (uid,))


def mfa_disable(uid, password, code):
    """Off again. Needs the password AND a code: a stolen session alone can't turn it off."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT totp_secret FROM users WHERE id = ?", (uid,)).fetchone()
        if not password_ok(con, uid, password):
            raise Bad(403, "Password is wrong")
        if row["totp_secret"] and not (totp_ok(con, uid, row["totp_secret"], code) or recovery_ok(con, uid, code)):
            raise Bad(403, refused(code))
        mfa_off(con, uid)


# ---------- 3. Sessions ----------

def token_hash(token):
    # the db keeps only a hash: a stolen users.db gives no working sessions
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(con, uid):
    con.execute("DELETE FROM sessions WHERE expires <= datetime('now')")  # tidy old ones
    token = secrets.token_urlsafe(32)
    ip = getattr(request, "ip", None)
    con.execute("""INSERT INTO sessions (user_id, token, expires, ip, ua, seen, seen_ip)
                   VALUES (?, ?, datetime('now', ?), ?, ?, datetime('now'), ?)""",
                (uid, token_hash(token), f"+{SESSION_DAYS} days", ip, getattr(request, "ua", None), ip))
    # the newest MAX_SESSIONS stay: a script logging in again and again can't grow the table
    con.execute("""DELETE FROM sessions WHERE user_id = ? AND id NOT IN
                   (SELECT id FROM sessions WHERE user_id = ? ORDER BY id DESC LIMIT ?)""", (uid, uid, MAX_SESSIONS))
    return token


def user_of(token):
    """The user id a session token belongs to, or None if it's unknown or expired."""
    if not token:
        return None
    ip = getattr(request, "ip", None)
    with closing(connect()) as con, con:
        row = con.execute("""SELECT s.id, s.user_id, s.seen_ip, u.username,
                                    s.seen IS NULL OR s.seen < datetime('now', '-5 minutes') AS stale
                             FROM sessions s JOIN users u ON u.id = s.user_id
                             WHERE s.token = ? AND s.expires > datetime('now')""", (token_hash(token),)).fetchone()
        if not row:
            return None
        moved = ip is not None and ip != row["seen_ip"]
        if row["stale"] or moved:  # written at most every 5 minutes, or when the address changes
            # "seen_ip IS ?": of a page's requests sent at once, only the first one makes the move (and logs it)
            try:
                first = con.execute("UPDATE sessions SET seen = datetime('now'), seen_ip = ? WHERE id = ? AND seen_ip IS ?",
                                    (ip or row["seen_ip"], row["id"], row["seen_ip"])).rowcount
                con.commit()
                moved = moved and first
            except sqlite3.DatabaseError as e:  # disk full: "last active" isn't worth refusing every page (a move is still logged)
                con.rollback()
                print("error: can't note the session's last use:", e, file=sys.stderr)
    if moved and row["seen_ip"]:
        # the same cookie from another address: a phone between networks, or a stolen cookie
        audit("session_new_ip", row["username"], ip, was=row["seen_ip"], session=row["id"])
    return row["user_id"]


def logout(token):
    if token:
        with closing(connect()) as con, con:
            con.execute("DELETE FROM sessions WHERE token = ?", (token_hash(token),))


def logout_everywhere(uid):
    """End every session of this user: every device, this one too."""
    with closing(connect()) as con, con:
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))


def known_address(username, ip):
    """Has this user logged in from here before (last time, or on a device still logged in)?"""
    with closing(connect()) as con:
        return con.execute("""SELECT 1 FROM users u WHERE u.username = ? AND (u.last_ip = ?
                              OR EXISTS (SELECT 1 FROM sessions s WHERE s.user_id = u.id AND s.ip = ?))""",
                           (username, ip, ip)).fetchone() is not None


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
        return [{"id": r["id"], "created": r["created"], "ip": r["seen_ip"] or r["ip"], "ua": r["ua"],
                 "seen": r["seen"] or r["created"], "current": r["token"] == token_hash(token or "")}
                for r in con.execute("""SELECT id, created, ip, ua, token, seen, seen_ip FROM sessions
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


def set_password(con, uid, password):
    salt = os.urandom(16)
    con.execute("UPDATE users SET pw_hash = ?, salt = ? WHERE id = ?", (hash_pw(password, salt), salt, uid))


def change_password(uid, old, new):
    """New password. Logs out every other device. Returns a fresh session token for this one."""
    check_new_password(new, username_of(uid))
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # two changes at once: the second one must see the first one's password
        if not password_ok(con, uid, old):
            raise Bad(403, "Current password is wrong")
        set_password(con, uid, new)
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        return new_session(con, uid)


def files_of(con, uid):
    return [r[0] for r in con.execute("""SELECT p.filename FROM pics p
                                         JOIN collections c ON c.id = p.collection_id
                                         WHERE c.user_id = ?
                                         UNION SELECT avatar FROM profiles WHERE user_id = ?
                                         UNION SELECT file FROM shelf WHERE user_id = ?""", (uid, uid, uid))]


def files_to_export(uid):
    """[(its name in the zip, where it is)]: your pictures, your avatar and your recordings, each by its title."""
    with closing(connect()) as con:
        files = con.execute("""SELECT 'recordings/' AS folder, file AS name, title FROM shelf WHERE user_id = :me AND file IS NOT NULL
                               UNION ALL SELECT 'pictures/', p.filename, p.title FROM pics p JOIN collections c ON c.id = p.collection_id WHERE c.user_id = :me
                               UNION ALL SELECT 'pictures/', avatar, 'Your avatar' FROM profiles WHERE user_id = :me AND avatar IS NOT NULL""", {"me": uid}).fetchall()
    out, taken = [], set()
    for folder, name, title in files:
        title = re.sub(r"[^\w\-,'’&() ]+", " ", title or "").strip()[:100].strip() or "Untitled"
        if re.fullmatch(r"con|prn|aux|nul|(com|lpt)\d", title, re.I):  # Windows keeps these names for itself
            title += "_"
        inside, n = folder + title + Path(name).suffix, 1
        while inside.lower() in taken:
            n += 1
            inside = f"{folder}{title} ({n}){Path(name).suffix}"
        taken.add(inside.lower())
        out.append((inside, UPLOADS / name))
    return out


def delete_account(uid, password):
    """Delete the user, everything they own (cascade), and their files on disk."""
    with closing(connect()) as con:
        if not password_ok(con, uid, password):  # outside the lock: scrypt is slow, uploads needn't wait
            raise Bad(403, "Password is wrong")
    with upload_lock, closing(connect()) as con, con:  # an upload landing mid-delete would leave a file nobody owns
        files = files_of(con, uid)
        con.execute("DELETE FROM users WHERE id = ?", (uid,))
    for f in files:
        remove_file(f)


# ---------- 4. Profiles ----------

# the first thing in collection c: "art:436535" or "pic:<file>", NULL when it's empty
COVER = """(SELECT kind || ':' || value FROM
              (SELECT 'art' AS kind, art_id AS value, position, id FROM collection_items WHERE collection_id = c.id
               UNION ALL
               SELECT 'pic', filename, position, id FROM pics WHERE collection_id = c.id)
            ORDER BY position, id LIMIT 1)"""


LOCKED = "EXISTS (SELECT 1 FROM turns WHERE poem_id = m.id AND user_id <> m.user_id) AS locked"  # others went on from it: see edit_poem()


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
        cols = con.execute(f"""SELECT id, name, description, public,
                                (SELECT count(*) FROM collection_items WHERE collection_id = c.id) AS art_count,
                                (SELECT count(*) FROM pics WHERE collection_id = c.id) AS pic_count,
                                {COVER} AS cover
                              FROM collections c WHERE user_id = ? AND (public = 1 OR ?)
                              ORDER BY created, id""", (p["id"], mine))
        out = dict(p)
        out["collections"] = [dict(c) for c in cols]
        for c in out["collections"]:
            kind, _, value = (c.pop("cover") or ":").partition(":")
            c["cover_art"] = int(value) if kind == "art" else None
            c["cover_pic"] = value if kind == "pic" else None
        out["artists"] = artists_of(con, p["id"])
        out["stamps"] = [r[0] for r in con.execute("SELECT name FROM stamps WHERE user_id = ? AND shown = 1 ORDER BY created, rowid", (p["id"],))]
        out["poems"] = [dict(r) for r in con.execute(
            f"SELECT id, title, substr(body, 1, {POEM_START}) AS body, length(body) > {POEM_START} AS cut, public, art_id, kind, pinned, {LOCKED}, {LIKES} FROM poems m WHERE user_id = ? AND (public = 1 OR ?) ORDER BY pinned DESC, id DESC",
            (viewer, p["id"], mine))]
        out["booklets"] = [dict(r) for r in con.execute("""SELECT b.id, b.title, count(*) AS poems FROM booklets b JOIN booklet_poems i ON i.booklet_id = b.id
            JOIN poems p ON p.id = i.poem_id AND (p.public = 1 OR ?) WHERE b.user_id = ? GROUP BY b.id ORDER BY b.id DESC""", (mine, p["id"]))]
        out["shelf"] = with_reads(con, [dict(r) for r in con.execute(
            f"SELECT {THING} FROM shelf s WHERE user_id = ? AND (public = 1 OR ?) ORDER BY id DESC", (viewer, p["id"], mine))], viewer)
        out["followers"] = con.execute("SELECT count(*) FROM follows WHERE followed = ?", (p["id"],)).fetchone()[0]
        out["followed"] = con.execute("SELECT 1 FROM follows WHERE follower = ? AND followed = ?", (viewer, p["id"])).fetchone() is not None
        out["blocked"] = con.execute("SELECT 1 FROM blocks WHERE blocker = ? AND blocked = ?", (viewer, p["id"])).fetchone() is not None  # by you
        out["common"] = in_common(con, viewer, p["id"])
        if mine:
            out["news"] = news(con, viewer)
            out["postcards"] = postcards(con, viewer)
            out["sent_some"] = con.execute("SELECT 1 FROM postcards WHERE user_id = ?", (viewer,)).fetchone() is not None
            out["shares"] = [dict(r) for r in con.execute("""SELECT c.id, c.name, w.display_name, m.joined FROM members m JOIN collections c ON c.id = m.collection_id
                JOIN profiles w ON w.user_id = c.user_id WHERE m.user_id = ? ORDER BY m.joined, m.rowid DESC""", (viewer,))]
            # only you see who you follow, and what you like
            out["following"] = [dict(r) for r in con.execute("""SELECT u.username, w.display_name, w.avatar FROM follows f
                JOIN users u ON u.id = f.followed JOIN profiles w ON w.user_id = u.id
                WHERE f.follower = ? ORDER BY f.rowid DESC""", (viewer,))]
            out["liked"] = [dict(r) for r in con.execute("""SELECT m.id, m.title, m.kind, w.display_name
                FROM poem_likes l JOIN poems m ON m.id = l.poem_id JOIN profiles w ON w.user_id = m.user_id
                WHERE l.user_id = ? AND m.public = 1 ORDER BY l.rowid DESC""", (viewer,))]
    del out["id"]
    out["mine"] = mine
    return out


def me(uid):
    """Just what the page keeps about you: names, bio (Settings edits it), avatar, your collections (for the Save menu)
    and saved: {art id: [ids of your collections it's in]}. Asked often, so no covers or counts."""
    with closing(connect()) as con:
        out = dict(con.execute("""SELECT u.username, p.display_name, p.bio, p.avatar, u.totp_secret IS NOT NULL AS mfa FROM users u
                                  JOIN profiles p ON p.user_id = u.id WHERE u.id = ?""", (uid,)).fetchone())
        out["mfa"] = bool(out["mfa"])
        if out["mfa"]:  # Settings says how many are left
            out["recovery_left"] = con.execute("SELECT count(*) FROM recovery_codes WHERE user_id = ?", (uid,)).fetchone()[0]
        out["collections"] = [dict(c) for c in con.execute(
            "SELECT id, name FROM collections WHERE user_id = ? ORDER BY created, id", (uid,))]
        out["collections"] += [dict(c) for c in con.execute("""SELECT c.id, c.name, p.display_name AS owner FROM members m JOIN collections c ON c.id = m.collection_id
                                                               JOIN profiles p ON p.user_id = c.user_id WHERE m.user_id = ? AND m.joined = 1 ORDER BY m.rowid""", (uid,))]
        out["artists"] = artists_of(con, uid)  # the star next to a maker's name
        out["blocked"] = [r[0] for r in con.execute("SELECT u.username FROM blocks b JOIN users u ON u.id = b.blocked WHERE b.blocker = ? ORDER BY b.rowid DESC", (uid,))]
        out["news"] = sum(n["new"] for n in news(con, uid))
        out["on_wall"] = new_on_wall(con, uid)
        out["saved"] = {}
        for art, cid in con.execute("""SELECT i.art_id, i.collection_id FROM collection_items i
                                       JOIN collections c ON c.id = i.collection_id WHERE c.user_id = :me
                                       OR c.id IN (SELECT collection_id FROM members WHERE user_id = :me AND joined = 1)""", {"me": uid}):
            out["saved"].setdefault(str(art), []).append(cid)
        # in a collection you share, saved by someone else: you can't take it out
        out["not_yours"] = [f"{art}/{cid}" for art, cid in con.execute("""SELECT i.art_id, i.collection_id FROM collection_items i JOIN members m ON m.collection_id = i.collection_id
                                                                         WHERE m.user_id = ? AND m.joined = 1 AND i.by_user IS NOT m.user_id""", (uid,))]
    return out


def export_data(uid):
    """Everything stored about you, as plain data: your copy (GDPR art. 20). No password hash, no session tokens."""
    with closing(connect()) as con:
        def rows(sql, key=uid):
            return [dict(r) for r in con.execute(sql, (key,))]
        collections = rows("SELECT id, name, description, public, created FROM collections WHERE user_id = ? ORDER BY id")
        for c in collections:
            c["works"] = rows("SELECT art_id, position, words, room, created FROM collection_items WHERE collection_id = ? ORDER BY position", c["id"])
            c["pictures"] = rows("SELECT filename, title, position, room, created FROM pics WHERE collection_id = ? ORDER BY position", c["id"])
        return {
            "account": rows("""SELECT username, created, last_login, last_ip, last_ua,
                               totp_secret IS NOT NULL AS two_step_login FROM users WHERE id = ?""")[0],  # on/off, never the key
            "profile": rows("SELECT display_name, bio, avatar, created FROM profiles WHERE user_id = ?")[0],
            "sessions": rows("SELECT created, expires, ip, ua FROM sessions WHERE user_id = ? ORDER BY id"),
            "collections": collections,
            "favorite_artists": rows("SELECT name, added FROM favorite_artists WHERE user_id = ? ORDER BY rowid"),
            "poems": rows("SELECT id, title, body, kind, word, public, pinned, art_id, created, hung, answers, (SELECT username FROM users WHERE id = for_user) AS for_someone FROM poems WHERE user_id = ? ORDER BY id"),
            "songs_and_books": rows("""SELECT kind, title, maker, link, note, art_id, artist, public, created, file
                                       FROM shelf WHERE user_id = ? ORDER BY id"""),
            "liked_poems": rows("""SELECT l.poem_id, CASE WHEN m.public THEN m.title END AS title, l.added  -- private now: its title too
                                   FROM poem_likes l JOIN poems m ON m.id = l.poem_id WHERE l.user_id = ? ORDER BY l.rowid"""),
            "lines_after_a_haiku": rows("SELECT poem_id, body, created FROM turns WHERE user_id = ? AND body <> '' ORDER BY id"),
            "collections_you_share": rows("""SELECT c.id, c.name, u.username AS owner, m.joined, m.added FROM members m JOIN collections c ON c.id = m.collection_id
                                             JOIN users u ON u.id = c.user_id WHERE m.user_id = ? ORDER BY m.rowid"""),
            "collections_you_said_no_to_or_left": rows("SELECT collection_id, said FROM refusals WHERE user_id = ? ORDER BY said"),
            "works_you_saved_there": rows("SELECT collection_id, art_id, words, created FROM collection_items WHERE by_user = ? ORDER BY id"),
            "people_you_blocked": rows("""SELECT u.username, b.added FROM blocks b JOIN users u ON u.id = b.blocked
                                          WHERE b.blocker = ? ORDER BY b.rowid"""),
            "your_reports": rows("SELECT kind, thing, reason, created FROM reports WHERE user_id = ? ORDER BY id"),
            "comments": rows("SELECT id, body, poem_id, art_id, spot, answers, edited, created FROM comments WHERE user_id = ? ORDER BY id"),
            "postcards_you_sent": rows("""SELECT u.username AS sent_to, m.art_id, m.body, m.spot, m.sent, m.created AS arrives FROM postcards m JOIN users u ON u.id = m.to_user WHERE m.user_id = ? ORDER BY m.id"""),
            "postcards_you_got": rows("""SELECT u.username AS sent_by, m.art_id, CASE m.hunt WHEN 1 THEN '' ELSE m.body END AS body, m.spot, m.created FROM postcards m JOIN users u ON u.id = m.user_id
                                         WHERE m.to_user = ? AND m.gone = 0 AND m.created <= CURRENT_TIMESTAMP ORDER BY m.id"""),
            "hearts_you_gave_to_songs_books_and_recordings": rows("SELECT thing_id, added FROM thing_hearts WHERE user_id = ? ORDER BY added"),
            "notes": rows("SELECT art_id, body, changed FROM notes WHERE user_id = ? ORDER BY changed, art_id"),
            "preferred": rows("SELECT one, other, art_id FROM preferred WHERE user_id = ? ORDER BY one, other"),
            "games": rows("SELECT day, guesses, score FROM games WHERE user_id = ? ORDER BY day"),
            "people_you_challenged": rows("SELECT u.username, c.day, c.created FROM challenges c JOIN users u ON u.id = c.to_user WHERE c.user_id = ? ORDER BY c.created"),
            "people_who_challenged_you": rows("SELECT u.username, c.day, c.created, c.shown FROM challenges c JOIN users u ON u.id = c.user_id WHERE c.to_user = ? ORDER BY c.created"),
            "hearts_you_gave_to_collections": rows("SELECT collection_id, added FROM collection_hearts WHERE user_id = ? ORDER BY added"),
            "poems_you_read_aloud": rows("SELECT r.poem_id, r.turn_id, s.title AS recording, r.created FROM readings r JOIN shelf s ON s.id = r.thing_id WHERE r.user_id = ? ORDER BY r.id"),
            "guest_books_you_signed": rows("SELECT collection_id, body, created FROM guests WHERE user_id = ? ORDER BY id"),
            "lines_you_love": rows("SELECT l.poem_id, l.line, l.added FROM line_hearts l JOIN poems m ON m.id = l.poem_id WHERE l.user_id = ? AND m.public = 1 ORDER BY l.added"),
            "hearts_you_gave_to_comments": rows("SELECT comment_id, added FROM comment_hearts WHERE user_id = ? ORDER BY added"),
            "people_you_follow": rows("""SELECT u.username, f.added FROM follows f JOIN users u ON u.id = f.followed
                                         WHERE f.follower = ? ORDER BY f.rowid"""),
            "booklets": [{**b, "poems": [r["poem_id"] for r in rows("SELECT poem_id FROM booklet_poems WHERE booklet_id = ? ORDER BY position", b["id"])]}
                         for b in rows("SELECT id, title, created FROM booklets WHERE user_id = ? ORDER BY id")],
            "stamps": rows("SELECT name, shown, created FROM stamps WHERE user_id = ? ORDER BY created"),
            "opened_each_year": rows("SELECT year, art_id, count FROM opened WHERE user_id = ? ORDER BY year, count DESC"),
            "opened": rows("SELECT art_id, count, seen FROM views WHERE user_id = ? ORDER BY seen DESC"),
            "not_interested": rows("SELECT art_id, added FROM hidden WHERE user_id = ? ORDER BY added DESC"),
            "security_events": activity(uid, limit=1000),  # the audit log keeps your IPs too: that's your data
        }


def here(created, zone):
    """A moment of the database (London's winter clock) on the clock of someone's zone, as it was that day: an hour more in summer."""
    return datetime.fromisoformat(created).replace(tzinfo=timezone.utc).astimezone(zone)


def memories(uid, today=None, zone=timezone.utc):
    """What you made here on this day, 1, 3 or 6 months ago and each year before: 3 at most, the oldest first. Only for you.
    zone = yours: just after midnight, it's already another day for you."""
    today = today or datetime.now(zone).date()
    ago = {}  # day -> how many months
    for months in (1, 3, 6, *range(12, 12 * 30, 12)):
        year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
        with suppress(ValueError):  # no 31 June
            ago[date(year, month + 1, today.day).isoformat()] = months
        if (today.month, today.day) == (2, 28) and months >= 12 and today.year % 4:  # 29 February comes back each year
            with suppress(ValueError):
                ago[date(year, 2, 29).isoformat()] = months
    with closing(connect()) as con:
        found = con.execute(f"""
            SELECT 'poem' AS what, id AS poem_id, art_id, title AS words, created, kind FROM poems WHERE user_id = :me
            UNION ALL SELECT kind, NULL, art_id, title, created, NULL FROM shelf WHERE user_id = :me
            UNION ALL SELECT 'comment', m.poem_id, m.art_id, m.body, m.created, NULL FROM comments m LEFT JOIN poems p ON p.id = m.poem_id
                      WHERE m.user_id = :me AND (p.id IS NULL OR p.public = 1 OR p.user_id = :me)
            ORDER BY created""", {"me": uid}).fetchall()
    day_of = lambda r: here(r["created"], zone).date().isoformat()
    return [{**dict(r), "words": r["words"][:140], "months": ago[day_of(r)]} for r in found if day_of(r) in ago][:3]


def year_of(uid, year, zone=timezone.utc):
    """What you did here in a year, for you alone: how many of each thing, the works that counted, and your busiest month.
    zone: see memories()."""
    begins = lambda y: datetime(y, 1, 1, tzinfo=zone).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")  # your midnight, on the clock of the server
    during = {"me": uid, "from": begins(year), "to": begins(year + 1), "year": year}
    with closing(connect()) as con:
        def made(table, columns="1", more=""):
            return con.execute(f"SELECT {columns}, created FROM {table} WHERE user_id = :me AND created >= :from AND created < :to {more}", during).fetchall()
        poems, comments = made("poems", "id, title, body, kind, art_id"), made("comments", "art_id, body")
        things, turns = made("shelf", "kind"), made("turns", "body", "AND body <> ''")
        saved = con.execute("""SELECT i.art_id, i.created FROM collection_items i JOIN collections c ON c.id = i.collection_id
                               WHERE coalesce(i.by_user, c.user_id) = :me AND i.created >= :from AND i.created < :to""", during).fetchall()
        opened = con.execute("SELECT art_id, count FROM opened WHERE user_id = :me AND year = :year ORDER BY count DESC, art_id", during).fetchall()
        hearts = con.execute("""SELECT count(*) FROM poem_likes l JOIN poems p ON p.id = l.poem_id
                                WHERE p.user_id = :me AND l.user_id <> :me AND l.added >= :from AND l.added < :to""", during).fetchone()[0]
        loved = con.execute("""SELECT p.id, p.title, p.kind, count(*) AS hearts FROM poem_likes l JOIN poems p ON p.id = l.poem_id
                               WHERE p.user_id = :me AND l.user_id <> :me AND l.added >= :from AND l.added < :to GROUP BY p.id ORDER BY hearts DESC, p.id LIMIT 1""", during).fetchone()
        joined = con.execute("SELECT created FROM users WHERE id = :me", during).fetchone()[0]
    months = Counter(here(r["created"], zone).month for r in (*poems, *comments, *things, *turns, *saved))
    kinds = Counter(r["kind"] for r in things)
    walk = {}  # one work a month: with your poem, else your comment, else one you saved
    for rows, words in ((poems, lambda r: r["body"].strip().split("\n")[0]), (comments, lambda r: r["body"]), (saved, lambda r: "")):
        for r in rows:
            if r["art_id"]:
                walk.setdefault(here(r["created"], zone).month, {"art_id": r["art_id"], "text": words(r)[:200]})
    return {"year": year, "walk": [{"month": month, **walk[month]} for month in sorted(walk)], "since": here(joined, zone).year, "poems": len(poems), "words": sum(len(p["body"].split()) for p in (*poems, *turns)), "comments": len(comments),
            "songs": kinds["song"], "books": kinds["book"], "recordings": kinds["recording"], "turns": len(turns), "hearts": hearts,
            "loved": dict(loved) if loved else None, "saved": len({r["art_id"] for r in saved}), "opened": len(opened),
            "month": min(months, key=lambda m: (-months[m], m)) if months else None,
            "top": [r["art_id"] for r in opened[:6]], "works": list({r["art_id"] for r in (*saved, *opened)})}


def names(viewer=None):
    """[(user id, username, display name)] of everyone: what a search for people looks through."""
    with closing(connect()) as con:
        apart = apart_from(con, viewer)
        return [tuple(r) for r in con.execute("""SELECT u.id, u.username, p.display_name FROM users u
                                                 JOIN profiles p ON p.user_id = u.id ORDER BY u.id""") if r["id"] not in apart]


def person(uid):
    """Someone found by name: only what is public, whoever asks. Their last pictures and poems.
    None: the account was deleted since the search began."""
    with closing(connect()) as con:
        row = con.execute("""SELECT u.username, p.display_name, p.avatar FROM users u
                                  JOIN profiles p ON p.user_id = u.id WHERE u.id = ?""", (uid,)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["pics"] = [dict(r) for r in con.execute("""SELECT p.filename, p.title, c.id AS collection, c.name FROM pics p
                                                       JOIN collections c ON c.id = p.collection_id
                                                       WHERE c.user_id = ? AND c.public = 1 ORDER BY p.id DESC LIMIT 6""", (uid,))]
        out["poems"] = [dict(r) for r in con.execute("""SELECT id, title, kind, substr(body, 1, 100) AS start FROM poems WHERE user_id = ? AND public = 1
                                                        ORDER BY id DESC LIMIT 4""", (uid,))]
    return out


def apart_from(con, uid):
    """The ids of who you blocked, and of who blocked you: to put into a query. Never told which of the two."""
    return [r[0] for r in con.execute("SELECT blocked FROM blocks WHERE blocker = ? UNION SELECT blocker FROM blocks WHERE blocked = ?", (uid, uid))]


def keep_apart(con, uid, other):
    if other in apart_from(con, uid):
        raise Bad(403, "You can’t do that with this person")


def block(uid, username, on):
    """Neither follows, answers or likes the other any more, nor sees what they say. What is public stays public:
    logged out, everyone sees it."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "You can't block yourself")
        if not on:
            con.execute("DELETE FROM blocks WHERE blocker = ? AND blocked = ?", (uid, row["id"]))
            return
        if con.execute("SELECT count(*) FROM blocks WHERE blocker = ?", (uid,)).fetchone()[0] >= MAX_FOLLOWS:
            raise Bad(403, f"You blocked {MAX_FOLLOWS:,} people, the most there can be")
        con.execute("INSERT OR IGNORE INTO blocks (blocker, blocked) VALUES (?, ?)", (uid, row["id"]))
        con.execute("DELETE FROM follows WHERE (follower = ? AND followed = ?) OR (followed = ? AND follower = ?)", (uid, row["id"]) * 2)
        for one, other in ((uid, row["id"]), (row["id"], uid)):  # out of each other's collections too
            con.execute("DELETE FROM members WHERE user_id = ? AND collection_id IN (SELECT id FROM collections WHERE user_id = ?)", (one, other))
            # and nothing of one stays tied to the other's: neither could take it off any more
            con.execute("UPDATE collection_items SET words = '' WHERE by_user = ? AND collection_id IN (SELECT id FROM collections WHERE user_id = ?)", (one, other))
            con.execute("DELETE FROM guests WHERE user_id = ? AND collection_id IN (SELECT id FROM collections WHERE user_id = ?)", (one, other))
            con.execute("DELETE FROM readings WHERE user_id = ? AND poem_id IN (SELECT id FROM poems WHERE user_id = ?)", (one, other))
            con.execute("UPDATE poems SET for_user = NULL WHERE user_id = ? AND for_user = ?", (one, other))
            con.execute("UPDATE poems SET answers = NULL WHERE user_id = ? AND answers IN (SELECT id FROM poems WHERE user_id = ?)", (one, other))


taken_off = {}  # (table, who, what): (when it was given, when it was taken off). Forgotten at a restart: no harm


def give(con, table, names, uid, thing, on):
    """A heart or a follow, given or taken off. Put back within a day, it keeps its first date: it isn't news again."""
    who, what = names
    if on:
        day_ago = time.time() - 86400
        given = taken_off.pop((table, uid, thing), ("", 0))
        con.execute(f"INSERT OR IGNORE INTO {table} ({who}, {what}, added) VALUES (?, ?, coalesce(?, CURRENT_TIMESTAMP))",
                    (uid, thing, given[0] if given[1] > day_ago else None))
    elif row := con.execute(f"DELETE FROM {table} WHERE {who} = ? AND {what} = ? RETURNING added", (uid, thing)).fetchone():
        for key in [k for k, (_, off) in list(taken_off.items()) if off < time.time() - 86400]:
            taken_off.pop(key, None)
        taken_off[table, uid, thing] = row[0], time.time()


def follow(uid, username, on):
    """Follow someone, or not any more. Returns how many follow them now."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # like create_collection
        row = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "You can't follow yourself")
        if not on:
            give(con, "follows", ("follower", "followed"), uid, row["id"], False)
        else:
            keep_apart(con, uid, row["id"])
            if con.execute("SELECT count(*) FROM follows WHERE follower = ?", (uid,)).fetchone()[0] >= MAX_FOLLOWS:
                raise Bad(403, f"You follow {MAX_FOLLOWS:,} people, the most there can be: unfollow someone first")
            give(con, "follows", ("follower", "followed"), uid, row["id"], True)
        return con.execute("SELECT count(*) FROM follows WHERE followed = ?", (row["id"],)).fetchone()[0]


def people_for(uid, limit=5):
    """People you may like, who show something and whom you don't follow yet: [{username, display_name, avatar, why, what}].
    why = "poem" (you liked one of theirs), "artist" (a favorite you share), "work" (saved by both; theirs in a public collection), or
    None: they made something lately. Only from what everyone can see of them, or the answer would tell a secret."""
    with closing(connect()) as con:
        return [dict(r) for r in con.execute("""
            WITH mine AS (SELECT i.art_id FROM collection_items i JOIN collections c ON c.id = i.collection_id WHERE c.user_id = :me),
            shared AS (
              SELECT m.user_id AS id, 'poem' AS why, m.title AS what, 3 AS points FROM poem_likes l JOIN poems m ON m.id = l.poem_id
              WHERE l.user_id = :me AND m.public = 1
              UNION ALL
              SELECT a.user_id, 'artist', a.name, 2 FROM favorite_artists a
              WHERE a.name IN (SELECT name FROM favorite_artists WHERE user_id = :me)
              UNION ALL
              SELECT DISTINCT c.user_id, 'work', i.art_id, 1 FROM collection_items i JOIN collections c ON c.id = i.collection_id
              WHERE c.public = 1 AND i.art_id IN (SELECT art_id FROM mine)),
            made AS (
              SELECT user_id AS id, max(created) AS last FROM (
                SELECT user_id, created FROM poems WHERE public = 1
                UNION ALL SELECT user_id, created FROM shelf WHERE public = 1
                UNION ALL SELECT c.user_id, p.created FROM pics p JOIN collections c ON c.id = p.collection_id WHERE c.public = 1
                UNION ALL SELECT c.user_id, i.created FROM collection_items i JOIN collections c ON c.id = i.collection_id WHERE c.public = 1)
              GROUP BY user_id)
            SELECT u.username, p.display_name, p.avatar, s.why, s.what
            FROM made JOIN users u ON u.id = made.id JOIN profiles p ON p.user_id = u.id
            LEFT JOIN (SELECT id, why, what, sum(points) AS points, max(points) FROM shared GROUP BY id) s ON s.id = u.id
            WHERE u.id <> :me AND u.id NOT IN (SELECT followed FROM follows WHERE follower = :me)
              AND u.id NOT IN (SELECT blocked FROM blocks WHERE blocker = :me UNION SELECT blocker FROM blocks WHERE blocked = :me)
            ORDER BY coalesce(s.points, 0) DESC, made.last DESC, u.id LIMIT :limit""", {"me": uid, "limit": limit})]


def update_profile(uid, display_name, bio):
    display_name = text(display_name, "Display name", 1, 50)
    bio = text(bio or "", "Bio", 0, 500)
    with closing(connect()) as con, con:
        con.execute("UPDATE profiles SET display_name = ?, bio = ? WHERE user_id = ?", (display_name, bio, uid))


def artists_of(con, uid):
    return [r["name"] for r in con.execute("SELECT name FROM favorite_artists WHERE user_id = ? ORDER BY rowid", (uid,))]


def favorite_artists(uid):
    with closing(connect()) as con:
        return artists_of(con, uid)


def add_artist(uid, name):
    name = text(name, "Artist", 1, 100)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # like create_collection
        if con.execute("SELECT count(*) FROM favorite_artists WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_ARTISTS:
            raise Bad(403, f"You have {MAX_ARTISTS} favorite artists, the most there can be: remove one first")
        try:
            con.execute("INSERT INTO favorite_artists (user_id, name) VALUES (?, ?)", (uid, name))
        except sqlite3.IntegrityError:
            raise Bad(409, "Already in your favorite artists")
    return name


def remove_artist(uid, name):
    with closing(connect()) as con, con:
        con.execute("DELETE FROM favorite_artists WHERE user_id = ? AND name = ?", (uid, text(name, "Artist", 1, 100)))


def reorder_artists(uid, names):
    """Every favorite exactly once, in the new order. The rows are written again: rowid is their order."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # nothing added or removed in between
        added = dict(con.execute("SELECT name, added FROM favorite_artists WHERE user_id = ?", (uid,)).fetchall())
        if not isinstance(names, list) or sorted(map(str, names)) != sorted(added):
            raise Bad(409, "Your favorite artists changed: reload the page and try again")
        con.execute("DELETE FROM favorite_artists WHERE user_id = ?", (uid,))
        con.executemany("INSERT INTO favorite_artists (user_id, name, added) VALUES (?, ?, ?)",
                        [(uid, name, added[name]) for name in names])


def plain(text):
    """Small letters without accents, like the search index."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def poem_fields(title, body, public, art_id, kind):
    if kind not in POEM_KINDS:
        raise Bad(400, "No such type of poem")
    return text(title, "Title", 1, 100), (text(body, "Story", 1, MAX_STORY) if kind == "story" else text(body, "Poem", 1, 5000)), int(bool(public)), art_id, kind


def poem(poem_id, viewer):
    """One poem and who wrote it. A private one is only for its writer."""
    with closing(connect()) as con:
        row = con.execute(f"""SELECT m.id, m.title, m.body, m.public, m.art_id, m.kind, m.word, m.user_id = ? AS mine, u.username, p.display_name, {LOCKED}, {LIKES}
                             FROM poems m JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = u.id
                             WHERE m.id = ? AND (m.public = 1 OR m.user_id = ?)""", (viewer or 0, viewer, poem_id, viewer or 0)).fetchone()
        if not row:
            raise Bad(404, "No such poem")
        out = dict(row)
        for name, side in (("newer", "> ? ORDER BY id"), ("older", "< ? ORDER BY id DESC")):  # the same writer's, that this viewer may see
            near = con.execute(f"""SELECT id, title FROM poems WHERE user_id = (SELECT user_id FROM poems WHERE id = ?)
                                   AND (public = 1 OR ?) AND id {side} LIMIT 1""", (poem_id, out["mine"], poem_id)).fetchone()
            out[name] = near and dict(near)
        out["turns"], out["next_lines"] = turns_of(con, out, viewer) if out["kind"] == "haiku" and out["public"] else ([], None)
        apart = ",".join(map(str, apart_from(con, viewer)))
        seen = lambda sql: con.execute(sql, {"id": poem_id, "me": viewer or 0})
        before = seen(f"""SELECT o.id, o.title, p.display_name FROM poems m JOIN poems o ON o.id = m.answers JOIN profiles p ON p.user_id = o.user_id
                          WHERE m.id = :id AND (o.public = 1 OR o.user_id = :me) AND o.user_id NOT IN ({apart})""").fetchone()
        out["answers"] = before and dict(before)
        out["answered_by"] = [dict(r) for r in seen(f"""SELECT m.id, m.title, m.kind, p.display_name FROM poems m JOIN profiles p ON p.user_id = m.user_id
                                                        WHERE m.answers = :id AND m.public = 1 AND m.user_id NOT IN ({apart}) ORDER BY m.id DESC LIMIT 200""")]
        out["readings"] = [] if not out["public"] else [dict(r) for r in seen(f"""
            SELECT r.id, r.turn_id, u.username, p.display_name, s.title, s.file, s.seconds FROM readings r JOIN shelf s ON s.id = r.thing_id AND s.public = 1
            JOIN users u ON u.id = r.user_id JOIN profiles p ON p.user_id = u.id WHERE r.poem_id = :id AND r.user_id NOT IN ({apart}) ORDER BY r.id LIMIT 50""")]
        out["turned_away"] = turned_away(con, "reading", poem_id, viewer)
        whose = seen(f"""SELECT u.username, p.display_name FROM poems m JOIN users u ON u.id = m.for_user JOIN profiles p ON p.user_id = u.id
                         WHERE m.id = :id AND u.id NOT IN ({apart})""").fetchone()
        out["for"] = whose and dict(whose)
        lines = lines_of(out["body"]) if out["kind"] != "story" else []
        hearts = [r for r in seen("SELECT user_id, line FROM line_hearts WHERE poem_id = :id") if r["line"] in lines]
        best = Counter(r["line"] for r in hearts).most_common()
        out["loved_line"] = min(({"line": line, "count": n} for line, n in best), key=lambda b: (-b["count"], lines.index(b["line"])), default=None)
        out["my_line"] = next((r["line"] for r in hearts if r["user_id"] == viewer), None)
    return out


def lines_of(body):
    return [line.strip() for line in body.split("\n") if line.strip()]


def love_line(uid, poem_id, line):
    """The line you love in someone's poem, instead of the one before. None: not any more."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_id, body, kind FROM poems WHERE id = ? AND (public = 1 OR user_id = ?)", (poem_id, uid)).fetchone()
        if not row:
            raise Bad(404, "No such poem")
        if row["user_id"] == uid:
            raise Bad(400, "You can’t like your own")
        if line is None:
            con.execute("DELETE FROM line_hearts WHERE poem_id = ? AND user_id = ?", (poem_id, uid))
            return
        keep_apart(con, uid, row["user_id"])
        if row["kind"] == "story" or not isinstance(line, str) or line.strip() not in lines_of(row["body"]):
            raise Bad(409, "That line isn’t in the poem any more")
        con.execute("INSERT INTO line_hearts (poem_id, user_id, line) VALUES (?, ?, ?) ON CONFLICT DO UPDATE SET line = excluded.line", (poem_id, uid, line.strip()))


lent_lately = {}  # user id -> when they lent their voice


def lend_voice(uid, poem_id, thing_id, turn_id=None):
    """One of your public recordings reads this poem, or the lines you added to it. Another one takes its place."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_id FROM poems WHERE id = ? AND public = 1", (poem_id,)).fetchone()
        if not row:
            raise Bad(404, "No such poem")
        keep_apart(con, uid, row["user_id"])
        if turn_id is not None and not con.execute("SELECT 1 FROM turns WHERE id = ? AND poem_id = ? AND user_id = ? AND body <> ''", (turn_id, poem_id, uid)).fetchone():
            raise Bad(404, "These lines are gone")
        if not con.execute("SELECT 1 FROM shelf WHERE id = ? AND user_id = ? AND kind = 'recording' AND public = 1", (thing_id, uid)).fetchone():
            raise Bad(404, "Choose one of your public recordings")
        if turned_away(con, "reading", poem_id, uid):
            raise Bad(403, "Your reading was taken off this poem")
        not_too_fast(lent_lately, uid, 20, 86400, "Twenty a day: try again tomorrow")
        con.execute("""INSERT INTO readings (poem_id, turn_id, user_id, thing_id, created) VALUES (?, ?, ?, ?, coalesce(?, CURRENT_TIMESTAMP))
                       ON CONFLICT (poem_id, user_id, coalesce(turn_id, 0)) DO UPDATE SET thing_id = excluded.thing_id""",
                    (poem_id, turn_id, uid, thing_id, first_date("readings", uid, (poem_id, turn_id))))


def stop_reading(uid, reading_id):
    """Yours, or one of your own poem."""
    with closing(connect()) as con, con:
        row = con.execute("DELETE FROM readings WHERE id = :id AND (user_id = :me OR poem_id IN (SELECT id FROM poems WHERE user_id = :me)) RETURNING *", {"id": reading_id, "me": uid}).fetchone()
        if not row:
            raise Bad(404, "No such reading")
        if row["user_id"] == uid:
            taken_off["readings", uid, (row["poem_id"], row["turn_id"])] = row["created"], time.time()
        else:
            con.execute("INSERT OR IGNORE INTO turned_away VALUES ('reading', ?, ?)", (row["poem_id"], row["user_id"]))


def with_reads(con, things, viewer):
    """Each song, book or recording with the public poem it reads: {id, title}, or None."""
    found = {r["thing_id"]: {"id": r["id"], "title": r["title"]} for r in con.execute(f"""
        SELECT r.thing_id, m.id, m.title FROM readings r JOIN poems m ON m.id = r.poem_id WHERE m.public = 1 AND r.thing_id IN (SELECT value FROM json_each(?))
        AND m.user_id NOT IN ({",".join(map(str, apart_from(con, viewer)))}) ORDER BY r.id""", (json.dumps([t["id"] for t in things]),))}  # the newest
    return [{**t, "reads": found.get(t["id"])} for t in things]


def your_poem(con, uid, poem_id):
    row = con.execute("SELECT * FROM poems WHERE id = ? AND user_id = ?", (poem_id, uid)).fetchone()
    if not row:
        raise Bad(404, "No such poem")
    return row


def answer_poem(uid, poem_id, other):
    """Your poem answers someone's."""
    with closing(connect()) as con, con:
        your_poem(con, uid, poem_id)
        row = con.execute("SELECT user_id FROM poems WHERE id = ? AND public = 1", (other if type(other) is int and 0 < other < 2**31 else 0,)).fetchone()
        if not row:
            raise Bad(404, "No such poem")
        if row["user_id"] == uid:
            raise Bad(400, "Answer someone else’s poem")
        keep_apart(con, uid, row["user_id"])
        if con.execute("SELECT 1 FROM kept_off WHERE poem_id = ? AND user_id = ?", (poem_id, row["user_id"])).fetchone():
            raise Bad(403, "They took your poem off theirs")
        con.execute("UPDATE poems SET answers = ?, answered = CASE public WHEN 1 THEN CURRENT_TIMESTAMP END WHERE id = ?", (other, poem_id))


def untie(uid, poem_id, answer):
    """A poem that answers yours doesn't any more. It stays where it is, and can't answer you again."""
    with closing(connect()) as con, con:
        answer = answer if type(answer) is int and 0 < answer < 2**31 else 0
        if not con.execute("UPDATE poems SET answers = NULL WHERE id = ? AND answers = (SELECT id FROM poems WHERE id = ? AND user_id = ?)", (answer, poem_id, uid)).rowcount:
            raise Bad(404, "No such poem")
        con.execute("INSERT OR IGNORE INTO kept_off VALUES (?, ?)", (answer, uid))


named_lately = {}


def dedicate(uid, poem_id, username):
    """Your poem is for someone: they hear about it. Empty: for nobody. Who it's for can empty it too, and isn't named on it again."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not username:
            if con.execute("UPDATE poems SET for_user = NULL WHERE id = :id AND for_user = :me AND user_id <> :me", {"id": poem_id, "me": uid}).rowcount:
                con.execute("INSERT OR IGNORE INTO kept_off VALUES (?, ?)", (poem_id, uid))
                return
            your_poem(con, uid, poem_id)
            con.execute("UPDATE poems SET for_user = NULL WHERE id = ?", (poem_id,))
            return
        your_poem(con, uid, poem_id)
        row = con.execute("SELECT id FROM users WHERE username = ?", (str(username).strip().removeprefix("@"),)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "Choose someone else")
        keep_apart(con, uid, row["id"])
        if con.execute("SELECT 1 FROM kept_off WHERE poem_id = ? AND user_id = ?", (poem_id, row["id"])).fetchone():
            raise Bad(403, "They took their name off this poem")
        not_too_fast(named_lately, uid, 10, 86400, "Ten a day: try again tomorrow")
        con.execute("UPDATE poems SET for_user = ?, for_since = CASE public WHEN 1 THEN CURRENT_TIMESTAMP END WHERE id = ?", (row["id"], poem_id))


def turns_of(con, poem, viewer):
    """How people went on from a haiku, and how many lines come next: 2 or 3, or None when it's full or the last lines are yours."""
    rows = [dict(r) for r in con.execute("""SELECT t.id, t.body, t.user_id, u.username, p.display_name FROM turns t JOIN users u ON u.id = t.user_id
                                            JOIN profiles p ON p.user_id = t.user_id WHERE t.poem_id = :poem AND (t.user_id = :viewer
                                            OR t.user_id NOT IN (SELECT blocked FROM blocks WHERE blocker = (SELECT user_id FROM poems WHERE id = :poem)))
                                            ORDER BY t.id""", {"poem": poem["id"], "viewer": viewer})]
    lines = 3 if rows and rows[-1]["body"].count("\n") == 1 else 2
    if len(rows) >= MAX_TURNS or (rows[-1]["user_id"] == viewer if rows else poem["mine"]):
        lines = None
    apart = apart_from(con, viewer)
    return [{**t, **({} if t["body"] else {"username": "", "display_name": ""}), "deletable": bool(viewer and t["body"]) and (poem["mine"] or by == viewer)} for t in rows if (by := t.pop("user_id")) not in apart], lines


def add_turn(uid, poem_id, body, after=None):
    """after = the last lines the page showed: their id, 0 for only the haiku."""
    lines = [line.strip() for line in text(body, "Lines", 1, 300).split("\n") if line.strip()]
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # two people at once: the second sees the first one's lines
        row = con.execute("SELECT id, user_id, kind, user_id = ? AS mine FROM poems WHERE id = ? AND public = 1", (uid, poem_id)).fetchone()
        if not row or row["kind"] != "haiku":
            raise Bad(404, "No such poem")
        keep_apart(con, uid, row["user_id"])
        before, wanted = turns_of(con, row, uid)
        if after is not None and after != (before[-1]["id"] if before else 0):
            raise Bad(409, "Someone was faster: read their lines, then go on from there")
        if not wanted:
            raise Bad(409, "It’s someone else’s turn, or the poem is finished")
        if len(lines) != wanted:
            raise Bad(400, f"Lines: {wanted} this time")
        not_too_fast(said_lately, uid, 30, 600, "That’s a lot of lines: wait a few minutes")
        return con.execute("INSERT INTO turns (poem_id, user_id, body) VALUES (?, ?, ?)", (poem_id, uid, "\n".join(lines))).lastrowid


def delete_turn(uid, turn_id):
    """Yours, or one after your own poem."""
    with closing(connect()) as con, con:
        if not con.execute("SELECT 1 FROM turns WHERE id = ? AND body <> '' AND (user_id = ? OR poem_id IN (SELECT id FROM poems WHERE user_id = ?))", (turn_id, uid, uid)).fetchone():
            raise Bad(404, "These lines are gone")
        remove_turn(con, turn_id)


def remove_turn(con, turn_id):
    """The words go. In the middle their place stays, empty: 2 lines still follow 3."""
    con.execute("UPDATE turns SET body = '' WHERE id = ?", (turn_id,))
    con.execute("DELETE FROM readings WHERE turn_id = ?", (turn_id,))
    con.execute("DELETE FROM reports WHERE kind = 'turn' AND thing = ?", (turn_id,))
    con.execute("""DELETE FROM turns WHERE poem_id = (SELECT poem_id FROM turns WHERE id = :id)
                   AND id > (SELECT coalesce(max(id), 0) FROM turns WHERE body <> '' AND poem_id = (SELECT poem_id FROM turns WHERE id = :id))""", {"id": turn_id})


def poems_about(art_ids, each=1, kind="", viewer=None, first=(), before=0):
    """{art id: {"poems": its newest public poems, "count": how many it has}}, for the works that have one.
    kind = only that type, first = ids of poems to put before the newest (they match a search),
    before = only the poems older than this one, counted from there."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        rows = con.execute(f"""SELECT * FROM (
                                 SELECT m.id, m.title, substr(m.body, 1, {POEM_START}) AS body, length(m.body) > {POEM_START} AS cut, m.kind, m.art_id, u.username, p.display_name, {LIKES},
                                        count(*) OVER (PARTITION BY m.art_id) AS n,
                                        row_number() OVER (PARTITION BY m.art_id ORDER BY m.id IN ({','.join('?' * len(first))}) DESC, m.id DESC) AS place
                                 FROM poems m JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = u.id
                                 WHERE m.public = 1 AND m.art_id IN ({','.join('?' * len(art_ids))})
                                       AND (? = '' OR m.kind = ?) AND (? = 0 OR m.id < ?) AND m.user_id NOT IN ({apart}))
                               WHERE place <= ? ORDER BY place""", (viewer, *first, *art_ids, kind, kind, before, before, each)).fetchall()
    out = {}
    for row in map(dict, rows):
        del row["place"]
        out.setdefault(row.pop("art_id"), {"poems": [], "count": row["n"]})["poems"].append(row)
        del row["n"]
    return out


def works_with_poems(kind="", limit=500):
    """Art ids with a public poem, the last written about first."""
    with closing(connect()) as con:
        return [r[0] for r in con.execute("""SELECT art_id FROM poems WHERE public = 1 AND art_id IS NOT NULL
                                             AND (? = '' OR kind = ?)
                                             GROUP BY art_id ORDER BY max(id) DESC LIMIT ?""", (kind, kind, limit))]


def poem_starts(ids):
    """{poem id: how it begins, one letter more than what is shown: it says if there is a rest}"""
    with closing(connect()) as con:
        return dict(tuple(r) for r in con.execute(f"SELECT id, substr(body, 1, ?) FROM poems WHERE id IN ({','.join('?' * len(ids))})", (POEM_START + 1, *ids)))


def made_by_people(limit=1000, texts=True, follower=None):
    """What people made and show to everyone, for the feed: poems, pictures, songs, books, recordings, collections with a saved work
    (one of pictures only shows through its pictures).
    Everyone's newest first, then everyone's second newest: 30 pictures by one person don't hide the others.
    what = poem, pic, collection, song, book or recording. about = the work a song, book or recording goes with. A work with poems is there once, by its newest
    (not with a follower: they want each friend's).
    texts = with the words of the poems (reading 1,000 long stories takes 0.3 s; without, an index is enough).
    follower = only what the people this user follows made, simply the newest first."""
    whose = "AND user_id IN (SELECT followed FROM follows WHERE follower = :follower)" if follower else ""
    newest = "" if follower else "AND (art_id IS NULL OR id IN (SELECT max(id) FROM poems WHERE public = 1 GROUP BY art_id))"
    order = "" if follower else "row_number() OVER (PARTITION BY what, made.user_id ORDER BY made.created DESC, made.id DESC),"
    with closing(connect()) as con:
        return [dict(r) for r in con.execute(f"""
            WITH made AS (
              SELECT 'poem' AS what, id, user_id, title, {'body' if texts else "''"} AS text, kind, art_id, created, NULL AS file, NULL AS collection, '' AS maker, NULL AS about
              FROM poems WHERE public = 1 {whose} {newest}
              UNION ALL
              SELECT 'pic', p.id, c.user_id, coalesce(p.title, ''), c.name, '', NULL, p.created, p.filename, c.id, '', NULL
              FROM pics p JOIN collections c ON c.id = p.collection_id WHERE c.public = 1 {whose}
              UNION ALL
              SELECT 'collection', c.id, c.user_id, c.name, coalesce(c.description, ''), '', NULL, c.created, {COVER}, c.id, '', NULL
              FROM collections c WHERE c.public = 1 {whose} AND EXISTS (SELECT 1 FROM collection_items WHERE collection_id = c.id)
              UNION ALL
              SELECT kind, id, user_id, title, note, '', NULL, created, file, NULL, maker, art_id FROM shelf WHERE public = 1 {whose})
            SELECT what, made.id, title, text, kind, art_id, file, collection, maker, about, u.username, p.display_name
            FROM made JOIN users u ON u.id = made.user_id JOIN profiles p ON p.user_id = made.user_id
            ORDER BY {order} made.created DESC, what, made.id DESC LIMIT :limit""", {"limit": limit, "follower": follower})]


def poems_saying(words, art_ids, kind=""):
    """{poem id: art id} of the public poems about these works that have all these words (plain ones) in their title, their lines
    or their writer's name."""
    with closing(connect()) as con:
        con.create_function("plain", 1, plain, deterministic=True)
        return dict(tuple(r) for r in con.execute(f"""SELECT m.id, m.art_id FROM poems m JOIN profiles p ON p.user_id = m.user_id
                                                      WHERE m.public = 1 AND m.art_id IN ({','.join('?' * len(art_ids))}) AND (? = '' OR m.kind = ?)
                                                      {'AND (instr(m.plain, ?) OR instr(plain(p.display_name), ?))' * len(words)}""",
                                                  (*art_ids, kind, kind, *(word for word in words for _ in range(2)))))


def add_poem(uid, title, body, public=True, art_id=None, kind="free", word=None):
    """word: the day whose word it comes from ("2027-01-01"), one of the last 30."""
    fields = poem_fields(title, body, public, art_id, kind)
    if word is not None and word not in days_back(30):
        raise Bad(400, "This word is too old")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # like create_collection
        if con.execute("SELECT count(*) FROM poems WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_POEMS:
            raise Bad(403, f"You have {MAX_POEMS} poems and stories, the most there can be: delete one first")
        return con.execute("INSERT INTO poems (title, body, public, art_id, kind, plain, user_id, word) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (*fields, plain(f"{fields[0]} {fields[1]}"), uid, word)).lastrowid


def days_back(n):
    """Today and the n days before, the newest first (UTC, like the database)."""
    today = datetime.now(timezone.utc).date()
    return [str(today - timedelta(days=i)) for i in range(n + 1)]


def note(uid, art_id):
    with closing(connect()) as con:
        row = con.execute("SELECT body FROM notes WHERE user_id = ? AND art_id = ?", (uid, art_id)).fetchone()
    return row["body"] if row else ""


def notes(uid):
    """Yours, the last one you changed first."""
    with closing(connect()) as con:
        return [dict(r) for r in con.execute("SELECT art_id, body, changed FROM notes WHERE user_id = ? ORDER BY changed DESC, art_id DESC", (uid,))]


def write_note(uid, art_id, body, was=None, sent=None):
    """An empty one goes away. was = what you had on the screen when you began: if it's something else by now (another tab,
    another device), refused, with the text of now. sent = what this page sent already, maybe without an answer: that isn't
    someone else's text. Returns what is kept."""
    body = without_gaps(text(body, "Note", 0, 4000))
    sent = [without_gaps(text(s, "Note", 0, 4000)) for s in sent[-9:]] if isinstance(sent, list) else []
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        now = con.execute("SELECT body FROM notes WHERE user_id = ? AND art_id = ?", (uid, art_id)).fetchone()
        now = now["body"] if now else ""
        if was is not None and now not in (was, body, *sent):
            raise Bad(409, "This note changed somewhere else too: both texts are here", now=now)
        if not body:
            con.execute("DELETE FROM notes WHERE user_id = ? AND art_id = ?", (uid, art_id))
            return body
        if con.execute("SELECT count(*) FROM notes WHERE user_id = ? AND art_id <> ?", (uid, art_id)).fetchone()[0] >= 1000:
            raise Bad(403, "You have 1,000 notes: delete one first")
        con.execute("""INSERT INTO notes (user_id, art_id, body) VALUES (?, ?, ?)
                       ON CONFLICT DO UPDATE SET changed = CURRENT_TIMESTAMP, body = excluded.body WHERE body <> excluded.body""", (uid, art_id, body))
    return body


def preferred(uid, one, other):
    """Of two works: the one you prefer, and how many chose each, once you did. Never who."""
    with closing(connect()) as con:
        counts = dict(con.execute("SELECT art_id, count(*) FROM preferred WHERE one = ? AND other = ? GROUP BY art_id", (min(one, other), max(one, other))).fetchall())
        mine = con.execute("SELECT art_id FROM preferred WHERE one = ? AND other = ? AND user_id = ?", (min(one, other), max(one, other), uid or 0)).fetchone()
    return {"mine": mine and mine[0], "counts": [counts.get(one, 0), counts.get(other, 0)] if mine else None}


def prefer(uid, one, other, art_id):
    """art_id: one of the two, or None to take it back."""
    if art_id not in (one, other, None):
        raise Bad(400, "No such artwork")
    pair = (min(one, other), max(one, other), uid)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM preferred WHERE one = ? AND other = ? AND user_id = ?", pair)
        if art_id is None:
            return
        if con.execute("SELECT count(*) FROM preferred WHERE user_id = ?", (uid,)).fetchone()[0] >= 5000:
            raise Bad(400, "You chose 5,000 times already")
        con.execute("INSERT INTO preferred VALUES (?, ?, ?, ?)", (*pair, art_id))


def poems_of_word(day, viewer, before=0):
    """The public poems written from the word of a day, the newest first, 20 at a time. And how many each of the last 30 days gave."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        poems = [dict(r) for r in con.execute(f"""SELECT m.id, m.title, substr(m.body, 1, {POEM_START}) AS body, length(m.body) > {POEM_START} AS cut, m.kind, m.art_id, u.username, p.display_name
            FROM poems m JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = u.id
            WHERE m.word = ? AND m.public = 1 AND m.user_id NOT IN ({apart}) AND (? = 0 OR m.id < ?) ORDER BY m.id DESC LIMIT 21""", (day, before, before))]
        counts = dict(con.execute(f"SELECT word, count(*) FROM poems m WHERE word >= ? AND public = 1 AND user_id NOT IN ({apart}) GROUP BY word", (days_back(30)[-1],)).fetchall())
    return {"poems": poems[:20], "more": len(poems) > 20, "days": [{"day": d, "count": counts.get(d, 0)} for d in days_back(30)]}


def edit_poem(uid, poem_id, title, body, public, art_id, kind="free"):
    fields = poem_fields(title, body, public, art_id, kind)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # nobody goes on from it in between
        now = con.execute("SELECT body, kind FROM poems WHERE id = ? AND user_id = ?", (poem_id, uid)).fetchone()
        if now and (now["body"], now["kind"]) != (fields[1], fields[4]) and con.execute("SELECT 1 FROM turns WHERE poem_id = ? AND user_id <> ?", (poem_id, uid)).fetchone():
            raise Bad(409, "Others went on from this haiku: its lines and its type stay as they are")
        if not con.execute("UPDATE poems SET title = ?, body = ?, public = ?, art_id = ?, kind = ?, plain = ? WHERE id = ? AND user_id = ?",
                           (*fields, plain(f"{fields[0]} {fields[1]}"), poem_id, uid)).rowcount:
            raise Bad(404, "No such poem")
        if now and lines_of(now["body"]) != lines_of(fields[1]):  # nobody read these words
            con.execute("DELETE FROM readings WHERE poem_id = ? AND turn_id IS NULL", (poem_id,))
        if public:  # it was private: whoever it's for, or answers, hears about it now
            con.execute("""UPDATE poems SET for_since = CASE WHEN for_user IS NOT NULL THEN coalesce(for_since, CURRENT_TIMESTAMP) END,
                           answered = CASE WHEN answers IS NOT NULL THEN coalesce(answered, CURRENT_TIMESTAMP) END WHERE id = ?""", (poem_id,))


def booklet(booklet_id, viewer):
    """A booklet and its poems. Others get the public ones; without any, it isn't there for them."""
    with closing(connect()) as con:
        row = con.execute("""SELECT b.id, b.title, b.user_id, b.user_id = ? AS mine, u.username, p.display_name FROM booklets b
                             JOIN users u ON u.id = b.user_id JOIN profiles p ON p.user_id = u.id WHERE b.id = ?""", (viewer or 0, booklet_id)).fetchone()
        out = dict(row) if row else {"mine": 0, "user_id": 0}
        writer = out.pop("user_id")
        out["poems"] = [dict(r) for r in con.execute("""SELECT m.id, m.title, m.body, m.kind, m.public, m.art_id FROM booklet_poems i JOIN poems m ON m.id = i.poem_id
                                                        WHERE i.booklet_id = ? AND (m.public = 1 OR ?) ORDER BY i.position""", (booklet_id, out["mine"]))]
        if not row or not (out["poems"] or out["mine"]):
            raise Bad(404, "No such booklet")
        for p in out["poems"]:  # read by who wrote it
            read = con.execute("""SELECT s.title, s.file, s.seconds FROM readings r JOIN shelf s ON s.id = r.thing_id AND s.public = 1
                                  WHERE r.poem_id = ? AND r.turn_id IS NULL AND r.user_id = ?""", (p["id"], writer)).fetchone() if p["public"] else None
            p["reading"] = read and dict(read)
        return out


def save_booklet(uid, booklet_id, title, poems):
    """A new booklet (booklet_id None), or a change. poems: the numbers of your poems, in order."""
    title = text(title, "Title", 1, 100)
    if not isinstance(poems, list) or not all(type(p) is int and 0 < p < 2**31 for p in poems) or not 0 < len(set(poems)) <= MAX_IN_BOOKLET:
        raise Bad(400, f"Choose 1 to {MAX_IN_BOOKLET} poems")
    poems = list(dict.fromkeys(poems))
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT count(*) FROM poems WHERE user_id = ? AND id IN (SELECT value FROM json_each(?))", (uid, json.dumps(poems))).fetchone()[0] != len(poems):
            raise Bad(404, "No such poem")
        if booklet_id is None:
            if con.execute("SELECT count(*) FROM booklets WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_BOOKLETS:
                raise Bad(403, f"You have {MAX_BOOKLETS} booklets, the most there can be: delete one first")
            booklet_id = con.execute("INSERT INTO booklets (user_id, title) VALUES (?, ?)", (uid, title)).lastrowid
        elif not con.execute("UPDATE booklets SET title = ? WHERE id = ? AND user_id = ?", (title, booklet_id, uid)).rowcount:
            raise Bad(404, "No such booklet")
        con.executemany("INSERT INTO booklet_poems VALUES (?, ?, ?) ON CONFLICT DO UPDATE SET position = excluded.position", [(booklet_id, p, i) for i, p in enumerate(poems)])
        con.execute("DELETE FROM booklet_poems WHERE booklet_id = ? AND poem_id NOT IN (SELECT value FROM json_each(?))", (booklet_id, json.dumps(poems)))  # last: an empty booklet goes away
        return booklet_id


def delete_booklet(uid, booklet_id):
    with closing(connect()) as con, con:
        if not con.execute("DELETE FROM booklets WHERE id = ? AND user_id = ?", (booklet_id, uid)).rowcount:
            raise Bad(404, "No such booklet")


def pin_poem(uid, poem_id, on):
    """Put one of your poems first on your profile (the one pinned before isn't any more), or not."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM poems WHERE id = ? AND user_id = ?", (poem_id, uid)).fetchone():
            raise Bad(404, "No such poem")
        if on:
            con.execute("UPDATE poems SET pinned = id = ? WHERE user_id = ?", (poem_id, uid))
        else:
            con.execute("UPDATE poems SET pinned = 0 WHERE id = ?", (poem_id,))


def delete_poem(uid, poem_id):
    with closing(connect()) as con, con:
        if not con.execute("DELETE FROM poems WHERE id = ? AND user_id = ?", (poem_id, uid)).rowcount:
            raise Bad(404, "No such poem")


def like_poem(uid, poem_id, on):
    """Like it, or not any more. Returns how many like it now. Your own: no. A private one: it doesn't exist for you."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # it can't be deleted or made private in between
        row = con.execute("SELECT user_id FROM poems WHERE id = ? AND (public = 1 OR user_id = ?)", (poem_id, uid)).fetchone()
        if not row:
            raise Bad(404, "No such poem")
        if row["user_id"] == uid:
            raise Bad(400, "You can't like your own poem")
        if on:
            keep_apart(con, uid, row["user_id"])
        give(con, "poem_likes", ("user_id", "poem_id"), uid, poem_id, on)
        return con.execute("SELECT count(*) FROM poem_likes WHERE poem_id = ?", (poem_id,)).fetchone()[0]


def like_thing(uid, thing_id, on):
    """Like like_poem(), for a song, a book or a recording."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_id FROM shelf WHERE id = ? AND (public = 1 OR user_id = ?)", (thing_id, uid)).fetchone()
        if not row:
            raise Bad(404, "No such thing")
        if row["user_id"] == uid:
            raise Bad(400, "You can’t like your own")
        if on:
            keep_apart(con, uid, row["user_id"])
        give(con, "thing_hearts", ("user_id", "thing_id"), uid, thing_id, on)
        return con.execute("SELECT count(*) FROM thing_hearts WHERE thing_id = ?", (thing_id,)).fetchone()[0]


def like_collection(uid, cid, on):
    """Like like_poem(), for a collection."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_id, public FROM collections WHERE id = ?", (cid,)).fetchone()
        if not row or not (row["public"] or row["user_id"] == uid or shared_with(con, uid, cid) is not None):
            raise Bad(404, "Collection not found")
        if row["user_id"] == uid:
            raise Bad(400, "You can’t like your own")
        if on:
            keep_apart(con, uid, row["user_id"])
        give(con, "collection_hearts", ("user_id", "collection_id"), uid, cid, on)
        return con.execute("SELECT count(*) FROM collection_hearts WHERE collection_id = ?", (cid,)).fetchone()[0]


def hung_in(viewer, art_id):
    """The public collections a work hangs in, the most loved first, 6 at most: [{id, name, display_name, words}].
    Only the owner's words: under their name, a member's would look like theirs."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        return [dict(r) for r in con.execute(f"""
            SELECT c.id, c.name, p.display_name, CASE WHEN i.by_user IS NULL THEN i.words ELSE '' END AS words
            FROM collection_items i JOIN collections c ON c.id = i.collection_id JOIN profiles p ON p.user_id = c.user_id
            WHERE i.art_id = ? AND c.public = 1 AND c.user_id NOT IN ({apart})
            ORDER BY (SELECT count(*) FROM collection_hearts WHERE collection_id = c.id) DESC, i.words <> '' DESC, i.id DESC LIMIT 6""", (art_id,))]


# ---------- Postcards ----------

def send_postcard(uid, username, art_id, body, spot=None, hunt=False, day=None, zone=timezone.utc):
    """A work and a few words, for the two of them only. hunt = they find its detail first, day = "2027-02-14": it arrives that morning."""
    body, spot = text(body, "A few words", 1, 200), spot_text(spot)
    if hunt and not spot:
        raise Bad(400, "Choose a detail to find")
    arrives = now = datetime.now(timezone.utc)
    if day:
        try:
            arrives = datetime.strptime(str(day), "%Y-%m-%d").replace(hour=8, tzinfo=zone)
        except ValueError:
            raise Bad(400, "Choose a day")
        if not 0 < (arrives.date() - now.astimezone(zone).date()).days <= 366:
            raise Bad(400, "From tomorrow to a year from now")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id FROM users WHERE username = ?", (str(username or "").strip().removeprefix("@"),)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "Send it to someone else")
        keep_apart(con, uid, row["id"])
        every, theirs = con.execute("SELECT count(*), coalesce(sum(to_user = ?), 0) FROM postcards WHERE user_id = ? AND sent > datetime('now', '-1 day')", (row["id"], uid)).fetchone()
        if every >= 20 or theirs >= 3:
            raise Bad(429, "Three postcards a day to the same person, 20 in all: try again tomorrow")
        return con.execute("INSERT INTO postcards (user_id, to_user, art_id, body, spot, hunt, created, sent) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                           (uid, row["id"], art_id, body, spot, int(bool(hunt)), arrives.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))).lastrowid


POSTCARD = """SELECT m.id, m.art_id, CASE m.hunt WHEN 1 THEN '' ELSE m.body END AS body, m.hunt = 1 AS to_find, m.spot, m.created, u.username, p.display_name, p.avatar
              FROM postcards m JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = m.user_id"""


def postcard(uid, card_id):
    """One you got. For anyone else it doesn't exist, who wrote it too: it would tell them what became of it."""
    with closing(connect()) as con:
        row = con.execute(f"{POSTCARD} WHERE m.id = :id AND m.to_user = :me AND m.gone = 0 AND m.created <= CURRENT_TIMESTAMP AND m.user_id NOT IN ({','.join(map(str, apart_from(con, uid)))})",
                          {"me": uid, "id": card_id}).fetchone()
        if not row:
            raise Bad(404, "No such postcard")
        return {**dict(row), "spot": row["spot"] and [int(n) for n in row["spot"].split(",")]}


def postcards(con, uid, before=2**62):
    """The ones you got, 50 at a time, the newest first."""
    return [dict(r) for r in con.execute(f"""{POSTCARD} WHERE m.to_user = :me AND m.gone = 0 AND m.created <= CURRENT_TIMESTAMP
                                             AND (m.created, m.id) < (SELECT coalesce(max(created), '9999'), coalesce(max(id), 0) FROM postcards WHERE id = :before AND to_user = :me)
                                             AND m.user_id NOT IN ({','.join(map(str, apart_from(con, uid)))}) ORDER BY m.created DESC, m.id DESC LIMIT 50""", {"me": uid, "before": before})]


def more_postcards(uid, before):
    with closing(connect()) as con:
        return postcards(con, uid, before)


def found_postcard(uid, card_id):
    """You found its detail, or asked to see it: you can read it now."""
    with closing(connect()) as con, con:
        con.execute("UPDATE postcards SET hunt = 2 WHERE id = ? AND to_user = ? AND hunt = 1 AND created <= CURRENT_TIMESTAMP", (card_id, uid))


def sent_postcards(uid, before=0):
    """The ones you sent, 50 at a time, the last written first. What became of them isn't said: only if they're still on their way."""
    with closing(connect()) as con:
        return [{**dict(r), "spot": r["spot"] and [int(n) for n in r["spot"].split(",")]} for r in con.execute("""
            SELECT m.id, m.art_id, m.body, m.spot, m.sent, m.created, m.created > CURRENT_TIMESTAMP AS on_its_way, u.username, p.display_name
            FROM postcards m JOIN users u ON u.id = m.to_user JOIN profiles p ON p.user_id = u.id
            WHERE m.user_id = ? AND (? = 0 OR m.id < ?) ORDER BY m.id DESC LIMIT 50""", (uid, before, before))]


def take_back(uid, card_id):
    """A postcard that hasn't arrived yet."""
    with closing(connect()) as con, con:
        if not con.execute("SELECT 1 FROM postcards WHERE id = ? AND user_id = ?", (card_id, uid)).fetchone():
            raise Bad(404, "No such postcard")
        if not con.execute("DELETE FROM postcards WHERE id = ? AND created > CURRENT_TIMESTAMP", (card_id,)).rowcount:
            raise Bad(409, "Too late: it has arrived")


def throw_postcard(uid, card_id):
    """One you got."""
    with closing(connect()) as con, con:
        if not con.execute("UPDATE postcards SET gone = 1 WHERE id = ? AND to_user = ? AND gone = 0 AND created <= CURRENT_TIMESTAMP", (card_id, uid)).rowcount:
            raise Bad(404, "No such postcard")


def in_common(con, uid, other):
    """What you both love: {artists, works}. Yours, and what everyone can see of theirs."""
    if not uid or uid == other or other in apart_from(con, uid):
        return {"artists": [], "works": []}
    both = {"me": uid, "other": other}
    return {"artists": [r[0] for r in con.execute("""SELECT name FROM favorite_artists WHERE user_id = :other
                                                     AND name IN (SELECT name FROM favorite_artists WHERE user_id = :me) ORDER BY rowid LIMIT 12""", both)],
            "works": [r[0] for r in con.execute("""
                SELECT i.art_id FROM collection_items i JOIN collections c ON c.id = i.collection_id WHERE c.user_id = :other AND c.public = 1
                AND i.art_id IN (SELECT i.art_id FROM collection_items i JOIN collections c ON c.id = i.collection_id WHERE c.user_id = :me)
                GROUP BY i.art_id ORDER BY max(i.created) DESC LIMIT 12""", both)]}


# ---------- News ----------

def news(con, uid):
    """What happened to you in the last 30 days, the latest first, 21 at most of each kind: [{what, created, new, …}].
    what = comment (with who, their words and where) under your poem, after you in a talk, or with your @name in it (named); hearts (how many a poem has); followers
    (how many you have); invite (to fill someone's collection); turn (who went on from your
    haiku, or after you). Who gave a heart or follows you isn't told: nobody sees that."""
    apart = ",".join(map(str, apart_from(con, uid)))
    since = con.execute("SELECT datetime('now', '-30 days')").fetchone()[0]
    found = [dict(r) for personal in (1, 0) for r in con.execute(f"""SELECT * FROM (  -- what is said to you has its own 21: a long talk doesn't hide it
        SELECT 'comment' AS what, m.id AS comment, coalesce(m.answers, m.id) AS first, max(m.created, coalesce((SELECT added FROM mentions WHERE comment_id = m.id AND user_id = :viewer), '')) AS created, m.poem_id, m.art_id, substr(m.body, 1, 200) AS text, u.username, w.display_name, w.avatar,
               p.title, coalesce(p.user_id = :viewer, 0) AS yours, m.id IN (SELECT comment_id FROM mentions WHERE user_id = :viewer) AS named,
               coalesce(coalesce(m.replied, m.answers) IN (SELECT id FROM comments WHERE user_id = :viewer), 0) AS answered
        FROM comments m JOIN users u ON u.id = m.user_id JOIN profiles w ON w.user_id = m.user_id LEFT JOIN poems p ON p.id = m.poem_id
        WHERE m.id IN (SELECT id FROM comments WHERE poem_id IN (SELECT id FROM poems WHERE user_id = :viewer UNION SELECT poem_id FROM comments WHERE user_id = :viewer)
                       UNION SELECT id FROM comments WHERE art_id IN (SELECT art_id FROM comments WHERE user_id = :viewer)
                       UNION SELECT comment_id FROM mentions WHERE user_id = :viewer)  -- only these: not everyone's
          AND m.user_id <> :viewer AND m.user_id NOT IN ({apart}) AND {NOT_BLOCKED} AND m.created > datetime('now', '-30 days')
          AND (p.user_id = :viewer
               OR (p.public = 1 AND p.user_id NOT IN ({apart}) AND m.id > (SELECT min(id) FROM comments WHERE user_id = :viewer AND poem_id = m.poem_id))
               OR m.id > (SELECT min(id) FROM comments WHERE user_id = :viewer AND art_id = m.art_id)
               OR (m.id IN (SELECT comment_id FROM mentions WHERE user_id = :viewer) AND (p.id IS NULL OR p.public = 1 AND p.user_id NOT IN ({apart}))))
          AND (m.answers IS NULL OR m.answers IN (SELECT t.id FROM comments t WHERE t.id = m.answers AND t.user_id NOT IN ({apart}) AND {NOT_BLOCKED.replace("m.", "t.")}))
        ) WHERE (named OR answered) = :personal ORDER BY comment DESC LIMIT 21""", {"viewer": uid, "personal": personal})]
    found += [dict(r) for r in con.execute("""
        SELECT 'hearts' AS what, max(l.added) AS created, l.poem_id, p.title, count(*) AS count FROM poems p JOIN poem_likes l ON l.poem_id = p.id
        WHERE p.user_id = ? GROUP BY p.id HAVING max(l.added) > datetime('now', '-30 days') ORDER BY 2 DESC LIMIT 21""", (uid,))]
    found += [dict(r) for r in con.execute(f"""
        SELECT 'comment hearts' AS what, m.id AS comment, coalesce((SELECT t.id FROM comments t WHERE t.id = m.answers AND t.user_id NOT IN ({apart})
                 AND {NOT_BLOCKED.replace("m.", "t.").replace(":viewer", ":me")}), m.id) AS first, max(l.added) AS created, m.poem_id, m.art_id, substr(m.body, 1, 200) AS text, count(*) AS count
        FROM comments m JOIN comment_hearts l ON l.comment_id = m.id LEFT JOIN poems p ON p.id = m.poem_id
        WHERE m.user_id = :me AND l.user_id NOT IN ({apart}) AND (p.id IS NULL OR p.public = 1 OR p.user_id = :me)
        GROUP BY m.id HAVING max(l.added) > datetime('now', '-30 days') ORDER BY 2 DESC LIMIT 21""", {"me": uid})]
    found += [dict(r) for r in con.execute(f"""
        SELECT s.kind || ' hearts' AS what, max(l.added) AS created, s.title, count(*) AS count FROM shelf s JOIN thing_hearts l ON l.thing_id = s.id
        WHERE s.user_id = ? AND l.user_id NOT IN ({apart}) GROUP BY s.id HAVING max(l.added) > datetime('now', '-30 days') ORDER BY 2 DESC LIMIT 21""", (uid,))]
    found += [dict(r) for r in con.execute(f"""
        SELECT 'collection hearts' AS what, max(l.added) AS created, c.id AS collection, c.name AS title, count(*) AS count FROM collections c JOIN collection_hearts l ON l.collection_id = c.id
        WHERE c.user_id = ? AND l.user_id NOT IN ({apart}) GROUP BY c.id HAVING max(l.added) > datetime('now', '-30 days') ORDER BY 2 DESC LIMIT 21""", (uid,))]
    found += [dict(r) for r in con.execute(f"""
        SELECT 'poem for you' AS what, m.for_since AS created, m.id AS poem_id, m.title, u.username, w.display_name, w.avatar
        FROM poems m JOIN users u ON u.id = m.user_id JOIN profiles w ON w.user_id = u.id WHERE m.for_user = :me AND m.public = 1 AND m.user_id NOT IN ({apart}) AND m.for_since > :since
        UNION ALL SELECT 'reading', r.created, m.id, m.title, u.username, w.display_name, w.avatar FROM readings r JOIN poems m ON m.id = r.poem_id JOIN shelf s ON s.id = r.thing_id AND s.public = 1
          JOIN users u ON u.id = r.user_id JOIN profiles w ON w.user_id = u.id WHERE m.user_id = :me AND m.public = 1 AND r.user_id <> :me AND r.user_id NOT IN ({apart}) AND r.created > :since
        UNION ALL SELECT 'poem answer', m.answered, m.id, m.title, u.username, w.display_name, w.avatar FROM poems o JOIN poems m ON m.answers = o.id
          JOIN users u ON u.id = m.user_id JOIN profiles w ON w.user_id = u.id WHERE o.user_id = :me AND m.public = 1 AND m.user_id NOT IN ({apart}) AND m.answered > :since
        ORDER BY 2 DESC LIMIT 21""", {"me": uid, "since": since})]
    found += [{k: r[k] for k in r.keys() if k != "body"} for r in con.execute(f"""
        SELECT 'line hearts' AS what, max(l.added) AS created, m.id AS poem_id, m.title, l.line AS text, count(*) AS count, m.body FROM poems m JOIN line_hearts l ON l.poem_id = m.id
        WHERE m.user_id = :me AND l.user_id NOT IN ({apart}) AND instr(m.body, l.line) > 0 GROUP BY m.id, l.line HAVING max(l.added) > :since
        ORDER BY 2 DESC LIMIT 21""", {"me": uid, "since": since}) if r["text"] in lines_of(r["body"])]  # rewritten: not that line any more
    found += [{"what": "postcard", "postcard": c["id"], "text": c["body"], **{k: c[k] for k in ("created", "art_id", "username", "display_name", "avatar")}}
              for c in postcards(con, uid)[:21] if c["created"] > since]
    who = f"JOIN users u ON u.id = c.%s JOIN profiles w ON w.user_id = u.id WHERE u.id NOT IN ({apart}) AND c.%s = :me"
    found += [dict(r) for r in con.execute(f"""
        SELECT 'challenge' AS what, c.created, u.username, w.display_name, w.avatar, NULL AS points, NULL AS yours, c.day FROM challenges c {who % ("user_id", "to_user")} AND c.day = date('now')
        UNION ALL SELECT 'challenge answered', c.shown, u.username, w.display_name, w.avatar, g.score, m.score, c.day FROM challenges c JOIN games g ON g.user_id = c.to_user AND g.day = c.day
          JOIN games m ON m.user_id = c.user_id AND m.day = c.day {who % ("to_user", "user_id")} AND c.shown > :since
        ORDER BY 2 DESC LIMIT 21""", {"me": uid, "since": since})]
    found += [dict(r) for r in con.execute(f"""
        SELECT 'guest' AS what, g.created, c.id AS collection, c.name AS title, g.body AS text, u.username, w.display_name, w.avatar
        FROM guests g JOIN collections c ON c.id = g.collection_id JOIN users u ON u.id = g.user_id JOIN profiles w ON w.user_id = u.id
        WHERE c.user_id = :me AND g.user_id NOT IN ({apart}) AND g.created > :since ORDER BY g.id DESC LIMIT 21""", {"me": uid, "since": since})]
    found += [dict(r) for r in con.execute("""
        SELECT 'followers' AS what, max(added) AS created, count(*) AS count FROM follows WHERE followed = ?
        HAVING max(added) > datetime('now', '-30 days')""", (uid,))]
    found += [dict(r) for r in con.execute("""
        SELECT 'invite' AS what, m.added AS created, c.id AS collection, c.name AS title, u.username, w.display_name, w.avatar
        FROM members m JOIN collections c ON c.id = m.collection_id JOIN users u ON u.id = c.user_id JOIN profiles w ON w.user_id = c.user_id
        WHERE m.user_id = ? AND m.joined = 0 ORDER BY m.rowid DESC LIMIT 21""", (uid,))]
    found += [dict(r) for r in con.execute(f"""
        SELECT 'turn' AS what, t.created, t.poem_id, p.title, p.user_id = :me AS yours, t.body AS text, u.username, w.display_name, w.avatar
        FROM turns t JOIN poems p ON p.id = t.poem_id JOIN users u ON u.id = t.user_id JOIN profiles w ON w.user_id = t.user_id
        WHERE t.poem_id IN (SELECT id FROM poems WHERE user_id = :me UNION SELECT poem_id FROM turns WHERE user_id = :me)  -- only these: not everyone's
          AND t.user_id <> :me AND t.body <> '' AND t.user_id NOT IN ({apart}) AND p.public = 1 AND p.kind = 'haiku' AND t.created > datetime('now', '-30 days')
          AND (p.user_id = :me OR t.id > (SELECT min(id) FROM turns WHERE user_id = :me AND poem_id = t.poem_id))
        ORDER BY t.id DESC LIMIT 21""", {"me": uid})]
    seen = con.execute("SELECT coalesce(news_seen, '') FROM profiles WHERE user_id = ?", (uid,)).fetchone()[0]
    return [{**n, "new": n["created"] > seen} for n in sorted(found, key=lambda n: n["created"], reverse=True)]


def new_on_wall(con, uid):
    """How many things the people you follow made since you last looked at that wall."""
    return con.execute("""
        WITH them AS (SELECT followed AS id, max(f.added, coalesce(w.wall_seen, w.created)) AS since
                      FROM follows f JOIN profiles w ON w.user_id = f.follower WHERE f.follower = ?)
        SELECT (SELECT count(*) FROM them JOIN poems p ON p.user_id = them.id AND p.public = 1 AND p.created > since)
             + (SELECT count(*) FROM them JOIN shelf s ON s.user_id = them.id AND s.public = 1 AND s.created > since)
             + (SELECT count(*) FROM them JOIN collections c ON c.user_id = them.id AND c.public = 1 JOIN pics p ON p.collection_id = c.id AND p.created > since)
        """, (uid,)).fetchone()[0]


def seen(uid, what):
    """You looked at your news, or at the wall of the people you follow."""
    if what not in ("news", "wall"):
        raise Bad(400, "news or wall")
    with closing(connect()) as con, con:
        con.execute(f"UPDATE profiles SET {what}_seen = datetime('now') WHERE user_id = ?", (uid,))


def answered(uid=None):
    """Ids of the Met works someone (or just this user) said something about, for everyone to see."""
    whose = "AND user_id = :uid" if uid else ""
    with closing(connect()) as con:
        return {r[0] for r in con.execute(f"""SELECT art_id FROM poems WHERE public = 1 {whose} UNION SELECT art_id FROM shelf WHERE public = 1 {whose}
                                              UNION SELECT art_id FROM comments WHERE 1 {whose}""", {"uid": uid})}


def is_answered(art_id):
    """answered(), for one work."""
    with closing(connect()) as con:
        return bool(con.execute("""SELECT EXISTS (SELECT 1 FROM poems WHERE public = 1 AND art_id = :id) OR EXISTS (SELECT 1 FROM shelf WHERE public = 1 AND art_id = :id)
                                   OR EXISTS (SELECT 1 FROM comments WHERE art_id = :id)""", {"id": art_id}).fetchone()[0])


def hung(poem_id):
    """The works its writer chose for the lines of a poem: {line: [art id, one for each time it comes]}."""
    with closing(connect()) as con:
        row = con.execute("SELECT hung FROM poems WHERE id = ?", (poem_id,)).fetchone()
    chosen = {}
    for line, art_id in json.loads(row and row["hung"] or "[]"):
        chosen.setdefault(line, []).append(art_id)
    return chosen


def keep_hung(uid, poem_id, chosen):
    with closing(connect()) as con, con:
        if not con.execute("UPDATE poems SET hung = ? WHERE id = ? AND user_id = ?", (json.dumps(chosen), poem_id, uid)).rowcount:
            raise Bad(404, "No such poem")


def work_of_day(day, choose):
    """The work chosen for that day: kept, so it's the same until midnight whatever people say. choose() is asked once a day."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT art_id FROM days WHERE day = ?", (day,)).fetchone()
        if not row and (chosen := choose()):
            con.execute("INSERT OR IGNORE INTO days VALUES (?, ?)", (day, chosen))
            row = con.execute("SELECT art_id FROM days WHERE day = ?", (day,)).fetchone()
        return row and row[0]


def works_of_game(day, choose):
    """Like work_of_day(), for the five of the game. choose(the works of the last 60 days)."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT works FROM game_days WHERE day = ?", (day,)).fetchone()
        if not row:
            lately = {i for r in con.execute("SELECT works FROM game_days WHERE day < ? AND day >= date(?, '-60 days')", (day, day)) for i in json.loads(r["works"])}
            chosen = choose(lately)
            if not chosen:
                return []
            con.execute("INSERT OR IGNORE INTO game_days VALUES (?, ?)", (day, json.dumps(chosen)))
            row = con.execute("SELECT works FROM game_days WHERE day = ?", (day,)).fetchone()
        return json.loads(row["works"])


def play(uid, day, guesses, score):
    """Your game of that day. The first one counts."""
    with closing(connect()) as con, con:
        con.execute("INSERT OR IGNORE INTO games VALUES (?, ?, ?, ?)", (uid, day, json.dumps(guesses), score))


def played(uid, day):
    """Your game of that day, or None: {guesses, score, others: how many played it too, beaten: how many of them did worse}."""
    with closing(connect()) as con:
        row = con.execute("SELECT guesses, score FROM games WHERE user_id = ? AND day = ?", (uid, day)).fetchone()
        if not row:
            return None
        others, beaten = con.execute("SELECT count(*) - 1, coalesce(sum(score < ?), 0) FROM games WHERE day = ?", (row["score"], day)).fetchone()
        return {"guesses": json.loads(row["guesses"]), "score": row["score"], "others": others, "beaten": beaten}


def days_played(uid, day):
    """{row: how many days in a row you played, up to that day, best: your best score, games: how many}. Only for you."""
    with closing(connect()) as con:
        games = {r["day"]: r["score"] for r in con.execute("SELECT day, score FROM games WHERE user_id = ? AND day <= ?", (uid, day))}
    row, at = 0, date.fromisoformat(day)
    while str(at - timedelta(row)) in games:
        row += 1
    return {"row": row, "best": max(games.values(), default=0), "games": len(games)}


def middle_guesses(uid, day):
    """What the others said for each work of that day: the middle of their guesses, to the nearest 50 years. The middle is always someone's year:
    never exact, never with fewer than five, nor with who you play against (you see their games: what's left would be one person's)."""
    with closing(connect()) as con:
        games = [json.loads(r["guesses"]) for r in con.execute(f"""
            SELECT guesses FROM games WHERE day = :day AND user_id <> :me AND user_id NOT IN ({",".join(map(str, apart_from(con, uid)))})
            AND user_id NOT IN (SELECT user_id FROM challenges WHERE to_user = :me AND day = :day UNION SELECT to_user FROM challenges WHERE user_id = :me AND day = :day)
            LIMIT 5000""", {"day": day, "me": uid})]
    return [round(median_low(years) / 50) * 50 for years in zip(*games)] if len(games) >= 5 else None


def challenge(uid, username, day):
    """Ask someone to play your game of that day. They see your guesses once they've played."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id FROM users WHERE username = ?", (str(username or "").strip().removeprefix("@"),)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "Challenge someone else")
        keep_apart(con, uid, row["id"])
        if not con.execute("SELECT 1 FROM games WHERE user_id = ? AND day = ?", (uid, day)).fetchone():
            raise Bad(400, "Play first")
        between = (uid, row["id"], row["id"], uid, day)
        if con.execute("SELECT 1 FROM challenges WHERE ((user_id = ? AND to_user = ?) OR (user_id = ? AND to_user = ?)) AND day = ?", between).fetchone():
            raise Bad(409, "You two already play against each other today")
        if con.execute("SELECT count(*) FROM challenges WHERE user_id = ? AND day = ?", (uid, day)).fetchone()[0] >= 5:
            raise Bad(429, "Five challenges a day: try again tomorrow")
        con.execute("INSERT INTO challenges (user_id, to_user, day) VALUES (?, ?, ?)", (uid, row["id"], day))


def show_game(uid, username, day):
    """Let who challenged you see your game too: nobody sees it before you say so."""
    with closing(connect()) as con, con:
        done = con.execute("""UPDATE challenges SET shown = coalesce(shown, CURRENT_TIMESTAMP) WHERE to_user = :me AND day = :day
                              AND user_id = (SELECT id FROM users WHERE username = :name) AND EXISTS (SELECT 1 FROM games WHERE user_id = :me AND day = :day)""",
                           {"me": uid, "day": day, "name": str(username or "")}).rowcount
        if not done:
            raise Bad(404, "No such challenge")


def rivals(uid, day):
    """Who you play against that day: [{username, display_name, asked: they challenged you, shown: you let them see your game, game: theirs or None}].
    Theirs is there once you have played, and for someone you challenged, once they let you see it."""
    with closing(connect()) as con:
        return [{"username": r["username"], "display_name": r["display_name"], "asked": bool(r["asked"]), "shown": bool(r["shown"]),
                 "game": {"guesses": json.loads(r["guesses"]), "score": r["score"]} if r["guesses"] and r["mine"] and (r["asked"] or r["shown"]) else None}
                for r in con.execute(f"""
                    SELECT u.username, p.display_name, c.to_user = :me AS asked, c.shown, g.guesses, g.score, EXISTS (SELECT 1 FROM games WHERE user_id = :me AND day = :day) AS mine
                    FROM challenges c JOIN users u ON u.id = CASE c.to_user WHEN :me THEN c.user_id ELSE c.to_user END JOIN profiles p ON p.user_id = u.id
                    LEFT JOIN games g ON g.user_id = u.id AND g.day = c.day
                    WHERE c.day = :day AND (c.to_user = :me OR c.user_id = :me) AND u.id NOT IN ({",".join(map(str, apart_from(con, uid)))})
                    ORDER BY c.created, u.id""", {"me": uid, "day": day})]


def first_answer(art_id, day):
    """Who was the first to say something about the work of that day: {username, display_name}, or None.
    Something older counts too, after the others: it became public that day, or got its work then."""
    with closing(connect()) as con:
        row = con.execute("""
            SELECT u.username, p.display_name FROM (
              SELECT created, user_id FROM poems WHERE public = 1 AND art_id = :art
              UNION ALL SELECT created, user_id FROM shelf WHERE public = 1 AND art_id = :art
              UNION ALL SELECT created, user_id FROM comments WHERE art_id = :art) a
            JOIN users u ON u.id = a.user_id JOIN profiles p ON p.user_id = a.user_id
            ORDER BY a.created < :day, a.created LIMIT 1""", {"art": art_id, "day": day}).fetchone()
        return row and dict(row)


# ---------- Reports ----------

REASONS = ("rude", "not theirs", "spam", "other")
# what can be reported: how to find one that you can see, with its words and who made it
REPORTABLE = {
    "poem": "SELECT user_id, title || ': ' || substr(body, 1, 300) AS words FROM poems WHERE id = ? AND public = 1",
    "comment": """SELECT user_id, body AS words FROM comments
                  WHERE id = ? AND (poem_id IS NULL OR poem_id IN (SELECT id FROM poems WHERE public = 1))""",
    "turn": "SELECT user_id, body AS words FROM turns WHERE id = ? AND body <> '' AND poem_id IN (SELECT id FROM poems WHERE public = 1)",
    "thing": "SELECT user_id, title || ' ' || maker || ' ' || link || ' ' || note AS words FROM shelf WHERE id = ? AND public = 1",
    "collection": """SELECT user_id, name || ' ' || coalesce(description, '') || ' ' || (SELECT count(*) FROM pics WHERE collection_id = c.id) || ' pictures'
                     || coalesce((SELECT ' ' || group_concat(words, ' / ') FROM collection_items WHERE collection_id = c.id AND words <> ''), '')
                     || coalesce((SELECT ' ' || group_concat(room, ' / ') FROM (SELECT room, collection_id FROM collection_items UNION ALL SELECT room, collection_id FROM pics) WHERE collection_id = c.id AND room <> ''), '') AS words
                     FROM collections c WHERE id = ? AND (public = 1 OR EXISTS (SELECT 1 FROM members WHERE collection_id = c.id))""",
    "postcard": "SELECT user_id, body AS words FROM postcards WHERE id = ?",
    "guest": "SELECT user_id, body AS words FROM guests WHERE id = ?",
    "booklet": "SELECT user_id, title AS words FROM booklets b WHERE id = ? AND EXISTS (SELECT 1 FROM booklet_poems JOIN poems p ON p.id = poem_id WHERE booklet_id = b.id AND p.public = 1)",
    "account": "SELECT user_id, display_name || ' ' || coalesce(bio, '') AS words FROM profiles WHERE user_id = ?"}


def report(uid, kind, thing, reason):
    """Tell whoever runs the server. Returns the username of who made it. Twice is once."""
    if not isinstance(kind, str) or kind not in REPORTABLE or reason not in REASONS:
        raise Bad(400, "No such thing to report")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if kind == "account":  # the page knows their name, not their number
            row = con.execute("SELECT id FROM users WHERE username = ?", (str(thing),)).fetchone()
            thing = row and row["id"]
        row = con.execute(REPORTABLE[kind], (thing,)).fetchone() if type(thing) is int and 0 < thing < 2**31 else None
        if row and kind == "collection" and shared_with(con, uid, thing) is None and not con.execute("SELECT public FROM collections WHERE id = ?", (thing,)).fetchone()[0]:
            row = None  # private: only who was asked in can report it
        if row and kind == "postcard" and not con.execute("SELECT 1 FROM postcards WHERE id = ? AND to_user = ? AND gone = 0 AND created <= CURRENT_TIMESTAMP", (thing, uid)).fetchone():
            row = None
        if row and kind == "guest" and not con.execute("""SELECT 1 FROM guests g JOIN collections c ON c.id = g.collection_id WHERE g.id = :id AND (c.public = 1 OR c.user_id = :me
                                                          OR EXISTS (SELECT 1 FROM members WHERE collection_id = c.id AND user_id = :me))""", {"id": thing, "me": uid}).fetchone():
            row = None
        if not row or row["user_id"] == uid:
            raise Bad(404, "No such thing to report")
        if con.execute("SELECT count(*) FROM reports WHERE user_id = ? AND created > datetime('now', '-1 day')", (uid,)).fetchone()[0] >= 20:
            raise Bad(429, "That’s a lot of reports: try again tomorrow")
        con.execute("INSERT OR IGNORE INTO reports (user_id, kind, thing, owner, reason) VALUES (?, ?, ?, ?, ?)", (uid, kind, thing, row["user_id"], reason))
        return con.execute("SELECT username FROM users WHERE id = ?", (row["user_id"],)).fetchone()[0], thing


def reports():
    """For whoever runs the server: what was reported, the most reported first. words = None: it's gone, or private now."""
    with closing(connect()) as con:
        out = []
        for r in con.execute("""SELECT kind, thing, owner, count(*) AS times, group_concat(DISTINCT reason) AS reasons, max(created) AS last
                                FROM reports GROUP BY kind, thing, owner ORDER BY times DESC, last DESC""").fetchall():
            found = con.execute(REPORTABLE[r["kind"]], (r["thing"],)).fetchone()
            by = con.execute("SELECT username FROM users WHERE id = ?", (r["owner"],)).fetchone()[0]
            out.append({**dict(r), "by": by, "words": found["words"] if found and found["user_id"] == r["owner"] else None})
        return out


def one_line(r):
    return re.sub(r"\s+", " ", r["words"]) if r["words"] else "(private now)"


def settle(kind, thing, remove, owner=None):
    """For whoever runs the server: take a reported thing away, or leave it (its reports go either way).
    Only what is reported, and still made by who was reported (owner: their id): the number may be someone else's by now."""
    if kind not in REPORTABLE:
        raise Bad(400, "Kinds: " + ", ".join(REPORTABLE))
    with upload_lock:  # like delete_account
        with closing(connect()) as con, con:
            row = con.execute("SELECT owner FROM reports WHERE kind = ? AND thing = ? AND owner = coalesce(?, owner)", (kind, thing, owner)).fetchone()
            if not row:
                raise Bad(404, "Nobody reported that")
            owner = row[0]
            files = []
            if remove:
                table = {"poem": "poems", "comment": "comments", "turn": "turns", "thing": "shelf", "collection": "collections", "postcard": "postcards", "guest": "guests", "booklet": "booklets", "account": "users"}[kind]
                now = con.execute(f"SELECT {'id' if kind == 'account' else 'user_id'} FROM {table} WHERE id = ?", (thing,)).fetchone()
                if now and now[0] != owner:
                    raise Bad(409, "Nothing removed: that number is someone else's now. keep takes the old report away")
                if kind == "account":
                    files = files_of(con, thing)
                elif kind == "collection":
                    files = [r[0] for r in con.execute("SELECT filename FROM pics WHERE collection_id = ?", (thing,))]
                elif kind == "thing":
                    files = [r[0] for r in con.execute("SELECT file FROM shelf WHERE id = ?", (thing,))]
                if kind == "turn":
                    remove_turn(con, thing)
                else:
                    con.execute(f"DELETE FROM {table} WHERE id = ?", (thing,))
            con.execute("DELETE FROM reports WHERE kind = ? AND thing = ? AND owner = ?", (kind, thing, owner))
        for f in files:
            remove_file(f)
    audit("admin_removed" if remove else "admin_kept", None, "console", kind=kind, thing=thing)


# ---------- Comments ----------

said_lately = {}  # user id -> when they commented in the last 10 minutes: the deleted ones count too
# not under the poem of someone who blocked them, for anyone else
NOT_BLOCKED = """(m.user_id = :viewer OR NOT EXISTS (SELECT 1 FROM poems p JOIN blocks b ON b.blocker = p.user_id
                  WHERE p.id = m.poem_id AND b.blocked = m.user_id))"""

def seen_poem(con, poem_id, viewer):
    """The id of who wrote it, or 404: a private poem doesn't exist for the others, nor what is said under it."""
    row = con.execute("SELECT user_id FROM poems WHERE id = ? AND (public = 1 OR user_id = ?)", (poem_id, viewer or 0)).fetchone()
    if not row:
        raise Bad(404, "No such poem")
    return row["user_id"]


def comments(viewer, poem_id=None, art_id=None, before=0, limit=20, only=0):
    """The last ones, in the order they were said, each with its last 3 answers (more = how many others). before = an id: the ones just before it.
    only = an id: just that one, with all its answers. alone: your own answer to someone you don't see any more, still yours to take back.
    count = how many there are up to there, without the answers; total = with them. deletable: yours, and everything under your own poem."""
    column, about = ("poem_id", poem_id) if poem_id else ("art_id", art_id)
    with closing(connect()) as con:
        writer = seen_poem(con, poem_id, viewer) if poem_id else None
        apart = ",".join(map(str, apart_from(con, viewer)))
        where = f"m.{column} = :about AND {NOT_BLOCKED} AND m.user_id NOT IN ({apart})"
        seen = f"(SELECT m.id FROM comments m WHERE {where})"
        alone = f"(m.user_id = :viewer AND m.answers NOT IN {seen})"
        values = {"about": about, "before": before, "viewer": viewer, "limit": limit, "only": only}
        firsts = f"{where} AND (m.answers IS NULL OR {alone}) AND (:before = 0 OR m.id < :before) AND (:only = 0 OR m.id = :only)"
        count = con.execute(f"SELECT count(*) FROM comments m WHERE {firsts}", values).fetchone()[0]
        ask = f"""SELECT m.id, m.body, m.created, m.spot, m.answers, m.edited, m.user_id, u.username, p.display_name, p.avatar,
                        (SELECT w.display_name FROM comments r JOIN profiles w ON w.user_id = r.user_id
                         WHERE r.id = m.replied AND r.id <> m.answers AND r.user_id NOT IN ({apart})) AS "to",
                        (SELECT count(*) FROM comment_hearts WHERE comment_id = m.id) AS likes,
                        EXISTS (SELECT 1 FROM comment_hearts WHERE comment_id = m.id AND user_id = :viewer) AS liked
                 FROM comments m JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = m.user_id WHERE """
        rows = con.execute(f"{ask} {firsts} ORDER BY m.id DESC LIMIT :limit", values).fetchall()
        top, more = {r["id"] for r in rows}, {}
        for row in con.execute(f"{ask} {where} AND m.answers IN ({','.join(map(str, top))}) ORDER BY m.id DESC", values).fetchall():
            more[row["answers"]] = more.get(row["answers"], 0) + 1
            if only or more[row["answers"]] <= 3:
                rows.append(row)
        # an answer to someone you don't see isn't there either
        total = con.execute(f"""SELECT count(*) FROM comments m WHERE {where} AND (m.answers IS NULL OR m.user_id = :viewer
                                OR m.answers IN {seen})""", values).fetchone()[0]
        names = {}
        for comment, name in con.execute(f"""SELECT n.comment_id, u.username FROM mentions n JOIN users u ON u.id = n.user_id
                                             WHERE n.comment_id IN ({','.join(str(r['id']) for r in rows)})"""):
            names.setdefault(comment, []).append(name)
    out, by_id = [], {}
    for row in sorted(map(dict, rows), key=lambda r: r["id"]):
        by, first = row.pop("user_id"), row.pop("answers")
        row["spot"] = [int(n) for n in row["spot"].split(",")] if row["spot"] else None
        alone = row["id"] in top and first is not None
        row = by_id[row["id"]] = {**row, "alone": alone, "more": 0 if only else max(0, more.get(row["id"], 0) - 3), "names": names.get(row["id"], []), "answers": [], "deletable": viewer is not None and viewer in (by, writer)}
        (out if row["id"] in top else by_id[first]["answers"]).append(row)
    return {"count": count, "total": total, "comments": out}


def spots(viewer, art_id, limit=200):
    """Where people point on a work, the newest first: [{id, first (of its talk), spot, text, display_name}]. Like comments(): not who you don't see."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        return [{**dict(r), "spot": [int(n) for n in r["spot"].split(",")]} for r in con.execute(f"""
            SELECT m.id, coalesce(m.answers, m.id) AS first, m.spot, substr(m.body, 1, 200) AS text, p.display_name
            FROM comments m JOIN profiles p ON p.user_id = m.user_id LEFT JOIN comments t ON t.id = m.answers
            WHERE m.art_id = ? AND m.spot IS NOT NULL AND m.user_id NOT IN ({apart}) AND coalesce(t.user_id, 0) NOT IN ({apart}) ORDER BY m.id DESC LIMIT ?""", (art_id, limit))]


def detail_of_the_day(viewer, day):
    """One of the last 500 spots people pointed at before today: the same one until midnight, except for who blocked its writer. None: there's none."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        found = con.execute(f"""
            SELECT m.id AS comment, coalesce(m.answers, m.id) AS first, m.art_id, m.spot, substr(m.body, 1, 200) AS text, m.user_id, t.user_id AS above, p.display_name
            FROM (SELECT * FROM comments WHERE spot IS NOT NULL AND created < ? ORDER BY id DESC LIMIT 500) m
            JOIN profiles p ON p.user_id = m.user_id LEFT JOIN comments t ON t.id = m.answers
            WHERE m.user_id NOT IN ({apart}) AND coalesce(t.user_id, 0) NOT IN ({apart})""", (day,)).fetchall()
    if not found:
        return None
    one = min(found, key=lambda r: hashlib.sha256(f"detail {day} {r['comment']}".encode()).digest())
    return {**{key: one[key] for key in ("comment", "first", "art_id", "text", "display_name")}, "spot": [int(n) for n in one["spot"].split(",")]}


def woken(viewer, art_id):
    """Who answered a work first, and with what: the oldest public thing still there. None: nobody, or nobody you see."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        row = con.execute(f"""
            SELECT m.*, u.username, p.display_name FROM (
              SELECT CASE kind WHEN 'story' THEN kind ELSE 'poem' END AS what, id, user_id, created, id AS first FROM poems WHERE public = 1 AND art_id = :id
              UNION ALL SELECT kind, id, user_id, created, id FROM shelf WHERE public = 1 AND art_id = :id
              UNION ALL SELECT 'comment', c.id, c.user_id, c.created, coalesce(c.answers, c.id) FROM comments c LEFT JOIN comments t ON t.id = c.answers
                        WHERE c.art_id = :id AND coalesce(t.user_id, 0) NOT IN ({apart})) m
            JOIN users u ON u.id = m.user_id JOIN profiles p ON p.user_id = m.user_id
            WHERE m.user_id NOT IN ({apart}) ORDER BY m.created, m.what, m.id LIMIT 1""", {"id": art_id}).fetchone()
        return {key: row[key] for key in ("what", "id", "first", "created", "username", "display_name")} if row else None


def not_too_fast(store, uid, most, seconds, refusal):
    """At most that many in that time. Call it after BEGIN IMMEDIATE: one at a time."""
    times = [t for t in store.get(uid, []) if t > time.time() - seconds]
    if len(times) >= most:
        raise Bad(429, refusal)
    store[uid] = times + [time.time()]


asked_lately = {}  # user id -> when they invited someone


NAMED = re.compile(r"(?<![\w@.])@([A-Za-z0-9_]{3,20})(?!\w)")  # "@lina", not "lina@home.fr" or "@linaé"


def name_people(con, uid, comment, body):
    """Tell the people whose @name is in it, 5 at most. After a change: the new ones, and not the ones that are gone."""
    names = list(dict.fromkeys(name.lower() for name in NAMED.findall(body)))
    apart = {uid, *apart_from(con, uid)}
    people = con.execute(f"SELECT id, username FROM users WHERE username IN ({','.join('?' * len(names))})", names).fetchall()
    meant = {r["id"] for r in sorted(people, key=lambda r: names.index(r["username"].lower()))[:5]} - apart
    con.execute(f"DELETE FROM mentions WHERE comment_id = ? AND user_id NOT IN ({','.join(map(str, meant))})", (comment,))
    con.executemany("INSERT OR IGNORE INTO mentions (comment_id, user_id) VALUES (?, ?)", [(comment, who) for who in sorted(meant)])


def spot_text(spot):
    """[x, y] from the page, in thousandths of the picture, as it's kept: "x,y". None stays None."""
    if spot is not None and not (isinstance(spot, list) and len(spot) == 2 and all(type(n) is int and 0 <= n <= 1000 for n in spot)):
        raise Bad(400, "That spot isn’t on the picture")
    return spot and "%d,%d" % tuple(spot)


def add_comment(uid, body, poem_id=None, art_id=None, spot=None, answers=None):
    """answers = the comment it answers. An answer to an answer goes under the same one."""
    body = without_gaps(text(body, "Comment", 1, 1000))
    spot = spot_text(spot if art_id or spot is None else [])
    replied = None
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # like create_collection. And the poem can't go private in between
        if poem_id:
            keep_apart(con, uid, seen_poem(con, poem_id, uid))
        if answers is not None:
            first = con.execute("SELECT id, answers, user_id FROM comments WHERE id = ? AND poem_id IS ? AND art_id IS ?", (answers, poem_id, art_id)).fetchone() if type(answers) is int and 0 < answers < 2**63 else None
            if not first:
                raise Bad(404, "This comment is gone")
            keep_apart(con, uid, first["user_id"])
            if first["answers"]:
                keep_apart(con, uid, con.execute("SELECT user_id FROM comments WHERE id = ?", (first["answers"],)).fetchone()[0])
            replied, answers = answers, first["answers"] or first["id"]
            if con.execute("SELECT count(*) FROM comments WHERE answers = ?", (answers,)).fetchone()[0] >= 100:
                raise Bad(403, "100 answers at most: say it as a new comment")
        if con.execute("SELECT count(*) FROM comments WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_COMMENTS:
            raise Bad(403, f"You have {MAX_COMMENTS:,} comments, the most there can be: delete some first")
        not_too_fast(said_lately, uid, 30, 600, "That’s a lot of comments: wait a few minutes")
        comment = con.execute("SELECT max(coalesce((SELECT max(id) FROM comments), 0), coalesce((SELECT id FROM last_comment), 0)) + 1").fetchone()[0]
        con.execute("INSERT OR REPLACE INTO last_comment VALUES (1, ?)", (comment,))
        con.execute("INSERT INTO comments (id, user_id, poem_id, art_id, body, spot, answers, replied) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (comment, uid, poem_id, art_id, body, spot, answers, replied))
        name_people(con, uid, comment, body)
        return comment


def edit_comment(uid, comment_id, body):
    """Yours, and only its words."""
    body = without_gaps(text(body, "Comment", 1, 1000))
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM comments WHERE id = ? AND user_id = ?", (comment_id, uid)).fetchone():
            raise Bad(404, "No such comment")
        not_too_fast(said_lately, uid, 30, 600, "That’s a lot of comments: wait a few minutes")
        con.execute("UPDATE comments SET edited = edited OR body <> ?, body = ? WHERE id = ?", (body, body, comment_id))
        name_people(con, uid, comment_id, body)


def like_comment(uid, comment_id, on):
    """Like like_poem()."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT user_id, poem_id FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if not row:
            raise Bad(404, "No such comment")
        if row["poem_id"]:
            seen_poem(con, row["poem_id"], uid)
        if row["user_id"] == uid:
            raise Bad(400, "You can’t like your own comment")
        if on:
            keep_apart(con, uid, row["user_id"])
        give(con, "comment_hearts", ("user_id", "comment_id"), uid, comment_id, on)
        return con.execute("SELECT count(*) FROM comment_hearts WHERE comment_id = ?", (comment_id,)).fetchone()[0]


def delete_comment(uid, comment_id):
    """Yours, or one under your own poem."""
    with closing(connect()) as con, con:
        if not con.execute("""DELETE FROM comments WHERE id = ? AND (user_id = ? OR poem_id IN (SELECT id FROM poems WHERE user_id = ?))""",
                           (comment_id, uid, uid)).rowcount:
            raise Bad(404, "No such comment")


# ---------- Songs and books ----------

THING = """s.id, s.kind, s.title, s.maker, s.link, s.note, s.art_id, s.artist, s.public, s.file, s.seconds,
           (SELECT count(*) FROM thing_hearts WHERE thing_id = s.id) AS likes, EXISTS (SELECT 1 FROM thing_hearts WHERE thing_id = s.id AND user_id = ?) AS liked"""


def thing_fields(kind, title, maker, link, note, art_id, artist, public):
    if kind not in ("song", "book", "recording"):
        raise Bad(400, "A song or a book")
    link = text(link or "", "Link", 0, 500)
    # http only: "javascript:…" would run in the page of whoever clicks. No "@": https://met.org@evil.com goes to evil.com
    if link and not re.fullmatch(r"https?://[^\s/@\\?#]+([/?#]\S*)?", link):
        raise Bad(400, "Link: a web address, like https://example.com")
    return (kind, text(title, "Title", 1, 150), text(maker or "", "By", 0, 100), link, text(note or "", "Note", 0, 500),
            art_id, text(artist or "", "Artist", 0, 100) or None, int(bool(public)))


def add_thing(uid, *fields, back=None):
    """back = the id it had, for Undo: it goes back to its place, if that id is free and isn't after the newest."""
    fields = thing_fields(*fields)
    if fields[0] == "recording":  # only add_recording() has the sound
        raise Bad(400, "A song or a book")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # like create_collection
        if con.execute("SELECT count(*) FROM shelf WHERE user_id = ?", (uid,)).fetchone()[0] >= MAX_THINGS:
            raise Bad(403, f"You have {MAX_THINGS} songs, books and recordings, the most there can be: delete one first")
        newest = con.execute("SELECT max(id) FROM shelf").fetchone()[0] or 0
        free = type(back) is int and 0 < back <= newest + 1 and not con.execute("SELECT 1 FROM shelf WHERE id = ?", (back,)).fetchone()
        return con.execute("""INSERT INTO shelf (kind, title, maker, link, note, art_id, artist, public, user_id, id, created)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, coalesce((SELECT min(created) FROM shelf WHERE id > ?), CURRENT_TIMESTAMP))""",
                           (*fields, uid, back if free else None, back if free else None)).lastrowid


def add_recording(uid, fields, sound):
    """sound = an open file: read here, one at a time, or twenty uploads at once would fill the memory."""
    fields = thing_fields(*fields)
    if fields[0] != "recording":
        raise Bad(400, "A song or a book")
    with upload_lock:  # like add_pic
        with closing(connect()) as con:
            every, sounds = con.execute("SELECT count(*), count(file) FROM shelf WHERE user_id = ?", (uid,)).fetchone()
        if sounds >= MAX_SOUNDS:
            raise Bad(403, f"You have {MAX_SOUNDS} recordings, the most there can be: delete one first")
        if every >= MAX_THINGS:
            raise Bad(403, f"You have {MAX_THINGS} songs, books and recordings, the most there can be: delete one first")
        name = save_sound(sound)
        try:
            seconds = seconds_of((UPLOADS / name).read_bytes())
            with closing(connect()) as con, con:
                return con.execute("""INSERT INTO shelf (kind, title, maker, link, note, art_id, artist, public, user_id, file, seconds)
                                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (*fields, uid, name, seconds)).lastrowid
        except Exception:
            remove_file(name)
            raise


def edit_thing(uid, thing_id, *fields):
    fields = thing_fields(*fields)
    with closing(connect()) as con, con:
        if not con.execute("""UPDATE shelf SET kind = ?, title = ?, maker = ?, link = ?, note = ?, art_id = ?, artist = ?, public = ?
                              WHERE id = ? AND user_id = ? AND (file IS NOT NULL) = ?""", (*fields, thing_id, uid, fields[0] == "recording")).rowcount:
            raise Bad(404, "It isn't on your profile any more")


def delete_thing(uid, thing_id):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT file FROM shelf WHERE id = ? AND user_id = ?", (thing_id, uid)).fetchone()
        if not row:
            raise Bad(404, "It isn't on your profile any more")
        con.execute("DELETE FROM shelf WHERE id = ?", (thing_id,))
    remove_file(row["file"])


def things_about(art_id, makers, viewer, limit=30):
    """The songs and books that go with this work, then with its artists. Public ones, and your own."""
    with closing(connect()) as con:
        return with_reads(con, [dict(r) for r in con.execute(f"""
            SELECT {THING}, u.username, p.display_name FROM shelf s JOIN users u ON u.id = s.user_id JOIN profiles p ON p.user_id = u.id
            WHERE (s.art_id = ? OR s.artist IN ({','.join('?' * len(makers))})) AND (s.public = 1 OR s.user_id = ?)
              AND s.user_id NOT IN ({','.join(map(str, apart_from(con, viewer)))})
            ORDER BY s.art_id IS ? DESC, s.id DESC LIMIT ?""", (viewer, art_id, *makers, viewer or 0, art_id, limit))], viewer)


def artist_here(name, art_ids, viewer):
    """What people here made of an artist: {loved: how many have them in their favorites, poems: the latest about their works, things: songs, books, recordings}."""
    with closing(connect()) as con:
        apart = ",".join(map(str, apart_from(con, viewer)))
        about = {"ids": json.dumps(art_ids), "name": name}
        return {
            "loved": con.execute("SELECT count(*) FROM favorite_artists WHERE name = ? COLLATE NOCASE", (name,)).fetchone()[0],
            "poems": [dict(r) for r in con.execute(f"""
                SELECT m.id, m.title, m.kind, m.art_id, p.display_name FROM poems m JOIN profiles p ON p.user_id = m.user_id
                WHERE m.public = 1 AND m.art_id IN (SELECT value FROM json_each(:ids)) AND m.user_id NOT IN ({apart}) ORDER BY m.id DESC LIMIT 10""", about)],
            "things": with_reads(con, [dict(r) for r in con.execute(f"""
                SELECT {THING.replace("?", ":me")}, u.username, p.display_name FROM shelf s JOIN users u ON u.id = s.user_id JOIN profiles p ON p.user_id = u.id
                WHERE s.public = 1 AND (s.artist = :name COLLATE NOCASE OR s.art_id IN (SELECT value FROM json_each(:ids))) AND s.user_id NOT IN ({apart})
                ORDER BY s.id DESC LIMIT 10""", {**about, "me": viewer or 0})], viewer)}


def written_about(art_ids, viewer):
    """The latest public poems about any of these works, 10 at most."""
    with closing(connect()) as con:
        return [dict(r) for r in con.execute(f"""
            SELECT m.id, m.title, m.kind, m.art_id, p.display_name FROM poems m JOIN profiles p ON p.user_id = m.user_id
            WHERE m.public = 1 AND m.art_id IN (SELECT value FROM json_each(?)) AND m.user_id NOT IN ({",".join(map(str, apart_from(con, viewer)))})
            ORDER BY m.id DESC LIMIT 10""", (json.dumps(art_ids),))]


def save_sound(sound):
    """Check a recording (an open file: MP3 or M4A), take its hidden data out and save it under a random name. Returns that name."""
    size = sound.seek(0, os.SEEK_END)
    if size > MAX_SOUND:
        raise Bad(413, "Recordings must be under 20 MB")
    pieces = []
    if size:  # read from the disk where it is: Python keeps the memory of 20 MB copies. What strip_m4a() blanks isn't written to that file
        data = mmap.mmap(sound.fileno(), 0, access=mmap.ACCESS_COPY)
        ext, strip = (".m4a", strip_m4a) if data[4:8] == b"ftyp" else (".mp3", strip_mp3)
        pieces = strip(data)
    if not pieces:
        raise Bad(415, "Only MP3 or M4A recordings")
    return store(pieces, ext)


MP3_FRAME = re.compile(rb"\xff[\xe2\xe3\xf2\xf3\xfa\xfb][\x10-\xef]")  # eleven ones, a version, layer 3, and a bit rate that exists
MP3_RATES = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320), False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}


def mp3_frame(data, at):
    """The piece of sound (1/40 of a second) that starts here: its size, and its seconds. (0, 0): none does."""
    head = data[at:at + 4]
    if len(head) < 4 or not MP3_FRAME.match(head) or head[2] & 12 == 12:
        return 0, 0
    version = head[1] >> 3 & 3  # 3: MPEG 1. 2: MPEG 2, half the frequency. 0: MPEG 2.5, a quarter
    hertz = (44100, 48000, 32000)[head[2] >> 2 & 3] // {3: 1, 2: 2, 0: 4}[version]
    waves = 1152 if version == 3 else 576
    return waves // 8 * 1000 * MP3_RATES[version == 3][head[2] >> 4] // hertz + (head[2] >> 1 & 1), waves / hertz


def seconds_of(data):
    """How long a recording lasts, from save_sound()'s file: a browser would download it to know. None: it doesn't say."""
    number = lambda at, size: int.from_bytes(data[at:at + size], "big")
    if data[4:8] != b"ftyp":
        at, seconds, piece = 0, 0, mp3_frame(data, 0)
        while piece[0]:
            at, seconds = at + piece[0], seconds + piece[1]
            piece = mp3_frame(data, at)
        return round(seconds, 2) or None
    at, end = 0, len(data)
    while at + 8 <= end:  # moov > mvhd: how many ticks, and how many in a second
        size, kind, head = number(at, 4), data[at + 4:at + 8], 8
        if size == 1:
            size, head = number(at + 8, 8), 16
        if kind == b"mvhd":
            body = at + head
            long = data[body:body + 1] == b"\1"  # bigger numbers
            ticks, length, unknown = (number(body + 20, 4), number(body + 24, 8), 2**64 - 1) if long else (number(body + 12, 4), number(body + 16, 4), 2**32 - 1)
            return round(length / ticks, 2) or None if ticks and length != unknown else None
        if size and size < head:
            break
        at += head if kind == b"moov" else size or end - at
    return None


def strip_mp3(data):
    """Only the pieces of sound, one after the other: what is before, between and after them goes, whatever its format
    (ID3, APE, Lyrics3: title, comments, cover, sometimes a place). [] when it's no MP3."""
    at = 0
    while data[at:at + 3] == b"ID3" and len(data) > at + 10:  # its size is written: a cover may look like sound
        size = 0
        for byte in data[at + 6:at + 10]:  # 7 bits in each
            size = size << 7 | byte & 127
        at += 10 + size + (10 if data[at + 5] & 16 else 0)
    runs, end, frames, misses = [], -1, 0, 0  # runs: [from, to], pieces that follow each other
    while found := MP3_FRAME.search(data, at):
        at = found.start()
        size, _ = mp3_frame(data, at)
        after = at + size
        # right after another piece, or followed by one: four bytes alone can be chance
        if size and after <= len(data) and (at == end or after == len(data) or mp3_frame(data, after)[0]):
            if at == end:
                runs[-1][1] = after
            else:
                runs.append([at, after])
            at = end = after
            frames += 1
        else:
            at += 1
            misses += 1
            if misses > 100_000:  # made to keep the server busy
                return []
    view = memoryview(data)
    return [view[start:stop] for start, stop in runs] if frames >= 10 else []  # a quarter of a second


def strip_m4a(data):
    """The same file, changed in place: its tags and dates are blank (a voice memo may say where you were). Each box keeps its size:
    the file says where the sound is by counting bytes. [] when it's no M4A, or has pictures: a video."""
    seen = set()

    def walk(at, end, deep=0):
        while at + 8 <= end:
            size, kind, head = int.from_bytes(data[at:at + 4], "big"), bytes(data[at + 4:at + 8]), 8
            if size == 1:  # a long one: 64 bits, after the name
                size, head = int.from_bytes(data[at + 8:at + 16], "big"), 16
            size = size or end - at  # 0: to the end
            if size < head or at + size > end:
                return False
            seen.add(kind)
            body = at + head
            if kind in (b"moov", b"trak", b"mdia"):
                if deep > 9 or not walk(body, at + size, deep + 1):  # a real one: 3 inside each other. Thousands crash Python
                    return False
            elif kind in (b"udta", b"meta", b"uuid"):
                data[at + 4:at + 8] = b"free"
                data[body:at + size] = bytes(size - head)
            elif kind in (b"mvhd", b"tkhd", b"mdhd"):  # made, changed: 4 bytes each, or 8
                dates = min(16 if data[body] else 8, size - head - 4)
                data[body + 4:body + 4 + dates] = bytes(max(0, dates))
            elif kind == b"hdlr":
                seen.add(bytes(data[body + 8:body + 12]))
            at += size
        return at == end

    return [data] if walk(0, len(data)) and {b"moov", b"mdat", b"soun"} <= seen and b"vide" not in seen else []


def save_upload(data):
    """Check a picture and save it under a random name. Returns that name."""
    if len(data) > MAX_UPLOAD:
        raise Bad(413, "Pictures must be under 5 MB")
    ext = next((e for magic, e in KINDS.items() if data.startswith(magic)), None)
    if not ext:
        raise Bad(415, "Only JPEG or PNG pictures")
    width, height = picture_size(data)
    if not width or not height:
        raise Bad(415, "That picture can't be read: save it again as JPEG or PNG")
    if width * height > MAX_PIXELS:  # 5 MB can hold 50000 x 50000 px of one colour: it'd freeze every viewer's tab
        raise Bad(413, f"That picture is too big: at most {MAX_PIXELS // 1_000_000} million pixels")
    return store([(strip_jpeg if ext == ".jpg" else strip_png)(data)], ext)


def store(pieces, ext):
    UPLOADS.mkdir(exist_ok=True)
    if shutil.disk_usage(UPLOADS).free < MIN_FREE:
        raise Bad(507, "The server has no room for more pictures")
    name = secrets.token_hex(16) + ext  # random: users never choose a path on our disk
    try:
        with open(UPLOADS / name, "wb") as file:
            file.writelines(pieces)
    except OSError:  # disk full halfway: half a file that no row points to would stay forever
        remove_file(name)
        raise
    return name


# Photos carry hidden data (EXIF: the GPS place, the camera, the time) that anyone viewing
# the picture could read. The page already redraws pictures without it; this is the backstop.
# A block we can't read ends the cleaning and the rest is kept as it is (nothing gets lost).

def strip_jpeg(data):
    """Drop APP1 (EXIF, XMP), APP13 (IPTC) and comment blocks, up to where the pixels start."""
    out, i = bytearray(data[:2]), 2
    while i + 4 <= len(data) and data[i] == 0xFF and data[i + 1] != 0xDA:  # DA = start of pixels
        if data[i + 1] == 0xFF:  # padding before a block: skip it, or the EXIF behind it would stay
            i += 1
            continue
        size = 2 + int.from_bytes(data[i + 2:i + 4], "big")
        if data[i + 1] not in (0xE1, 0xED, 0xFE):
            out += data[i:i + size]
        i += size
    return bytes(out + data[i:])


def picture_size(data):
    """(width, height) from the header, or (0, 0) if we can't read it: refused then, a browser may still draw it."""
    if data.startswith(b"\x89PNG") and data[12:16] == b"IHDR":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    i = 2
    while i + 9 <= len(data) and data[i] == 0xFF and data[i + 1] != 0xDA:
        if data[i + 1] == 0xFF:  # padding: allowed before any block, and browsers skip it
            i += 1
            continue
        if data[i + 1] == 0x01 or 0xD0 <= data[i + 1] <= 0xD9:  # no length after these: not in a real header
            break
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
    """A picture in a private collection is only for its owner and the people invited to it, like the collection itself.
    Avatars and pictures in public collections are for everyone."""
    with closing(connect()) as con:
        row = con.execute("""SELECT c.public, c.user_id, c.id AS cid FROM pics p JOIN collections c ON c.id = p.collection_id
                             WHERE p.filename = ?
                             UNION ALL SELECT public, user_id, NULL FROM shelf WHERE file = ?""", (name, name)).fetchone()
        return not row or row["public"] or row["user_id"] == viewer or shared_with(con, viewer, row["cid"]) is not None


def remove_file(name):
    if name:
        (UPLOADS / name).unlink(missing_ok=True)
        (UPLOADS / small_name(name)).unlink(missing_ok=True)


def set_avatar(uid, data):
    """A new picture, or none (data is None). The old file goes from the disk too."""
    with upload_lock:  # two at once would both read the same "old" and leave a file nobody deletes
        name = None if data is None else save_upload(data)
        try:
            with closing(connect()) as con, con:
                row = con.execute("SELECT avatar FROM profiles WHERE user_id = ?", (uid,)).fetchone()
                if not row:  # the account was deleted meanwhile
                    raise Bad(401, "Log in first")
                con.execute("UPDATE profiles SET avatar = ? WHERE user_id = ?", (name, uid))
        except Exception:
            remove_file(name)  # like add_pic
            raise
        remove_file(row["avatar"])
    return name


# ---------- 5. Collections ----------

def owned(con, uid, cid):
    """Stop here unless collection cid belongs to user uid."""
    if not con.execute("SELECT 1 FROM collections WHERE id = ? AND user_id = ?", (cid, uid)).fetchone():
        raise Bad(404, "Collection not found")


def shared_with(con, uid, cid):
    """1 = in it, 0 = invited, None = neither."""
    row = con.execute("SELECT joined FROM members WHERE collection_id = ? AND user_id = ?", (cid, uid)).fetchone()
    return row and row["joined"]


def owner_to_fill(con, uid, cid):
    """The owner of a collection this user may save works in: theirs, or one they joined. Else 404."""
    row = con.execute("SELECT user_id FROM collections WHERE id = ?", (cid,)).fetchone()
    if not row or (row["user_id"] != uid and not shared_with(con, uid, cid)):
        raise Bad(404, "Collection not found")
    return row["user_id"]


def invite(uid, cid, username):
    """The owner asks someone to fill it with them. They answer with join() or leave()."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        owned(con, uid, cid)
        row = con.execute("SELECT id FROM users WHERE username = ?", (str(username or "").strip().removeprefix("@"),)).fetchone()
        if not row:
            raise Bad(404, "No such user")
        if row["id"] == uid:
            raise Bad(400, "It’s your collection already")
        keep_apart(con, uid, row["id"])
        if con.execute("SELECT count(*) FROM members WHERE collection_id = ?", (cid,)).fetchone()[0] >= MAX_MEMBERS:
            raise Bad(403, f"{MAX_MEMBERS} people at most in a collection")
        if con.execute("SELECT 1 FROM members WHERE collection_id = ? AND user_id = ?", (cid, row["id"])).fetchone():
            raise Bad(409, "Already invited, or already in it")
        if con.execute("SELECT 1 FROM refusals WHERE collection_id = ? AND user_id = ? AND said > datetime('now', '-30 days')", (cid, row["id"])).fetchone():
            raise Bad(409, "You can’t ask this person again yet")
        not_too_fast(asked_lately, uid, 20, 3600, "That’s a lot of invitations: wait an hour")
        con.execute("INSERT INTO members (collection_id, user_id) VALUES (?, ?)", (cid, row["id"]))


def join(uid, cid):
    with closing(connect()) as con, con:
        if not con.execute("UPDATE members SET joined = 1 WHERE collection_id = ? AND user_id = ?", (cid, uid)).rowcount:
            raise Bad(404, "Collection not found")


def leave(uid, cid, username=None):
    """Leave it, or say no to the invitation; or the owner takes `username` out. The works they saved stay."""
    with closing(connect()) as con, con:
        if username is not None:
            owned(con, uid, cid)
            row = con.execute("SELECT id FROM users WHERE username = ?", (str(username),)).fetchone()
            uid = row and row["id"]
            if uid and shared_with(con, uid, cid) is not None:  # a day before you can ask again: each time is a number on their name
                con.execute("INSERT OR REPLACE INTO refusals (collection_id, user_id, said) VALUES (?, ?, datetime('now', '-29 days'))", (cid, uid))
        elif shared_with(con, uid, cid) is not None:
            con.execute("INSERT OR REPLACE INTO refusals (collection_id, user_id) VALUES (?, ?)", (cid, uid))
        con.execute("DELETE FROM members WHERE collection_id = ? AND user_id = ?", (cid, uid))
        con.execute("UPDATE collection_items SET words = '' WHERE collection_id = ? AND by_user = ?", (cid, uid))  # they couldn't take them back any more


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
        con.execute("BEGIN")  # every read below sees the same moment, or a picture added between two of them is a crash
        c = con.execute("""SELECT c.id, c.name, c.description, c.public, c.user_id, u.username,
                                  p.display_name, p.avatar
                           FROM collections c JOIN users u ON u.id = c.user_id
                           JOIN profiles p ON p.user_id = u.id WHERE c.id = ?""", (cid,)).fetchone()
        # private looks exactly like missing to others: no hint that it exists
        shared = shared_with(con, viewer, cid)
        if not c or (not c["public"] and c["user_id"] != viewer and shared is None):
            raise Bad(404, "Collection not found")
        out = dict(c)
        people = [dict(r) for r in con.execute("""SELECT u.username, p.display_name, p.avatar, m.joined FROM members m JOIN users u ON u.id = m.user_id
                                                  JOIN profiles p ON p.user_id = u.id WHERE m.collection_id = ? ORDER BY m.rowid""", (cid,))]
        out["likes"], out["liked"] = con.execute("SELECT count(*), coalesce(max(user_id = ?), 0) FROM collection_hearts WHERE collection_id = ?", (viewer, cid)).fetchone()
        out["shared"] = {None: "", 0: "invited", 1: "joined"}[shared]
        out["with"] = sum(m["joined"] for m in people)  # everyone sees how many, only those in it see who
        inside = c["user_id"] == viewer or shared
        out["members"] = [m for m in people if m["joined"] or c["user_id"] == viewer] if inside else []
        # "Play" is a visit told by the people who fill it: their latest public recording about each work. Outside, no name
        out["voices"] = {r["art_id"]: dict(r) for r in con.execute(f"""
            SELECT s.art_id, s.title, s.file, CASE WHEN :inside OR s.user_id = :owner THEN p.display_name END AS display_name FROM shelf s JOIN profiles p ON p.user_id = s.user_id
            WHERE s.file IS NOT NULL AND s.public = 1 AND s.art_id IN (SELECT art_id FROM collection_items WHERE collection_id = :cid)
              AND (s.user_id = :owner OR s.user_id IN (SELECT user_id FROM members WHERE collection_id = :cid AND joined = 1))
              AND s.user_id NOT IN ({','.join(map(str, apart_from(con, viewer)))})
            ORDER BY s.id""", {"cid": cid, "owner": c["user_id"], "inside": bool(inside)})}
        saved_by = dict(con.execute("""SELECT i.art_id, u.username FROM collection_items i JOIN users u ON u.id = i.by_user
                                       WHERE i.collection_id = ?""", (cid,)).fetchall()) if inside else {}
        words = dict(con.execute(f"""SELECT art_id, words FROM collection_items WHERE collection_id = ? AND words <> ''
                                     AND coalesce(by_user, 0) NOT IN ({','.join(map(str, apart_from(con, viewer)))})""", (cid,)).fetchall())
        rooms = rooms_of(con, cid)
        apart = ",".join(map(str, apart_from(con, viewer)))
        out["guests"] = [dict(r) for r in con.execute(f"""SELECT g.id, g.body, g.created, u.username, p.display_name FROM guests g JOIN users u ON u.id = g.user_id
            JOIN profiles p ON p.user_id = u.id WHERE g.collection_id = :cid AND g.user_id NOT IN ({apart})
            AND (:public OR g.user_id IN (SELECT user_id FROM members WHERE collection_id = :cid AND joined = 1))  -- private: who can't come in any more isn't in it
            ORDER BY g.user_id = :me DESC, g.created DESC, g.id DESC LIMIT 1000""", {"cid": cid, "me": viewer or 0, "public": c["public"]})]
        out["turned_away"] = turned_away(con, "guest", cid, viewer)
        out["alike"] = [dict(r) for r in con.execute(f"""SELECT c.id, c.name, p.display_name, count(*) AS common, min(i.art_id) AS art_id FROM collection_items i
            JOIN collections c ON c.id = i.collection_id JOIN profiles p ON p.user_id = c.user_id
            WHERE i.art_id IN (SELECT art_id FROM collection_items WHERE collection_id = :cid) AND c.id <> :cid AND c.public = 1
            AND c.user_id NOT IN (:me, :owner) AND c.user_id NOT IN ({apart}) GROUP BY c.id ORDER BY common DESC, c.id DESC LIMIT 2""", {"cid": cid, "me": viewer or 0, "owner": c["user_id"]})]
        pics = {r["id"]: dict(r) for r in con.execute(
            "SELECT id, filename, title FROM pics WHERE collection_id = ?", (cid,))}
        # one list in the owner's order: {"type": "art", "art_id", "position"} or {"type": "pic", ...picture}
        out["items"] = [{"type": "art", "art_id": key, "position": place, "by": saved_by.get(key), "words": words.get(key, ""), "room": rooms.get((kind, key), "")} if kind == "art"
                        else {"type": "pic", **pics[key], "position": place, "room": rooms.get((kind, key), "")}
                        for kind, key, place, *_ in ordered(con, cid)]
    out["mine"] = out.pop("user_id") == viewer
    if out["mine"]:  # the page makes the ones that are missing
        for item in out["items"]:
            if item["type"] == "pic":
                item["no_small"] = not (UPLOADS / small_name(item["filename"])).exists()
    return out


def turned_away(con, kind, thing, uid):
    return con.execute("SELECT 1 FROM turned_away WHERE kind = ? AND thing = ? AND user_id = ?", (kind, thing, uid)).fetchone() is not None


def first_date(table, uid, thing):
    """Put back within a day, a thing keeps its first date: it isn't news again (see give())."""
    date, off = taken_off.pop((table, uid, thing), ("", 0))
    return date if off > time.time() - 86400 else None


def write_in(uid, cid, body):
    """Your page of a collection's guest book, instead of the one before. Empty: no page any more."""
    body = without_gaps(text(body or "", "A few words", 0, 300))
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not body:  # always, also when you can't see that collection any more
            gone = con.execute("DELETE FROM guests WHERE collection_id = ? AND user_id = ? RETURNING created", (cid, uid)).fetchone()
            if not gone:
                raise Bad(400, "Write a few words first")
            taken_off["guests", uid, cid] = gone[0], time.time()
            return
        row = con.execute("SELECT user_id, public FROM collections WHERE id = ?", (cid,)).fetchone()
        if not row or (not row["public"] and row["user_id"] != uid and shared_with(con, uid, cid) is None):
            raise Bad(404, "Collection not found")
        if row["user_id"] == uid:
            raise Bad(400, "Your guests write here")
        if not row["public"] and not shared_with(con, uid, cid):
            raise Bad(403, "Join it first")
        keep_apart(con, uid, row["user_id"])
        if turned_away(con, "guest", cid, uid):
            raise Bad(403, "Your page was taken out of this book")
        not_too_fast(said_lately, uid, 30, 600, "That’s a lot of messages: wait a few minutes")
        con.execute("""INSERT INTO guests (collection_id, user_id, body, created) VALUES (?, ?, ?, coalesce(?, CURRENT_TIMESTAMP))
                       ON CONFLICT (collection_id, user_id) DO UPDATE SET body = excluded.body""", (cid, uid, body, first_date("guests", uid, cid)))


def tear_out(uid, page):
    """A page of the guest book of your own collection."""
    with closing(connect()) as con, con:
        row = con.execute("DELETE FROM guests WHERE id = ? AND collection_id IN (SELECT id FROM collections WHERE user_id = ?) RETURNING collection_id, user_id", (page, uid)).fetchone()
        if not row:
            raise Bad(404, "No such page")
        con.execute("INSERT OR IGNORE INTO turned_away VALUES ('guest', ?, ?)", tuple(row))


# ---------- 6. Saved art ----------

removed = {}  # (who, collection, work) -> (its place, the room it started, when): for Undo by someone who isn't the owner


def add_art(uid, cid, art_id, position=None, by=None):
    """Save a work at the end, or back at `position` (Undo puts it where it was). by = who had saved it: it's theirs again."""
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # count and insert in one locked step (see create_collection)
        owner = owner_to_fill(con, uid, cid)
        there = con.execute("SELECT 1 FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id)).fetchone()
        if not there and con.execute("""SELECT count(*) FROM collection_items i JOIN collections c
                                        ON c.id = i.collection_id WHERE c.user_id = ?""", (owner,)).fetchone()[0] >= MAX_SAVES:
            raise Bad(403, "This collection is full" if owner != uid else f"You have {MAX_SAVES:,} saved works, the most there can be: remove some first")
        room = ""
        if owner != uid:  # not anywhere they like, but Undo puts it back
            position, room, when = removed.pop((uid, cid, art_id), (None, "", 0))
            if when < time.time() - 600:
                position, room = None, ""
        if type(position) is not int or not 0 < position < 2**31:
            position = next_position(con, cid)
        theirs = uid
        if owner == uid and by:
            row = con.execute("SELECT u.id FROM users u JOIN members m ON m.user_id = u.id WHERE m.collection_id = ? AND m.joined = 1 AND u.username = ?", (cid, str(by))).fetchone()
            theirs = row["id"] if row else uid
        con.execute("INSERT OR IGNORE INTO collection_items (collection_id, art_id, position, by_user) VALUES (?, ?, ?, ?)",
                    (cid, art_id, position, theirs if theirs != owner else None))
        after = after_it(con, cid, "art", art_id)
        if room and not (after and not rooms_of(con, cid).get(after)):  # the next work lost the title since: the owner took it off
            start_room(con, cid, "art", art_id, room)
        return not by or theirs != owner  # False: who saved it has left, it's the owner's now


def set_words(uid, cid, art_id, words):
    """A few words under a work of a collection, by who saved it. The owner can empty someone else's."""
    words = text(words or "", "A few words", 0, 200)
    with closing(connect()) as con, con:
        owner = owner_to_fill(con, uid, cid)
        row = con.execute("SELECT coalesce(by_user, ?) AS who FROM collection_items WHERE collection_id = ? AND art_id = ?", (owner, cid, art_id)).fetchone()
        if not row:
            raise Bad(404, "No such work in it")
        if row["who"] != uid and (words or owner != uid):
            raise Bad(403, "Only who saved it writes under it")
        con.execute("UPDATE collection_items SET words = ? WHERE collection_id = ? AND art_id = ?", (words, cid, art_id))


def reorder(uid, cid, order, rooms=None):
    """New order from drag and drop: ["art:436535", "pic:7", ...], every item exactly once.
    rooms: {"art:436535": "Winter"}, where each room starts now. None: they stay with their works."""
    if rooms is not None:
        if not isinstance(rooms, dict) or not isinstance(order, list) or not set(rooms) <= set(map(str, order)):
            raise Bad(400, "No such work in it")
        rooms = {item: text(title, "A title", 1, 60) for item, title in rooms.items()}
    with closing(connect()) as con, con:
        owned(con, uid, cid)
        current = [f"{kind}:{key}" for kind, key, *_ in ordered(con, cid)]
        if not isinstance(order, list) or sorted(map(str, order)) != sorted(current):
            raise Bad(409, "The collection changed: reload it and try again")
        for place, item in enumerate(order, 1):
            kind, key = item.split(":")
            set_position(con, cid, kind, int(key), place)
            if rooms is not None:
                put_room(con, cid, kind, int(key), rooms.get(item, ""))


# ---------- Feed signals ----------

def record_view(uid, art_id, zone=timezone.utc):
    with closing(connect()) as con, con:
        con.execute("""INSERT INTO opened (user_id, year, art_id) SELECT ?, ?, ?
                       WHERE (SELECT count(*) FROM opened WHERE user_id = ?) < 50000  -- nobody opens that many
                       ON CONFLICT DO UPDATE SET count = count + 1""", (uid, datetime.now(zone).year, art_id, uid))
        con.execute("""INSERT INTO views (user_id, art_id) VALUES (?, ?)
                       ON CONFLICT DO UPDATE SET count = count + 1, seen = CURRENT_TIMESTAMP""", (uid, art_id))
        if con.execute("SELECT count(*) FROM views WHERE user_id = ?", (uid,)).fetchone()[0] > MAX_VIEWS:
            con.execute("""DELETE FROM views WHERE user_id = ? AND art_id NOT IN
                           (SELECT art_id FROM views WHERE user_id = ? ORDER BY seen DESC LIMIT ?)""",
                        (uid, uid, MAX_VIEWS))


def card_facts(uid):
    """For your museum card: the works you opened, and the stamps what you made gives you: {name: the date of the first one}."""
    made = {"poem": "created) FROM poems WHERE user_id = :me", "turn": "created) FROM turns WHERE user_id = :me AND body <> ''",
            "voice": "created) FROM shelf WHERE user_id = :me AND kind = 'recording'", "postcard": "coalesce(sent, created)) FROM postcards WHERE user_id = :me",
            "collection": "i.created) FROM collection_items i JOIN collections c ON c.id = i.collection_id WHERE c.user_id = :me",
            "guest": "created) FROM guests WHERE user_id = :me", "guess": "day || ' 12:00:00') FROM games WHERE user_id = :me"}
    with closing(connect()) as con:
        opened = [r[0] for r in con.execute("SELECT art_id FROM opened WHERE user_id = :me UNION SELECT art_id FROM views WHERE user_id = :me", {"me": uid})]
        firsts = {name: con.execute(f"SELECT min({rest}", {"me": uid}).fetchone()[0] for name, rest in made.items()}
        return opened, {name: date for name, date in firsts.items() if date}


def stamps_of(uid, earned):
    """Your stamps, with those you just earned: {name: since when, or "" when nobody knows}."""
    with closing(connect()) as con:
        get = lambda: [dict(r) for r in con.execute("SELECT name, shown, created FROM stamps WHERE user_id = ? ORDER BY created, rowid", (uid,))]
        have = get()
        if new := sorted(set(earned) - {s["name"] for s in have}):
            with con:
                con.executemany("INSERT OR IGNORE INTO stamps (user_id, name, created) VALUES (?, ?, ?)", [(uid, name, earned[name]) for name in new])
            have = get()
        return have


def show_stamps(uid, names):
    """The stamps on your profile: 3 at most, among yours."""
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names) or len(set(names)) > 3:
        raise Bad(400, "3 stamps at most")
    with closing(connect()) as con, con:
        con.execute("UPDATE stamps SET shown = name IN (SELECT value FROM json_each(?)) WHERE user_id = ?", (json.dumps(names), uid))


def recent_views(uid):
    """The 12 works you opened last, newest first (your profile shows them; only you)."""
    with closing(connect()) as con:
        return [r[0] for r in con.execute("SELECT art_id FROM views WHERE user_id = ? ORDER BY seen DESC LIMIT 12", (uid,))]


def hide(uid, art_id):
    with closing(connect()) as con, con:
        con.execute("INSERT OR IGNORE INTO hidden (user_id, art_id) VALUES (?, ?)", (uid, art_id))
        con.execute("""DELETE FROM hidden WHERE user_id = ? AND rowid NOT IN
                       (SELECT rowid FROM hidden WHERE user_id = ? ORDER BY added DESC, rowid DESC LIMIT ?)""",
                    (uid, uid, MAX_SAVES))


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
        con.execute("DELETE FROM opened WHERE user_id = ?", (uid,))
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
        if owner_to_fill(con, uid, cid) != uid and not con.execute(
                "SELECT 1 FROM collection_items WHERE collection_id = ? AND art_id = ? AND by_user = ?", (cid, art_id, uid)).fetchone():
            raise Bad(403, "Only whoever saved it, or the owner, can take it out")
        if row := con.execute("SELECT position, room FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id)).fetchone():
            for key in [k for k, (*_, when) in list(removed.items()) if when < time.time() - 600]:
                removed.pop(key, None)
            removed[uid, cid, art_id] = *row, time.time()
        hand_over(con, cid, "art", art_id)
        con.execute("DELETE FROM collection_items WHERE collection_id = ? AND art_id = ?", (cid, art_id))


# ---------- 7. Pictures ----------

def small_name(name):
    """The small copy of a picture, for the wall and the lists: beside it on the disk. Pictures from before have none."""
    return name.rsplit(".", 1)[0] + "-small.jpg"


def save_small(name, small):
    if small.startswith(b"\xff\xd8\xff") and len(small) <= MAX_SMALL and 0 < max(picture_size(small)) <= 1000:
        (UPLOADS / small_name(name)).write_bytes(strip_jpeg(small))
        return True


def add_small(uid, pic_id, small):
    """The small copy of a picture from before they existed: its owner's page makes it."""
    with upload_lock:  # not while the picture is deleted
        with closing(connect()) as con:
            name = owned_pic(con, uid, pic_id)
        if not (UPLOADS / small_name(name)).exists() and not save_small(name, small):
            raise Bad(415, "Only JPEG or PNG pictures")


def add_pic(uid, cid, data, small=b""):
    """small = the page's own small copy (a JPEG). One that isn't small, or isn't a JPEG, is left out."""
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
            save_small(name, small)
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
    with upload_lock:  # not while its small copy arrives
        with closing(connect()) as con, con:
            filename = owned_pic(con, uid, pic_id)
            hand_over(con, con.execute("SELECT collection_id FROM pics WHERE id = ?", (pic_id,)).fetchone()[0], "pic", pic_id)
            con.execute("DELETE FROM pics WHERE id = ?", (pic_id,))
        remove_file(filename)


def list_users():
    """For whoever runs the server: every account at a glance (no secrets). Times are UTC."""
    with closing(connect()) as con:
        return [dict(r) for r in con.execute("""
            SELECT u.username, u.last_login, u.last_ip, u.totp_secret IS NOT NULL AS mfa,
                   (SELECT count(*) FROM sessions s WHERE s.user_id = u.id AND s.expires > datetime('now')) AS devices
            FROM users u ORDER BY u.username""")]


def admin_reset(username, what, new_password=None):
    """For whoever runs the server: turn off two-step login (lost phone), set a new password (forgotten),
    or "sessions" only (an account looks taken over: throw the attacker out first). Every session of
    theirs ends, and it goes to the audit log."""
    with closing(connect()) as con, con:
        row = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            raise Bad(404, f"No user called {username}")
        if what == "2fa":
            mfa_off(con, row["id"])
        elif what == "password":
            check_new_password(new_password, username)
            set_password(con, row["id"], new_password)
        con.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
    audit(f"admin_reset_{what}", username, "console")


def backups_in(folder):
    """The finished ones, the oldest first."""
    return sorted(d for d in Path(folder).iterdir() if re.fullmatch(r"bleu-museum-\d{4}-\d\d-\d\d-\d{6}", d.name))


def backup(folder, by="console"):
    """A copy of users.db and uploads/ in a new folder there, safe while the site runs. Returns its path.
    A picture never changes, so one that is in the backup before is linked, not copied: it takes no more room."""
    folder = Path(folder)
    if not folder.is_dir():  # never made here: it may be a disk that isn't plugged in, and the copy would land on this one
        raise Bad(404, f"No such folder: {folder}")
    if ROOT.resolve() in (folder.resolve(), *folder.resolve().parents):  # one "git add" away from everyone
        raise Bad(400, "Choose a folder outside the project: git could publish this one")
    new = folder / f"bleu-museum-{datetime.now():%Y-%m-%d-%H%M%S}"
    half = new.with_name(new.name + ".partial")  # stopped halfway, it never looks like a good one
    for left in folder.glob("bleu-museum-*.partial"):  # the computer went off in the middle of one
        if time.time() - left.stat().st_mtime > 3600:
            shutil.rmtree(left, ignore_errors=True)
    before = backups_in(folder)[-1:]
    half.mkdir(mode=0o700)  # it has the two-step keys and the private pictures, like the originals
    try:
        with closing(connect()) as con, closing(sqlite3.connect(half / "users.db")) as copy:
            con.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Bad(500, "users.db is damaged: the backups before are kept")
        with suppress(OSError):  # most USB sticks (FAT, exFAT) have no permissions at all
            (half / "users.db").chmod(0o600)
        (half / "uploads").mkdir(mode=0o700)
        for file in UPLOADS.iterdir():
            try:
                last = before[0] / "uploads" / file.name
                if last.stat().st_size == file.stat().st_size:  # else it was damaged there: a good copy, not the bad one for ever
                    os.link(last, half / "uploads" / file.name)
                    continue
            except (IndexError, OSError):  # the first backup, a new picture, or a USB stick without links
                pass
            try:
                shutil.copyfile(file, half / "uploads" / file.name)
            except FileNotFoundError:  # deleted by its owner just now
                pass
        half.rename(new)
    except BaseException:
        shutil.rmtree(half, ignore_errors=True)
        raise
    for old in backups_in(folder)[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)  # the new one is good, whatever happens to this one
    audit("backup_made", None, by, folder=str(new))
    return new


def on_this_disk(folder):
    return Path(folder).is_dir() and Path(folder).stat().st_dev == DB_PATH.stat().st_dev


def daily_backup(folder):
    """A backup, if the last one there is a day old. Returns its path, or None."""
    done = backups_in(folder) if Path(folder).is_dir() else []
    if done and abs(time.time() - done[-1].stat().st_mtime) < 86400:  # abs: one from "next year" (a wrong clock) doesn't count
        return None
    if on_this_disk(folder) and shutil.disk_usage(folder).free < MIN_FREE:
        raise Bad(507, "Less than 5 GB free on this disk")  # the site needs the rest
    return backup(folder, "server")


if __name__ == "__main__":
    # python3 users_db.py                         create the tables
    # python3 users_db.py reset-2fa alice         alice lost her phone and her recovery codes
    # python3 users_db.py reset-password alice    alice forgot her password (asks for the new one)
    # python3 users_db.py logout alice            alice's account looks taken over: end all its sessions
    # python3 users_db.py users                   every account: last login, two-step, devices
    # python3 users_db.py reports                 what people reported
    # python3 users_db.py remove poem 12          take that poem away (or comment, thing, collection, account), and its reports
    # python3 users_db.py keep poem 12            nothing wrong with it: only its reports go
    # python3 users_db.py backup /media/usb       a copy of users.db and uploads/ there (the last 7 are kept)
    import getpass
    init()
    if sys.argv[1:] == ["users"]:
        for u in list_users():
            print(f"{u['username']:<20} last login {u['last_login'] or '-':<19}  from {u['last_ip'] or '-':<15}"
                  f"  two-step {'on ' if u['mfa'] else 'off'}  devices {u['devices']}")
    elif len(sys.argv) == 3 and sys.argv[1] in ("reset-2fa", "reset-password", "logout"):
        what = "sessions" if sys.argv[1] == "logout" else sys.argv[1].removeprefix("reset-")
        new = getpass.getpass("New password: ") if what == "password" else None
        if new and getpass.getpass("Again: ") != new:  # it doesn't show: a typo would be a password nobody knows
            sys.exit("Not the same twice: nothing changed.")
        try:
            admin_reset(sys.argv[2], what, new)
        except Bad as e:
            sys.exit(str(e))
        print(f"Done: {sys.argv[2]} is logged out everywhere.")
    elif sys.argv[1:] == ["reports"]:
        for r in reports():
            print(f"{r['kind']} {r['thing']}  by {r['by']}  reported {r['times']}x: {r['reasons']}\n    {one_line(r)}")
    elif len(sys.argv) == 4 and sys.argv[1] in ("remove", "keep") and re.fullmatch("[0-9]{1,9}", sys.argv[3]):
        what, thing, remove = sys.argv[2], int(sys.argv[3]), sys.argv[1] == "remove"
        found = next((r for r in reports() if (r["kind"], r["thing"]) == (what, thing)), None)
        if remove and found:
            print(f"By {found['by']}: {one_line(found)}")
            if input(f"Remove this {what} for good? Type yes: ") != "yes":
                sys.exit("Nothing changed.")
        try:
            settle(what, thing, remove, found and found["owner"])
        except Bad as e:
            sys.exit(str(e))
        print("Done.")
    elif len(sys.argv) == 3 and sys.argv[1] == "backup":
        try:
            print(f"Backup made: {backup(sys.argv[2])}")
        except (Bad, OSError) as e:  # OSError: that disk is full, or read-only
            sys.exit(f"No backup made. {e}")
    elif sys.argv[1:]:  # never "ready" for a typo: throwing an attacker out must not only look done
        sys.exit("Nothing done. Commands: users, logout NAME, reset-password NAME, reset-2fa NAME, reports, remove KIND NUMBER, keep KIND NUMBER, backup FOLDER")
    else:
        print("users.db ready")

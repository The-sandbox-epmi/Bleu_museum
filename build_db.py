"""Turn the Met's CSV into a searchable SQLite database (public-domain works only)."""
import csv
import os
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CSV = ROOT / "openaccess" / "MetObjects.csv"
DB = ROOT / "met.db"
VERSION = 3  # of what build() makes. One more = server.py builds everyone's met.db again


def to_int(s):
    try:
        return int(s)
    except ValueError:
        return None


def makers(r):
    """The names on a work, once each. The Met separates them by "|"."""
    return list(dict.fromkeys(a.strip() for a in r["Artist Display Name"].split("|") if a.strip()))


def rows(withheld, sorted_as):
    """The public works. The others only count: withheld[artist] = how many works the Met doesn't share,
    and sorted_as[artist] = "Picasso, Pablo": the last name first, a company has no comma."""
    with CSV.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["Is Public Domain"] != "True":
                withheld.update(makers(r))
                sorted_as.update(zip((a.strip() for a in r["Artist Display Name"].split("|")), (r["Artist Alpha Sort"] or "").split("|")))
                continue
            g = lambda k: (r[k] or "").strip()
            yield (
                int(r["Object ID"]), g("Title") or g("Object Name") or "Untitled",
                # several makers stay separated by "|": a name can have a comma ("Hobbs, Brockunier and Company")
                "|".join(makers(r)),
                g("Object Date"), to_int(g("Object Begin Date")), to_int(g("Object End Date")),
                g("Department"), g("Culture"), g("Medium"), g("Object Name"),
                g("Classification").replace("|", ", "), g("Dimensions"), g("Credit Line"),
                g("Gallery Number"), g("Tags").replace("|", ", "), int(r["Is Highlight"] == "True"),
            )


def up_to_date():
    """Is met.db there, and made by this version of build()?"""
    if not DB.exists():  # connecting would make an empty one
        return False
    with closing(sqlite3.connect(DB)) as con:
        return con.execute("PRAGMA user_version").fetchone()[0] == VERSION


def build():
    if not CSV.exists():
        sys.exit(f"{CSV.relative_to(ROOT)} is missing: get the Met's data first (README: git clone …openaccess.git)")
    with CSV.open("rb") as f:
        pointer = f.read(40).startswith(b"version https://git-lfs")  # cloned without Git LFS: a tiny stand-in file
    if pointer:
        sys.exit(f"{CSV.name} is only a Git LFS pointer. Run: git lfs install && cd openaccess && git lfs pull")
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript(f"""
        PRAGMA user_version = {VERSION};
        CREATE TABLE art (id INTEGER PRIMARY KEY, title, artist, date, y0 INTEGER, y1 INTEGER,
            department, culture, medium, kind, classification, dimensions, credit, gallery,
            tags, highlight INTEGER);
        -- how many works of an artist the Met doesn't share: Picasso has 563, and none here
        CREATE TABLE withheld (artist PRIMARY KEY, sorted_as, works INTEGER) WITHOUT ROWID;
        -- image lookups from the Met API are remembered here
        CREATE TABLE images (id INTEGER PRIMARY KEY, small TEXT, large TEXT, extra TEXT);
    """)
    withheld, sorted_as = Counter(), {}
    con.executemany(f"INSERT INTO art VALUES ({','.join('?' * 16)})", rows(withheld, sorted_as))
    con.executemany("INSERT INTO withheld VALUES (?, ?, ?)", ((a, sorted_as.get(a, ""), n) for a, n in withheld.items() if n > 1))
    con.executescript("""
        CREATE INDEX art_dept ON art(department);
        CREATE INDEX art_hl ON art(highlight);
        -- the search index. With the department: it's often the only place that says a work is Egyptian or Islamic.
        -- And the date: "van gogh 1889"
        CREATE VIRTUAL TABLE fts USING fts5(title, artist, culture, medium, kind, classification, tags, department, date,
            content='art', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
        INSERT INTO fts(fts) VALUES ('rebuild');
    """)
    if DB.exists():  # a rebuild (newer CSV): keep the image links already looked up, asking again takes hours
        try:
            con.execute("ATTACH ? AS old", (str(DB),))
            con.execute("INSERT INTO images SELECT * FROM old.images WHERE id IN (SELECT id FROM art)")
            con.commit()
        except sqlite3.DatabaseError as e:  # a broken old met.db is a reason to rebuild, not to stop
            print("Could not keep the saved image links:", e)
    n = con.execute("SELECT count(*) FROM art").fetchone()[0]
    con.close()
    os.replace(tmp, DB)
    print(f"{n:,} public-domain works -> {DB.name}")


if __name__ == "__main__":
    build()

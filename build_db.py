"""Turn the Met's CSV into a searchable SQLite database (public-domain works only)."""
import csv
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CSV = ROOT / "openaccess" / "MetObjects.csv"
DB = ROOT / "met.db"


def to_int(s):
    try:
        return int(s)
    except ValueError:
        return None


def rows():
    with CSV.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["Is Public Domain"] != "True":
                continue
            g = lambda k: (r[k] or "").strip()
            yield (
                int(r["Object ID"]), g("Title") or g("Object Name") or "Untitled",
                # several makers are separated by "|"
                ", ".join(dict.fromkeys(a.strip() for a in g("Artist Display Name").split("|") if a.strip())),
                g("Object Date"), to_int(g("Object Begin Date")), to_int(g("Object End Date")),
                g("Department"), g("Culture"), g("Medium"), g("Object Name"),
                g("Classification").replace("|", ", "), g("Dimensions"), g("Credit Line"),
                g("Gallery Number"), g("Tags").replace("|", ", "), int(r["Is Highlight"] == "True"),
            )


def build():
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript("""
        CREATE TABLE art (id INTEGER PRIMARY KEY, title, artist, date, y0 INTEGER, y1 INTEGER,
            department, culture, medium, kind, classification, dimensions, credit, gallery,
            tags, highlight INTEGER);
        CREATE VIRTUAL TABLE fts USING fts5(title, artist, culture, medium, kind, classification, tags,
            content='art', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
        -- image lookups from the Met API are remembered here
        CREATE TABLE images (id INTEGER PRIMARY KEY, small TEXT, large TEXT, extra TEXT);
    """)
    con.executemany(f"INSERT INTO art VALUES ({','.join('?' * 16)})", rows())
    con.executescript("""
        CREATE INDEX art_dept ON art(department);
        CREATE INDEX art_hl ON art(highlight);
        INSERT INTO fts(fts) VALUES ('rebuild');
    """)
    con.commit()
    n = con.execute("SELECT count(*) FROM art").fetchone()[0]
    con.close()
    os.replace(tmp, DB)
    print(f"{n:,} public-domain works -> {DB.name}")


if __name__ == "__main__":
    build()

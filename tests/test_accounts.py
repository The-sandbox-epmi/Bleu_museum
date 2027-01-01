"""Tests for accounts, collections, privacy and the feed.  Run:  python3 -m unittest discover tests

Each test uses a throwaway users.db, uploads/ and auth.log in a temp folder:
your real accounts are never touched. The feed tests read met.db (read-only).
"""
import base64
import contextlib
import csv
import datetime
import functools
import gzip
import importlib.util
import io
import itertools
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
import users_db  # noqa: E402
import words
from users_db import Bad  # noqa: E402

# met.db is built from the Met's CSV (a big Git LFS download): CI doesn't have it
needs_met = unittest.skipUnless(server.build_db.up_to_date(), "needs a new met.db (python3 server.py builds it from the Met's CSV)")

PARIS = ZoneInfo("Europe/Paris")
PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\0\1\0\0\0\1\x08\x02\0\0\0crc!"  # a 1 x 1 header: all the upload check reads


class Speed(unittest.TestCase):
    @needs_met
    def test_a_common_word_with_a_filter_is_quick(self):
        for p in {"q": ["a"], "hl": ["1"]}, {"q": ["bowl"], "dept": ["Asian Art"]}:
            start = time.time()
            self.assertGreater(server.search({"sort": ["best"], **p})["total"], 100)
            self.assertLess(time.time() - start, 5, p)  # about 1 s; it was 40 when SQLite started from the filter


class Images(unittest.TestCase):
    @needs_met
    def test_unknown_id_never_reaches_the_met(self):
        real = server.urllib.request.urlopen
        def no_network(*args, **kwargs):
            raise AssertionError("asked the Met about a work that isn't in met.db")
        server.urllib.request.urlopen = no_network
        try:
            self.assertEqual(server.image(987654321), {"small": "", "large": "", "extra": []})
        finally:
            server.urllib.request.urlopen = real

    def with_fake_met(self, answer):
        """A small met.db of its own (works 1 and 2, only 1 has its picture saved), and a Met that says answer()."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, name, value in ((server.build_db, "DB", Path(folder.name) / "met.db"),
                                    (server.urllib.request, "urlopen", lambda *a, **k: answer())):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        with contextlib.closing(server.connect()) as con, con:
            con.executescript("""CREATE TABLE art (id INTEGER PRIMARY KEY);
                CREATE TABLE images (id INTEGER PRIMARY KEY, small TEXT, large TEXT, extra TEXT);
                INSERT INTO art VALUES (1), (2);
                INSERT INTO images VALUES (1, 's.jpg', 'l.jpg', '[]')""")

    def test_only_a_real_answer_is_remembered(self):
        said = {"message": "too many requests"}
        self.with_fake_met(lambda: io.BytesIO(json.dumps(said).encode()))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(server.images([2]), {"2": None})
        said = {"objectID": 2, "primaryImageSmall": "a.jpg", "primaryImage": "b.jpg", "additionalImages": ["c.jpg"]}
        right = {"small": "a.jpg", "large": "b.jpg", "extra": ["c.jpg"]}
        self.assertEqual(server.images([2, 1]), {"2": right, "1": {"small": "s.jpg", "large": "l.jpg", "extra": []}})
        said = {}
        self.assertEqual(server.image(2), right)  # saved: the Met isn't asked again

    def test_a_picture_shows_when_its_links_cant_be_saved(self):
        self.with_fake_met(lambda: io.BytesIO(b'{"objectID": 2, "primaryImageSmall": "a.jpg"}'))
        with mock.patch.object(server, "connect", DiskFull.no_writes(server.connect)), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(server.image(2)["small"], "a.jpg")

    def test_one_address_cant_fill_the_queue_for_the_met(self):
        met = threading.Event()  # set: the Met answers
        self.addCleanup(met.set)
        def slow(url, **_):
            met.wait(10)
            return io.BytesIO(json.dumps({"objectID": int(url.full_url.rsplit("/", 1)[1]), "primaryImageSmall": "a.jpg"}).encode())
        self.with_fake_met(lambda: None)
        with contextlib.closing(server.connect()) as con, con:
            con.executemany("INSERT INTO art VALUES (?)", [(n,) for n in range(3, 20)])
        answers = {}
        def ask(ids, ip):
            answers[ip, ids[0]] = server.images(ids, ip)
        with mock.patch.object(server.urllib.request, "urlopen", slow), mock.patch.object(server, "MAX_LOOKUPS", 3):
            first = threading.Thread(target=ask, args=([2, 3, 4, 5, 6], "6.6.6.6"))
            first.start()
            give_up = time.time() + 5
            while server.lookups["6.6.6.6"] < 3 and time.time() < give_up:
                time.sleep(0.01)
            ask([1, 7], "6.6.6.6")  # it has 3 waiting: a saved one still comes, a new one is for later
            self.assertEqual(answers["6.6.6.6", 1]["7"], None)
            self.assertEqual(answers["6.6.6.6", 1]["1"]["small"], "s.jpg")
            other = threading.Thread(target=ask, args=([8, 9], "10.0.0.1"))
            other.start()
            met.set()
            first.join()
            other.join()
        self.assertEqual([k for k, v in answers["6.6.6.6", 2].items() if v], ["2", "3", "4"])
        self.assertTrue(all(answers["10.0.0.1", 8].values()))  # someone else isn't affected
        self.assertEqual(server.lookups, {})

    def test_saved_pictures_dont_wait_for_a_stuck_met(self):
        self.with_fake_met(lambda: self.fail("asked the Met"))
        free = threading.Event()
        self.addCleanup(free.set)
        for _ in range(10):  # every worker is waiting for the Met
            server.pool.submit(free.wait, 10)
        start = time.time()
        self.assertEqual(server.images([1])["1"]["small"], "s.jpg")
        self.assertLess(time.time() - start, 5)


class Search(unittest.TestCase):
    @needs_met
    def test_a_title_in_two_languages_is_split(self):
        for title, want, original in [
            ("韓安之印|Seal", "Seal", "韓安之印"),
            ("唐土訓蒙図彙|Illustrated China 唐土訓蒙図彙", "Illustrated China", "唐土訓蒙図彙"),
            ("禁 |Ritual Altar Table (Jin)", "Ritual Altar Table (Jin)", "禁"),
            ("Nativity | Adoration", "Nativity | Adoration", None),
            ("韓安|之印", "之印", "韓安"),
            ("Sword guard (&lt;i&gt;Tsuba&lt;/i&gt;)", "Sword guard (Tsuba)", None),
            ("Textile &lt;Tiraz&gt;", "Textile <Tiraz>", None),  # a name, not a code
            ("Seal", "Seal", None),
        ]:
            work = server.as_work({"title": title})
            self.assertEqual((work["title"], work.get("original")), (want, original))
        self.assertEqual(server.as_work({"title": "", "date": "ca.1796"})["date"], "ca. 1796")

    def test_french_words_people_type(self):
        from french import in_english, phrases_in_english
        self.assertEqual([in_english(w) for w in ("squelettes", "samourai", "œil", "vitraux", "grande")],
                         [["skeleton"], ["samurai"], ["eye"], ["stained-glass"], ["great", "large"]])
        self.assertEqual([phrases_in_english(p) for p in ("nature morte", "moyen-age", "boucles d\u2019oreilles", "chat de michel-ange", "nature", "tete de femme", "tete-a-tete", "robe de mariee", "nympheas")],
                         ["still life", "medieval", "earring", "chat de michelangelo", "nature", "head de femme", "tete-a-tete", "wedding dress", "water lilies"])
        self.assertEqual([in_english(w) for w in ("dore", "brun", "freres", "fontaine", "tete", "robe", "pain", "nez")], [[]] * 8)  # artists, and English words

    def test_explains_in_whole_sentences(self):
        from explain import explain
        first = lambda **work: explain({"makers": [], **work}).split(". ")[0].rstrip(".")
        self.assertEqual(first(kind="Tazza", culture="British, after Italian original"), "This is a tazza (British, after Italian original)")
        self.assertEqual(first(kind="Goblet", culture="British, London"), "This is a British goblet from London")
        self.assertEqual(first(kind="One of a pair of pistols", culture="German, Saxony"), "This is one of a pair of German pistols from Saxony")

    def test_a_paragraph_explains_each_work(self):
        def about(**facts):
            return server.as_work({"title": "x", "department": "Asian Art", **facts})["about"]
        kylix = about(kind="Kylix fragment; lipped inside", culture="Greek, Attic", date="ca. 500 BCE", y0=-505, y1=-495,
                      medium="Terracotta", tags="Men, Hercules", department="Greek and Roman Art")
        self.assertTrue(kylix.startswith("This is a Greek kylix fragment from Attica, the land around Athens, made around 500 BCE. That's about 2,500"))
        for part in ("A kylix is", "Fired clay", "What to look for: men and Hercules.", "Athens was known"):
            self.assertIn(part, kylix)
        self.assertTrue(about(kind="Earrings", culture="Japan", date="19th century").startswith("These are earrings from Japan, made in the 19th century."))
        self.assertIn("Hiroshige (1797", about(kind="Print", artist="Utagawa Hiroshige"))
        self.assertNotIn("Hiroshige (1797", about(kind="Print", artist="Utagawa Hiroshige II"))  # someone else
        self.assertIn("instrument", about(kind="Frame Drum"))  # not a picture frame
        self.assertNotIn("furniture", about(kind="Table knife"))
        self.assertNotIn("Lead is", about(kind="Jar", medium="Lead-glazed earthenware"))  # a glaze, not a lead jar
        self.assertNotIn("Iron is", about(kind="Painting", classification="Paintings", medium="Iron and gold on silk"))
        for medium, true, false in (  # a colour or a name isn't a material
                ("Etching on ivory laid paper", "etching", "tusks"), ("Ivory, gold", "tusks", "etching"),
                ("Pressed purple marble glass", "melted sand", "Marble can"), ("Marble", "Marble can", "melted sand"),
                ("Porcelain with copper red under transparent glaze", "white clay", "Copper is"), ("Copper", "Copper is", "white clay"),
                ("Non-lead glass", "melted sand", "Lead is"), ("Colorless glass, silver stain", "melted sand", "Silver is"),
                ("Cast iron", "poured", "hammered"), ("Iron", "hammered", "poured")):
            text = about(kind="Thing", medium=medium)
            self.assertTrue(true in text and false not in text, text)
        self.assertNotIn("China", about(kind="Architectural model", culture="French", department="European Sculpture and Decorative Arts"))
        self.assertEqual(about(kind=""), "This is a work of art. It's in the Met's Asian Art collection.")

    @needs_met
    def test_every_work_has_a_clean_paragraph(self):
        with contextlib.closing(server.connect()) as con:
            for row in con.execute("SELECT * FROM art WHERE id % 97 = 0"):
                text = server.as_work(row)["about"]
                self.assertGreaterEqual(text.count(". "), 1, row["id"])
                self.assertNotRegex(text, r"None|<|&\w+;|\(\(|\)\)|made made", row["id"])

    @needs_met
    def test_long_queries_are_cut_to_ten_different_words(self):
        same = server.search({"q": ["e"], "hl": ["0"]})["total"]
        self.assertEqual(server.search({"q": [" ".join(["e"] * 200)], "hl": ["0"]})["total"], same)
        ten = server.search({"q": ["b c e f g h i j k m"], "hl": ["0"]})["total"]
        self.assertGreater(ten, 0)
        # an 11th word that matches nothing is dropped, so it can't empty the results
        self.assertEqual(server.search({"q": ["b c e f g h i j k m zzzzqqqq"], "hl": ["0"]})["total"], ten)


class TinyMuseum:
    """A met.db of its own, made by build_db from a tiny CSV: no download needed, so these tests run in CI too."""
    COLUMNS = ["Object ID", "Title", "Object Name", "Artist Display Name", "Artist Alpha Sort", "Object Date", "Object Begin Date",
               "Object End Date", "Department", "Culture", "Medium", "Classification", "Dimensions", "Credit Line",
               "Gallery Number", "Tags", "Is Highlight", "Is Public Domain"]

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, file in (("CSV", "MetObjects.csv"), ("DB", "met.db")):
            patch = mock.patch.object(server.build_db, name, Path(folder.name) / file)
            patch.start()
            self.addCleanup(patch.stop)
        for counted in (f for f in vars(server).values() if hasattr(f, "cache_clear")):  # the other tests' met.db isn't this one
            counted.cache_clear()
            self.addCleanup(counted.cache_clear)

    def build(self, *works):
        with server.build_db.CSV.open("w", encoding="utf-8", newline="") as f:
            out = csv.DictWriter(f, self.COLUMNS, restval="")
            out.writeheader()
            out.writerows({"Is Public Domain": "True", **work} for work in works)
        with contextlib.redirect_stdout(io.StringIO()):
            server.build_db.build()


class Start(TinyMuseum, unittest.TestCase):
    def test_the_real_thing_starts_and_makes_its_backup(self):
        """python3 server.py itself: the other tests only import it, and a site that is up restarts with new code by itself."""
        self.build({"Object ID": 1, "Title": "Wave"})
        site = server.build_db.DB.parent / "site"
        site.mkdir()
        for file in (*server.build_db.ROOT.glob("*.py"), server.build_db.DB):
            shutil.copy(file, site)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        env = {name: value for name, value in os.environ.items() if name not in ("HOST", "BACKUPS")}
        run = subprocess.Popen([sys.executable, "-u", "server.py"], cwd=site, env={**env, "PORT": str(port)},
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(run.stdout.close)
        self.addCleanup(run.wait)
        self.addCleanup(run.kill)
        stop = threading.Timer(40, run.kill)  # never a test that hangs
        stop.start()
        self.addCleanup(stop.cancel)
        said = [run.stdout.readline() for _ in range(2)]
        self.assertTrue(said[0].startswith("Open http") and said[1].startswith("Backup made: "), said)
        self.assertEqual(len(list((site.parent / "site-backups").iterdir())), 1)
        # new code that doesn't start, with its mistake where "import server" can't see it: the version before stays up
        code = (site / "server.py").read_text(encoding="utf-8")
        for change, answer in (("    users_db.connect().execute('CREATE TABLE refused (x)')\n    a_name_nobody_knows\n", "The code changed but doesn't start"), ("", "The code changed: restarting")):
            (site / "server.py").write_text(code.replace("    users_db.init()\n", "    users_db.init()\n" + change) + "\n", encoding="utf-8")
            line = run.stdout.readline()
            while line and not line.startswith("The code"):
                line = run.stdout.readline()
            self.assertTrue(line.startswith(answer), line)
            status = None
            for _ in range(50):  # it takes a moment to come back
                with contextlib.suppress(OSError, http.client.HTTPException), \
                        contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as con:
                    con.request("GET", "/api/me")
                    status = con.getresponse().status
                    break
                time.sleep(.1)
            self.assertEqual(status, 200)
            with contextlib.closing(sqlite3.connect(site / "users.db")) as con:  # and it hasn't touched your data
                self.assertEqual(con.execute("SELECT count(*) FROM sqlite_master WHERE name = 'refused'").fetchone()[0], 0)


class Build(TinyMuseum, unittest.TestCase):
    def test_whole_words_come_first(self):
        self.build({"Object ID": 1, "Title": "Catherine", "Is Highlight": "True"},
                   {"Object ID": 2, "Title": "A long title in which there are two sleeping cats"},
                   {"Object ID": 3, "Title": "Catalogue"}, {"Object ID": 4, "Title": "Dog"})
        found = lambda q: [w["id"] for w in server.search({"q": [q], "sort": ["best"]})["items"]]
        self.assertEqual(found("cat")[0], 2)
        self.assertEqual(sorted(found("cat")), [1, 2, 3])  # the others are still found
        self.assertEqual(found("cather"), [1])  # half typed

    def test_plurals_find_the_singular(self):
        self.build({"Object ID": 1, "Title": "Sword"}, {"Object ID": 2, "Title": "Swords"}, {"Object ID": 3, "Title": "Glas"},
                   {"Object ID": 4, "Title": "A"})
        found = lambda q: sorted(w["id"] for w in server.search({"q": [q]})["items"])
        self.assertEqual(found("swords"), [1, 2])
        self.assertEqual(found("as"), [])  # too short to be a plural

    def test_the_last_s_of_a_name_stays(self):
        self.build({"Object ID": 1, "Title": "Razor", "Tags": "Dega"}, {"Object ID": 2, "Title": "Dancer", "Artist Display Name": "Edgar Degas"},
                   {"Object ID": 3, "Title": "Dres"}, {"Object ID": 4, "Title": "Dress"})
        found = lambda q: [w["id"] for w in server.search({"q": [q]})["items"]]
        self.assertEqual(found("degas"), [2])
        self.assertEqual(found("dress"), [4])

    def test_the_department_and_other_spellings_are_found(self):
        self.build({"Object ID": 1, "Title": "Bowl", "Department": "Egyptian Art"}, {"Object ID": 2, "Title": "Egyptian Court"},
                   {"Object ID": 3, "Title": "Armor"}, {"Object ID": 4, "Title": "Mask", "Department": "Arts of Africa"})
        found = lambda q: [w["id"] for w in server.search({"q": [q], "sort": ["best"]})["items"]]
        self.assertEqual(found("egyptian"), [2, 1])  # the title counts more
        self.assertEqual(found("egyptian bowl"), [1])
        self.assertEqual(found("armour"), [3])
        self.assertEqual(found("african"), [4])
        accents = "e\u0301"  # é as two characters, as a Mac's file names have it
        self.assertEqual(server.words_of(f"C{accents}zanne ẹ́rọ̀"), [f"C{accents}zanne", "ẹ́rọ̀"])

    def test_every_mix_of_words_filters_and_order(self):
        works = [{"Object ID": i, "Title": title, "Department": department, "Object Begin Date": year, "Object End Date": year,
                  "Object Date": year, "Is Highlight": str(i % 2 == 0)}
                 for i, (title, department, year) in enumerate(itertools.product(("Cat", "Dog"), ("Asian Art", "Photographs"), (1650, 1889)), 1)]
        self.build(*works)
        taste = f'{server.ABOUT_THE_ART} : ("Cat" OR "Dog")'
        for q, dept, years, hl, (sort, match) in itertools.product(
                ("", "cat", "cats 1889", "19th century cat", "asian"), ("", "Asian Art"), (("", ""), ("1800", "1900")), ("0", "1"),
                (("best", None), ("old", None), ("new", None), ("shuffle", None), ("foryou", taste))):
            with self.subTest(q=q, dept=dept, years=years, hl=hl, sort=sort, match=match):
                p = {"q": [q], "dept": [dept], "from": [years[0]], "to": [years[1]], "hl": [hl], "sort": [sort]}
                want = {w["Object ID"] for w in works
                        if ("cat" not in q or w["Title"] == "Cat") and ("1889" not in q and "19th" not in q or w["Object Date"] == 1889)
                        and (q != "asian" or w["Department"] == "Asian Art") and (not dept or w["Department"] == dept)
                        and (not years[0] or w["Object Date"] == 1889) and (hl == "0" or w["Is Highlight"] == "True")}
                found = server.search(p, match, boost=["Asian Art"] if match else ())
                self.assertEqual({w["id"] for w in found["items"]}, want)
                self.assertEqual(found["total"], len(want))

    def test_an_empty_search_says_what_would_find_something(self):
        self.build({"Object ID": 1, "Title": "Vase", "Department": "Asian Art"}, {"Object ID": 2, "Title": "Vase", "Department": "Asian Art"})
        wider = lambda q, dept: server.wider({"q": [q], "hl": ["1"], "dept": [dept]})
        self.assertEqual(wider("vase", "Asian Art"), {"hl": 2})
        self.assertEqual(wider("vase", "Photographs"), {"all": 2})
        self.assertEqual(wider("picasso", "Photographs"), {})

    def test_years_and_centuries_are_found(self):
        dates = [("1889", 1889, 1889), ("19th century", 1800, 1899), ("18th century", 1700, 1800), ("5th century BCE", -500, -401)]
        self.build(*({"Object ID": i, "Title": "Vase", "Object Date": date, "Object Begin Date": y0, "Object End Date": y1}
                     for i, (date, y0, y1) in enumerate(dates, 1)))
        found = lambda q: sorted(w["id"] for w in server.search({"q": [q]})["items"])
        self.assertEqual(found("vase 1889"), [1])
        self.assertEqual(found("19th century"), [1, 2])
        self.assertEqual(found("18th-century vase"), [3])
        self.assertEqual(found("5th century BC vase"), [4])
        self.assertEqual(found("5th century B.C.E."), [4])
        self.assertEqual(found("19th century sword"), [])
        self.assertEqual(found("0th century"), [])  # nonsense, not a crash
        self.assertEqual(found("vase XIXe siècle"), [1, 2])
        self.assertEqual(found("19e siecle"), [1, 2])
        self.assertEqual(found("Ve siècle av. J.-C."), [4])
        for roman, n in (("i", 1), ("iv", 4), ("ix", 9), ("xiv", 14), ("xviii", 18), ("xix", 19)):
            self.assertEqual(server.century_of(f"{roman}e siècle")[1], n * 100)

    def test_a_period_has_what_was_made_in_it(self):
        years = [(1800, 1900), (1900, 1900), (1890, 1910), (0, 0), (600, 0), (-100, 0), (1, 50)]  # (600, 0) = "after 600"
        self.build(*({"Object ID": i, "Title": "Vase", "Object Begin Date": y0, "Object End Date": y1} for i, (y0, y1) in enumerate(years, 1)))
        found = lambda q="", first="", last="": sorted(w["id"] for w in server.search({"q": [q], "from": [first], "to": [last]})["items"])
        self.assertEqual(found(first="1900"), [2, 3])  # the 19th century ended there
        self.assertEqual(found("20th century"), [2, 3])  # typed or chosen: the same works
        self.assertEqual(found(first="1800", last="1900"), [1, 3])
        self.assertEqual(found("19th century"), [1, 3])
        self.assertEqual(found(first="0", last="1000"), [5, 7])  # not the undated one: there's no year 0
        self.assertEqual(found(last="0"), [6])

    def test_newest_first_is_the_last_begun(self):
        years = [(1800, 1999), (1950, 1950), ("", ""), (1990, 1990), (1990, 1960)]  # the last one: the Met's mistake
        self.build(*({"Object ID": i, "Title": "Vase", "Object Begin Date": y0, "Object End Date": y1} for i, (y0, y1) in enumerate(years, 1)))
        order = lambda sort: [w["id"] for w in server.search({"q": [""], "sort": [sort]})["items"]]
        self.assertEqual(order("new"), [4, 5, 2, 1, 3])
        self.assertEqual(order("old"), [1, 2, 4, 5, 3])  # without a year: last both ways

    def test_the_feed_and_the_suggestions_know_whole_names(self):
        kinds = ([("W. Duke, Sons & Co.|Knapp & Company", "India (Rajasthan, Sirohi)", "Women|Men")] * 2
                 + [("Anonymous, British, 19th century", "", "Women")] * 3 + [("Hobbs, Brockunier and Company", "", "")] + [("", "", "")] * 6)
        self.build(*({"Object ID": i, "Title": "Card", "Artist Display Name": artist, "Culture": culture, "Tags": tags}
                     for i, (artist, culture, tags) in enumerate(kinds, 1)))
        works = server.arts(range(1, 6))
        liked = server.taste([(w, 1) for w in works])
        self.assertEqual(set(liked), {"W. Duke, Sons & Co.", "Knapp & Company", "India (Rajasthan, Sirohi)", "Women", "Men"})
        self.assertEqual(server.reason(works[4], ["Men", "Women"]), "Women")  # "Men" is in "Women", but not as a word
        self.assertEqual(server.suggest("duke"), ["W. Duke, Sons & Co."])
        self.assertEqual(server.suggest("sons"), ["W. Duke, Sons & Co."])
        self.assertEqual(server.suggest("british"), [])  # not an artist
        self.assertEqual(server.suggest("brockunier"), ["Hobbs, Brockunier and Company"])  # one maker, with a comma
        self.assertEqual((works[0]["makers"], works[0]["artist"]), (["W. Duke, Sons & Co.", "Knapp & Company"], "W. Duke, Sons & Co., Knapp & Company"))
        self.assertIn("credited to Hobbs, Brockunier and Company.", server.arts([6])[0]["about"])

    def test_french_words_are_found(self):
        self.build({"Object ID": 1, "Title": "Sword"}, {"Object ID": 2, "Title": "Two swords"}, {"Object ID": 3, "Title": "Black cat", "Culture": "Japan"},
                   {"Object ID": 4, "Title": "Tissue box"}, {"Object ID": 5, "Title": "Textile"})
        found = lambda q: sorted(w["id"] for w in server.search({"q": [q]})["items"])
        self.assertEqual(found("épée"), [1, 2])
        self.assertEqual(found("Épées"), [1, 2])
        self.assertEqual(found("e\u0301pe\u0301e"), [1, 2])  # accents that are a character of their own
        self.assertEqual(found("le chat noir japonais"), [3])
        self.assertEqual(found("tissue"), [4])  # an English word is only itself

    def test_old_worlds_are_where_the_met_keeps_them(self):
        old = {"Department": "Greek and Roman Art"}
        self.build({"Object ID": 1, "Title": "Jar", "Culture": "Greek, Attic", **old}, {"Object ID": 2, "Title": "Coin", "Culture": "Roman", **old},
                   {"Object ID": 3, "Title": "Greek girls", "Culture": "American"}, {"Object ID": 4, "Title": "Vase with romantic scenes"},
                   {"Object ID": 5, "Title": "Cat", "Department": "Egyptian Art"}, {"Object ID": 6, "Title": "Field Armor", "Department": "Arms and Armor"},
                   {"Object ID": 7, "Title": "Map of Ancient Rome"}, {"Object ID": 8, "Title": "Bust", "Culture": "Roman", "Is Highlight": "True", **old})
        found = lambda q: sorted(w["id"] for w in server.search({"q": [q]})["items"])
        self.assertEqual([found(q) for q in ("Ancient Greece", "grèce antique", "ancient greek jar", "ancient rome", "map of ancient rome", "greece and rome", "égypte ancienne", "suits of armour")],
                         [[1], [1], [1], [2, 7, 8], [7], [1, 2, 8], [5], [6]])
        best = server.search({"q": ["ancient rome"], "sort": ["best"], "seed": ["7"]})["items"]
        self.assertEqual((best[0]["id"], len(best)), (8, 3))  # the masterpiece first

    def test_an_artist_the_met_keeps_to_itself(self):
        hidden = {"Is Public Domain": "False"}
        self.build({"Object ID": 1, "Title": "Boat", "Artist Display Name": "Claude Monet"},
                   {"Object ID": 2, "Title": "Horse", "Artist Display Name": "Rosa Bonheur"},
                   *({"Object ID": 10 + n, "Artist Display Name": "Claude Monet|Pablo Picasso",
                      "Artist Alpha Sort": "Monet, Claude|Picasso, Pablo", **hidden} for n in range(3)),
                   *({"Object ID": 30 + n, "Artist Display Name": "Roullier Galleries", "Artist Alpha Sort": "Roullier Galleries", **hidden} for n in range(3)),
                   {"Object ID": 20, "Artist Display Name": "Rosa Bonheur", "Artist Alpha Sort": "Bonheur, Rosa", **hidden})
        def told(q, **more):
            return server.withheld({"q": [q], **more})
        self.assertEqual(told("monet"), {"artist": "Claude Monet", "works": 3})
        self.assertEqual(told("Pablo PICASSO"), {"artist": "Pablo Picasso", "works": 3})
        self.assertEqual(server.suggest("picas"), ["Pablo Picasso"])
        self.assertEqual(server.suggest("claude mon"), ["Claude Monet"])  # here and withheld: once
        self.assertEqual(server.museum_spelling("pablo picasso"), "Pablo Picasso")
        for q in ("pablo", "bonheur", "picasso boat", "horse", "galleries", ""):  # a first name, one work only, not a name
            self.assertIsNone(told(q), q)
        self.assertEqual(told("roullier galleries")["works"], 3)
        self.assertIsNone(told("monet", dept=["Asian Art"]))  # the filter may be why

    def test_a_famous_name_with_a_mistake(self):
        self.build({"Object ID": 1, "Title": "Rain"},
                   *({"Object ID": 10 + n, "Artist Display Name": "Pablo Picasso|Marc Chagall|Théodore Rousseau",
                      "Artist Alpha Sort": "Picasso, Pablo|Chagall, Marc|Rousseau, Théodore", "Is Public Domain": "False"} for n in range(20)))
        for typed, meant in (("picaso", "picasso"), ("Pikasso", "picasso"), ("pablo picaso", "pablo picasso"), ("shagall", "chagall"), ("trousseaux", ""), ("rain", "")):
            self.assertEqual(server.withheld_meant(typed, ""), meant, typed)
        self.assertEqual(server.withheld_meant("picaso", "picassos"), "picasso")  # the closest one

    def test_a_rebuild_keeps_the_image_links(self):
        self.build({"Object ID": 1}, {"Object ID": 2})
        with contextlib.closing(server.connect()) as con, con:
            con.executemany("INSERT INTO images VALUES (?, 's', 'l', '[]')", [(1,), (2,)])
        self.build({"Object ID": 2}, {"Object ID": 3})  # work 1 left the collection
        with contextlib.closing(server.connect()) as con:
            self.assertEqual([tuple(r) for r in con.execute("SELECT * FROM images")], [(2, "s", "l", "[]")])

    def test_a_met_db_from_before_is_built_again(self):
        self.assertFalse(server.build_db.up_to_date())  # none yet
        self.assertFalse(server.build_db.DB.exists())  # and asking didn't make an empty one
        self.build({"Object ID": 1})
        self.assertTrue(server.build_db.up_to_date())
        with contextlib.closing(server.connect()) as con:
            con.execute("PRAGMA user_version = 0")
        self.assertFalse(server.build_db.up_to_date())

    def test_only_public_domain_works_from_a_whole_csv(self):
        self.build({"Object ID": 1, "Title": "Vase"}, {"Object ID": 2, "Title": "Vase", "Is Public Domain": "False"})
        server.build_db.CSV.write_text("version https://git-lfs.github.com/spec/v1")  # cloned without Git LFS
        with self.assertRaisesRegex(SystemExit, "git lfs pull"):
            server.build_db.build()
        self.assertEqual([w["id"] for w in server.search({"q": ["vase"]})["items"]], [1])

    def test_a_broken_old_database_does_not_stop_a_rebuild(self):
        server.build_db.DB.write_bytes(b"not a database, just some text" * 100)
        self.build({"Object ID": 1, "Title": "Vase"})
        self.assertEqual(server.search({"q": ["vase"]})["total"], 1)


class Base(unittest.TestCase):
    def setUp(self):
        users_db.wrong_codes.clear()
        users_db.said_lately.clear()
        users_db.asked_lately.clear()
        users_db.named_lately.clear()
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        tmp = Path(folder.name)
        # put back by a cleanup, not tearDown: those run last-in first-out, so after the ones that stop a test's server
        # and browser. In tearDown, their last requests went into your real logs/
        for name, value in (("DB_PATH", tmp / "u.db"), ("UPLOADS", tmp / "up"), ("AUDIT_LOG", tmp / "logs" / "a.log"),
                            ("MIN_FREE", 0)):  # the tests don't need 5 GB
            patch = mock.patch.object(users_db, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        users_db.same_lines.clear()
        users_db.init()
        users_db.signup("alice", "alicepassword")
        users_db.signup("bob", "bobpassword1")
        self.alice, self.bob = 1, 2

    def serve(self, handler=server.Handler):
        """A real server on a free port, until the test ends."""
        httpd = server.Server(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()  # 0.01: shutdown() waits that long
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd

    def assertRefused(self, code, fn, *args):
        with self.assertRaises(Bad) as caught:
            fn(*args)
        self.assertEqual(caught.exception.code, code)


class Auth(Base):
    def test_login(self):
        token = users_db.login("ALICE", "alicepassword")  # usernames ignore case
        self.assertEqual(users_db.user_of(token), self.alice)
        self.assertRefused(401, users_db.login, "alice", "wrong-password")
        self.assertRefused(401, users_db.login, "nobody", "whatever123")

    def test_db_never_holds_the_real_token(self):
        token = users_db.login("alice", "alicepassword")
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            stored = [r[0] for r in con.execute("SELECT token FROM sessions")]
        self.assertNotIn(token, stored)

    def test_change_password_logs_out_other_devices(self):
        other = users_db.login("alice", "alicepassword")
        self.assertRefused(403, users_db.change_password, self.alice, "wrong", "newpassword1")
        new = users_db.change_password(self.alice, "alicepassword", "newpassword1")
        self.assertIsNone(users_db.user_of(other))
        self.assertEqual(users_db.user_of(new), self.alice)
        users_db.login("alice", "newpassword1")

    def test_a_deleted_account_leaves_nothing(self):
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.add_pic(self.alice, cid, PNG)
        users_db.add_art(self.alice, cid, 1)
        users_db.set_avatar(self.alice, PNG)
        users_db.record_view(self.alice, 1)
        users_db.hide(self.alice, 2)
        users_db.add_artist(self.alice, "Hokusai")
        users_db.add_poem(self.alice, "Blue", "The sea")
        users_db.mfa_confirm(self.alice, users_db.totp_code(users_db.mfa_start(self.alice, "alicepassword"), int(time.time()) // 30))
        self.assertRefused(403, users_db.delete_account, self.alice, "wrong")
        users_db.delete_account(self.alice, "alicepassword")
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])
        self.assertRefused(404, users_db.profile, "alice", None)
        users_db.delete_account(self.bob, "bobpassword1")
        with contextlib.closing(users_db.connect()) as con:
            tables = [name for name, in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            self.assertEqual({t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}, dict.fromkeys(tables, 0))
        users_db.signup("carol", "a long password")  # with alice's old id: she mustn't find alice's things

    def test_a_deleted_picture_leaves_the_disk(self):
        cid = users_db.create_collection(self.alice, "A", "")
        first = users_db.add_pic(self.alice, cid, PNG)
        users_db.add_pic(self.alice, cid, PNG)
        users_db.delete_pic(self.alice, first)
        self.assertEqual(len(list(users_db.UPLOADS.iterdir())), 1)
        users_db.delete_collection(self.alice, cid)
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])

    def test_a_stolen_hash_is_slow_to_guess(self):
        with mock.patch.object(users_db.hashlib, "scrypt", wraps=users_db.hashlib.scrypt) as scrypt:
            users_db.signup("carol", "the same phrase")
            users_db.signup("david", "the same phrase")
            users_db.change_password(self.alice, "alicepassword", "the same phrase")
            users_db.change_password(self.bob, "bobpassword1", "the same phrase")
        self.assertGreaterEqual(min(call.kwargs["n"] for call in scrypt.call_args_list), 2**14)
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual(len({salt for salt, in con.execute("SELECT salt FROM users")}), 4)  # else one guess tries everybody's

    def test_audit_log_is_json_lines(self):
        users_db.audit("login_failed", "alice", "127.0.0.1")
        line = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
        self.assertEqual((line["event"], line["user"], line["ip"]), ("login_failed", "alice", "127.0.0.1"))
        self.assertNotIn("ua", line)  # no request (a script calling audit directly): no ua key

    def test_a_scan_shows_and_the_logins_stay(self):
        now = time.time()
        with mock.patch.object(users_db.time, "time", return_value=now):  # one minute, on a slow computer too
            for i in range(200):
                users_db.audit("unknown_path", None, "6.6.6.6", path=f"/{i}")
                users_db.audit("login_throttled", f"name{i}", "6.6.6.6")  # a new name isn't a new thing
            users_db.audit("unknown_path", None, "7.7.7.7", path="/")  # another address, another account: counted apart
            users_db.audit("login", "alice", "6.6.6.6")
        with mock.patch.object(users_db.time, "time", return_value=now + 60):
            users_db.audit("unknown_path", None, "6.6.6.6", path="/again")
        lines = [json.loads(line) for line in users_db.AUDIT_LOG.read_text().splitlines()]
        count = lambda event, ip: sum((line["event"], line["ip"]) == (event, ip) for line in lines)
        self.assertEqual([count("unknown_path", "6.6.6.6"), count("login_throttled", "6.6.6.6"), count("unknown_path", "7.7.7.7"),
                          count("login", "6.6.6.6")], [61, 60, 1, 1])

    def test_audit_log_has_the_user_agent(self):
        users_db.request.ua = "curl/8.7.1"
        try:
            users_db.audit("login_failed", "alice", "127.0.0.1")
        finally:
            users_db.request.ua = None
        self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["ua"], "curl/8.7.1")


class FakeRequest(server.Handler):
    """A Handler without a socket: answer() writes into a buffer."""
    def __init__(self, path, command="GET", body=b""):
        self.path, self.command, self.headers = path, command, {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.client_address, self.request_version, self.requestline = ("10.0.0.5", 1), "HTTP/1.0", f"{command} {path}"
        self.close_connection = True  # what parse_request sets for HTTP/1.0
        self.wfile = io.BytesIO()

    def status(self):
        return int(self.wfile.getvalue().split(b" ", 2)[1])


class HandlerLogs(Base):
    def setUp(self):
        super().setUp()
        users_db.AUDIT_LOG.touch()

    def last_line(self):
        return json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])

    def answer_to(self, path, body):
        """alice posts this body."""
        fake = FakeRequest(path, "POST", body)
        fake.answer(lambda u, _: fake.post(u, self.alice))
        return fake

    def test_unknown_path_is_logged(self):
        fake = FakeRequest("/.env")
        fake.answer(fake.get)
        line = self.last_line()
        self.assertEqual((fake.status(), line["event"], line["path"], line["ip"]), (404, "unknown_path", "/.env", "10.0.0.5"))

    def test_a_scanner_that_posts_is_logged_too(self):
        for uid in (None, self.alice):
            fake = FakeRequest("/wp-login.php", "POST", b"log=admin&pwd=admin")
            fake.answer(lambda u, _: fake.post(u, uid))
            line = self.last_line()
            self.assertEqual((fake.status(), line["event"], line["method"], line["path"]),
                             (404, "unknown_path", "POST", "/wp-login.php"))

    def test_the_session_is_found_among_other_cookies(self):
        fake = FakeRequest("/")
        for cookies, token in (("sid=abc-_1", "abc-_1"), ('theme={"dark":true}; sid=abc; x=1', "abc"), ("a=1;sid=abc", "abc"),
                               ("mysid=abc", None), ("a=sid=abc", None), ("sid=", None), ("", None)):
            fake.headers = {"Cookie": cookies}
            self.assertEqual(fake.token(), token, cookies)

    def test_the_right_password_without_the_code_is_logged(self):
        self.addCleanup(server.fails.clear)
        users_db.mfa_confirm(self.alice, users_db.totp_code(users_db.mfa_start(self.alice, "alicepassword"), int(time.time()) // 30))
        fake = FakeRequest("/api/login", "POST", b'{"username": "alice", "password": "alicepassword"}')
        fake.answer(fake.post)
        self.assertEqual((fake.status(), self.last_line()["event"]), (401, "mfa_asked"))

    def test_an_export_is_logged_and_a_look_at_it_is_not(self):
        for method, logged in (("HEAD", False), ("GET", True)):
            fake = FakeRequest("/api/export", method)
            fake.answer(lambda u, _: fake.get(u, self.alice))
            self.assertEqual(fake.status(), 200)
            self.assertEqual("data_exported" in users_db.AUDIT_LOG.read_text(), logged)

    def test_login_tries_sent_at_once_are_still_throttled(self):
        server.fails.clear()
        body = json.dumps({"username": "alice", "password": "wrong-password"}).encode()
        requests = [FakeRequest("/api/login", "POST", body) for _ in range(12)]
        threads = [threading.Thread(target=r.answer, args=(r.post,)) for r in requests]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(r.status() for r in requests)
        self.assertEqual(codes, [401] * server.MAX_FAILS + [429] * (12 - server.MAX_FAILS))
        server.fails.clear()

    def test_broken_text_is_a_bad_request_not_a_crash(self):
        self.addCleanup(server.fails.clear)
        for body in (b'{"username": "alice", "password": "\\ud800 long enough"}', b'{"username": "\\ud800"}',
                     b'{"bio": ' + b"[" * 250_000):
            server.fails.clear()
            r = FakeRequest("/api/login", "POST", body)
            r.answer(r.post)
            self.assertEqual(r.status(), 400)

    def test_requests_are_as_big_as_they_need_to_be(self):
        status = lambda path, size: self.answer_to(path, b"x" * size).status()
        self.assertEqual(status("/api/login", server.MAX_FORM + 1), 413)  # Python needs 30 times its size to unpack it
        longest = json.dumps({"order": [f"art:{n}" for n in range(900_000, 900_000 + users_db.MAX_SAVES)]}).encode()
        self.assertLess(len(longest), server.MAX_FORM)
        cid = users_db.create_collection(self.alice, "A", "")
        for path in ("/api/avatar", f"/api/collections/{cid}/pics"):
            self.assertEqual(status(path, server.MAX_FORM + 1), 415)  # read: only not a picture
            self.assertEqual(status(path, users_db.MAX_UPLOAD + 1), 413)
        sound = FakeRequest("/api/recordings", "POST", b"")
        sound.headers["Content-Length"] = str(users_db.MAX_SOUND + 1)
        sound.answer(lambda u, _: sound.post(u, self.alice))
        self.assertEqual(sound.status(), 413)
        logged = [json.loads(line) for line in users_db.AUDIT_LOG.read_text().splitlines()]  # refused before it's read, but not in silence
        self.assertEqual([e["reason"] for e in logged if e["event"] == "upload_rejected"][-1], "Recordings must be under 20 MB")
        self.assertEqual(sum(e.get("reason") == "Pictures must be under 5 MB" for e in logged), 2)

    def test_half_a_picture_is_not_a_picture(self):
        cid = users_db.create_collection(self.alice, "A", "")
        fake = FakeRequest(f"/api/collections/{cid}/pics", "POST", PNG)
        fake.headers["Content-Length"] = str(len(PNG) + 1000)  # the tab was closed before the rest
        fake.answer(lambda u, _: fake.post(u, self.alice))
        self.assertEqual((fake.status(), list(users_db.UPLOADS.iterdir())), (400, []))

    def test_numbers_too_big_for_the_database_are_refused(self):
        self.assertEqual(self.answer_to("/api/view", b'{"art_id": 99999999999999999999999}').status(), 400)
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.add_art(self.alice, cid, 5, 10**30)
        self.assertEqual(users_db.collection(cid, self.alice)["items"][0]["position"], 1)

    def test_a_lost_connection_is_not_a_server_error(self):
        for problem in (BrokenPipeError(), ConnectionResetError(), socket.timeout(), ssl.SSLEOFError()):
            fake = FakeRequest("/api/me")
            fake.close_connection = False
            fake.wfile = types.SimpleNamespace(write=mock.Mock(side_effect=problem))
            fake.answer(fake.get)
            self.assertTrue(fake.close_connection)
        self.assertNotIn("server_error", users_db.AUDIT_LOG.read_text())

    def test_a_big_answer_goes_out_in_pieces(self):
        # the 30 s limit is for one write: a 5 MB picture in one go needs 170 KB/s, in pieces 2 KB/s
        fake, pieces = FakeRequest("/"), []
        fake.wfile = types.SimpleNamespace(write=pieces.append)
        fake.send(200, b"x" * 200_000, "image/png")
        self.assertEqual(b"".join(pieces).count(b"x" * 200_000), 1)
        self.assertLessEqual(max(map(len, pieces)), 65536)

    def test_a_malformed_request_is_answered_and_logged(self):
        httpd = self.serve()
        for request, status in ((b"GET http://[bad/ HTTP/1.1\r\n", 400),
                                (b"POST /api/login HTTP/1.1\r\nOrigin: http://[bad\r\n", 403),
                                (b"POST /api/login HTTP/1.1\r\nContent-Length: \xb2\r\n", 400)):
            with socket.create_connection(httpd.server_address, timeout=5) as sock:
                sock.sendall(request + b"Host: x\r\n\r\n")
                self.assertTrue(sock.recv(65536).startswith(b"HTTP/1.1 %d " % status), request)
        access = users_db.AUDIT_LOG.with_name("access.log").read_text().splitlines()
        self.assertEqual(len(access), 3)  # a probe leaves a trace
        self.assertIn('"blocked_origin"', users_db.AUDIT_LOG.read_text())

    def test_only_our_own_pages_may_post(self):
        httpd = self.serve()
        def status(origin):
            con = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
            con.request("POST", "/api/logout", b"{}", {"Host": "art:1", **({"Origin": origin} if origin else {})})
            code = con.getresponse().status
            con.close()
            return code
        for https, allowed in ((False, {"http://art:1", "https://art:1", None}),  # https: behind nginx
                               (True, {"https://art:1", None})):                  # None: curl, not a browser
            with mock.patch.object(server, "HTTPS", https):
                for origin in ("http://art:1", "https://art:1", None, "https://evil", "null", "https://art:1.evil", "ftp://art:1"):
                    self.assertEqual(status(origin), 200 if origin in allowed else 403, (https, origin))

    def test_own_logins_dont_buy_more_guesses_at_others(self):
        # password spraying: guess at 4 people, log in to your own account to reset the count, again
        server.fails.clear()
        def login(name, password):
            fake = FakeRequest("/api/login", "POST", json.dumps({"username": name, "password": password}).encode())
            fake.answer(fake.post)
            return fake.status()
        codes = []
        for n in range(12):
            codes.append(login(f"victim{n}", "Summer2026!"))
            if n % 4 == 3:
                login("alice", "alicepassword")
        self.assertEqual(codes.count(401), server.MAX_FAILS)
        self.assertEqual(codes.count(429), 12 - server.MAX_FAILS)
        server.fails.clear()
        self.assertEqual({login("alice", "alicepassword") for _ in range(8)}, {200})  # right ones never add up
        self.assertEqual(server.fails, {})

    def test_strangers_cant_lock_the_owner_out(self):
        def login(ip, password, name="alice"):
            r = FakeRequest("/api/login", "POST", json.dumps({"username": name, "password": password}).encode())
            r.client_address = (ip, 1)
            users_db.request.ip = ip  # what handle_one_request does
            r.answer(r.post)
            return r.status()
        server.fails.clear()
        self.addCleanup(server.fails.clear)
        self.addCleanup(setattr, users_db.request, "ip", None)
        self.assertEqual(login("10.0.0.1", "alicepassword"), 200)  # her own computer
        self.assertEqual(login("10.0.0.2", "alicepassword"), 200)  # then her phone: the computer is still logged in
        self.assertEqual([login(f"6.6.6.{i}", "guess-number-x") for i in range(7)], [401] * 5 + [429] * 2)
        self.assertEqual(login("10.0.0.1", "alicepassword"), 200)  # she still gets in
        self.assertEqual(login("6.6.6.99", "alicepassword"), 429)  # a new address doesn't
        self.assertEqual([login("10.0.0.1", "guess-number-x") for _ in range(6)], [401] * 5 + [429])  # hers has a limit too
        server.fails.clear()
        for typed in ("alice from 10.0.0.1", "10.0.0.1:alice", "@10.0.0.1:alice"):  # a name that looks like her key
            for i in range(5):
                login(f"6.6.7.{i}", "guess-number-x", typed)
            server.fails = {k: v for k, v in server.fails.items() if not k.startswith("ip:")}
        self.assertEqual(login("10.0.0.1", "alicepassword"), 200)

    def test_a_stolen_session_cant_guess_the_password_without_limit(self):
        server.fails.clear()
        token = users_db.login("alice", "alicepassword")
        codes = []
        for path, body in [("/api/password", {"old": "guess-one!", "new": "a fine new phrase"})] * 5 + [
                ("/api/account/delete", {"password": "guess-six!"})]:
            fake = FakeRequest(path, "POST", json.dumps(body).encode())
            fake.answer(lambda u, uid: fake.post(u, self.alice))
            codes.append(fake.status())
        self.assertEqual(codes, [403] * 5 + [429])
        self.assertEqual(users_db.user_of(token), self.alice)  # nothing changed, account still there
        server.fails.clear()

    def test_server_error_is_logged_without_details(self):
        fake = FakeRequest("/api/boom")
        with contextlib.redirect_stderr(io.StringIO()):  # the terminal line isn't the point here
            fake.answer(lambda u, uid: 1 / 0)
        line = self.last_line()
        self.assertEqual((fake.status(), line["event"], line["error"]), (502, "server_error", "ZeroDivisionError"))
        self.assertNotIn(b"division", fake.wfile.getvalue())  # the browser gets no details


class Rules(Base):
    """The small rules nobody sees until one breaks."""
    def setUp(self):
        super().setUp()
        self.addCleanup(server.fails.clear)
        self.addCleanup(server.signups.clear)
        self.address = self.serve().server_address

    def ask(self, method, path, form=None, cookie=""):
        """(status, headers, answer), as a browser gets them."""
        with contextlib.closing(http.client.HTTPConnection(*self.address, timeout=5)) as con:
            con.request(method, path, json.dumps(form) if form else None, {"Cookie": cookie})
            r = con.getresponse()
            return r.status, r.headers, r.read()

    def events(self):
        return [json.loads(line) for line in users_db.AUDIT_LOG.read_text().splitlines()]

    def test_the_login_cookie_is_locked_and_dies_with_the_session(self):
        alice = {"username": "alice", "password": "alicepassword"}
        for secure in "", "; Secure":
            with mock.patch.object(server, "SECURE", secure):
                cookie = self.ask("POST", "/api/login", alice)[1]["Set-Cookie"]
            self.assertTrue(cookie.endswith("; Path=/; HttpOnly; SameSite=Strict" + secure), cookie)
        sid = cookie.split(";")[0]
        _, headers, me = self.ask("GET", "/api/me", cookie=sid)
        self.assertEqual((json.loads(me)["username"], headers["Cache-Control"]), ("alice", "no-store"))
        self.assertIn("sid=; Max-Age=0", self.ask("POST", "/api/logout", cookie=sid)[1]["Set-Cookie"])
        self.assertEqual(self.ask("GET", "/api/me", cookie=sid)[2], b"null")  # a copy of the cookie is worth nothing now

    def test_with_a_certificate_the_cookies_are_secure(self):
        spec = importlib.util.spec_from_file_location("server_with_https", server.__file__)
        https = importlib.util.module_from_spec(spec)
        with mock.patch.object(Path, "exists", return_value=True):  # cert.pem and key.pem are there
            spec.loader.exec_module(https)
        self.assertEqual((https.SECURE, https.LOGGED_OUT[-8:]), ("; Secure", "; Secure"))

    def test_no_account_farms(self):
        with mock.patch.object(server, "MAX_SIGNUPS", 2):
            codes = [self.ask("POST", "/api/signup", {"username": f"robot{i}", "password": "a long password"})[0] for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual((self.events()[-1]["event"], self.events()[-1]["user"]), ("signup_throttled", "robot2"))

    def test_other_methods_are_logged(self):
        self.assertEqual(self.ask("DELETE", "/api/me")[0], 501)
        self.assertEqual((self.events()[-1]["event"], self.events()[-1]["method"]), ("bad_method", "DELETE"))

    def test_a_quiet_connection_is_closed(self):
        self.assertLessEqual(server.Handler.timeout, 60)  # a number: None waits for ever
        with mock.patch.object(server.Handler, "timeout", 0.2), socket.create_connection(self.address, timeout=5) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\n")  # half a request, then nothing
            self.assertEqual(sock.recv(1), b"")

    def test_a_login_from_a_new_address_says_so(self):
        self.addCleanup(setattr, users_db.request, "ip", None)
        for ip, new in ("10.0.0.5", False), ("10.0.0.5", False), ("10.0.0.6", True):
            fake = FakeRequest("/api/login", "POST", b'{"username": "alice", "password": "alicepassword"}')
            fake.client_address, users_db.request.ip = (ip, 1), ip
            fake.answer(fake.post)
            self.assertEqual((self.events()[-1]["event"], self.events()[-1]["new_ip"]), ("login", new))

    def test_one_request_asks_for_a_few_pictures(self):
        with mock.patch.object(server, "images", lambda ids, ip: ids):
            asked = self.ask("GET", "/api/images?ids=" + ",".join(map(str, range(1, 500))))[2]
        self.assertEqual(len(json.loads(asked)), server.MAX_IDS)

    def test_a_session_ends_after_its_days(self):
        token = users_db.login("alice", "alicepassword")
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE sessions SET expires = datetime('now', '-1 second')")
        self.assertIsNone(users_db.user_of(token))
        self.assertEqual(users_db.sessions(self.alice, token), [])

    def test_an_unknown_name_takes_as_long_as_a_wrong_password(self):
        for name in "alice", "nobody":  # else the time says which names exist
            with mock.patch.object(users_db, "hash_pw", wraps=users_db.hash_pw) as hashed:
                self.assertRefused(401, users_db.login, name, "wrong-password")
            self.assertEqual(hashed.call_count, 1, name)

    def test_an_app_code_is_for_now(self):
        secret, now = users_db.mfa_start(self.alice, "alicepassword"), 1_800_000_000
        with mock.patch.object(users_db.time, "time", return_value=now), contextlib.closing(users_db.connect()) as con, con:
            right = [step for step in range(-9, 10)
                     if users_db.totp_ok(con, self.alice, secret, users_db.totp_code(secret, now // users_db.TOTP_STEP + step))]
        self.assertEqual(right, [-1, 0, 1])  # a phone's clock may be 30 s off, not more

    def test_a_feed_reset_forgets_what_you_hid(self):
        users_db.hide(self.alice, 1)
        users_db.reset_feed(self.alice)
        self.assertEqual(users_db.hidden_works(self.alice), [])

    def test_a_new_collection_is_public(self):
        made = self.ask("POST", "/api/collections", {"name": "Cats"}, "sid=" + users_db.login("alice", "alicepassword"))[2]
        self.assertEqual(users_db.collection(json.loads(made)["id"], None)["name"], "Cats")  # the Save box doesn't say

    def test_only_the_last_views_are_kept(self):
        with mock.patch.object(users_db, "MAX_VIEWS", 3):
            for art in range(1, 8):
                users_db.record_view(self.alice, art)
        self.assertEqual(len(users_db.recent_views(self.alice)), 3)

    def test_every_answer_has_the_security_headers(self):
        picture = "/uploads/" + users_db.save_upload(PNG)
        for path in "/", "/api/me", picture, "/nothing":
            headers = self.ask("GET", path)[1]
            policy = headers["Content-Security-Policy"]
            self.assertTrue("default-src 'self';" in policy and "frame-ancestors 'none'" in policy and "unsafe" not in policy, policy)
            self.assertEqual([headers[name] for name in ("Referrer-Policy", "X-Content-Type-Options", "Strict-Transport-Security")],
                             ["same-origin", "nosniff", None])
        self.assertEqual(self.ask("GET", picture)[1].get_all("Cache-Control"), ["no-cache"])  # made private, it stops showing
        with mock.patch.object(server, "HTTPS", True):
            self.assertIn("max-age=", self.ask("GET", "/")[1]["Strict-Transport-Security"])

    def test_what_happens_to_an_account_is_logged(self):
        sid = lambda headers: headers["Set-Cookie"].split(";")[0]
        old = sid(self.ask("POST", "/api/login", {"username": "alice", "password": "alicepassword"})[1])
        new = sid(self.ask("POST", "/api/password", {"old": "alicepassword", "new": "a fine new phrase"}, old)[1])
        self.assertEqual([users_db.user_of(cookie[4:]) for cookie in (old, new)], [None, self.alice])
        codes = users_db.mfa_confirm(self.alice, users_db.totp_code(users_db.mfa_start(self.alice, "a fine new phrase"), int(time.time()) // 30))
        self.ask("POST", "/api/login", {"username": "alice", "password": "a fine new phrase", "code": codes[0]})
        self.assertEqual(self.ask("POST", "/api/account/delete", {"password": "not hers"}, new)[0], 403)
        self.assertEqual(sid(self.ask("POST", "/api/account/delete", {"password": "a fine new phrase"}, new)[1]), "sid=")
        self.assertEqual([(e["event"], e["user"]) for e in self.events()], [(event, "alice") for event in (
            "login", "password_changed", "recovery_code_used", "login", "account_delete_failed", "account_deleted")])

    def test_a_huge_request_is_one_short_line(self):
        long = b"\xff" * 60000  # was a line of 1 MB: 21 of them pushed everything else out of the log
        for path in b"/", b"/" + long:
            with socket.create_connection(self.address, timeout=5) as sock:
                sock.sendall(b"GET " + path + b" HTTP/1.1\r\nReferer: " + long + b"\r\nUser-Agent: " + long + b"\r\nConnection: close\r\n\r\n")
                while sock.recv(65536):
                    pass
        lines = users_db.AUDIT_LOG.with_name("access.log").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        for line, status in zip(lines, (200, 414)):  # what isn't in the log isn't answered
            self.assertLess(len(line), 40000)
            self.assertRegex(line, rf'^127\.0\.0\.1 - - \[[^]]+\] "GET /\S* HTTP/1\.1" {status} - "\S+" "\S+"$')

    def test_a_second_server_on_the_same_port_is_refused(self):
        with self.assertRaises(OSError) as caught:  # macOS alone lets it start
            server.Server(("0.0.0.0", self.address[1]), server.Handler).server_close()
        self.assertEqual(caught.exception.errno, server.errno.EADDRINUSE)

    def test_your_taste_is_on_your_own_profile_only(self):
        sid = "sid=" + users_db.login("alice", "alicepassword")
        for name, mine in ("alice", True), ("bob", False):
            profile = json.loads(self.ask("GET", "/api/profile/" + name, cookie=sid)[2])
            self.assertEqual(("taste" in profile, "recent" in profile), (mine, mine), name)

    def test_a_profile_has_its_limits(self):
        for name, bio in ("", ""), ("x" * 51, ""), ("Alice", "x" * 501):
            self.assertRefused(400, users_db.update_profile, self.alice, name, bio)


class ConnectionCap(Base):
    def test_one_address_cant_hold_every_thread(self):
        saved, server.MAX_CONNECTIONS = server.MAX_CONNECTIONS, 3
        httpd = self.serve()
        idle = [socket.create_connection(httpd.server_address) for _ in range(5)]  # open, send nothing
        try:
            time.sleep(0.3)
            closed = 0
            for sock in idle:
                sock.settimeout(0.2)
                try:
                    closed += sock.recv(1) == b""
                except socket.timeout:
                    pass  # still open: one of the 3 allowed
            self.assertEqual(closed, 2)
            self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["event"], "too_many_connections")
        finally:
            for sock in idle:
                sock.close()
            server.MAX_CONNECTIONS = saved


class Head(Base):
    def test_head_is_get_without_the_body(self):
        httpd = self.serve()
        answers = {}
        for method in ("GET", "HEAD"):
            with socket.create_connection(httpd.server_address, timeout=5) as sock:  # http.client hides a HEAD's body
                sock.sendall(method.encode() + b" / HTTP/1.1\r\nConnection: close\r\n\r\n")
                head, _, body = b"".join(iter(lambda: sock.recv(65536), b"")).partition(b"\r\n\r\n")
            answers[method] = [line for line in head.splitlines() if not line.startswith(b"Date")], body
        self.assertEqual(answers["HEAD"][0], answers["GET"][0])  # the same headers, its length too
        self.assertEqual(answers["HEAD"][1], b"")
        self.assertGreater(len(answers["GET"][1]), 0)
        log = users_db.AUDIT_LOG.read_text() if users_db.AUDIT_LOG.exists() else ""
        self.assertNotIn("bad_method", log)  # a HEAD isn't a probe
        con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
        con.request("PUT", "/")  # Python's own error page: it gets the security headers too
        r = con.getresponse()
        self.assertEqual((r.status, r.getheader("X-Content-Type-Options")), (501, "nosniff"))
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        con.close()

    def test_our_files_are_compressed_and_private_answers_are_not(self):
        httpd = self.serve()

        def get(path, **headers):
            con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
            con.request("GET", path, headers=headers)
            r = con.getresponse()
            body = r.read()
            con.close()
            return r, body

        plain, original = get("/app.js")
        packed, small = get("/app.js", **{"Accept-Encoding": "gzip, br"})
        self.assertIsNone(plain.getheader("Content-Encoding"))
        self.assertEqual(packed.getheader("Content-Encoding"), "gzip")
        self.assertEqual(gzip.decompress(small), original)
        again, body = get("/app.js", **{"Accept-Encoding": "gzip, br", "If-None-Match": packed.getheader("ETag")})
        self.assertEqual((again.status, body), (304, b""))
        icon, picture = get("/icon.png")
        self.assertEqual((icon.getheader("Content-Type"), picture[:4]), ("image/png", b"\x89PNG"))
        manifest, text = get("/manifest.json")
        self.assertEqual((manifest.status, json.loads(text)["start_url"]), (200, "/"))
        private, _ = get("/api/me", **{"Accept-Encoding": "gzip, br"})  # its size could leak what's in it
        self.assertIsNone(private.getheader("Content-Encoding"))
        with mock.patch.object(server, "search", lambda p: {"total": 99, "items": []}), \
             mock.patch.object(server, "feed", lambda p, uid: {"total": 99, "items": []}):
            public, small = get("/api/search?sort=best", **{"Accept-Encoding": "gzip"})  # the same for everyone
            self.assertEqual(json.loads(gzip.decompress(small))["total"], 99)
            for sort in ("foryou", "f%6Fryou", "following"):  # yours only
                private, _ = get("/api/search?sort=" + sort, **{"Accept-Encoding": "gzip"})
                self.assertIsNone(private.getheader("Content-Encoding"))


class AccessLog(Base):
    def test_a_log_that_cant_be_written_doesnt_stop_the_site(self):
        users_db.AUDIT_LOG.parent.rmdir()
        users_db.AUDIT_LOG.parent.write_text("a file where the folder should be")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            users_db.init()  # a restart works too
            users_db.audit("login_failed", "alice", "6.6.6.6")  # doesn't raise
        self.assertIn('"login_failed"', err.getvalue())  # the event isn't lost: it's in the terminal

    def test_a_dropped_connection_prints_no_traceback(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        try:
            for problem, silent in ((ConnectionResetError(), True), (ValueError("a real bug"), False)):
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    try:
                        raise problem
                    except Exception:
                        httpd.handle_error(None, ("10.0.0.1", 1))
                self.assertEqual(err.getvalue() == "", silent)
        finally:
            httpd.server_close()

    def test_only_the_server_can_read_the_db_and_uploads(self):
        mode = lambda path: path.stat().st_mode & 0o777
        users_db.DB_PATH.chmod(0o644)  # like a db made before this
        users_db.init()
        self.assertEqual([mode(p) for p in (users_db.DB_PATH, users_db.UPLOADS, users_db.AUDIT_LOG.parent)], [0o600, 0o700, 0o700])

    def test_every_request_is_one_combined_line(self):
        httpd = self.serve()
        for raw in (b'GET /nothing?q=1%27%20OR%201=1 HTTP/1.1\r\nUser-Agent: sqlmap/1.8\r\nReferer: x"y\r\n\r\n',
                    b'GET /a"b\x01 HTTP/1.1\r\n\r\n'):  # a quote and a control character: must stay one line
            with socket.create_connection(httpd.server_address) as sock:
                sock.sendall(raw)
                sock.recv(65536)
        time.sleep(0.2)
        lines = users_db.AUDIT_LOG.with_name("access.log").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        # what Wazuh's "web-accesslog" decoder expects: ip - - [date] "request" status size "referer" "agent"
        self.assertRegex(lines[0], r'^127\.0\.0\.1 - - \[\d\d/\w{3}/\d{4}:\d\d:\d\d:\d\d \+0000\] '
                                   r'"GET /nothing\?q=1%27%20OR%201=1 HTTP/1\.1" 404 - "x\\"y" "sqlmap/1\.8"$')
        self.assertIn(r'/a\"b\u0001', lines[1])


class KeepAlive(Base):
    def test_an_unread_body_is_never_taken_for_the_next_request(self):
        httpd = self.serve()
        smuggled = b"GET /smuggled HTTP/1.1\r\nHost: x\r\n\r\n"
        # refused before its body is read (foreign Origin): the body must not become a request
        raw = (b"POST /api/login HTTP/1.1\r\nHost: x\r\nOrigin: http://evil.example\r\n"
               b"Content-Length: %d\r\n\r\n" % len(smuggled) + smuggled)
        with socket.create_connection(httpd.server_address, timeout=5) as sock:
            sock.sendall(raw)
            answer = b""
            while chunk := sock.recv(65536):  # the server closes: no second answer comes
                answer += chunk
        self.assertEqual(answer.count(b"HTTP/1.1 "), 1)
        self.assertIn(b"Connection: close", answer)
        time.sleep(0.1)
        self.assertNotIn("/smuggled", users_db.AUDIT_LOG.with_name("access.log").read_text())
        # a plain GET keeps the connection for the next one
        con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
        for _ in range(2):
            con.request("GET", "/api/me")
            r = con.getresponse()
            r.read()
            self.assertEqual((r.status, r.getheader("Connection")), (200, None))
        con.close()
        with socket.create_connection(httpd.server_address, timeout=5) as sock:
            # "may I send the body?": a bare yes, or the client would hang up before the picture is sent
            sock.sendall(b"POST /api/login HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\nContent-Length: 2\r\n\r\n")
            self.assertEqual(sock.recv(65536), b"HTTP/1.1 100 Continue\r\n\r\n")
            sock.sendall(b"{}")
            self.assertIn(b"HTTP/1.1 401 ", sock.recv(65536))
        with socket.create_connection(httpd.server_address, timeout=5) as sock:
            # a garbled request after a good one: its log line mustn't carry the good one's User-Agent
            sock.sendall(b"GET /nothing HTTP/1.1\r\nHost: x\r\nUser-Agent: first\r\n\r\n")
            time.sleep(0.2)
            sock.recv(65536)
            sock.sendall(b"GARBAGE\r\n\r\n")
            time.sleep(0.2)
        last = users_db.AUDIT_LOG.with_name("access.log").read_text().splitlines()[-1]
        self.assertIn('"GARBAGE" 400', last)
        self.assertNotIn("first", last)


class Ownership(Base):
    def test_no_route_lets_an_outsider_touch_private_things(self):
        cid = users_db.create_collection(self.alice, "SECRET", "SECRET", False)
        pic = users_db.add_pic(self.alice, cid, PNG)
        users_db.login("alice", "alicepassword")
        def everything():
            with contextlib.closing(users_db.connect()) as con:
                return [[tuple(r) for r in con.execute(f"SELECT * FROM {table}")]
                        for table in ("collections", "collection_items", "pics", "sessions", "poems")]
        session = users_db.sessions(self.alice, None)[0]["id"]
        filename = next(users_db.UPLOADS.iterdir()).name
        poem = users_db.add_poem(self.alice, "SECRET", "SECRET", public=False)
        before = everything()
        # a new route on someone's things? add it here
        posts = [(f"/api/collections/{cid}/{action}", {"name": "x", "order": [], "public": True})
                 for action in ("delete", "edit", "order")]
        posts += [(f"/api/pics/{pic}/delete", {}), (f"/api/pics/{pic}/caption", {"title": "x"}),
                  (f"/api/sessions/{session}/end", {}), (f"/api/poems/{poem}/delete", {}), (f"/api/poems/{poem}/pin", {}), (f"/api/poems/{poem}/unpin", {}),
                  (f"/api/poems/{poem}/edit", {"title": "x", "body": "x"})]
        for uid, refused in ((self.bob, 404), (None, 401)):
            for path, form in posts:
                r = FakeRequest(path, "POST", json.dumps(form).encode())
                r.answer(lambda u, _: r.post(u, uid))
                self.assertEqual(r.status(), refused, path)
            for path in (f"/api/collections/{cid}", f"/uploads/{filename}", f"/api/poems/{poem}"):
                r = FakeRequest(path)
                r.answer(lambda u, _: r.get(u, uid))
                self.assertEqual(r.status(), 404, path)
            for path in ("/api/hidden", "/api/activity", "/api/sessions", "/api/export"):  # each one's own
                r = FakeRequest(path)
                r.answer(lambda u, _: r.get(u, uid))
                self.assertEqual(r.status(), 200 if uid else 401, path)
            r = FakeRequest("/api/profile/alice")
            r.answer(lambda u, _: r.get(u, uid))
            self.assertNotIn(b"SECRET", r.wfile.getvalue())
        self.assertEqual(everything(), before)

    def test_a_tab_left_on_another_account_writes_nothing(self):
        for name, status in (("alice", 409), ("bob", 200), (None, 200)):  # None: a page from before this check
            r = FakeRequest("/api/poems", "POST", b'{"title": "x", "body": "x"}')
            if name:
                r.headers["X-Account"] = name
            r.answer(lambda u, _: r.post(u, self.bob))
            self.assertEqual(r.status(), status, name)
        self.assertEqual(len(users_db.profile("bob", self.bob)["poems"]), 2)


class ArtistsAndPoems(Base):
    def ask(self, path, form):
        r = FakeRequest(path, "POST", json.dumps(form).encode())
        r.answer(lambda u, _: r.post(u, self.alice))
        self.assertEqual(r.status(), 200, path)

    def test_a_private_poem_is_yours_alone(self):
        poem = users_db.add_poem(self.alice, "Diary", "x", public=False)
        self.assertEqual(users_db.profile("alice", self.bob)["poems"], [])
        self.assertEqual(len(users_db.profile("alice", self.alice)["poems"]), 1)
        self.assertRefused(404, users_db.poem, poem, self.bob)
        self.assertRefused(404, users_db.poem, poem, None)
        self.assertEqual(users_db.poem(poem, self.alice)["mine"], 1)
        users_db.edit_poem(self.alice, poem, "Diary", "x", True, None)
        self.assertEqual(users_db.poem(poem, None)["mine"], 0)

    def test_poems_from_before_get_the_new_columns(self):
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("DROP TABLE poems")
            con.execute("CREATE TABLE poems (id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT, body TEXT, created TEXT)")
            con.execute("INSERT INTO poems (user_id, title, body) VALUES (1, 'Old', 'x')")
        users_db.init()
        poem = users_db.poem(1, None)
        self.assertEqual((poem["title"], poem["public"], poem["art_id"], poem["kind"]), ("Old", 1, None, "free"))

    def test_a_pinned_poem_is_first(self):
        ids = [users_db.add_poem(self.alice, title, "x", public) for title, public in (("Old", True), ("Mid", False), ("New", True))]
        order = lambda viewer: [p["title"] for p in users_db.profile("alice", viewer)["poems"]]
        users_db.pin_poem(self.alice, ids[0], True)
        self.assertEqual((order(self.alice), order(None)), (["Old", "New", "Mid"], ["Old", "New"]))
        self.ask(f"/api/poems/{ids[1]}/pin", {})  # one at a time; a private one is first only for you
        self.assertEqual((order(self.alice), order(None)), (["Mid", "New", "Old"], ["New", "Old"]))
        self.ask(f"/api/poems/{ids[1]}/unpin", {})
        self.assertEqual(order(self.alice), ["New", "Mid", "Old"])
        self.assertRefused(404, users_db.pin_poem, self.bob, ids[0], True)

    def test_the_type_of_a_poem(self):
        self.ask("/api/poems", {"title": "Pond", "body": "a", "kind": "haiku"})
        poem = users_db.profile("alice", None)["poems"][0]
        self.assertEqual(poem["kind"], "haiku")
        self.ask(f"/api/poems/{poem['id']}/edit", {"title": "Pond", "body": "a", "kind": "tanka", "public": True})
        self.assertEqual(users_db.poem(poem["id"], None)["kind"], "tanka")
        for kind in ("epic", "", None, ["haiku"], {}):
            self.assertRefused(400, users_db.add_poem, self.alice, "x", "x", True, None, kind)
        page = (server.build_db.ROOT / "actions" / "app.js").read_text(encoding="utf-8")
        kinds = page.split("const KINDS = {")[1].split("\n};")[0]
        self.assertEqual(tuple(re.findall(r"^  (\w+): ", kinds, re.M)), users_db.POEM_KINDS)  # the page offers the same ones
        menu = (server.build_db.ROOT / "index.html").read_text(encoding="utf-8")
        self.assertEqual(tuple(re.findall(r'"poems:(\w+)"', menu)), users_db.POEM_KINDS)

    def test_a_poem_is_never_public_by_accident(self):
        for form, public in (({}, 1), ({"public": False}, 0), ({"public": "false"}, 0), ({"public": None}, 0)):
            self.ask("/api/poems", {"title": "x", "body": "x", **form})
            poem = users_db.profile("alice", self.alice)["poems"][0]
            self.assertEqual(poem["public"], public, form)
        self.ask(f"/api/poems/{poem['id']}/edit", {"title": "y", "body": "x"})
        self.assertRefused(404, users_db.poem, poem["id"], None)

    def test_only_public_poems_are_beside_the_art(self):
        users_db.add_poem(self.alice, "SECRET", "SECRET", False, 7)
        self.assertEqual((users_db.poems_about([7]), users_db.works_with_poems()), ({}, []))
        users_db.add_poem(self.alice, "Old", "x", True, 7)
        users_db.add_poem(self.bob, "New", "x" * 5000, True, 7)
        users_db.add_poem(self.bob, "Other", "x", True, 8)
        about = users_db.poems_about([7])
        self.assertEqual((list(about), about[7]["count"], [p["title"] for p in about[7]["poems"]]), ([7], 2, ["New"]))
        self.assertEqual([p["title"] for p in users_db.poems_about([7], 20)[7]["poems"]], ["New", "Old"])
        newest = users_db.poems_about([7])[7]["poems"][0]["id"]
        older = users_db.poems_about([7], 20, before=newest)[7]  # "Show more" goes on from there
        self.assertEqual(([p["title"] for p in older["poems"]], older["count"]), (["Old"], 1))
        self.assertEqual(users_db.works_with_poems(), [8, 7])
        self.assertEqual(len(server.with_poems([{"id": 7}])[0]["poem"]["body"]), server.POEM_START)
        for uid in (None, self.bob, self.alice):
            r = FakeRequest(f"/api/work/7/poems?before={newest}")
            r.answer(lambda u, _: r.get(u, uid))
            self.assertEqual([p["title"] for p in json.loads(r.wfile.getvalue().split(b"\r\n\r\n")[-1])["poems"]], ["Old"])
            r = FakeRequest("/api/work/7/poems")
            r.answer(lambda u, _: r.get(u, uid))
            self.assertEqual(r.status(), 200)
            self.assertNotIn(b"SECRET", r.wfile.getvalue())

    def test_a_typed_name_gets_the_museum_spelling(self):
        with mock.patch.object(server, "suggest", lambda text: ["Eugène Delacroix"]):
            self.assertEqual(server.museum_spelling(" eugene delacroix"), "Eugène Delacroix")
            self.assertEqual(server.museum_spelling("Banksy"), "Banksy")
        self.assertIsNone(server.museum_spelling(None))

    def test_the_poems_before_and_after(self):
        first, secret, last = (users_db.add_poem(self.alice, title, "Words", public)
                               for title, public in (("First", True), ("Secret", False), ("Last", True)))
        users_db.add_poem(self.bob, "Of Bob", "Words", True)
        near = lambda poem, viewer: [other and other["title"] for other in map(users_db.poem(poem, viewer).get, ("newer", "older"))]
        self.assertEqual(near(first, self.alice), ["Secret", None])
        self.assertEqual(near(secret, self.alice), ["Last", "First"])
        for viewer in (None, self.bob):  # a private title never shows, not even as the next one
            self.assertEqual(near(first, viewer), ["Last", None])
            self.assertEqual(near(last, viewer), [None, "First"])

    def test_likes(self):
        poem = users_db.add_poem(self.alice, "Sea", "Words")
        secret = users_db.add_poem(self.alice, "SECRET", "Words", False)
        path = f"/api/poems/{poem}/"
        for action, count in (("like", 1), ("like", 1), ("unlike", 0), ("unlike", 0), ("like", 1)):  # twice is once
            r = FakeRequest(path + action, "POST", b"{}")
            r.answer(lambda u, _: r.post(u, self.bob))
            self.assertIn(b'{"likes": %d}' % count, r.wfile.getvalue().replace(b'":', b'": ').replace(b":  ", b": "))
        self.assertRefused(400, users_db.like_poem, self.alice, poem, True)
        for hidden in (secret, 999):
            self.assertRefused(404, users_db.like_poem, self.bob, hidden, True)
        for viewer, liked in ((self.bob, 1), (self.alice, 0), (None, 0)):
            seen = users_db.poem(poem, viewer)
            self.assertEqual((seen["likes"], seen["liked"]), (1, liked))
        liked = lambda: [p["title"] for p in users_db.profile("bob", self.bob)["liked"]]
        self.assertEqual(liked(), ["Sea"])
        self.assertNotIn("liked", users_db.profile("bob", self.alice))  # nobody else sees what bob likes
        self.assertEqual(len(users_db.export_data(self.bob)["liked_poems"]), 1)
        users_db.edit_poem(self.alice, poem, "Sea", "Words", False, None)  # private now: gone from bob's list too
        self.assertEqual(liked(), [])
        users_db.delete_poem(self.alice, poem)
        self.assertEqual(users_db.export_data(self.bob)["liked_poems"], [])

    def test_artists_in_your_order(self):
        for name in ("Monet", "Hokusai", "Degas"):
            users_db.add_artist(self.alice, name)
        users_db.add_artist(self.bob, "Hokusai")
        self.ask("/api/artists/order", {"names": ["Degas", "Monet", "Hokusai"]})
        self.assertEqual(users_db.favorite_artists(self.alice), ["Degas", "Monet", "Hokusai"])
        for wrong in (["Degas", "Monet"], ["Degas", "Monet", "Hokusai", "Hokusai"], ["Degas", "Monet", "Banksy"], "Degas", None, [1, {}, []]):
            self.assertRefused(409, users_db.reorder_artists, self.alice, wrong)
        users_db.add_artist(self.alice, "Banksy")
        self.assertEqual(users_db.favorite_artists(self.alice), ["Degas", "Monet", "Hokusai", "Banksy"])
        self.assertEqual(users_db.favorite_artists(self.bob), ["Hokusai"])

    def test_favorite_artists_teach_the_feed(self):
        with mock.patch.object(server, "rarity", lambda term: 1), mock.patch.object(server, "arts", lambda ids: []):
            self.assertEqual(server.my_taste(self.alice)[0], [])
            users_db.add_artist(self.alice, "Katsushika Hokusai")
            self.assertEqual(server.my_taste(self.alice)[0], ["Katsushika Hokusai"])

    def test_limits(self):
        users_db.add_artist(self.alice, "Monet")
        self.assertRefused(409, users_db.add_artist, self.alice, "monet")
        for name in ("", "x" * 101, None):
            self.assertRefused(400, users_db.add_artist, self.alice, name)
        for title, body in (("", "x"), ("x", " "), ("x" * 101, "x"), ("x", "x" * 5001), ("x", None)):
            self.assertRefused(400, users_db.add_poem, self.alice, title, body)
        with mock.patch.object(users_db, "MAX_ARTISTS", 1), mock.patch.object(users_db, "MAX_POEMS", 1):
            self.assertRefused(403, users_db.add_artist, self.alice, "Hokusai")
            users_db.add_poem(self.alice, "One", "x")
            with self.assertRaisesRegex(users_db.Bad, "1 poems and stories,"):  # they share the limit
                users_db.add_poem(self.alice, "Two", "x", kind="story")


class Stories(TinyMuseum, Base):
    def test_longer_than_a_poem(self):
        self.build({"Object ID": 1, "Title": "Vase"}, {"Object ID": 2, "Title": "Bowl"})
        long = "Once. " * 4000
        story = users_db.add_poem(self.alice, "The vase", long, True, 1, "story")
        users_db.add_poem(self.alice, "Blue", "The sea", True, 2, "haiku")
        self.assertEqual(users_db.poem(story, None)["body"], long.strip())
        for kind, size in (("story", users_db.MAX_STORY + 1), ("free", 5001)):
            with self.assertRaises(users_db.Bad) as e:
                users_db.edit_poem(self.alice, story, "The vase", "x" * size, True, 1, kind)
            self.assertEqual(e.exception.code, 400)
        works = server.poem_view({"sort": ["poems:story"], "hl": ["0"]}, "story")["items"]
        self.assertEqual([(w["id"], len(w["poem"]["body"])) for w in works], [(1, server.POEM_START)])  # the wall gets its start
        feed = server.feed({"sort": ["foryou"], "hl": ["0"], "seed": ["1"]}, None)["items"]
        self.assertEqual({w["id"]: w["reason"] for w in feed if "inspired" in (w.get("reason") or "")}, {1: "It inspired a story", 2: "It inspired a poem"})


class LongStories(TinyMuseum, Base):
    def test_only_their_start_is_sent(self):
        self.build({"Object ID": 1, "Title": "Vase"})
        users_db.add_poem(self.alice, "La forêt", "Il était une fois. " * 1500 + "Éléphant", True, 1, "story")
        users_db.add_poem(self.alice, "Loin", "Là-bas. " * 2000, True, None, "story")
        self.assertEqual(len(users_db.poems_about([1])[1]["poems"][0]["body"]), server.POEM_START)
        made = server.feed({"sort": ["best"]}, None)["made"]
        self.assertEqual([len(m["text"]) for m in made], [server.POEM_START])
        for size in 800, 801:
            users_db.add_poem(self.alice, str(size), "x" * size, True, None, "story")
        ends = {m["title"]: (len(m["text"]), m["cut"]) for m in server.feed({"sort": ["best"]}, None)["made"]}
        self.assertEqual((ends["800"], ends["801"]), ((800, False), (800, True)))
        for poem in users_db.profile("alice", self.alice)["poems"][:2]:
            users_db.delete_poem(self.alice, poem["id"])
        profile = users_db.profile("alice", self.alice)["poems"]  # its page too, and it says there is more
        self.assertEqual([(len(m["body"]), m["cut"]) for m in profile], [(server.POEM_START, 1)] * 2)
        self.assertGreater(len(users_db.poem(1, None)["body"]), 20_000)
        # and still found by its last word, with or without accents, also after a change
        found = lambda q: [w["id"] for w in server.poem_view({"q": [q]}, "")["items"]]
        self.assertEqual((found("elephant"), found("éléphant foret alice"), found("girafe")), ([1], [1], []))
        self.assertEqual(len(server.feed({"sort": ["foryou"], "q": ["bas"]}, None)["made"]), 1)
        users_db.edit_poem(self.alice, 1, "La forêt", "Une girafe", True, 1, "story")
        self.assertEqual((found("elephant"), found("girafe")), ([], [1]))


def jpeg(width, height):
    """The start and the end of a JPEG: enough for its size to be read."""
    frame = b"\xff\xc0\x00\x11\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x03" + b"\x01\x11\x00" * 3
    return b"\xff\xd8" + b"\xff\xe0\x00\x07JFIF\0" + frame + b"\xff\xda\x00\x02\xff\xd9"


class SoundLengths(Base):
    def test_the_server_counts_them(self):
        mp3 = lambda head, size, count: (head + bytes(size - 4)) * count
        self.assertEqual(users_db.seconds_of(mp3(b"\xff\xfb\x90\x00", 417, 1000)), 26.12)  # 1152 / 44,100 each
        self.assertEqual(users_db.seconds_of(mp3(b"\xff\xf3\x40\x00", 104, 1000)), 26.12)  # MPEG 2: 576 / 22,050
        box = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body
        four = lambda *numbers: b"".join(n.to_bytes(4, "big") for n in numbers)
        m4a = lambda head: box(b"ftyp", b"M4A ") + box(b"mdat", b"mvhd" * 9) + box(b"moov", box(b"mvhd", head))
        self.assertEqual(users_db.seconds_of(m4a(four(0, 0, 0, 1000, 61500))), 61.5)
        self.assertEqual(users_db.seconds_of(m4a(b"\1\0\0\0" + four(0, 0, 0, 0, 1000, 0, 61500))), 61.5)
        self.assertIsNone(users_db.seconds_of(m4a(four(0, 0, 0, 0, 0))))
        self.assertIsNone(users_db.seconds_of(box(b"ftyp", b"M4A ") + four(3)))
        for unknown in four(0, 0, 0, 1000, 2**32 - 1), b"\1\0\0\0" + four(0, 0, 0, 0, 1000, 2**32 - 1, 2**32 - 1):
            self.assertIsNone(users_db.seconds_of(m4a(unknown)))
        # an old users.db, with a cut file, one that can't be read (a folder), one that is gone, and a good one
        cut = m4a(four(0, 0, 0, 1000, 61500))
        cut = cut[:cut.rindex(b"mvhd") + 4]
        users_db.UPLOADS.mkdir(exist_ok=True)
        (users_db.UPLOADS / "cut.m4a").write_bytes(cut)
        (users_db.UPLOADS / "folder.mp3").mkdir()
        (users_db.UPLOADS / "good.mp3").write_bytes(mp3(b"\xff\xfb\x90\x00", 417, 1000))
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("ALTER TABLE shelf RENAME COLUMN seconds TO before_it_was_there")
            for file in "cut.m4a", "folder.mp3", "gone.mp3", "good.mp3":
                con.execute("INSERT INTO shelf (user_id, kind, title, file) VALUES (?, 'recording', ?, ?)", (self.alice, file, file))
        users_db.init()
        self.assertEqual({t["title"]: t["seconds"] for t in users_db.profile("alice", self.alice)["shelf"]},
                         {"cut.m4a": None, "folder.mp3": None, "gone.mp3": None, "good.mp3": 26.12})


class SmallCopies(Base):
    def test_the_wall_gets_the_small_one(self):
        cid, small = users_db.create_collection(self.alice, "A", "", False), jpeg(800, 600)
        site, sid = self.serve(), "sid=" + users_db.login("alice", "alicepassword")
        def ask(method, path, body=None, **headers):
            with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
                con.request(method, path, body, headers)
                r = con.getresponse()
                return r.status, r.read()
        def upload(small, length):
            self.assertEqual(ask("POST", f"/api/collections/{cid}/pics", PNG + small, Cookie=sid, **{"X-Small": length})[0], 200)
            return max(users_db.collection(cid, self.alice)["items"], key=lambda item: item["position"])["filename"]
        name = upload(small, str(len(small)))
        self.assertEqual(ask("GET", f"/uploads/{name}?small", Cookie=sid), (200, small))
        self.assertEqual(ask("GET", f"/uploads/{name}", Cookie=sid)[1], (users_db.UPLOADS / name).read_bytes())
        self.assertEqual(ask("GET", f"/uploads/{name}?small")[0], 404)  # private, like the picture
        self.assertEqual(ask("GET", f"/uploads/{users_db.small_name(name)}", Cookie=sid)[0], 404)  # only through the picture's name
        # a picture from before: only its owner may give it one, once
        (users_db.UPLOADS / users_db.small_name(name)).unlink()
        pic = users_db.collection(cid, self.alice)["items"][0]
        self.assertTrue(pic["no_small"])
        give = lambda body, **who: ask("POST", f"/api/pics/{pic['id']}/small", body, **who)[0]
        self.assertEqual((give(small), give(b"<html>", Cookie=sid), give(small, Cookie=sid)), (401, 415, 200))
        self.assertEqual(ask("GET", f"/uploads/{name}?small", Cookie=sid), (200, small))
        self.assertFalse(users_db.collection(cid, self.alice)["items"][0]["no_small"])
        big = upload(jpeg(5000, 5000), str(len(jpeg(5000, 5000))))  # not small: left out, and the picture takes its place
        self.assertEqual(ask("GET", f"/uploads/{big}?small", Cookie=sid)[1], (users_db.UPLOADS / big).read_bytes())
        self.assertEqual(len(list(users_db.UPLOADS.iterdir())), 3)
        users_db.delete_collection(self.alice, cid)
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])


class SongsAndBooks(TinyMuseum, Base):
    def test_yours_and_next_to_the_art(self):
        self.build({"Object ID": 1, "Title": "Wheat Field", "Artist Display Name": "Vincent van Gogh"}, {"Object ID": 2, "Title": "Vase"},
                   {"Object ID": 3, "Title": "Irises", "Artist Display Name": "Vincent van Gogh"})
        add = lambda uid, *fields: users_db.add_thing(uid, *fields)
        vincent = add(self.alice, "song", "Vincent", "Don McLean", "https://example.com/v", "The stars", None, "vincent van gogh", True)
        wheat = add(self.alice, "book", "Dear Theo", "", "", "", 1, "", True)
        secret = add(self.alice, "book", "Secret", None, None, None, 1, None, False)
        about = lambda art, viewer, makers=("Vincent van Gogh",): [t["id"] for t in users_db.things_about(art, list(makers), viewer)]
        self.assertEqual(about(1, None), [wheat, vincent])  # this work first, then its artist
        self.assertEqual(about(1, self.bob), [wheat, vincent])
        self.assertEqual(about(1, self.alice), [secret, wheat, vincent])
        self.assertEqual((about(3, None), about(2, None, [])), ([vincent], []))
        shelf = lambda viewer: [t["title"] for t in users_db.profile("alice", viewer)["shelf"]]
        self.assertEqual((shelf(self.alice), shelf(self.bob)), (["Secret", "Dear Theo", "Vincent"], ["Dear Theo", "Vincent"]))
        self.assertEqual({m["title"] for m in users_db.made_by_people()}, {"Vincent", "Dear Theo"})
        self.assertEqual(len(users_db.export_data(self.alice)["songs_and_books"]), 3)
        for act in (lambda: users_db.delete_thing(self.bob, vincent), lambda: users_db.edit_thing(self.bob, vincent, "song", "Mine", "", "", "", None, "", True)):
            self.assertEqual(self.refused(act), 404)  # not yours
        users_db.edit_thing(self.alice, vincent, "song", "Starry", "", "", "", 2, "", False)
        self.assertEqual((about(3, self.alice), about(2, self.alice, []), about(2, None, [])), ([], [vincent], []))
        users_db.delete_thing(self.alice, vincent)
        self.assertEqual(shelf(self.alice), ["Secret", "Dear Theo"])

    def test_only_safe_links_and_real_words(self):
        song = lambda link="", kind="song", title="A": lambda: users_db.add_thing(self.alice, kind, title, "", link, "", None, "", True)
        for link in ("javascript:alert(1)", "data:text/html,x", "https://met.org@evil.com", "https://", "//evil.com", "https:/x", "ftp://a.b", "https://a.b/ c"):
            self.assertEqual(self.refused(song(link)), 400, link)
        for link in ("", "https://example.com", "http://example.com/a?b=c@d#e", "https://example.com?x"):
            song(link)()
        self.assertEqual((self.refused(song(kind="film")), self.refused(song(title=" "))), (400, 400))
        with mock.patch.object(users_db, "MAX_THINGS", 4):  # shared by the three, and the message says so
            for add in (song(), lambda: self.record("Sea")):
                with self.assertRaisesRegex(users_db.Bad, "4 songs, books and recordings,") as e:
                    add()
                self.assertEqual(e.exception.code, 403)

    def refused(self, act):
        with self.assertRaises(users_db.Bad) as e:
            act()
        return e.exception.code

    def test_undo_puts_it_back_in_its_place(self):
        add = lambda title, back=None: users_db.add_thing(self.alice, "song", title, "", "", "", None, "", True, back=back)
        titles = lambda: [thing["title"] for thing in users_db.profile("alice", self.alice)["shelf"]]
        first, _, last = add("A"), add("B"), add("C")
        for thing, title in ((first, "A"), (last, "C")):
            users_db.delete_thing(self.alice, thing)
            self.assertEqual(add(title, back=thing), thing)
            self.assertEqual(titles(), ["C", "B", "A"])
        for n, bad in enumerate((first, 10**15, -1, True, "2")):  # taken, too far, not a number: a new one
            self.assertEqual(add("D", back=bad), last + 1 + n)

    def file(self, data):
        made = tempfile.TemporaryFile()
        self.addCleanup(made.close)
        made.write(data)
        return made

    def record(self, title, public=True):
        return users_db.add_recording(self.alice, ("recording", title, "", "", "", None, "", public), self.file(self.SOUND))

    SOUND = (b"\xff\xfb\x90\x64" + bytes(413)) * 40  # one second of silence, as MP3

    def test_a_recording_loses_its_hidden_data(self):
        mp3 = lambda data: b"".join(users_db.strip_mp3(data))
        clean_m4a = lambda data: b"".join(users_db.strip_m4a(bytearray(data)))
        tag = b"ID3\x04\0\0\0\0\x01\x0a" + b"Cergy".ljust(138, b"\0")
        self.assertEqual(mp3(tag + self.SOUND + b"TAG" + b"Cergy".ljust(125)), self.SOUND)
        ape = b"APETAGEX" + bytes(24) + b"Location\0Cergy" + b"APETAGEX" + bytes(24)
        half = len(self.SOUND) // 2
        self.assertEqual(mp3(self.SOUND[:half] + ape + self.SOUND[half:] + ape + b"TAG" + bytes(125)), self.SOUND)
        page = b"\xff\xfb\x90\x64<html><script>alert(1)</script>".ljust(5000)
        self.assertEqual((mp3(page), mp3(self.SOUND[:417] + page)), (b"", b""))
        self.assertEqual(mp3(b"\xff\xfb\x90\x64\0" * 300_000), b"")  # and it doesn't take minutes
        box = lambda kind, body: (8 + len(body)).to_bytes(4, "big") + kind + body
        hdlr = lambda what: box(b"hdlr", bytes(8) + what + bytes(12))
        def m4a(what=b"soun", *more):
            return box(b"ftyp", b"M4A \0\0\0\0") + box(b"moov", box(b"mvhd", bytes(4) + b"DATEDATE" + b"rest") + box(b"trak", box(b"mdia", hdlr(what))) + box(
                b"udta", b"+48.8566+002.3522/")) + box(b"mdat", b"the sound") + b"".join(more)
        clean = clean_m4a(m4a())
        self.assertEqual(len(clean), len(m4a()))  # nothing moved
        self.assertIn(b"the sound", clean)
        self.assertIn(b"rest", clean)
        self.assertFalse([word for word in (b"48.8566", b"DATE", b"udta") if word in clean])
        for bad in (m4a(b"vide"), m4a()[:-3], box(b"ftyp", b"M4A "), m4a() + b"\0\0\0\2free", m4a() + b"junk"):
            self.assertEqual(clean_m4a(bad), b"", bad[-20:])
        for bad in (b"", b"<?php", b"ID3", tag, tag + b"<html>", b"\xff\xd8\xff\xe0 a photo", b"\xff\xfb"):
            self.assertEqual(self.refused(lambda: users_db.save_sound(self.file(bad))), 415, bad[:9])
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])

    def test_a_recording_is_private_until_you_say(self):
        rec = self.record("Prelude", False)
        shelf = lambda viewer: users_db.profile("alice", viewer)["shelf"]
        file = shelf(self.alice)[0]["file"]
        see = lambda: [users_db.can_see_file(file, who) for who in (self.alice, self.bob, None)]
        self.assertEqual((shelf(self.bob), see()), ([], [True, False, False]))
        users_db.edit_thing(self.alice, rec, "recording", "Prelude", "Me", "", "", None, "", True)
        self.assertEqual((shelf(self.bob)[0]["file"], see()), (file, [True, True, True]))
        self.assertEqual([m["what"] for m in users_db.made_by_people()], ["recording"])
        # it can't become a song that has a file, nor the other way round
        self.assertEqual(self.refused(lambda: users_db.edit_thing(self.alice, rec, "song", "A", "", "", "", None, "", True)), 404)
        self.assertEqual(self.refused(lambda: users_db.add_thing(self.alice, "recording", "A", "", "", "", None, "", True)), 400)
        self.assertEqual(self.refused(lambda: users_db.delete_thing(self.bob, rec)), 404)
        self.assertTrue((users_db.UPLOADS / file).exists())
        with mock.patch.object(users_db, "MAX_SOUNDS", 1):
            self.assertEqual(self.refused(lambda: self.record("B")), 403)
        users_db.delete_thing(self.alice, rec)
        self.assertFalse((users_db.UPLOADS / file).exists())
        self.record("C")
        users_db.delete_account(self.alice, "alicepassword")
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])

    def test_a_recording_arrives_with_its_form(self):
        site, token = self.serve(), users_db.login("alice", "alicepassword")
        def send(sound, **fields):
            with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
                con.request("POST", "/api/recordings", sound, {"Cookie": "sid=" + token, "X-Fields": quote(json.dumps({"kind": "recording", **fields}))})
                return con.getresponse().status
        self.assertEqual(send(self.SOUND, title="Prélude", note="Été", public=True), 200)
        self.assertEqual([send(self.SOUND, title=""), send(self.SOUND, title="A", kind="song"), send(b"<?php", title="A")], [400, 400, 415])
        thing, = users_db.profile("alice", None)["shelf"]
        self.assertEqual((thing["title"], thing["note"]), ("Prélude", "Été"))
        self.assertEqual([file.name for file in users_db.UPLOADS.iterdir()], [thing["file"]])  # the refused ones left nothing
        self.assertIn("3c3f706870", users_db.AUDIT_LOG.read_text(encoding="utf-8"))

    def test_a_length_that_cant_be_read_leaves_no_file(self):
        with mock.patch.object(users_db, "seconds_of", side_effect=ValueError), self.assertRaises(ValueError):
            self.record("Prelude")
        self.assertEqual(list(users_db.UPLOADS.glob("*")), [])

    def test_boxes_inside_boxes_without_end_are_refused(self):
        n = 3000
        nest = b"".join((8 * (n - i)).to_bytes(4, "big") + b"moov" for i in range(n))
        self.assertEqual(users_db.strip_m4a(bytearray(nest)), [])

    def test_a_long_recording_isnt_read_whole(self):
        site, name = self.serve(), "a" * 32 + ".mp3"
        users_db.UPLOADS.mkdir(exist_ok=True)
        (users_db.UPLOADS / name).write_bytes(bytes(8_000_000))
        for headers in {}, {"Range": "bytes=0-"}:
            with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
                tracemalloc.start()
                self.addCleanup(tracemalloc.stop)
                con.request("GET", "/uploads/" + name, headers=headers)
                r, got = con.getresponse(), 0
                while piece := r.read(65536):
                    got += len(piece)
                self.assertEqual(got, 8_000_000)
                self.assertLess(tracemalloc.get_traced_memory()[1], 2_000_000)
                tracemalloc.stop()

    def test_the_player_gets_the_piece_it_asks_for(self):
        rec = self.record("Prelude", False)
        site, file = self.serve(), users_db.profile("alice", self.alice)["shelf"][0]["file"]
        def ask(**headers):
            with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
                con.request("GET", "/uploads/" + file, headers=headers)
                r = con.getresponse()
                return r.status, r.read(), r.getheader("Content-Range"), r.getheader("Content-Type")
        self.assertEqual(ask()[0], 404)  # private
        users_db.edit_thing(self.alice, rec, "recording", "Prelude", "", "", "", None, "", True)
        size = len(self.SOUND)
        self.assertEqual(ask(), (200, self.SOUND, None, "audio/mpeg"))
        self.assertEqual(ask(Range="bytes=0-1"), (206, self.SOUND[:2], f"bytes 0-1/{size}", "audio/mpeg"))
        self.assertEqual(ask(Range="bytes=417-")[1:3], (self.SOUND[417:], f"bytes 417-{size - 1}/{size}"))
        self.assertEqual(ask(Range="bytes=-5")[1:3], (self.SOUND[-5:], f"bytes {size - 5}-{size - 1}/{size}"))
        self.assertEqual(ask(Range=f"bytes=5-{size * 9}")[2], f"bytes 5-{size - 1}/{size}")
        tag = {"If-None-Match": f'"{file[:32]}"'}  # the browser has it already
        self.assertEqual((ask(**tag)[:2], ask(**{"If-None-Match": '"x"'})[0]), ((304, b""), 200))
        self.assertEqual(ask(Range="bytes=0-1", **{"If-Range": '"x"'})[0], 200)
        self.assertEqual((ask(Range=f"bytes={size}-")[0], ask(Range="bytes=5-2")[0], ask(Range="lines=1-2")[0]), (416, 416, 200))
        users_db.edit_thing(self.alice, rec, "recording", "Prelude", "", "", "", None, "", False)
        self.assertEqual(ask(**tag)[0], 404)  # private again: not even "you have it"
        with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
            con.putrequest("POST", "/api/recordings")  # a stranger: refused before the 20 MB
            con.putheader("Content-Length", str(users_db.MAX_SOUND))
            con.endheaders()
            self.assertEqual(con.getresponse().status, 401)


class Following(TinyMuseum, Base):
    def ask(self, path, form):
        r = FakeRequest(path, "POST", json.dumps(form).encode())
        r.answer(lambda u, _: r.post(u, self.alice))
        return json.loads(r.wfile.getvalue().split(b"\r\n\r\n")[1])

    def test_follow_and_what_they_make(self):
        self.build({"Object ID": 1, "Title": "Wave"}, {"Object ID": 2, "Title": "Boat"})
        wall = lambda uid, **p: server.following_feed({"sort": ["following"], **p}, uid)
        users_db.add_poem(self.bob, "Old", "The sea", True, 1)
        users_db.add_poem(self.bob, "Secret", "Hush", False)
        mine = users_db.add_poem(self.alice, "Mine", "about the wave", True, 1)  # newer, but not by someone she follows
        users_db.add_thing(self.bob, "song", "La mer", "Trenet", "", "", None, "", True)
        self.assertEqual((wall(self.alice)["total"], wall(None)["total"]), (0, 0))
        self.assertEqual(self.ask("/api/people/BOB/follow", {}), {"followers": 1})
        self.assertEqual(self.ask("/api/people/bob/follow", {}), {"followers": 1})  # twice is once
        out = wall(self.alice)
        self.assertEqual((out["total"], [m["title"] for m in out["made"]], [w["poem"]["title"] for w in out["items"]]), (2, ["La mer"], ["Old"]))
        self.assertEqual(wall(self.alice, q=["mer"])["total"], 1)
        self.assertEqual(wall(self.alice, offset=["40"])["made"], [])
        self.assertEqual(wall(self.bob)["total"], 0)  # following isn't mutual
        self.assertTrue(mine)

    def test_two_friends_about_the_same_work(self):
        self.build({"Object ID": 1, "Title": "Wave"})
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        for uid, title in ((self.bob, "First"), (carol, "Second"), (self.bob, "Third")):
            users_db.add_poem(uid, title, "The sea", True, 1)
        for name in ("bob", "carol"):
            users_db.follow(self.alice, name, True)
        out = server.following_feed({"sort": ["following"]}, self.alice)
        self.assertEqual((out["total"], [w["poem"]["title"] for w in out["items"]], [m["title"] for m in out["made"]]), (3, ["Third"], ["Second", "First"]))
        self.assertEqual(out["made"][1]["text"], "The sea")

    def test_everyone_sees_how_many_never_who(self):
        users_db.follow(self.alice, "bob", True)
        seen = users_db.profile("bob", self.bob)
        self.assertEqual((seen["followers"], seen["followed"], seen["following"]), (1, False, []))
        self.assertNotIn("alice", json.dumps(seen))
        self.assertNotIn("following", users_db.profile("alice", self.bob))
        self.assertEqual([p["username"] for p in users_db.profile("alice", self.alice)["following"]], ["bob"])
        self.assertTrue(users_db.profile("bob", self.alice)["followed"])
        self.assertEqual(users_db.export_data(self.alice)["people_you_follow"][0]["username"], "bob")
        self.assertRefused(400, users_db.follow, self.alice, "Alice", True)
        self.assertRefused(404, users_db.follow, self.alice, "nobody", True)
        with mock.patch.object(users_db, "MAX_FOLLOWS", 1):
            self.assertRefused(403, users_db.follow, self.alice, "bob", True)
        self.assertEqual(users_db.follow(self.alice, "bob", False), 0)
        users_db.follow(self.alice, "bob", True)
        users_db.delete_account(self.bob, "bobpassword1")
        self.assertEqual(users_db.profile("alice", self.alice)["following"], [])

    def test_suggestions_come_from_what_everyone_can_see(self):
        self.assertEqual(users_db.people_for(self.alice), [])  # bob shows nothing
        for uid in (self.alice, self.bob):
            users_db.add_art(uid, users_db.create_collection(uid, "Saved", "", uid == self.alice), 1)
        users_db.add_poem(self.bob, "Secret", "Hush", False)
        self.assertEqual(users_db.people_for(self.alice), [])  # his collection and his poem are private
        poem = users_db.add_poem(self.bob, "Open", "Hello")
        self.assertEqual([(p["username"], p["why"]) for p in users_db.people_for(self.alice)], [("bob", None)])  # not "you both saved"
        users_db.add_artist(self.alice, "monet")
        users_db.add_artist(self.bob, "Monet")
        self.assertEqual([(p["why"], p["what"]) for p in users_db.people_for(self.alice)], [("artist", "Monet")])
        users_db.like_poem(self.alice, poem, True)
        self.assertEqual([(p["why"], p["what"]) for p in users_db.people_for(self.alice)], [("poem", "Open")])
        self.assertEqual([p["why"] for p in users_db.people_for(self.bob)], ["artist"])
        users_db.follow(self.alice, "bob", True)
        self.assertEqual(users_db.people_for(self.alice), [])


class Comments(TinyMuseum, Base):
    def test_who_sees_and_deletes_them(self):
        poem = users_db.add_poem(self.alice, "Sea", "Blue")
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        first = users_db.add_comment(self.bob, " Nice\n", poem_id=poem)
        said = lambda viewer, **how: users_db.comments(viewer, poem_id=poem, **how)
        self.assertEqual([(c["body"], c["username"], c["deletable"]) for c in said(None)["comments"]], [("Nice", "bob", False)])
        self.assertNotIn("user_id", said(None)["comments"][0])
        self.assertEqual([said(who)["comments"][0]["deletable"] for who in (self.alice, self.bob, carol)], [True, True, False])
        self.assertRefused(404, users_db.delete_comment, carol, first)
        users_db.edit_poem(self.alice, poem, "Sea", "Blue", False, None)  # private now: so is what was said
        self.assertRefused(404, said, self.bob)
        self.assertRefused(404, users_db.add_comment, self.bob, "Hello?", poem)
        self.assertEqual(said(self.alice)["count"], 1)
        users_db.delete_comment(self.alice, first)
        self.assertEqual(said(self.alice), {"count": 0, "total": 0, "comments": []})
        for bad in ("", " ", "x" * 1001, None):
            self.assertRefused(400, users_db.add_comment, self.alice, bad, poem)

    def test_in_order_a_page_at_a_time(self):
        self.build({"Object ID": 1, "Title": "Wave"})
        ids = [users_db.add_comment(self.bob, str(n), art_id=1) for n in range(25)]
        last = users_db.comments(None, art_id=1)
        self.assertEqual(([c["id"] for c in last["comments"]], last["count"]), (ids[5:], 25))
        before = users_db.comments(None, art_id=1, before=ids[5])
        self.assertEqual(([c["id"] for c in before["comments"]], before["count"]), (ids[:5], 5))
        for _ in range(5):
            users_db.add_comment(self.bob, "more", art_id=1)
        users_db.delete_comment(self.bob, ids[24])  # a deleted one was said too
        self.assertRefused(429, users_db.add_comment, self.bob, "too fast", None, 1)
        users_db.said_lately.clear()
        users_db.add_comment(self.bob, "later", art_id=1)
        self.assertEqual(len(users_db.export_data(self.bob)["comments"]), 30)
        site, token = self.serve(), users_db.login("alice", "alicepassword")
        def ask(method, path, form=None):
            with contextlib.closing(http.client.HTTPConnection("localhost", site.server_port, timeout=10)) as con:
                con.request(method, path, json.dumps(form) if form else None, {"Cookie": "sid=" + token})
                r = con.getresponse()
                return r.status, json.loads(r.read())
        self.assertEqual(len(ask("GET", "/api/work/1/comments?last=3")[1]["comments"]), 3)
        self.assertEqual(ask("POST", "/api/work/2/comments", {"body": "Hi"})[0], 400)  # no such work
        status, new = ask("POST", "/api/work/1/comments", {"body": "Hi"})
        self.assertEqual((status, ask("POST", f"/api/comments/{ids[0]}/delete", {})[0], ask("POST", f"/api/comments/{new['id']}/delete", {})[0]), (200, 404, 200))


class Blocking(Base):
    def test_neither_hears_the_other(self):
        poem = users_db.add_poem(self.alice, "Sea", "Blue", True, 1)
        his = users_db.add_poem(self.bob, "Hill", "Green", True, 1)
        users_db.add_thing(self.bob, "song", "La mer", "", "", "", 1, "", True)
        users_db.add_comment(self.bob, "Rude", poem_id=poem)
        users_db.follow(self.bob, "alice", True)
        users_db.follow(self.alice, "bob", True)
        users_db.block(self.alice, "BOB", True)
        users_db.block(self.alice, "bob", True)
        self.assertEqual(users_db.profile("alice", None)["followers"], 0)
        self.assertEqual(users_db.profile("bob", None)["followers"], 0)
        for one, other in ((self.alice, "bob"), (self.bob, "alice")):
            self.assertRefused(403, users_db.follow, one, other, True)
            self.assertEqual(users_db.people_for(one), [])
            self.assertEqual([p["username"] for p in server.people("bob", one) + server.people("alice", one) if p["username"] == other], [])
        self.assertRefused(403, users_db.add_comment, self.bob, "Again", poem)
        self.assertRefused(403, users_db.like_poem, self.bob, poem, True)
        self.assertRefused(403, users_db.add_comment, self.alice, "And you", his)
        self.assertEqual(users_db.comments(self.alice, poem_id=poem), {"count": 0, "total": 0, "comments": []})
        self.assertEqual(users_db.comments(None, poem_id=poem)["count"], 0)  # not under her poem any more
        self.assertEqual(users_db.comments(self.bob, poem_id=poem)["count"], 1)  # he isn't told
        self.assertEqual([p["username"] for p in users_db.poems_about([1], 20, viewer=self.alice)[1]["poems"]], ["alice"])
        self.assertEqual(users_db.things_about(1, [], self.alice), [])
        self.assertEqual((users_db.me(self.alice)["blocked"], users_db.me(self.bob)["blocked"]), (["bob"], []))  # he isn't told
        self.assertEqual((users_db.profile("bob", self.alice)["blocked"], users_db.profile("alice", self.bob)["blocked"]), (True, False))
        self.assertEqual(users_db.export_data(self.alice)["people_you_blocked"][0]["username"], "bob")
        self.assertRefused(400, users_db.block, self.alice, "alice", True)
        users_db.block(self.alice, "bob", False)
        self.assertEqual(users_db.comments(self.alice, poem_id=poem)["count"], 1)
        self.assertEqual(users_db.follow(self.bob, "alice", True), 1)


class ComingBack(TinyMuseum, Base):
    def ago(self, table, days, column="created"):
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute(f"UPDATE {table} SET {column} = datetime('now', '-{days} days')")

    def test_news(self):
        self.build({"Object ID": 1, "Title": "Wave"})
        news = lambda uid: [(n["what"], n.get("text") or n.get("count"), n["new"]) for n in users_db.profile(users_db.username_of(uid), uid)["news"]]
        self.assertEqual((news(self.alice), users_db.me(self.alice)["news"]), ([], 0))
        poem = users_db.add_poem(self.alice, "Sea", "Blue")
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        users_db.add_comment(self.bob, "Early", art_id=1)
        users_db.add_comment(self.alice, "Mine", art_id=1)
        users_db.add_comment(self.bob, "Nice", poem_id=poem)
        users_db.add_comment(carol, "Later", art_id=1)
        self.assertEqual({n[1] for n in news(self.alice)}, {"Nice", "Later"})  # not what was said before you, nor your own
        self.assertEqual({n[1] for n in news(self.bob)}, {"Mine", "Later"})
        self.assertEqual(news(carol), [])
        users_db.like_poem(self.bob, poem, True)
        users_db.like_poem(carol, poem, True)
        users_db.follow(self.bob, "alice", True)
        self.assertEqual(users_db.me(self.alice)["news"], 4)
        quiet = [n for n in users_db.profile("alice", self.alice)["news"] if n["what"] != "comment"]
        self.assertEqual({(n["what"], n["count"]) for n in quiet}, {("hearts", 2), ("followers", 1)})
        self.assertNotIn("bob", json.dumps(quiet))  # how many, never who
        self.assertNotIn("news", users_db.profile("alice", self.bob))
        users_db.block(self.alice, "carol", True)
        self.assertNotIn("Later", str(news(self.alice)))
        for table, column in (("comments", "created"), ("poem_likes", "added"), ("follows", "added")):
            self.ago(table, 1, column)
        users_db.seen(self.alice, "news")
        self.assertEqual((users_db.me(self.alice)["news"], len(news(self.alice))), (0, 3))  # still there, not new
        self.ago("comments", 31)
        self.assertNotIn("Nice", str(news(self.alice)))
        users_db.edit_poem(self.alice, poem, "Sea", "Blue", False, None)
        self.assertRefused(400, users_db.seen, self.alice, "news_seen = 1 --")

    def test_a_private_poem_goes_silent(self):
        poem = users_db.add_poem(self.alice, "Sea", "Blue")
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        users_db.add_comment(self.bob, "Nice", poem_id=poem)
        users_db.add_comment(carol, "Yes", poem_id=poem)
        self.assertEqual(users_db.me(self.bob)["news"], 1)
        users_db.edit_poem(self.alice, poem, "Sea", "Blue", False, None)
        self.assertEqual((users_db.me(self.bob)["news"], users_db.me(self.alice)["news"]), (0, 2))

    def test_new_on_the_wall(self):
        users_db.add_poem(self.bob, "Old", "Before")
        self.ago("poems", 1)
        users_db.follow(self.alice, "bob", True)
        self.ago("follows", .5, "added")
        self.ago("profiles", 2, "wall_seen")
        self.assertEqual(users_db.me(self.alice)["on_wall"], 0)  # it was there before you followed
        users_db.add_poem(self.bob, "New", "After")
        users_db.add_poem(self.bob, "Secret", "Hush", False)
        users_db.add_thing(self.bob, "song", "La mer", "", "", "", None, "", True)
        self.assertEqual((users_db.me(self.alice)["on_wall"], users_db.me(self.bob)["on_wall"]), (2, 0))
        self.ago("poems", .1)
        self.ago("shelf", .1)
        users_db.seen(self.alice, "wall")
        self.assertEqual(users_db.me(self.alice)["on_wall"], 0)

    def test_never_answered(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": "True"} for n in range(1, 4)), {"Object ID": 9, "Title": "Not a highlight"})
        day = server.never_answered()
        self.assertIn(day["id"], (1, 2, 3))
        self.assertIsNone(day["first"])
        users_db.add_poem(self.alice, "Secret", "Hush", False, day["id"])
        self.assertIsNone(server.never_answered()["first"])
        users_db.add_comment(self.bob, "Me first", art_id=day["id"])
        users_db.add_poem(self.alice, "Late", "Second", True, day["id"])
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE comments SET created = strftime('%Y-%m-%d 00:00:00', 'now')")
        again = server.never_answered()
        self.assertEqual((again["id"], again["first"]["username"]), (day["id"], "bob"))  # the same all day, and who was first
        self.ago("comments", 1)
        self.tomorrow()
        self.assertNotEqual(server.never_answered()["id"], day["id"])  # answered yesterday
        for n in (1, 2, 3):
            users_db.add_comment(self.bob, "x", art_id=n)
        self.tomorrow()
        self.assertIsNone(server.never_answered())

    def tomorrow(self):
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("DELETE FROM days")

    def test_the_same_work_until_midnight(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": "True"} for n in range(1, 9)))
        day = server.never_answered()["id"]
        private, untied = users_db.add_poem(self.alice, "Old", "Mine", False, day), users_db.add_poem(self.bob, "Older", "Ours")
        self.ago("poems", 3)
        users_db.edit_poem(self.alice, private, "Old", "Mine", True, day)  # public now
        seen = server.never_answered()
        self.assertEqual((seen["id"], seen["first"]["username"], seen["poem"]["title"]), (day, "alice", "Old"))
        users_db.delete_poem(self.alice, private)
        self.assertEqual((server.never_answered()["id"], server.never_answered()["first"]), (day, None))
        users_db.edit_poem(self.bob, untied, "Older", "Ours", True, day)  # tied to it now
        self.assertEqual(server.never_answered()["first"]["username"], "bob")
        users_db.add_comment(self.alice, "Hello", art_id=day)
        self.assertEqual(server.never_answered()["first"]["username"], "alice")  # said today, before what is older

    def test_not_a_work_without_a_picture(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": "True"} for n in range(1, 9)))
        with contextlib.closing(server.connect()) as con, con:
            con.executemany("INSERT INTO images VALUES (?, '', '', '[]')", [(n,) for n in range(1, 8)])
        self.assertEqual(server.never_answered()["id"], 8)

    def test_a_heart_put_back_is_not_news(self):
        poem = users_db.add_poem(self.alice, "Sea", "Blue")
        users_db.like_poem(self.bob, poem, True)
        users_db.follow(self.bob, "alice", True)
        self.ago("poem_likes", 2, "added")
        self.ago("follows", 2, "added")
        users_db.seen(self.alice, "news")
        for on in (False, True, False, True):
            users_db.like_poem(self.bob, poem, on)
            users_db.follow(self.bob, "alice", on)
        self.assertEqual((users_db.me(self.alice)["news"], len(users_db.profile("alice", self.alice)["news"])), (0, 2))

    def test_a_busy_poem_leaves_room_for_hearts(self):
        poem = users_db.add_poem(self.alice, "Sea", "Blue")
        users_db.like_poem(self.bob, poem, True)
        self.ago("poem_likes", 1, "added")
        with contextlib.closing(users_db.connect()) as con, con:
            con.executemany("INSERT INTO comments (user_id, poem_id, body) VALUES (?, ?, ?)", [(self.bob, poem, f"x{n}") for n in range(27)])
        self.assertGreater(users_db.me(self.alice)["news"], 20)  # the page says 20+
        self.assertIn("hearts", {n["what"] for n in users_db.profile("alice", self.alice)["news"]})


class Shared(TinyMuseum, Base):
    def setUp(self):
        super().setUp()
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.cid = users_db.create_collection(self.alice, "Trip", "", False)
        users_db.add_art(self.alice, self.cid, 1)

    def test_invite_join_save_leave(self):
        self.assertRefused(404, users_db.collection, self.cid, self.bob)
        users_db.invite(self.alice, self.cid, " @Bob ")
        self.assertEqual([(n["what"], n["title"], n["new"]) for n in users_db.profile("bob", self.bob)["news"]], [("invite", "Trip", True)])
        self.assertEqual(users_db.collection(self.cid, self.bob)["shared"], "invited")  # look before you answer
        self.assertRefused(404, users_db.add_art, self.bob, self.cid, 2)  # not in yet
        self.assertEqual(users_db.collection(self.cid, self.bob)["members"], [])
        users_db.join(self.bob, self.cid)
        users_db.add_art(self.bob, self.cid, 2, 1)
        seen = users_db.collection(self.cid, self.bob)
        self.assertEqual([(i["art_id"], i["by"]) for i in seen["items"]], [(1, None), (2, "bob")])
        self.assertEqual((seen["shared"], seen["mine"], seen["with"], [m["username"] for m in seen["members"]]), ("joined", False, 1, ["bob"]))
        me = users_db.me(self.bob)
        self.assertEqual((me["collections"], me["saved"]), ([{"id": self.cid, "name": "Trip", "owner": "alice"}], {"1": [self.cid], "2": [self.cid]}))
        self.assertRefused(403, users_db.remove_art, self.bob, self.cid, 1)  # hers
        for forbidden in ((users_db.delete_collection, self.bob, self.cid), (users_db.update_collection, self.bob, self.cid, "Mine", "", True),
                          (users_db.reorder, self.bob, self.cid, []), (users_db.invite, self.bob, self.cid, "carol"),
                          (users_db.leave, self.bob, self.cid, "bob"), (users_db.add_pic, self.bob, self.cid, PNG)):
            self.assertRefused(404, *forbidden)
        users_db.leave(self.bob, self.cid)
        self.assertRefused(404, users_db.collection, self.cid, self.bob)
        self.assertRefused(404, users_db.add_art, self.bob, self.cid, 3)
        self.assertEqual(len(users_db.collection(self.cid, self.alice)["items"]), 2)  # what he saved stays

    def test_the_visit_with_their_voices(self):
        def voice(uid, title, public=True):
            with contextlib.closing(users_db.connect()) as con, con:
                con.execute("INSERT INTO shelf (user_id, kind, title, maker, link, note, art_id, public, file) VALUES (?, 'recording', ?, '', '', '', 1, ?, ?)",
                            (uid, title, public, title + ".mp3"))
        told = lambda: {art: v["title"] for art, v in users_db.collection(self.cid, self.alice)["voices"].items()}
        voice(self.carol, "not in it")
        voice(self.alice, "secret", False)
        self.assertEqual(told(), {})
        voice(self.alice, "hers")
        voice(self.bob, "his")
        self.assertEqual(told(), {1: "hers"})
        users_db.invite(self.alice, self.cid, "bob")
        self.assertEqual(told(), {1: "hers"})
        users_db.join(self.bob, self.cid)
        self.assertEqual(told(), {1: "his"})  # the latest
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE collections SET public = 1")
        self.assertIsNone(users_db.collection(self.cid, None)["voices"][1]["display_name"])  # outside: a voice, no name
        users_db.block(self.carol, "bob", True)
        self.assertEqual([v["title"] for v in users_db.collection(self.cid, self.carol)["voices"].values()], ["hers"])

    def test_no_is_no(self):
        users_db.invite(self.alice, self.cid, "bob")
        self.assertRefused(409, users_db.invite, self.alice, self.cid, "bob")
        self.assertRefused(404, users_db.report, self.carol, "collection", self.cid, "rude")  # private: it doesn't exist for her
        users_db.report(self.bob, "collection", self.cid, "rude")
        self.assertIn("Trip", users_db.reports()[0]["words"])
        users_db.leave(self.bob, self.cid)
        self.assertRefused(409, users_db.invite, self.alice, self.cid, "bob")
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE refusals SET said = datetime('now', '-31 days')")
        users_db.invite(self.alice, self.cid, "bob")
        users_db.leave(self.alice, self.cid, "bob")  # taken back: a day, not a month
        self.assertRefused(409, users_db.invite, self.alice, self.cid, "bob")
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE refusals SET said = datetime(said, '-1 day')")
        users_db.invite(self.alice, self.cid, "bob")
        users_db.leave(self.bob, self.cid)
        self.assertEqual(users_db.export_data(self.bob)["collections_you_said_no_to_or_left"][0]["collection_id"], self.cid)
        users_db.asked_lately[self.alice] = [time.time()] * 20
        self.assertRefused(429, users_db.invite, self.alice, self.cid, "carol")

    def test_undo_gives_it_back_to_who_saved_it(self):
        users_db.invite(self.alice, self.cid, "bob")
        users_db.join(self.bob, self.cid)
        users_db.add_art(self.bob, self.cid, 2)
        self.assertEqual((users_db.me(self.bob)["not_yours"], users_db.me(self.alice)["not_yours"]), ([f"1/{self.cid}"], []))
        users_db.remove_art(self.alice, self.cid, 2)
        users_db.add_art(self.alice, self.cid, 2, 1, "bob")
        users_db.remove_art(self.bob, self.cid, 2)
        users_db.add_art(self.alice, self.cid, 3, 1, "carol")  # not in it: hers
        self.assertEqual([i["by"] for i in users_db.collection(self.cid, self.alice)["items"]], [None, None])

    def test_everyone_sees_how_many_never_who(self):
        users_db.invite(self.alice, self.cid, "bob")
        users_db.join(self.bob, self.cid)
        users_db.invite(self.alice, self.cid, "carol")
        users_db.add_art(self.bob, self.cid, 2)
        users_db.update_collection(self.alice, self.cid, "Trip", "", True)
        seen = users_db.collection(self.cid, None)
        self.assertEqual((seen["with"], seen["members"]), (1, []))
        self.assertNotIn("bob", json.dumps(seen))
        self.assertEqual(len(users_db.collection(self.cid, self.alice)["members"]), 2)  # she sees who hasn't answered
        self.assertEqual(len(users_db.collection(self.cid, self.bob)["members"]), 1)

    def test_its_pictures_and_the_ends(self):
        users_db.add_pic(self.alice, self.cid, PNG)
        name = users_db.collection(self.cid, self.alice)["items"][-1]["filename"]
        self.assertFalse(users_db.can_see_file(name, self.bob))
        self.assertFalse(users_db.can_see_file(name, None))
        users_db.invite(self.alice, self.cid, "bob")
        users_db.join(self.bob, self.cid)
        self.assertTrue(users_db.can_see_file(name, self.bob))
        users_db.add_art(self.bob, self.cid, 2)
        users_db.block(self.bob, "alice", True)  # out at once, and not invited again
        self.assertFalse(users_db.can_see_file(name, self.bob))
        self.assertRefused(403, users_db.invite, self.alice, self.cid, "bob")
        users_db.delete_account(self.bob, "bobpassword1")
        self.assertEqual([(i["type"], i.get("by")) for i in users_db.collection(self.cid, self.alice)["items"]], [("art", None), ("pic", None), ("art", None)])
        for who, code in (("alice", 400), ("nobody", 404), (None, 404)):
            self.assertRefused(code, users_db.invite, self.alice, self.cid, who)
        self.assertRefused(404, users_db.join, self.carol, self.cid)
        with mock.patch.object(users_db, "MAX_MEMBERS", 0):
            self.assertRefused(403, users_db.invite, self.alice, self.cid, "carol")


class Comfort(TinyMuseum, Base):
    def test_a_zip_with_your_files(self):
        users_db.set_avatar(self.alice, PNG)
        cid = users_db.create_collection(self.alice, "Mine", "", False)
        users_db.add_pic(self.alice, cid, PNG)
        (users_db.UPLOADS / ("a" * 32 + ".mp3")).write_bytes(b"sound")
        with contextlib.closing(users_db.connect()) as con, con:
            for name in ("a", "b"):  # b: its file is gone
                con.execute("INSERT INTO shelf (user_id, kind, title, maker, link, note, public, file) VALUES (?, 'recording', 'Rain', '', '', '', 0, ?)", (self.alice, name * 32 + ".mp3"))
        users_db.add_pic(self.bob, users_db.create_collection(self.bob, "His", "", True), PNG)
        r = FakeRequest("/api/export")
        r.answer(lambda u, _: r.get(u, self.alice))
        head, _, body = r.wfile.getvalue().partition(b"\r\n\r\n")
        self.assertIn(b"Content-Length: %d" % len(body), head)
        with zipfile.ZipFile(io.BytesIO(body)) as pack:
            self.assertIsNone(pack.testzip())
            names = pack.namelist()
            data = json.loads(pack.read("bleu-museum-alice.json"))
            self.assertEqual(pack.read("recordings/Rain.mp3"), b"sound")
        self.assertEqual(sorted(n.split("/")[0] for n in names), ["bleu-museum-alice.json", "pictures", "pictures", "recordings"])
        self.assertEqual(sorted(data["files_in_this_zip"].values()), ["pictures/Untitled.png", "pictures/Your avatar.png", "recordings/Rain (2).mp3", "recordings/Rain.mp3"])
        self.assertEqual(data["files_in_this_zip"][data["profile"]["avatar"]], "pictures/Your avatar.png")
        self.assertEqual((server.exporting, len(list(users_db.UPLOADS.glob("tmp*")))), (set(), 0))

    def test_names_in_the_zip(self):
        with contextlib.closing(users_db.connect()) as con, con:
            for n, title in enumerate(("../../etc/passwd", "CON", "a:b?*", "é ñ 猫", "x" * 200, "...")):
                con.execute("INSERT INTO shelf (user_id, kind, title, maker, link, note, public, file) VALUES (?, 'recording', ?, '', '', '', 0, ?)", (self.alice, title, f"{n}.mp3"))
        self.assertEqual([name for name, _ in users_db.files_to_export(self.alice)],
                         [f"recordings/{n}.mp3" for n in ("etc passwd", "CON_", "a b", "é ñ 猫", "x" * 100, "Untitled")])

    def test_the_museum_wakes_up(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": str(n < 4)} for n in range(1, 6)))
        users_db.add_comment(self.bob, "Hello", art_id=1)
        users_db.add_poem(self.alice, "Hush", "x", False, 2)
        users_db.add_poem(self.alice, "Sea", "x", True, 3)
        users_db.add_poem(self.alice, "Sea", "x", True, 5)
        self.assertEqual([w[0] for w in server.awake(None)["works"]], [1, 2, 3])
        self.assertEqual((server.awake(None)["awake"], server.awake(None)["yours"], server.awake(self.alice)["yours"]), ([1, 3], [], [3]))


class SpeakingToEachOther(TinyMuseum, Base):
    def setUp(self):
        super().setUp()
        self.build(*({"Object ID": n, "Title": f"Pond {n}", "Is Highlight": str(n < 4), "Tags": "Ponds"} for n in range(1, 9)))
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))

    def news(self, uid):
        with contextlib.closing(users_db.connect()) as con:
            return [(n["text"], n["named"]) for n in users_db.news(con, uid) if n["what"] == "comment"]

    def test_a_name_in_a_comment(self):
        users_db.add_comment(self.alice, "Look @BOB, @bob! and @alice, @nobody, me@carol.fr", art_id=1)
        self.assertEqual(users_db.comments(None, art_id=1)["comments"][0]["names"], ["bob"])
        self.assertEqual((self.news(self.bob), self.news(self.carol), self.news(self.alice)), ([("Look @BOB, @bob! and @alice, @nobody, me@carol.fr", 1)], [], []))
        users_db.add_comment(self.bob, "Yes", art_id=1)
        users_db.add_comment(self.alice, "So, @bob?", art_id=1)
        self.assertEqual([n for n in self.news(self.bob) if n[0] == "So, @bob?"], [("So, @bob?", 1)])  # once
        poem = users_db.add_poem(self.alice, "Sea", "x", True, None)
        users_db.add_comment(self.alice, "For @carol", poem_id=poem)
        self.assertEqual(self.news(self.carol), [("For @carol", 1)])
        users_db.edit_poem(self.alice, poem, "Sea", "x", False, None)
        self.assertEqual(self.news(self.carol), [])  # private now
        users_db.block(self.carol, "alice", True)
        users_db.add_comment(self.alice, "Hey @carol", art_id=2)
        self.assertEqual((self.news(self.carol), users_db.comments(None, art_id=2)["comments"][0]["names"]), ([], []))

    def test_answers(self):
        poem = users_db.add_poem(self.alice, "Sea", "x", True, None)
        first = users_db.add_comment(self.bob, "One", poem)
        answer = users_db.add_comment(self.carol, "Under one", poem, answers=first)
        users_db.add_comment(self.alice, "Under that", poem, answers=answer)  # the same place
        users_db.add_comment(self.alice, "Two", poem)
        said = lambda who=None, **how: users_db.comments(who, poem, **how)
        self.assertEqual([(c["body"], [a["body"] for a in c["answers"]]) for c in said()["comments"]], [("One", ["Under one", "Under that"]), ("Two", [])])
        self.assertEqual((said()["count"], said()["total"], len(said(only=first)["comments"][0]["answers"]), said(limit=1)["comments"][0]["body"]), (2, 4, 2, "Two"))
        for wrong in (999, "1", -1, [1]):
            self.assertRefused(404, users_db.add_comment, self.bob, "x", poem, None, None, wrong)
        self.assertRefused(404, users_db.add_comment, self.bob, "x", None, 1, None, first)  # said elsewhere
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual([n["answered"] for n in users_db.news(con, self.bob) if n.get("text") == "Under one"], [1])
        users_db.block(self.alice, "bob", True)
        self.assertEqual(([c["body"] for c in said(self.alice)["comments"]], said(self.alice)["total"]), (["Under that", "Two"], 2))  # her own answer stays hers
        self.assertRefused(403, users_db.add_comment, self.alice, "x", poem, None, None, first)
        users_db.delete_comment(self.bob, first)
        self.assertEqual((said()["total"], said()["comments"][0]["body"]), (1, "Two"))

    def test_hearts_and_changes(self):
        said = users_db.add_comment(self.alice, "Hello @bob", art_id=1)
        users_db.like_comment(self.bob, said, True)
        users_db.like_comment(self.bob, said, True)
        one = lambda who: users_db.comments(who, art_id=1)["comments"][0]
        self.assertEqual([(one(who)["likes"], one(who)["liked"]) for who in (None, self.bob, self.carol)], [(1, 0), (1, 1), (1, 0)])
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual([(n["text"], n["count"]) for n in users_db.news(con, self.alice) if n["what"] == "comment hearts"], [("Hello @bob", 1)])
        self.assertRefused(400, users_db.like_comment, self.alice, said, True)
        self.assertRefused(404, users_db.like_comment, self.bob, 999, True)
        hidden = users_db.add_comment(self.alice, "Mine", users_db.add_poem(self.alice, "Hush", "x", False))
        self.assertRefused(404, users_db.like_comment, self.bob, hidden, True)
        users_db.like_comment(self.bob, said, False)
        self.assertRefused(404, users_db.edit_comment, self.bob, said, "Ha")
        users_db.edit_comment(self.alice, said, "Hello @bob")
        self.assertEqual((one(None)["likes"], one(None)["edited"]), (0, 0))  # the same words
        users_db.edit_comment(self.alice, said, "Hello @carol")
        self.assertEqual((one(None)["body"], one(None)["edited"], one(None)["names"]), ("Hello @carol", 1, ["carol"]))
        self.assertEqual((len(self.news(self.carol)), self.news(self.bob)), (1, []))
        users_db.block(self.alice, "bob", True)
        self.assertRefused(403, users_db.like_comment, self.bob, said, True)

    def test_waking_one_up(self):
        say = lambda uid, art: server.waking(art, lambda: users_db.add_comment(uid, "Hello", art_id=art))
        self.assertEqual(say(self.alice, 1)["woke"], {"id": 1, "title": "Pond 1"})
        self.assertNotIn("woke", say(self.bob, 1))
        self.assertNotIn("woke", say(self.bob, 7))  # no highlight
        self.assertNotIn("woke", server.waking(2, lambda: users_db.add_poem(self.alice, "a", "b", False, 2)))
        self.assertIn("woke", server.waking(2, lambda: users_db.add_poem(self.alice, "a", "b", True, 2)))
        secret = users_db.add_poem(self.alice, "a", "b", False, 3)
        r = FakeRequest(f"/api/poems/{secret}/edit", "POST", json.dumps({"title": "a", "body": "b", "public": True, "art_id": 3, "kind": "free"}).encode())
        r.headers["Content-Type"] = "application/json"
        self.assertEqual(r.post(server.urlparse(r.path), self.alice)["woke"]["id"], 3)  # private no more
        self.assertNotIn("woke", server.waking(None, lambda: users_db.add_poem(self.alice, "a", "b", True, None)))

    def test_keep_the_works(self):
        poem = users_db.add_poem(self.alice, "Two", "the pond\na pond", True, None)
        first = lambda who=None: [line["works"][0]["id"] for line in server.hang(users_db.poem(poem, who))["lines"]]
        def keep(uid, works, lines=("the pond", "a pond")):
            r = FakeRequest(f"/api/poems/{poem}/hang", "POST", json.dumps({"works": works, "lines": lines}).encode())
            r.headers["Content-Type"] = "application/json"
            return r.post(server.urlparse(r.path), uid)
        keep(self.alice, [7, 5])
        self.assertEqual(first(), [7, 5])
        for uid, works in ((self.bob, [1, 2]), (self.alice, [1]), (self.alice, [1, 99]), (self.alice, "12"), (self.alice, [True, 2])):
            with self.assertRaises(Bad):
                keep(uid, works)
        self.assertEqual(first(), [7, 5])
        users_db.edit_poem(self.alice, poem, "Two", "a new line\nthe pond\na pond", True, None)
        self.assertEqual(first()[1:], [7, 5])  # they follow their lines
        self.assertRefused(409, keep, self.alice, [7, 5])  # the page is from before
        users_db.edit_poem(self.alice, poem, "Two", "the pond\nanother pond", True, None)
        self.assertEqual(first()[0], 7)
        self.assertEqual(len({w for w in first()}), 2)


class LongTalks(TinyMuseum, Base):
    def setUp(self):
        super().setUp()
        self.build(*({"Object ID": n, "Title": f"Work {n}"} for n in range(1, 4)))
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.say = lambda uid, body, answers=None, art_id=1: users_db.add_comment(uid, body, art_id=art_id, answers=answers)
        self.mock(users_db, "not_too_fast", lambda *_: None)

    def mock(self, where, name, value):
        patch = mock.patch.object(where, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def told(self, uid):
        with contextlib.closing(users_db.connect()) as con:
            return [(n["text"], bool(n["answered"]), bool(n["named"]), n["first"]) for n in users_db.news(con, uid) if n["what"] == "comment"]

    def test_who_was_answered(self):
        first = self.say(self.alice, "One")
        second = self.say(self.bob, "Two", first)
        self.say(self.carol, "Three", second)
        self.assertEqual(self.told(self.bob), [("Three", True, False, first)])
        self.assertCountEqual(self.told(self.alice), [("Two", True, False, first), ("Three", False, False, first)])  # in the order of their seconds
        self.assertEqual([c["to"] for c in users_db.comments(None, art_id=1)["comments"][0]["answers"]], [None, "bob"])

    def test_an_answer_to_someone_who_blocked_you(self):
        for blocker, blocked in ((self.bob, "alice"), (self.alice, "bob")):
            first = self.say(self.bob, "First")
            mine = self.say(self.alice, "Mine", first)
            self.say(self.carol, "Hi @alice", first)
            users_db.block(blocker, blocked, True)
            seen = users_db.comments(self.alice, art_id=1)
            self.assertEqual([(c["body"], c["alone"]) for c in seen["comments"]], [("Mine", True)])
            self.assertEqual((seen["count"], seen["total"]), (1, 1))
            users_db.like_comment(self.carol, mine, True)
            with contextlib.closing(users_db.connect()) as con:
                self.assertEqual([n["first"] for n in users_db.news(con, self.alice) if n["what"] == "comment hearts"], [mine])
            self.assertEqual(self.told(self.alice), [])  # she can't read what it's under
            self.assertRefused(403, self.say, self.alice, "Again", mine)
            self.assertEqual(len(users_db.comments(self.carol, art_id=1)["comments"][0]["answers"]), 2)
            users_db.edit_comment(self.alice, mine, "Changed")
            users_db.delete_comment(self.alice, mine)
            users_db.block(blocker, blocked, False)
            users_db.delete_comment(self.bob, first)

    def test_your_name_in_the_chatter(self):
        self.say(self.alice, "I was here", art_id=2)
        self.say(self.carol, "Look @alice")
        for n in range(22):
            self.say(self.bob, f"Talk {n}", art_id=2)
        told = self.told(self.alice)
        self.assertEqual((len(told), sum(named for _, _, named, _ in told)), (22, 1))

    def test_a_number_only_once(self):
        first = self.say(self.alice, "Gone soon")
        users_db.delete_comment(self.alice, first)
        self.assertGreater(self.say(self.bob, "Another"), first)
        self.assertRefused(404, self.say, self.carol, "To alice", first)

    def test_whole_names(self):
        for body in ("@bob\u00e9", "\u00e9@bob", "Jos\u00e9@bob", "x@bob.fr"):
            self.say(self.alice, body)
        self.assertEqual(self.told(self.bob), [])
        self.say(self.alice, "@nobody1 @nobody2 @nobody3 @nobody4 @nobody5 @bob")  # only real people count
        self.assertEqual(len(self.told(self.bob)), 1)

    def test_a_hundred_answers(self):
        first = self.say(self.alice, "First")
        for n in range(100):
            self.say(self.bob, f"Answer {n}", first)
        seen = users_db.comments(None, art_id=1)
        self.assertEqual(([a["body"] for a in seen["comments"][0]["answers"]], seen["comments"][0]["more"], seen["total"]), (["Answer 97", "Answer 98", "Answer 99"], 97, 101))
        self.assertEqual(len(users_db.comments(None, art_id=1, only=first)["comments"][0]["answers"]), 100)


class InFrontOfThePicture(TinyMuseum, Base):
    def setUp(self):
        super().setUp()
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": str(n == 1)} for n in (1, 2)))
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))

    def test_where_people_point(self):
        first = users_db.add_comment(self.bob, "Here", art_id=1, spot=[100, 200])
        users_db.add_comment(self.bob, "No spot", art_id=1)
        answer = users_db.add_comment(self.alice, "No, there", art_id=1, spot=[900, 800], answers=first)
        users_db.add_comment(self.bob, "Elsewhere", art_id=2, spot=[1, 1])
        seen = lambda who: [(s["id"], s["first"], s["spot"]) for s in users_db.spots(who, 1)]
        self.assertEqual(seen(None), [(answer, first, [900, 800]), (first, first, [100, 200])])
        self.assertEqual(users_db.comments(None, art_id=1, only=first)["comments"][0]["answers"][0]["spot"], [900, 800])
        self.assertEqual(len(users_db.spots(None, 1, limit=1)), 1)
        users_db.block(self.carol, "bob", True)
        self.assertEqual(seen(self.carol), [])  # nor the answer to him

    def test_a_detail_a_day(self):
        today, tomorrow = (str(datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(n)) for n in (0, 1))
        first = users_db.add_comment(self.bob, "Here", art_id=2, spot=[100, 200])
        self.assertIsNone(users_db.detail_of_the_day(None, today))  # the one of today doesn't change because someone spoke
        detail = users_db.detail_of_the_day(None, tomorrow)
        self.assertEqual((detail["comment"], detail["spot"], detail["text"], detail["display_name"]), (first, [100, 200], "Here", "bob"))
        self.assertNotIn("user_id", detail)
        users_db.block(self.carol, "bob", True)
        self.assertIsNone(users_db.detail_of_the_day(self.carol, tomorrow))
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE comments SET created = '2026-01-01 10:00:00'")
        wall = lambda q="": FakeRequest("/").get(server.urlparse("/api/search?" + q), None).get("detail")
        self.assertEqual((wall()["work"]["id"], wall("q=work"), wall("offset=1")), (2, None, None))

    def test_a_postcard_of_a_detail(self):
        users_db.send_postcard(self.alice, "bob", 1, "This hand", [10, 990])
        card = users_db.send_postcard(self.alice, "bob", 1, "All of it")
        self.assertEqual([users_db.postcard(self.bob, n)["spot"] for n in (card - 1, card)], [[10, 990], None])
        for wrong in ([1], [1, 1001], "1,5", {}, [True, 1]):
            self.assertRefused(400, users_db.send_postcard, self.alice, "bob", 1, "x", wrong)

    def test_walk_through_your_year(self):
        for what, made, day in (("poems", users_db.add_poem(self.alice, "Hush", "my line\nmore", False, 1), "2025-03-02"), ("comments", users_db.add_comment(self.alice, "Ah", art_id=2), "2025-03-01"),
                                ("comments", users_db.add_comment(self.alice, "Oh", art_id=2), "2025-07-31")):
            with contextlib.closing(users_db.connect()) as con, con:
                con.execute(f"UPDATE {what} SET created = ? WHERE id = ?", (day + " 22:30:00", made))
        users_db.add_poem(self.alice, "About nothing", "x")
        walk = lambda *zone: [(s["month"], s["work"]["id"], s["text"]) for s in server.year_of(self.alice, 2025, *zone)["walk"]]
        self.assertEqual(walk(), [(3, 1, "my line"), (7, 2, "Oh")])
        self.assertEqual(walk(PARIS), [(3, 1, "my line"), (8, 2, "Oh")])  # already August there

    def test_who_woke_it(self):
        who = lambda viewer=None: (by := users_db.woken(viewer, 1)) and (by["what"], by["id"], by["username"])
        self.assertIsNone(who())
        for uid, what, made, day in ((self.alice, "poems", users_db.add_poem(self.alice, "Hush", "x", False, 1), 1), (self.carol, "comments", users_db.add_comment(self.carol, "Ah", art_id=1), 3),
                                     (self.bob, "poems", users_db.add_poem(self.bob, "Once", "x", True, 1, "story"), 2)):
            with contextlib.closing(users_db.connect()) as con, con:
                con.execute(f"UPDATE {what} SET created = ? WHERE id = ?", (f"2026-01-0{day} 10:00:00", made))
        self.assertEqual((who()[0], who()[2]), ("story", "bob"))  # not the private one before
        users_db.block(self.alice, "bob", True)
        self.assertEqual((who(self.alice)[0], who(self.alice)[2]), ("comment", "carol"))
        talk = users_db.add_comment(self.bob, "First", art_id=2)
        users_db.add_comment(self.carol, "Second", art_id=2, answers=talk)
        self.assertIsNone(users_db.woken(self.alice, 2))  # an answer to someone you don't see: it couldn't be opened
        users_db.delete_comment(self.bob, talk)
        get = lambda n, more="": FakeRequest("/").get(server.urlparse(f"/api/work/{n}/comments?{more}"), None)
        self.assertEqual((get(1, "last=3")["woken"]["username"], get(2, "last=3")["woken"]), ("bob", None))
        self.assertNotIn("woken", get(1))


class PoemsThatAnswer(Base):
    def setUp(self):
        super().setUp()
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.sea = users_db.add_poem(self.alice, "Sea", "The  sea « is » cold\n\n it waits \nfor me", True)

    def told(self, uid, what):
        with contextlib.closing(users_db.connect()) as con:
            return [(n.get("username"), n["title"], n.get("text"), n.get("count")) for n in users_db.news(con, uid) if n["what"] == what]

    def test_a_poem_for_a_poem(self):
        mine = users_db.add_poem(self.bob, "Shore", "I wait too", True)
        users_db.answer_poem(self.bob, mine, self.sea)
        seen = lambda who=None: [p["title"] for p in users_db.poem(self.sea, who)["answered_by"]]
        self.assertEqual((seen(), users_db.poem(mine, None)["answers"]["title"]), (["Shore"], "Sea"))
        self.assertEqual(self.told(self.alice, "poem answer"), [("bob", "Shore", None, None)])
        self.assertRefused(400, users_db.answer_poem, self.alice, self.sea, self.sea)
        self.assertRefused(404, users_db.answer_poem, self.carol, mine, self.sea)
        for nothing in (None, 999, "1", True, 10**20):
            self.assertRefused(404, users_db.answer_poem, self.bob, mine, nothing)
        def write(**more):  # like the page: the poem and what it answers, in one go
            r = FakeRequest("/api/poems", "POST", json.dumps({"title": "Wave", "body": "me too", "public": True, **more}).encode())
            r.answer(lambda u, _: r.post(u, self.carol))
            return json.loads(r.wfile.getvalue().split(b"\r\n\r\n")[1])
        lost, wave = write(answers=999), write(answers=self.sea)
        self.assertEqual((lost["refused"], users_db.poem(lost["id"], None)["answers"]), ("No such poem", None))  # saved all the same
        self.assertEqual(("refused" in wave, sorted(seen())), (False, ["Shore", "Wave"]))
        for poem in lost, wave:
            users_db.delete_poem(self.carol, poem["id"])
        users_db.block(self.carol, "bob", True)
        self.assertEqual(seen(self.carol), [])
        users_db.edit_poem(self.bob, mine, "Shore", "I wait too", False, None, "free")
        self.assertEqual((seen(), seen(self.alice), self.told(self.alice, "poem answer")), ([], [], []))  # private now
        users_db.delete_poem(self.alice, self.sea)
        self.assertIsNone(users_db.poem(mine, self.bob)["answers"])
        secret = users_db.add_poem(self.alice, "Secret", "x", False)
        self.assertRefused(404, users_db.answer_poem, self.bob, mine, secret)

    def test_the_line_you_love(self):
        seen = lambda who=None: (lambda p: (p["loved_line"], p["my_line"]))(users_db.poem(self.sea, who))
        users_db.love_line(self.bob, self.sea, "it waits")
        users_db.love_line(self.carol, self.sea, "for me")
        self.assertEqual(seen(self.carol), ({"line": "it waits", "count": 1}, "for me"))  # as many: the first in the poem
        users_db.love_line(self.carol, self.sea, "it waits")  # one each
        self.assertEqual(seen(), ({"line": "it waits", "count": 2}, None))
        self.assertEqual(self.told(self.alice, "line hearts"), [(None, "Sea", "it waits", 2)])
        self.assertRefused(400, users_db.love_line, self.alice, self.sea, "it waits")
        for wrong in ("waits", "", 3):
            self.assertRefused(409, users_db.love_line, self.bob, self.sea, wrong)
        users_db.love_line(self.bob, self.sea, None)
        self.assertEqual(seen()[0]["count"], 1)
        users_db.edit_poem(self.alice, self.sea, "Sea", "it waits", False, None, "free")
        self.assertEqual(users_db.export_data(self.carol)["lines_you_love"], [])  # private now
        users_db.edit_poem(self.alice, self.sea, "Sea", "it waits no more", True, None, "free")
        self.assertEqual(self.told(self.alice, "line hearts"), [])  # a piece of a line isn't the line
        users_db.edit_poem(self.alice, self.sea, "Sea", "it sleeps", True, None, "free")
        self.assertEqual((seen(self.carol), self.told(self.alice, "line hearts")), ((None, None), []))
        users_db.block(self.alice, "bob", True)
        self.assertRefused(403, users_db.love_line, self.bob, self.sea, "it sleeps")

    def test_your_notebook(self):
        ask = lambda path, uid=None: FakeRequest("/").get(server.urlparse(path), uid)
        users_db.write_note(self.alice, 1, "  The blue\n\n\n\nof the door ")
        users_db.write_note(self.alice, 2, "Gold")
        self.assertEqual((ask("/api/work/1/note", self.alice), ask("/api/work/1/note", self.bob), ask("/api/work/1/note")), ({"body": "The blue\n\nof the door"}, {"body": ""}, {"body": ""}))
        self.assertEqual([n["art_id"] for n in users_db.notes(self.alice)], [2, 1])
        self.assertEqual(users_db.notes(self.bob), [])
        self.assertRefused(401, ask, "/api/notes")
        self.assertRefused(400, users_db.write_note, self.alice, 1, "x" * 4001)
        self.assertRefused(409, lambda: users_db.write_note(self.alice, 1, "Mine", "Something older"))
        self.assertEqual(users_db.note(self.alice, 1), "The blue\n\nof the door")
        self.assertEqual(users_db.write_note(self.alice, 1, " Mine ", "The blue\n\nof the door"), "Mine")
        self.assertEqual(users_db.write_note(self.alice, 1, "Mine", "The blue\n\nof the door"), "Mine")  # sent twice: the answer was lost
        self.assertEqual(users_db.write_note(self.alice, 1, "Less", "The blue\n\nof the door", ["Mine ", "Less"]), "Less")  # its own, not another tab's
        users_db.write_note(self.alice, 1, " ")  # emptied
        self.assertEqual([n["body"] for n in users_db.notes(self.alice)], ["Gold"])
        self.assertEqual([n["body"] for n in users_db.export_data(self.alice)["notes"]], ["Gold"])

    @mock.patch.object(server, "arts", lambda ids: [{"id": n} for n in ids if n < 20])
    def test_side_by_side(self):
        ask = lambda path, uid=None: FakeRequest("/").get(server.urlparse(path), uid)
        for wrong in ("1/1", "1/999999999"):
            self.assertRefused(404, ask, "/api/pair/" + wrong)
        seen = ask("/api/pair/2/1", self.bob)
        self.assertEqual(([w["id"] for w in seen["works"]], seen["mine"], seen["counts"]), ([2, 1], None, None))
        users_db.prefer(self.alice, 2, 1, 1)
        self.assertIsNone(ask("/api/pair/1/2", self.bob)["counts"])  # not before you chose
        users_db.prefer(self.bob, 1, 2, 2)
        users_db.prefer(self.carol, 1, 2, 2)
        self.assertEqual((ask("/api/pair/1/2", self.bob)["counts"], ask("/api/pair/2/1", self.bob)["counts"]), ([1, 2], [2, 1]))
        users_db.prefer(self.bob, 2, 1, 1)  # another mind
        self.assertEqual(ask("/api/pair/1/2", self.bob)["counts"], [2, 1])
        users_db.prefer(self.bob, 1, 2, None)
        self.assertEqual((ask("/api/pair/1/2", self.bob)["mine"], ask("/api/pair/1/2")["counts"]), (None, None))
        self.assertRefused(400, users_db.prefer, self.bob, 1, 2, 3)

    def test_the_word_of_the_day(self):
        self.assertEqual(len({words.word_of(str(datetime.date(2027, 1, 1) + datetime.timedelta(days=n)))["en"] for n in range(len(words.WORDS))}), len(words.WORDS))  # each comes once
        ask = lambda path, uid=None: FakeRequest("/").get(server.urlparse(path), uid)
        today, *before = users_db.days_back(30)
        for wrong in ("2027-02-31", "2999-01-01", "1999-01-01"):
            self.assertRefused(404, ask, "/api/word/" + wrong)
        for wrong in ("2020-01-01", 3, "x"):
            self.assertRefused(400, lambda: users_db.add_poem(self.alice, "Sea", "x", word=wrong))
        sea = users_db.add_poem(self.alice, "Sea", "x", word=today)
        secret = users_db.add_poem(self.alice, "Secret", "x", False, word=before[-1])
        seen = ask("/api/word")
        self.assertEqual((seen["day"], seen["word"], [p["title"] for p in seen["poems"]], seen["more"]), (today, words.word_of(today), ["Sea"], False))
        self.assertEqual((len(seen["days"]), seen["days"][0]["count"], seen["days"][-1]["count"]), (31, 1, 0))  # not the private one
        self.assertEqual(ask(f"/api/poems/{sea}")["word"], {"day": today, **words.word_of(today)})
        users_db.block(self.carol, "alice", True)
        self.assertEqual((ask("/api/word", self.carol)["poems"], ask("/api/word", self.carol)["days"][0]["count"]), ([], 0))
        users_db.delete_poem(self.alice, secret)
        for n in range(21):
            users_db.add_poem(self.bob, f"P{n}", "x", word=before[0])
        first = ask(f"/api/word/{before[0]}")
        rest = ask(f"/api/word/{before[0]}?before={first['poems'][-1]['id']}")
        self.assertEqual((len(first["poems"]), first["more"], [p["title"] for p in rest["poems"]], rest["more"]), (20, True, ["P0"], False))

    def test_booklets(self):
        secret = users_db.add_poem(self.alice, "Secret", "nobody reads it", False)
        theirs = users_db.add_poem(self.bob, "Shore", "I wait too", True)
        for wrong in ([], None, ["1"], [True], [10**20], list(range(1, 102))):
            self.assertRefused(400, users_db.save_booklet, self.alice, None, "Tides", wrong)
        self.assertRefused(404, users_db.save_booklet, self.alice, None, "Tides", [theirs])
        self.assertRefused(400, users_db.save_booklet, self.alice, None, " ", [self.sea])
        book = users_db.save_booklet(self.alice, None, "Tides", [secret, self.sea, secret])
        titles = lambda who: [p["title"] for p in users_db.booklet(book, who)["poems"]]
        on_profile = lambda who: [(b["title"], b["poems"]) for b in users_db.profile("alice", who)["booklets"]]
        self.assertEqual((titles(self.alice), titles(None)), (["Secret", "Sea"], ["Sea"]))
        self.assertEqual((on_profile(self.alice), on_profile(None)), ([("Tides", 2)], [("Tides", 1)]))
        self.assertNotIn("user_id", users_db.booklet(book, None))
        self.assertRefused(404, users_db.save_booklet, self.bob, book, "Mine", [theirs])
        self.assertRefused(404, users_db.delete_booklet, self.bob, book)
        self.assertEqual(users_db.report(self.bob, "booklet", book, "rude")[0], "alice")
        self.assertEqual(users_db.reports()[0]["words"], "Tides")
        users_db.save_booklet(self.alice, book, "Secrets", [secret])
        self.assertEqual(on_profile(None), [])  # nothing in it for them
        for who in (self.bob, None):
            self.assertRefused(404, users_db.booklet, book, who)
        self.assertIsNone(users_db.reports()[0]["words"])
        self.assertEqual(users_db.export_data(self.alice)["booklets"][0]["poems"], [secret])
        users_db.save_booklet(self.alice, book, "Secrets", [self.sea])  # all others: still the same booklet
        users_db.save_booklet(self.alice, book, "Secrets", [secret])
        users_db.delete_poem(self.alice, secret)  # its last poem: it goes too
        self.assertRefused(404, users_db.booklet, book, self.alice)
        self.assertEqual(users_db.reports(), [])

    def test_a_private_poem_is_news_once_public(self):
        mine = users_db.add_poem(self.bob, "Shore", "I wait too", False)
        users_db.answer_poem(self.bob, mine, self.sea)
        users_db.dedicate(self.bob, mine, "alice")
        both = lambda: [len(self.told(self.alice, what)) for what in ("poem for you", "poem answer")]
        self.assertEqual(both(), [0, 0])
        users_db.edit_poem(self.bob, mine, "Shore", "I wait too", True, None, "free")
        self.assertEqual(both(), [1, 1])
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE poems SET for_since = datetime('now', '-40 days'), answered = datetime('now', '-40 days') WHERE id = ?", (mine,))
        for public in (False, True):  # the first time only
            users_db.edit_poem(self.bob, mine, "Shore", "I wait too", public, None, "free")
        self.assertEqual(both(), [0, 0])

    def test_off_your_poem(self):
        mine = users_db.add_poem(self.bob, "Shore", "I wait too", True)
        answers = lambda: [p["title"] for p in users_db.poem(self.sea, None)["answered_by"]]
        users_db.answer_poem(self.bob, mine, self.sea)
        for who, which in ((self.carol, mine), (self.bob, mine), (self.alice, 999), (self.alice, None), (self.alice, 10**20)):
            self.assertRefused(404, users_db.untie, who, self.sea, which)
        users_db.untie(self.alice, self.sea, mine)
        self.assertEqual((answers(), users_db.poem(mine, None)["title"]), ([], "Shore"))
        self.assertRefused(403, users_db.answer_poem, self.bob, mine, self.sea)
        for name, who in (("alice", self.alice), ("carol", self.carol)):  # everyone who took their name off stays off
            other = mine if name == "carol" else users_db.add_poem(self.bob, "Other", "x", True)
            users_db.dedicate(self.bob, other, name)
            users_db.dedicate(who, other, "")
            self.assertRefused(403, users_db.dedicate, self.bob, other, name)

    def test_a_block_unties_everything(self):
        mine = users_db.add_poem(self.bob, "Shore", "I wait too", True)
        users_db.answer_poem(self.bob, mine, self.sea)
        users_db.dedicate(self.bob, mine, "alice")
        users_db.dedicate(self.alice, self.sea, "bob")
        cid = users_db.create_collection(self.alice, "Water", "")
        users_db.invite(self.alice, cid, "bob")
        users_db.join(self.bob, cid)
        users_db.add_art(self.bob, cid, 1)
        users_db.set_words(self.bob, cid, 1, "Mine")
        users_db.write_in(self.bob, cid, "Lovely")
        users_db.block(self.alice, "bob", True)
        self.assertEqual((users_db.poem(mine, None)["for"], users_db.poem(mine, None)["answers"], users_db.poem(self.sea, None)["for"]), (None, None, None))
        seen = users_db.collection(cid, None)
        self.assertEqual((seen["items"][0]["words"], seen["guests"]), ("", []))

    def test_for_someone(self):
        who = lambda viewer=None: users_db.poem(self.sea, viewer)["for"]
        users_db.dedicate(self.alice, self.sea, "@bob")
        self.assertEqual((who()["username"], self.told(self.bob, "poem for you")), ("bob", [("alice", "Sea", None, None)]))
        self.assertRefused(404, users_db.dedicate, self.carol, self.sea, "")  # not hers
        self.assertRefused(400, users_db.dedicate, self.alice, self.sea, "alice")
        users_db.dedicate(self.bob, self.sea, "")
        self.assertEqual((who(), self.told(self.bob, "poem for you")), (None, []))
        self.assertRefused(403, users_db.dedicate, self.alice, self.sea, "bob")
        users_db.block(self.carol, "alice", True)
        self.assertRefused(403, users_db.dedicate, self.alice, self.sea, "carol")
        secret = users_db.add_poem(self.alice, "Secret", "x", False)
        self.assertRefused(403, users_db.dedicate, self.alice, self.sea, "bob")
        users_db.dedicate(self.alice, secret, "bob")
        self.assertEqual(self.told(self.bob, "poem for you"), [])  # not before he can read it
        self.assertEqual(users_db.export_data(self.alice)["poems"][-1]["for_someone"], "bob")


class RealVoices(Base):
    def test_taken_off_for_good(self):
        voice, other = self.record(self.bob, "One"), self.record(self.bob, "Two")
        second = users_db.add_poem(self.alice, "Second", "a b\nc", True)
        reads = lambda poem: [r["title"] for r in users_db.poem(poem, None)["readings"]]
        for poem in (self.pond, second):
            users_db.lend_voice(self.bob, poem, voice)
        thing = lambda: next(t for t in users_db.profile("bob", None)["shelf"] if t["id"] == voice)
        self.assertEqual(thing()["reads"]["title"], "Second")  # the newest
        users_db.edit_poem(self.alice, second, "Renamed", "a b\n\nc", True, None, "free")
        self.assertEqual(len(reads(second)), 1)  # the same lines
        users_db.edit_poem(self.alice, second, "Renamed", "other words", True, None, "free")
        self.assertEqual(reads(second), [])  # nobody read these
        mine = users_db.poem(self.pond, None)["readings"][0]["id"]
        users_db.stop_reading(self.bob, mine)
        users_db.lend_voice(self.bob, self.pond, other)
        users_db.stop_reading(self.alice, users_db.poem(self.pond, None)["readings"][0]["id"])
        self.assertRefused(403, users_db.lend_voice, self.bob, self.pond, voice)

    def setUp(self):
        super().setUp()
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.pond = users_db.add_poem(self.alice, "Pond", "An old pond\nA frog\nSplash", True, None, "haiku")

    def record(self, uid, title, public=True):
        with tempfile.TemporaryFile() as made:
            made.write((b"\xff\xfb\x90\x64" + bytes(413)) * 40)
            return users_db.add_recording(uid, ("recording", title, "", "", "", None, "", public), made)

    def readings(self, viewer=None):
        return [(r["username"], r["title"], r["turn_id"]) for r in users_db.poem(self.pond, viewer)["readings"]]

    def test_read_by_people(self):
        voice, other, secret = self.record(self.bob, "Me reading"), self.record(self.bob, "Again"), self.record(self.bob, "Secret", False)
        song = users_db.add_thing(self.bob, "song", "La mer", "", "", "", None, "", True)
        for wrong in (secret, song, 0, self.record(self.alice, "Hers")):
            self.assertRefused(404, users_db.lend_voice, self.bob, self.pond, wrong)
        users_db.lend_voice(self.bob, self.pond, voice)
        users_db.lend_voice(self.bob, self.pond, other)  # one each
        self.assertEqual(self.readings(), [("bob", "Again", None)])
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual([(n["username"], n["title"]) for n in users_db.news(con, self.alice) if n["what"] == "reading"], [("bob", "Pond")])
        reads = lambda viewer=None: {t["title"]: t["reads"] and t["reads"]["title"] for t in users_db.profile("bob", viewer)["shelf"]}
        self.assertEqual(reads(), {"La mer": None, "Again": "Pond", "Me reading": None})
        users_db.block(self.carol, "bob", True)
        self.assertEqual(self.readings(self.carol), [])
        users_db.block(self.carol, "alice", True)
        users_db.block(self.carol, "bob", False)
        self.assertIsNone(reads(self.carol)["Again"])  # not the poem of someone they blocked
        users_db.edit_thing(self.bob, other, "recording", "Again", "", "", "", None, "", False)
        self.assertEqual(self.readings(), [])
        users_db.edit_thing(self.bob, other, "recording", "Again", "", "", "", None, "", True)
        self.assertEqual(len(users_db.export_data(self.bob)["poems_you_read_aloud"]), 1)
        number = users_db.poem(self.pond, None)["readings"][0]["id"]
        self.assertRefused(404, users_db.stop_reading, self.carol, number)
        users_db.stop_reading(self.bob, number)
        users_db.lend_voice(self.bob, self.pond, voice)
        users_db.delete_thing(self.bob, voice)
        self.assertEqual(self.readings(), [])
        users_db.lend_voice(self.bob, self.pond, other)
        users_db.edit_poem(self.alice, self.pond, "Pond", "An old pond\nA frog\nSplash", False, None, "haiku")
        self.assertEqual((reads()["Again"], self.readings(self.alice)), (None, []))  # private now

    def test_your_own_lines(self):
        turn = users_db.add_turn(self.bob, self.pond, "Rings\nReeds")
        mine, hers = self.record(self.bob, "My lines"), self.record(self.alice, "My haiku")
        self.assertRefused(404, users_db.lend_voice, self.alice, self.pond, hers, turn)
        users_db.lend_voice(self.alice, self.pond, hers)
        users_db.lend_voice(self.bob, self.pond, mine, turn)
        users_db.lend_voice(self.bob, self.pond, mine)  # all of it too
        self.assertEqual(self.readings(), [("alice", "My haiku", None), ("bob", "My lines", turn), ("bob", "My lines", None)])
        users_db.delete_turn(self.bob, turn)
        self.assertEqual(len(self.readings()), 2)


class LookFurther(TinyMuseum, Base):
    def test_an_artists_room(self):
        self.build({"Object ID": "1", "Title": "Wave", "Artist Display Name": "Katsushika Hokusai"}, {"Object ID": "2", "Title": "Fuji", "Artist Display Name": "Katsushika Hokusai", "Is Highlight": "True"},
                   {"Object ID": "3", "Title": "Pot", "Artist Display Name": "Unknown"}, {"Object ID": "4", "Title": "Cats", "Artist Display Name": "Kuniyoshi"})
        users_db.add_artist(self.alice, "Katsushika Hokusai")
        seen = users_db.add_poem(self.bob, "Blue", "x", True, 1)
        users_db.add_poem(self.bob, "Secret", "x", False, 1)
        users_db.add_poem(self.bob, "Cats", "x", True, 4)
        users_db.add_thing(self.bob, "song", "La mer", "Debussy", "https://example.com", "", None, "katsushika hokusai", True)
        room = lambda name, viewer=None: server.artist_room(name, viewer)
        found = room("Katsushika Hokusai")
        self.assertEqual((found["name"], found["count"], found["loved"]), ("Katsushika Hokusai", 2, 1))
        self.assertEqual([w["id"] for w in found["works"]], [2, 1])  # the masterpiece first
        self.assertEqual([p["id"] for p in found["poems"]], [seen])
        self.assertEqual([t["title"] for t in found["things"]], ["La mer"])
        users_db.block(self.alice, "bob", True)
        found = room("Katsushika Hokusai", self.alice)
        self.assertEqual((found["poems"], found["things"]), ([], []))
        for name in ("", "Unknown", "Nobody Here", '"', "!!", "a\0b", "x" * 2000):
            self.assertRefused(404, room, name)

    def test_at_the_same_time_elsewhere(self):
        work = lambda n, room, y0, y1, star="True": {"Object ID": str(n), "Title": f"Work {n}", "Department": room, "Is Highlight": star, "Object Begin Date": str(y0), "Object End Date": str(y1)}
        self.build(work(1, "Asian Art", 1830, 1832, "False"), work(2, "Paintings", 1825, 1825), work(3, "Arms", 1840, 1840), work(4, "Arms", 1835, 1835), work(5, "Asian Art", 1831, 1831),
                   work(6, "Costume", 1900, 1900), work(7, "Egypt", 1600, 1900), work(8, "Medieval", 1830, 1830, "False"), work(9, "Photographs", 1700, 1990, "False"))
        found = [w["id"] for w in server.elsewhere(1)]
        self.assertEqual(len(found), 2)
        self.assertIn(2, found)
        self.assertEqual(found, [w["id"] for w in server.elsewhere(1)])
        self.assertEqual((server.elsewhere(9), server.elsewhere(6), server.elsewhere(99)), ([], [], []))  # vague, alone, not there

    def test_the_word_on_the_walls(self):
        work = lambda n, title, star="False": {"Object ID": str(n), "Title": title, "Is Highlight": star}
        self.build(work(1, "A stone lion, sitting"), work(2, "Stone head"), work(3, "The stone bridge", "True"), work(4, "Stone head"), work(5, "Stoneware jar"), work(6, "Lion"))
        self.assertEqual([w["id"] for w in server.works_named("stone")], [3, 2, 1])
        self.assertEqual(server.works_named("breath"), [])

    def test_through_time(self):
        self.assertEqual([server.century_number(y) for y in (-500, -401, -100, -1, 1, 100, 101, 1900, 1901)], [-5, -5, -1, -1, 1, 1, 2, 19, 20])
        work = lambda n, y0, y1, star="True": {"Object ID": str(n), "Title": f"Work {n}", "Is Highlight": star, "Object Begin Date": str(y0), "Object End Date": str(y1)}
        self.build(work(1, -320, -280), work(2, 1785, 1790), work(3, 1789, 1789, "False"), work(4, 1700, 1990), work(5, 1750, 1751), work(6, 1801, 1850, "False"))
        found = server.centuries()
        self.assertEqual([f["century"] for f in found], [-3, 18])
        self.assertIn(found[1]["work"]["id"], (2, 5))
        self.assertEqual(found, server.centuries())
        ask = lambda path, uid=None: FakeRequest("/").get(server.urlparse(path), uid)
        poem = users_db.add_poem(self.alice, "Then", "x", True, 3)
        users_db.add_poem(self.alice, "Secret", "x", False, 3)
        year = ask("/api/time/1789")
        self.assertEqual(([w["id"] for w in year["works"]], year["count"], [p["id"] for p in year["poems"]]), ([2, 3], 2, [poem]))
        users_db.block(self.bob, "alice", True)
        self.assertEqual(ask("/api/time/1789", self.bob)["poems"], [])
        self.assertEqual([w["id"] for w in ask("/api/time/-300")["works"]], [1])
        self.assertEqual(ask("/api/time/3")["works"], [])
        self.assertEqual([w["id"] for w in ask("/api/time/1789?skip=1")["works"]], [3])
        for wrong in ("0", "9999"):
            self.assertRefused(404, ask, "/api/time/" + wrong)


class Exhibitions(Base):
    def setUp(self):
        super().setUp()
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.cid = users_db.create_collection(self.alice, "Water", "")
        users_db.add_art(self.alice, self.cid, 1)
        users_db.invite(self.alice, self.cid, "bob")
        users_db.join(self.bob, self.cid)
        users_db.add_art(self.bob, self.cid, 2)

    def words(self, viewer=None):
        return {i["art_id"]: i["words"] for i in users_db.collection(self.cid, viewer)["items"]}

    def test_words_on_the_wall(self):
        users_db.set_words(self.alice, self.cid, 1, " The cold ")
        users_db.set_words(self.bob, self.cid, 2, "My sea")
        self.assertEqual(self.words(), {1: "The cold", 2: "My sea"})
        self.assertRefused(403, users_db.set_words, self.alice, self.cid, 2, "Not mine")
        self.assertRefused(403, users_db.set_words, self.bob, self.cid, 1, "")
        self.assertRefused(404, users_db.set_words, self.carol, self.cid, 1, "x")
        self.assertRefused(404, users_db.set_words, self.alice, self.cid, 9, "x")
        self.assertRefused(400, users_db.set_words, self.alice, self.cid, 1, "x" * 201)
        users_db.block(self.carol, "bob", True)
        self.assertEqual(self.words(self.carol)[2], "")
        self.assertEqual(users_db.export_data(self.bob)["works_you_saved_there"][0]["words"], "My sea")
        users_db.set_words(self.alice, self.cid, 2, "")  # the owner takes them off
        self.assertEqual(self.words()[2], "")
        users_db.set_words(self.bob, self.cid, 2, "Again")
        users_db.report(self.carol, "collection", self.cid, "rude")
        self.assertIn("Again", users_db.reports()[0]["words"])
        self.assertEqual(users_db.hung_in(None, 2)[0]["words"], "")  # under the owner's name they would look like hers
        users_db.leave(self.bob, self.cid)
        self.assertEqual(self.words()[2], "")  # he couldn't take them back any more
        users_db.remove_art(self.alice, self.cid, 2)
        self.assertFalse(users_db.add_art(self.alice, self.cid, 2, 2, "bob"))  # Undo: not the owner's words either
        users_db.delete_account(self.bob, "bobpassword1")
        self.assertEqual(self.words(), {1: "The cold", 2: ""})  # the work stays, not as if she had said it

    def rooms(self):
        return [(i["art_id"], i["room"]) for i in users_db.collection(self.cid, None)["items"]]

    def test_rooms(self):
        users_db.add_art(self.alice, self.cid, 3)
        self.assertRefused(404, users_db.set_room, self.bob, self.cid, "art:1", "Mine")
        for wrong in ("art:9", "pic:1", "x", None, "art:-1"):
            self.assertRefused(404, users_db.set_room, self.alice, self.cid, wrong, "Winter")
        self.assertRefused(400, users_db.set_room, self.alice, self.cid, "art:1", "x" * 61)
        users_db.set_room(self.alice, self.cid, "art:1", " Winter ")
        users_db.set_room(self.alice, self.cid, "art:3", "Spring")
        self.assertEqual(self.rooms(), [(1, "Winter"), (2, ""), (3, "Spring")])
        users_db.reorder(self.alice, self.cid, ["art:3", "art:1", "art:2"])
        self.assertEqual(self.rooms(), [(3, "Spring"), (1, "Winter"), (2, "")])
        users_db.remove_art(self.alice, self.cid, 1)
        self.assertEqual(self.rooms(), [(3, "Spring"), (2, "Winter")])  # the room stays
        users_db.add_art(self.alice, self.cid, 1, 2)  # Undo
        users_db.set_room(self.alice, self.cid, "art:1", "Winter")
        self.assertEqual(sorted(self.rooms()), [(1, "Winter"), (2, ""), (3, "Spring")])
        users_db.report(self.carol, "collection", self.cid, "rude")
        self.assertIn("Spring", users_db.reports()[0]["words"])
        users_db.set_room(self.alice, self.cid, "art:3", "")
        self.assertEqual(dict(self.rooms())[3], "")

    def test_rooms_when_you_arrange(self):
        users_db.add_art(self.alice, self.cid, 3)
        users_db.set_room(self.alice, self.cid, "art:1", "Winter")
        for wrong in ([], {"art:9": "x"}, {"art:1": ""}, {"art:1": "x" * 61}, {"art:1": 3}):
            self.assertRefused(400, users_db.reorder, self.alice, self.cid, ["art:2", "art:1", "art:3"], wrong)
        users_db.reorder(self.alice, self.cid, ["art:2", "art:1", "art:3"], {"art:2": "Winter"})  # the first two swapped
        self.assertEqual(self.rooms(), [(2, "Winter"), (1, ""), (3, "")])
        users_db.add_art(self.bob, self.cid, 4)
        users_db.reorder(self.alice, self.cid, ["art:2", "art:4", "art:1", "art:3"], {"art:4": "Spring"})
        users_db.remove_art(self.bob, self.cid, 4)
        self.assertEqual(self.rooms(), [(2, ""), (1, "Spring"), (3, "")])
        users_db.add_art(self.bob, self.cid, 4)  # Undo, by who isn't the owner
        self.assertEqual(self.rooms(), [(2, ""), (4, "Spring"), (1, ""), (3, "")])
        users_db.remove_art(self.bob, self.cid, 4)
        users_db.set_room(self.alice, self.cid, "art:1", "")  # she takes the title off meanwhile
        users_db.add_art(self.bob, self.cid, 4)
        self.assertEqual(self.rooms(), [(2, ""), (4, ""), (1, ""), (3, "")])

    def test_the_guest_book(self):
        pages = lambda viewer=None: [(g["username"], g["body"]) for g in users_db.collection(self.cid, viewer)["guests"]]
        users_db.write_in(self.carol, self.cid, "Cold and lovely")
        users_db.write_in(self.carol, self.cid, "Lovely")  # one page each
        users_db.write_in(self.bob, self.cid, "Mine too")
        self.assertEqual(pages(self.carol)[0], ("carol", "Lovely"))
        self.assertEqual(len(pages()), 2)
        self.assertRefused(400, users_db.write_in, self.alice, self.cid, "Me")
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual(sorted((n["username"], n["text"], n["collection"]) for n in users_db.news(con, self.alice) if n["what"] == "guest"), [("bob", "Mine too", self.cid), ("carol", "Lovely", self.cid)])
        page = next(g["id"] for g in users_db.collection(self.cid, None)["guests"] if g["username"] == "carol")
        self.assertEqual(users_db.report(self.bob, "guest", page, "rude")[0], "carol")
        self.assertEqual(users_db.reports()[0]["words"], "Lovely")
        self.assertRefused(404, users_db.tear_out, self.bob, page)
        users_db.tear_out(self.alice, page)
        self.assertEqual((pages(), users_db.reports()), ([("bob", "Mine too")], []))
        users_db.write_in(self.bob, self.cid, "")
        self.assertEqual(pages(), [])
        self.assertRefused(400, users_db.write_in, self.bob, self.cid, "  ")  # there was none
        self.assertRefused(403, users_db.write_in, self.carol, self.cid, "Again")  # taken out: for good
        self.assertEqual([users_db.collection(self.cid, who)["turned_away"] for who in (self.carol, self.bob, None)], [True, False, False])
        told = lambda: [n["username"] for n in users_db.news(con, self.alice) if n["what"] == "guest"]
        with contextlib.closing(users_db.connect()) as con:
            users_db.write_in(self.bob, self.cid, "One\n\n \n\n\nTwo")
            self.assertEqual(pages(), [("bob", "One\n\nTwo")])
            with con:
                con.execute("UPDATE guests SET created = '2020-01-01 10:00:00'")
            users_db.write_in(self.bob, self.cid, "")
            users_db.write_in(self.bob, self.cid, "Back")
            self.assertEqual(told(), [])  # the same day: not news again
        dave = users_db.user_of(users_db.signup("davina", "davepassword"))
        users_db.write_in(dave, self.cid, "Again")
        users_db.write_in(self.bob, self.cid, "")
        users_db.block(self.bob, "davina", True)
        self.assertEqual((pages(self.bob), len(pages())), ([], 1))
        page = users_db.collection(self.cid, None)["guests"][0]["id"]
        users_db.update_collection(self.alice, self.cid, "Water", "", False)
        outsider = users_db.user_of(users_db.signup("dave", "davepassword"))
        self.assertRefused(404, users_db.write_in, outsider, self.cid, "x")
        self.assertRefused(404, users_db.report, outsider, "guest", page, "rude")
        self.assertEqual(pages(self.alice), [])  # who can't come in any more isn't in it
        users_db.invite(self.alice, self.cid, "dave")
        self.assertRefused(403, users_db.write_in, outsider, self.cid, "x")  # only asked: not in it yet
        users_db.write_in(dave, self.cid, "")  # but can always empty it
        users_db.block(self.alice, "carol", True)
        users_db.update_collection(self.alice, self.cid, "Water", "", True)
        self.assertRefused(403, users_db.write_in, self.carol, self.cid, "x")

    def test_collections_that_look_alike(self):
        alike = lambda viewer=None: [(c["name"], c["common"]) for c in users_db.collection(self.cid, viewer)["alike"]]
        self.assertEqual(alike(), [])
        for who, name, public, works in ((self.carol, "One", True, [1, 7]), (self.carol, "Both", True, [1, 2]), (self.bob, "Secret", False, [1, 2]), (self.alice, "Hers", True, [1]), (self.bob, "Other", True, [8])):
            cid = users_db.create_collection(who, name, "", public)
            for work in works:
                users_db.add_art(who, cid, work)
        self.assertEqual(alike(), [("Both", 2), ("One", 1)])
        self.assertEqual(alike(self.carol), [])  # not your own
        users_db.block(self.bob, "carol", True)
        self.assertEqual(alike(self.bob), [])

    def test_hearts_for_a_collection(self):
        self.assertEqual(users_db.like_collection(self.carol, self.cid, True), 1)
        self.assertRefused(400, users_db.like_collection, self.alice, self.cid, True)
        seen = users_db.collection(self.cid, self.carol)
        self.assertEqual((seen["likes"], seen["liked"]), (1, 1))
        with contextlib.closing(users_db.connect()) as con:
            told = [n for n in users_db.news(con, self.alice) if n["what"] == "collection hearts"]
        self.assertEqual([(n["title"], n["count"], n["collection"]) for n in told], [("Water", 1, self.cid)])
        self.assertNotIn("username", told[0])
        users_db.update_collection(self.alice, self.cid, "Water", "", False)
        self.assertRefused(404, users_db.like_collection, self.carol, self.cid, False)
        self.assertEqual(users_db.like_collection(self.bob, self.cid, True), 2)  # he is in it
        users_db.update_collection(self.alice, self.cid, "Water", "", True)
        users_db.block(self.alice, "carol", True)
        self.assertRefused(403, users_db.like_collection, self.carol, self.cid, True)

    def test_hung_in(self):
        users_db.set_words(self.alice, self.cid, 1, "The cold")
        other = users_db.create_collection(self.bob, "Snow", "")
        users_db.add_art(self.bob, other, 1)
        secret = users_db.create_collection(self.bob, "Secret", "", False)
        users_db.add_art(self.bob, secret, 1)
        names = lambda viewer=None: [(c["name"], c["words"]) for c in users_db.hung_in(viewer, 1)]
        self.assertEqual(names(), [("Water", "The cold"), ("Snow", "")])
        users_db.like_collection(self.carol, other, True)
        self.assertEqual(names(), [("Snow", ""), ("Water", "The cold")])
        users_db.block(self.carol, "bob", True)
        self.assertEqual(names(self.carol), [("Water", "The cold")])


class TwoPeople(TinyMuseum, Base):
    def setUp(self):
        super().setUp()
        self.build(*({"Object ID": n, "Title": f"Work {n}"} for n in range(1, 6)))
        self.carol = users_db.user_of(users_db.signup("carol", "carolpassword"))

    def news(self, uid):
        with contextlib.closing(users_db.connect()) as con:
            return users_db.news(con, uid)

    def cards(self, uid):
        with contextlib.closing(users_db.connect()) as con:
            return [c["body"] for c in users_db.postcards(con, uid)]

    def test_a_postcard_to_find(self):
        self.assertRefused(400, users_db.send_postcard, self.alice, "bob", 1, "Here", None, True)
        card = users_db.send_postcard(self.alice, "bob", 1, "Here", [10, 20], True)
        self.assertEqual((users_db.postcard(self.bob, card)["body"], users_db.postcard(self.bob, card)["to_find"], self.cards(self.bob)), ("", 1, [""]))
        self.assertEqual([n["text"] for n in self.news(self.bob)], [""])
        self.assertEqual(users_db.export_data(self.bob)["postcards_you_got"][0]["body"], "")
        users_db.found_postcard(self.carol, card)
        users_db.found_postcard(self.alice, card)
        self.assertEqual(self.cards(self.bob), [""])  # only who got it
        users_db.found_postcard(self.bob, card)
        self.assertEqual((users_db.postcard(self.bob, card)["body"], users_db.postcard(self.bob, card)["to_find"]), ("Here", 0))

    def test_a_postcard_for_a_day(self):
        now = datetime.datetime.now(PARIS).date()
        on = lambda days: str(now + datetime.timedelta(days=days))
        for wrong in (on(0), on(-1), on(400), "soon", 5, "2027-02-31"):
            self.assertRefused(400, users_db.send_postcard, self.alice, "bob", 1, "x", None, False, wrong, PARIS)
        later = users_db.send_postcard(self.alice, "bob", 1, "Later", None, False, on(3), PARIS)
        now_one = users_db.send_postcard(self.alice, "bob", 2, "Now")
        for call in (users_db.postcard, users_db.throw_postcard):
            self.assertRefused(404, call, self.bob, later)
        self.assertRefused(404, users_db.report, self.bob, "postcard", later, "rude")
        self.assertEqual((self.cards(self.bob), len(self.news(self.bob)), len(users_db.export_data(self.bob)["postcards_you_got"])), (["Now"], 1, 1))
        sent = lambda: [(c["body"], c["on_its_way"]) for c in users_db.sent_postcards(self.alice)]
        self.assertEqual(sent(), [("Now", 0), ("Later", 1)])
        self.assertRefused(404, users_db.take_back, self.bob, later)
        self.assertRefused(409, users_db.take_back, self.alice, now_one)
        with contextlib.closing(users_db.connect()) as con, con:
            self.assertTrue(con.execute("SELECT created FROM postcards WHERE id = ?", (later,)).fetchone()[0][11:] in ("06:00:00", "07:00:00"))  # 8 in Paris
            con.execute("UPDATE postcards SET created = datetime('now', '-1 second') WHERE id = ?", (later,))  # the day has come
            con.execute("UPDATE postcards SET created = datetime('now', '-1 day') WHERE id = ?", (now_one,))
        self.assertEqual(self.cards(self.bob), ["Later", "Now"])  # by the day they arrived
        self.assertEqual([c["id"] for c in users_db.more_postcards(self.bob, later)], [now_one])
        users_db.throw_postcard(self.bob, later)
        users_db.block(self.bob, "alice", True)
        self.assertEqual(sent(), [("Now", 0), ("Later", 0)])  # she isn't told
        gone = users_db.send_postcard(self.alice, "carol", 1, "Oops", None, False, on(1), PARIS)
        users_db.take_back(self.alice, gone)
        self.assertRefused(404, users_db.take_back, self.alice, gone)  # another tab did it
        self.assertEqual(len(sent()), 2)

    def test_a_postcard(self):
        card = users_db.send_postcard(self.alice, "@BOB", 1, " For you ")
        self.assertEqual((self.cards(self.bob), self.cards(self.alice), self.cards(self.carol)), (["For you"], [], []))
        self.assertEqual([(n["what"], n["postcard"], n["text"]) for n in self.news(self.bob)], [("postcard", card, "For you")])
        self.assertEqual(users_db.postcard(self.bob, card)["body"], "For you")
        for call in ((users_db.postcard, self.alice, card), (users_db.postcard, self.carol, card), (users_db.throw_postcard, self.carol, card), (users_db.throw_postcard, self.alice, card),
                     (users_db.report, self.carol, "postcard", card, "rude"), (users_db.send_postcard, self.alice, "nobody", 1, "x")):
            self.assertRefused(404, *call)
        self.assertRefused(400, users_db.send_postcard, self.alice, "alice", 1, "x")
        self.assertRefused(400, users_db.send_postcard, self.alice, "bob", 1, "x" * 201)
        for _ in range(2):
            users_db.send_postcard(self.alice, "bob", 2, "Again")
        self.assertRefused(429, users_db.send_postcard, self.alice, "bob", 2, "Again")
        self.assertEqual(len(users_db.export_data(self.bob)["postcards_you_got"]), 3)
        self.assertEqual(users_db.export_data(self.alice)["postcards_you_sent"][0]["sent_to"], "bob")
        users_db.report(self.bob, "postcard", card, "rude")
        users_db.throw_postcard(self.bob, card)
        self.assertEqual(self.cards(self.bob), ["Again", "Again"])
        self.assertRefused(404, users_db.postcard, self.bob, card)
        self.assertEqual([(r["kind"], r["by"], r["words"]) for r in users_db.reports()], [("postcard", "alice", "For you")])  # still there to be read
        users_db.settle("postcard", card, False)
        for c in users_db.more_postcards(self.bob, 2**31):
            users_db.throw_postcard(self.bob, c["id"])
        self.assertRefused(429, users_db.send_postcard, self.alice, "bob", 2, "A fourth")  # thrown away or not
        self.assertEqual(len(users_db.export_data(self.alice)["postcards_you_sent"]), 3)  # nor is she told
        users_db.block(self.bob, "alice", True)
        self.assertEqual((self.cards(self.bob), self.news(self.bob)), ([], []))
        self.assertRefused(403, users_db.send_postcard, self.alice, "bob", 1, "x")

    def test_in_common(self):
        for uid, public, works in ((self.alice, False, (1, 2, 3)), (self.bob, True, (2, 3, 4)), (self.bob, False, (1,))):
            c = users_db.create_collection(uid, f"C{works[0]}", "", public)
            for n in works:
                users_db.add_art(uid, c, n)
        users_db.add_artist(self.alice, "Degas")
        users_db.add_artist(self.bob, "Degas")
        common = lambda who: users_db.profile("bob", who)["common"]
        self.assertEqual((common(self.alice)["artists"], sorted(common(self.alice)["works"])), (["Degas"], [2, 3]))  # not 1: it's private
        nothing = {"artists": [], "works": []}
        self.assertEqual([common(who) for who in (None, self.bob, self.carol)], [nothing] * 3)
        users_db.block(self.bob, "alice", True)
        self.assertEqual(common(self.alice), nothing)

    def test_hearts_for_a_song(self):
        song = users_db.add_thing(self.alice, "song", "La mer", "", "", "", 1, "", True)
        secret = users_db.add_thing(self.alice, "book", "Mine", "", "", "", 1, "", False)
        self.assertEqual(users_db.like_thing(self.bob, song, True), 1)
        self.assertEqual([(t["likes"], t["liked"]) for who in (self.bob, self.carol, None) for t in users_db.profile("alice", who)["shelf"]], [(1, 1), (1, 0), (1, 0)])
        self.assertEqual([(n["what"], n["title"], n["count"]) for n in self.news(self.alice)], [("song hearts", "La mer", 1)])
        self.assertRefused(400, users_db.like_thing, self.alice, song, True)
        self.assertRefused(404, users_db.like_thing, self.bob, secret, True)
        self.assertEqual(users_db.like_thing(self.bob, song, False), 0)
        users_db.block(self.alice, "bob", True)
        self.assertRefused(403, users_db.like_thing, self.bob, song, True)


class ThisWeek(TinyMuseum, Base):
    def test_guess_the_year(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": str(n != 9), "Object Date": str(1800 + n), "Object Begin Date": str(1800 + n if n < 8 else 1700), "Object End Date": str(1800 + n)} for n in range(1, 10)))
        game = server.guess_game(None)
        self.assertEqual((len(game["works"]), game["played"]), (5, None))
        self.assertEqual([w["id"] for w in game["works"]], [w["id"] for w in server.guess_game(self.bob)["works"]])
        self.assertTrue({w["id"] for w in game["works"]} <= set(range(1, 8)))  # no highlight, or made in a hundred years: no
        right = [w["years"][0] for w in game["works"]]
        self.assertEqual([server.points(g, [1800, 1805]) for g in (1800, 1805, 1807, 1780, 1500)], [100, 100, 99, 90, 0])
        play = lambda uid, guesses, day=game["day"]: server.guess_game(uid, {"day": day, "guesses": guesses})["played"]
        self.assertEqual(play(self.bob, [g + 2 for g in right]), {"guesses": [g + 2 for g in right], "score": 495, "others": 0, "beaten": 0})
        self.assertEqual(play(self.bob, right)["score"], 495)  # once a day
        self.assertEqual({k: v for k, v in play(self.alice, right).items() if k != "guesses"}, {"score": 500, "others": 1, "beaten": 1})
        self.assertEqual(server.guess_game(self.bob)["played"]["beaten"], 0)
        for wrong in (None, right[:4], [*right[:4], "1800"], [*right[:4], 9999], [*right[:4], True]):
            self.assertRefused(400, play, self.alice, wrong)
        self.assertRefused(409, play, self.alice, right, "2020-01-01")
        self.assertEqual(users_db.export_data(self.bob)["games"][0]["score"], 495)
        with contextlib.closing(server.connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO images (id, small) SELECT id, '' FROM art")
        self.assertEqual(server.guess_game(self.bob)["works"], game["works"])  # the Met has no picture any more: the same five until tomorrow

    def test_beat_me(self):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        seen = lambda uid: [(r["username"], r["asked"], r["shown"], r["game"] and r["game"]["score"]) for r in users_db.rivals(uid, today)]
        news = lambda uid: [(n["what"], n["username"], n["points"], n["yours"]) for n in self.news_of(uid) if n["what"].startswith("challenge")]
        self.assertRefused(400, users_db.challenge, self.alice, "bob", today)  # not before you played
        users_db.play(self.alice, today, [1500] * 5, 300)
        for status, name in ((404, "nobody"), (400, "alice")):
            self.assertRefused(status, users_db.challenge, self.alice, name, today)
        users_db.challenge(self.alice, "@bob", today)
        self.assertEqual(seen(self.bob), [("alice", True, False, None)])  # nothing before he played
        self.assertEqual(news(self.bob), [("challenge", "alice", None, None)])
        self.assertRefused(404, users_db.show_game, self.bob, "alice", today)
        users_db.play(self.bob, today, [1600] * 5, 250)
        self.assertEqual(seen(self.bob), [("alice", True, False, 300)])
        self.assertEqual((seen(self.alice), news(self.alice)), ([("bob", False, False, None)], []))  # he didn't say yes
        self.assertRefused(409, users_db.challenge, self.bob, "alice", today)
        users_db.show_game(self.bob, "alice", today)
        self.assertEqual(seen(self.alice), [("bob", False, True, 250)])
        self.assertEqual(news(self.alice), [("challenge answered", "bob", 250, 300)])
        self.assertRefused(404, users_db.show_game, self.alice, "bob", today)
        self.assertEqual(users_db.export_data(self.bob)["people_who_challenged_you"][0]["username"], "alice")
        users_db.block(self.bob, "alice", True)
        self.assertEqual((seen(self.alice), seen(self.bob), news(self.alice), news(self.bob)), ([], [], [], []))
        self.assertRefused(403, users_db.challenge, self.alice, "bob", today)

    def news_of(self, uid):
        with contextlib.closing(users_db.connect()) as con:
            return users_db.news(con, uid)

    def test_days_in_a_row_and_the_middle(self):
        for day in ("2026-02-25", "2026-02-27", "2026-02-28", "2026-03-01"):
            users_db.play(self.alice, day, [1500] * 5, 400 if day == "2026-02-25" else 100)
        row = lambda day: users_db.days_played(self.alice, day)
        self.assertEqual((row("2026-03-01"), row("2026-02-25")["row"], row("2026-03-02")["row"]), ({"row": 3, "best": 400, "games": 4}, 1, 0))
        users_db.play(self.bob, "2026-03-01", [1600, 1400, 1700, 1700, 1700], 1)
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        users_db.play(carol, "2026-03-01", [1610, 1900, 1700, 1700, 1700], 1)
        users_db.play(users_db.user_of(users_db.signup("dave", "davepassword1")), "2026-03-01", [1950, 1410, 1700, 1700, 1700], 1)
        users_db.play(users_db.user_of(users_db.signup("erin", "erinpassword1")), "2026-03-01", [1660, 1410, 1700, 1700, 1700], 1)
        middle = lambda: users_db.middle_guesses(self.alice, "2026-03-01")
        self.assertIsNone(middle())  # four: you could tell who
        frank = users_db.user_of(users_db.signup("frank", "frankpassword"))
        users_db.play(frank, "2026-03-01", [1630, 1410, 1700, 1700, 1700], 1)
        self.assertEqual(middle(), [1650, 1400, 1700, 1700, 1700])  # 1630, but not exactly
        users_db.challenge(self.alice, "bob", "2026-03-01")
        self.assertIsNone(middle())  # not with who you play against
        users_db.play(users_db.user_of(users_db.signup("gina", "ginapassword1")), "2026-03-01", [1630] * 5, 1)
        self.assertEqual(middle()[0], 1650)
        users_db.block(self.alice, "frank", True)
        self.assertIsNone(middle())

    def test_no_work_twice_in_two_months(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Is Highlight": "True", "Object Date": "1800", "Object Begin Date": "1800", "Object End Date": "1800"} for n in range(1, 311)))
        days = [(datetime.date(2027, 1, 1) + datetime.timedelta(n)).isoformat() for n in range(63)]
        works = [w["id"] for day in days[:61] for w in server.todays_works(day)]
        self.assertEqual((len(works), len(set(works))), (305, 305))
        self.assertEqual(len(server.todays_works(days[61])), 5)

    def test_the_theme_changes_on_monday(self):
        week = [server.theme_of_the_week(datetime.date(2027, 1, d)) for d in (4, 10, 11)]
        self.assertEqual([w["days"] for w in week], [7, 1, 7])
        self.assertEqual(week[0]["en"], week[1]["en"])
        self.assertNotEqual(week[1]["en"], week[2]["en"])
        self.build({"Object ID": 1, "Title": "Wave"})
        get = lambda q: FakeRequest("/").get(server.urlparse("/api/search?q=" + q), None)
        now = server.theme_of_the_week()
        self.assertEqual([get(q).get("theme") for q in ("", now["en"].upper(), server.quote(now["fr"]), "wave")], [now, now, now, None])


class Memories(TinyMuseum, Base):
    def when(self, table, id, created):
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute(f"UPDATE {table} SET created = ? WHERE id = ?", (created + " 10:00:00", id))

    def test_a_comment_points_at_a_spot(self):
        users_db.add_comment(self.alice, "This hand!", art_id=1, spot=[250, 1000])
        users_db.add_comment(self.bob, "Yes", art_id=1)
        self.assertEqual([c["spot"] for c in users_db.comments(None, art_id=1)["comments"]], [[250, 1000], None])
        poem = users_db.add_poem(self.alice, "Sea", "x", True, None)
        for wrong in ([1], [1, 1001], [-1, 5], [True, 5], [1.5, 5], "1,5", {}, 0):
            self.assertRefused(400, users_db.add_comment, self.alice, "Here", None, 1, wrong)
        self.assertRefused(400, users_db.add_comment, self.alice, "Here", poem, None, [1, 1])
        self.assertEqual(users_db.export_data(self.alice)["comments"][0]["spot"], "250,1000")

    def test_on_this_day(self):
        today = datetime.date(2027, 3, 31)
        for title, day in (("month", "2027-02-28"), ("three", "2026-12-31"), ("year", "2026-03-31"), ("near", "2026-03-30"), ("old", "2024-03-31"), ("today", "2027-03-31")):
            self.when("poems", users_db.add_poem(self.alice, title, "x", False, None), day)
        self.when("poems", users_db.add_poem(self.bob, "his", "x", True, None), "2026-03-31")
        self.assertEqual([(m["words"], m["months"]) for m in users_db.memories(self.alice, today)], [("old", 36), ("year", 12), ("three", 3)])
        self.assertEqual(users_db.memories(self.alice, datetime.date(2028, 2, 29)), [])
        self.when("poems", users_db.add_poem(self.alice, "leap", "x", False, None), "2024-02-29")
        self.assertEqual([[m["words"] for m in users_db.memories(self.alice, datetime.date(y, 2, d))] for y, d in ((2025, 28), (2026, 27), (2028, 28), (2028, 29))], [["leap"], [], ["month"], ["leap"]])
        with contextlib.closing(users_db.connect()) as con, con:  # 23:30 in London is the next day in Paris
            con.execute("UPDATE poems SET created = '2025-06-30 23:30:00' WHERE title = 'leap'")
        self.assertEqual([[m["words"] for m in users_db.memories(self.alice, datetime.date(2026, 7, 1), zone)] for zone in (datetime.timezone.utc, PARIS)], [[], ["leap"]])
        with contextlib.closing(users_db.connect()) as con, con:  # July seen in January: two hours then, one now
            con.execute("UPDATE poems SET created = '2026-06-30 22:30:00' WHERE title = 'leap'")
        self.assertEqual([[m["words"] for m in users_db.memories(self.alice, datetime.date(2027, 1, day), PARIS)] for day in (1, 30)], [["leap"], []])
        self.assertNotIn("memories", FakeRequest("/api/profile/alice").get(server.urlparse("/api/profile/alice"), self.bob))

    def test_your_museum_card(self):
        dates = {1: (-200, -100), 2: (1801, 1900), 3: (1850, 1850), 4: (0, 0)}
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Department": "Prints" if n < 4 else "Arms", "Object Begin Date": str(a), "Object End Date": str(b)} for n, (a, b) in dates.items()))
        names = lambda who: {s["name"] for s in server.museum_card(who)["stamps"]}
        empty = server.museum_card(self.bob)
        self.assertEqual((empty["works"], empty["centuries"], empty["stamps"]), (0, 0, []))
        self.assertEqual(empty["rooms"], [{"name": "Arms", "opened": 0}, {"name": "Prints", "opened": 0}])
        for n in (2, 3, 3):
            users_db.record_view(self.alice, n)
        card = server.museum_card(self.alice)
        self.assertEqual((card["works"], card["centuries"], [r["opened"] for r in card["rooms"]]), (2, 1, [0, 2]))
        self.assertEqual(names(self.alice), {"work"})
        poem = users_db.add_poem(self.alice, "Sea", "x", False, None)
        for n in (1, 4):
            users_db.record_view(self.alice, n)
        self.assertEqual(names(self.alice), {"work", "poem", "old", "all rooms"})
        users_db.delete_poem(self.alice, poem)
        self.assertIn("poem", names(self.alice))  # nothing to lose
        self.when("poems", users_db.add_poem(self.bob, "Old", "x"), "2025-03-01")
        self.assertEqual({s["name"]: s["created"] for s in server.museum_card(self.bob)["stamps"]}, {"poem": "2025-03-01 10:00:00"})  # its own day
        self.assertEqual([s["created"] for s in server.museum_card(self.alice)["stamps"] if s["name"] == "work"], [""])  # nobody knows
        shown = lambda: users_db.profile("alice", None)["stamps"]
        self.assertEqual(shown(), [])
        for wrong in (None, "work", [1], ["work", "poem", "old", "all rooms"]):
            self.assertRefused(400, users_db.show_stamps, self.alice, wrong)
        users_db.show_stamps(self.alice, ["old", "work", "hundred"])  # only those you have
        self.assertEqual(sorted(shown()), ["old", "work"])
        users_db.show_stamps(self.alice, [])
        self.assertEqual(shown(), [])
        self.assertEqual(len(users_db.export_data(self.alice)["stamps"]), 4)
        self.assertRefused(401, FakeRequest("/").get, server.urlparse("/api/card"), None)

    def test_your_year(self):
        self.build(*({"Object ID": n, "Title": f"Work {n}", "Artist Display Name": "Degas" if n < 3 else "Unknown", "Department": "Prints"} for n in range(1, 6)))
        for n in (1, 2, 3, 4, 2):
            users_db.record_view(self.alice, n)
        this = datetime.datetime.now(datetime.timezone.utc).year
        poem = users_db.add_poem(self.alice, "Sea", "two words", True, None)
        users_db.like_poem(self.bob, poem, True)
        self.when("comments", users_db.add_comment(self.alice, "Old", art_id=1), "2020-05-01")
        year = server.year_of(self.alice, this)
        self.assertEqual((year["opened"], year["poems"], year["words"], year["comments"], year["hearts"], year["loved"]["title"]), (4, 1, 2, 0, 1, "Sea"))
        self.assertEqual((year["artist"], year["department"], year["top"][0]["id"]), ("Degas", "Prints", 2))
        self.assertEqual((server.year_of(self.alice, 2020)["comments"], server.year_of(self.alice, 2020)["month"]), (1, 5))
        self.assertEqual((server.year_of(self.bob, this)["opened"], server.year_of(self.bob, this)["month"], server.year_of(self.bob, this)["top"]), (0, None, []))
        self.assertRefused(401, FakeRequest("/").get, server.urlparse(f"/api/year/{this}"), None)
        with contextlib.closing(users_db.connect()) as con, con:  # opened in another year too: that one keeps it
            con.execute("UPDATE opened SET year = 2020")
        users_db.record_view(self.alice, 2)
        self.assertEqual([(server.year_of(self.alice, y)["opened"], server.year_of(self.alice, y)["top"][0]["id"]) for y in (2020, this)], [(4, 2), (1, 2)])
        users_db.add_comment(self.alice, "Late", art_id=1)
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE comments SET created = '2021-12-31 23:30:00' WHERE body = 'Late'")
        self.assertEqual([server.year_of(self.alice, 2022, zone)["comments"] for zone in (datetime.timezone.utc, PARIS)], [0, 1])
        self.assertEqual([str(server.zone_of(x)) for x in ("Europe/Paris", "Mars/Base", "../../etc/passwd", "Europe", "", "x" * 99, 60, None)], ["Europe/Paris"] + ["UTC"] * 7)
        users_db.reset_feed(self.alice)
        self.assertEqual(server.year_of(self.alice, 2020)["opened"], 0)


class OnTheWall(TinyMuseum, Base):
    def test_a_song_knows_its_work(self):
        self.build({"Object ID": 1, "Title": "Wave"})
        users_db.add_thing(self.bob, "song", "La mer", "", "", "", 1, "", True)
        users_db.add_thing(self.bob, "book", "Alone", "", "", "", None, "", True)
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("INSERT INTO shelf (user_id, kind, title, maker, link, note, public, file) VALUES (?, 'recording', 'Rain', '', '', '', 1, 'a.mp3')", (self.bob,))
        made = {m["title"]: (m["about"], m["file"]) for m in server.feed({}, None)["made"]}
        self.assertEqual(made, {"La mer": (1, None), "Alone": (None, None), "Rain": (None, "a.mp3")})

    def test_hang_a_poem(self):
        self.build({"Object ID": 1, "Title": "Frog pendant"}, {"Object ID": 2, "Title": "Landscape", "Tags": "Seas|Ships"}, {"Object ID": 3, "Title": "The sea"},
                   {"Object ID": 4, "Title": "Masterpiece", "Is Highlight": "True"})
        poem = users_db.add_poem(self.alice, "Pond", "Les grenouilles\n\nLa mer!\nthe and of\nThe sea", False)
        hung = server.hang(users_db.poem(poem, self.alice))
        self.assertEqual([(line["text"], [w["id"] for w in line["works"]]) for line in hung["lines"]],
                         [("Les grenouilles", [1]), ("La mer!", [2]), ("the and of", [4]), ("The sea", [])])
        r = FakeRequest(f"/api/poems/{poem}/hang")
        r.answer(lambda u, _: r.get(u, self.bob))
        self.assertEqual(r.status(), 404)  # private
        long = users_db.add_poem(self.alice, "Long", "\n".join(["frog"] * 50))
        self.assertEqual(len(server.hang(users_db.poem(long, None))["lines"]), server.MAX_HUNG)
        haiku = users_db.add_poem(self.alice, "Pond", "a\nb\nc", True, None, "haiku")
        users_db.delete_turn(self.bob, users_db.add_turn(self.bob, haiku, "gone\ngone"))
        users_db.add_turn(self.bob, haiku, "his\nlines")
        self.assertEqual([x["text"] for x in server.hang(users_db.poem(haiku, None))["lines"]], ["a", "b", "c", "his", "lines"])
        self.assertTrue(users_db.poem(haiku, self.alice)["locked"] and not users_db.poem(long, None)["locked"])


class Turns(Base):
    def test_go_on_from_a_haiku(self):
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        poem = users_db.add_poem(self.alice, "Pond", "An old silent pond\nA frog jumps in\nSplash", True, None, "haiku")
        turn = lambda uid, n: users_db.add_turn(uid, poem, "\n".join(["a line"] * n))
        wanted = lambda uid: users_db.poem(poem, uid)["next_lines"]
        self.assertEqual((wanted(None), wanted(self.alice), wanted(self.bob)), (2, None, 2))
        self.assertRefused(409, turn, self.alice, 2)  # not after yourself
        self.assertRefused(400, turn, self.bob, 3)
        first = turn(self.bob, 2)
        self.assertRefused(409, turn, self.bob, 3)
        turn(self.alice, 3)
        turn(carol, 2)
        self.assertRefused(400, turn, self.bob, 2)
        turn(self.bob, 3)
        self.assertRefused(409, turn, carol, 2)  # 5 in all
        seen = users_db.poem(poem, carol)["turns"]
        self.assertEqual([(t["username"], t["deletable"]) for t in seen], [("bob", False), ("alice", False), ("carol", True), ("bob", False)])
        self.assertNotIn("user_id", seen[0])
        self.assertEqual({n["what"] for n in users_db.profile("carol", carol)["news"]}, {"turn"})
        self.assertEqual(users_db.me(self.alice)["news"], 3)
        self.assertRefused(404, users_db.delete_turn, carol, first)
        users_db.report(carol, "turn", first, "rude")
        users_db.settle("turn", first, True)
        self.assertEqual(([(t["body"], t["username"]) for t in users_db.poem(poem, None)["turns"]][:2], users_db.reports()), ([("", ""), ("a line\na line\na line", "alice")], []))
        users_db.block(self.alice, "bob", True)
        self.assertEqual([t["username"] for t in users_db.poem(poem, self.alice)["turns"]], ["alice", "carol"])
        self.assertRefused(403, turn, self.bob, 2)
        self.assertEqual(len(users_db.export_data(carol)["lines_after_a_haiku"]), 1)

    def test_two_at_once_and_a_haiku_that_stays(self):
        poem = users_db.add_poem(self.alice, "Pond", "a\nb\nc", True, None, "haiku")
        first = users_db.add_turn(self.bob, poem, "x\ny", 0)
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.assertRefused(409, users_db.add_turn, carol, poem, "x\ny", 0)  # she hadn't seen bob's
        second = users_db.add_turn(carol, poem, "x\ny\nz", first)
        self.assertRefused(409, users_db.edit_poem, self.alice, poem, "Pond", "other\nb\nc", True, None, "haiku")
        self.assertRefused(409, users_db.edit_poem, self.alice, poem, "Pond", "a\nb\nc", True, None, "free")
        users_db.edit_poem(self.alice, poem, "Lake", "a\nb\nc", True, None, "haiku")
        users_db.delete_turn(self.bob, first)
        self.assertRefused(404, users_db.delete_turn, self.bob, first)
        self.assertEqual(users_db.poem(poem, self.bob)["next_lines"], 2)  # carol's 3 lines come before
        users_db.delete_turn(carol, second)
        self.assertEqual((users_db.poem(poem, self.bob)["turns"], users_db.poem(poem, self.bob)["next_lines"]), ([], 2))
        for _ in range(28):
            users_db.delete_turn(self.bob, users_db.add_turn(self.bob, poem, "x\ny"))
        users_db.add_turn(self.bob, poem, "x\ny")
        self.assertRefused(429, users_db.add_turn, self.bob, users_db.add_poem(self.alice, "Two", "a\nb\nc", True, None, "haiku"), "x\ny")

    def test_only_a_public_haiku(self):
        for public, kind in ((False, "haiku"), (True, "free")):
            poem = users_db.add_poem(self.alice, "Pond", "a\nb\nc", public, None, kind)
            self.assertRefused(404, users_db.add_turn, self.bob, poem, "x\ny")
            self.assertEqual((users_db.poem(poem, self.alice)["turns"], users_db.poem(poem, self.alice)["next_lines"]), ([], None))


class Reports(Base):
    def test_from_the_page_to_the_console(self):
        def ask(form, uid):
            r = FakeRequest("/api/report", "POST", json.dumps(form).encode())
            r.answer(lambda u, _: r.post(u, uid))
            return r.status()
        poem, secret = users_db.add_poem(self.bob, "Sea", "Rude\nwords"), users_db.add_poem(self.bob, "Diary", "x", False)
        said = users_db.add_comment(self.bob, "Buy this", poem_id=poem)
        self.assertEqual([ask({"kind": "poem", "thing": poem, "reason": "rude"}, self.alice) for _ in range(2)], [200, 200])
        self.assertEqual(ask({"kind": "account", "thing": "bob", "reason": "spam"}, self.alice), 200)
        self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["owner"], "bob")
        users_db.report(self.alice, "comment", said, "spam")
        self.assertEqual([ask(form, uid) for form, uid in (({"kind": "poem", "thing": secret, "reason": "rude"}, self.alice), ({"kind": "poem", "thing": poem, "reason": "rude"}, self.bob),
                          ({"kind": "poem", "thing": poem, "reason": "x"}, self.alice), ({"kind": "users", "thing": 1, "reason": "rude"}, self.alice),
                          ({"kind": ["poem"], "thing": [1], "reason": "rude"}, self.alice))], [404, 404, 400, 400, 400])
        self.assertEqual({(r["kind"], r["times"], r["by"]) for r in users_db.reports()}, {("poem", 1, "bob"), ("account", 1, "bob"), ("comment", 1, "bob")})
        self.assertRefused(404, users_db.settle, "poem", secret, False)
        users_db.settle("comment", said, False)
        self.assertEqual(users_db.comments(None, poem_id=poem)["count"], 1)  # kept
        users_db.settle("poem", poem, True)
        self.assertRefused(404, users_db.poem, poem, self.bob)
        users_db.set_avatar(self.bob, PNG)
        users_db.settle("account", self.bob, True)
        self.assertEqual((users_db.username_of(self.bob), users_db.reports(), list(users_db.UPLOADS.glob("*"))), (None, [], []))
        self.assertIn('"admin_removed"', users_db.AUDIT_LOG.read_text())

    def test_a_number_used_again(self):
        first = users_db.add_poem(self.bob, "Rude", "words")
        users_db.report(self.alice, "poem", first, "rude")
        users_db.delete_poem(self.bob, first)
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        self.assertEqual(users_db.add_poem(carol, "Innocent", "words"), first)
        self.assertEqual(users_db.reports(), [])
        self.assertRefused(404, users_db.settle, "poem", first, True)
        self.assertEqual(users_db.poem(first, None)["title"], "Innocent")
        users_db.report(self.alice, "poem", first, "spam")
        self.assertEqual([(r["by"], r["reasons"]) for r in users_db.reports()], [("carol", "spam")])

    def test_never_someone_elses(self):
        carol = users_db.user_of(users_db.signup("carol", "carolpassword"))
        poem = users_db.add_poem(carol, "Innocent", "words")
        users_db.report(self.alice, "poem", poem, "spam")
        with contextlib.closing(users_db.connect()) as con, con:  # an old report, from when the number was bob's
            con.execute("UPDATE reports SET owner = ?", (self.bob,))
        self.assertRefused(409, users_db.settle, "poem", poem, True)
        users_db.report(self.bob, "poem", poem, "spam")
        self.assertRefused(409, users_db.settle, "poem", poem, True, self.bob)  # reported too: "yes" was about bob's
        users_db.settle("poem", poem, False, self.bob)
        self.assertEqual([r["by"] for r in users_db.reports()], ["carol"])
        users_db.settle("poem", poem, True, carol)
        self.assertRefused(404, users_db.poem, poem, None)

    def test_not_under_a_private_poem(self):
        poem = users_db.add_poem(self.bob, "Sea", "Blue")
        said = users_db.add_comment(self.bob, "x", poem_id=poem)
        users_db.edit_poem(self.bob, poem, "Sea", "Blue", False, None)
        self.assertRefused(404, users_db.report, self.alice, "comment", said, "spam")

    def test_twenty_a_day(self):
        ids = [users_db.add_comment(self.bob, "x", art_id=1) for _ in range(21)]
        for thing in ids[:20]:
            users_db.report(self.alice, "comment", thing, "spam")
        self.assertRefused(429, users_db.report, self.alice, "comment", ids[20], "spam")


class OnTheProfile(TinyMuseum, Base):
    ask = ArtistsAndPoems.ask

    def test_everyone_sees_them_on_the_profile(self):
        self.build({"Object ID": 1, "Title": "Wave", "Artist Display Name": "Hokusai"})
        for name in ("Hokusai", "Vincent van Gogh", "Monet"):
            self.ask("/api/artists", {"name": name})
        self.ask("/api/artists/remove", {"name": "Hokusai"})
        self.ask("/api/poems", {"title": "First", "body": "a\n\n  b"})
        self.ask("/api/poems", {"title": "Second", "body": "c"})
        first = users_db.profile("alice", None)["poems"][1]
        self.assertEqual(first["body"], "a\n\n  b")  # its lines and indents stay
        self.ask(f"/api/poems/{first['id']}/edit", {"title": "Third", "body": "d", "public": True})
        seen = users_db.profile("alice", self.bob)
        self.assertEqual(seen["artists"], ["Vincent van Gogh", "Monet"])
        self.assertEqual([p["title"] for p in seen["poems"]], ["Second", "Third"])
        self.ask(f"/api/poems/{first['id']}/delete", {})
        self.assertEqual(len(users_db.profile("alice", None)["poems"]), 1)
        self.assertEqual((users_db.profile("bob", None)["artists"], users_db.profile("bob", None)["poems"]), ([], []))


class Backup(Base):
    def test_a_backup_has_everything_and_old_ones_go(self):
        cid = users_db.create_collection(self.alice, "Mine", "", False)
        users_db.add_pic(self.alice, cid, PNG)
        users_db.add_poem(self.alice, "Blue", "The sea")
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "bleu-museum-notes").mkdir()  # not one of ours: it stays
            for day in range(1, 9):
                (folder / f"bleu-museum-2026-01-0{day}-120000").mkdir()
            made = users_db.backup(folder)
            left = sorted(d.name for d in folder.iterdir())
            self.assertEqual((len(left), left[0], made.name in left), (8, "bleu-museum-2026-01-03-120000", True))
            self.assertEqual([made.stat().st_mode & 0o777, (made / "users.db").stat().st_mode & 0o777], [0o700, 0o600])
            self.assertEqual([f.name for f in (made / "uploads").iterdir()], [f.name for f in users_db.UPLOADS.iterdir()])
            with mock.patch.object(users_db, "DB_PATH", made / "users.db"):
                self.assertEqual(users_db.profile("alice", self.alice)["poems"][0]["title"], "Blue")
            photo = next((made / "uploads").iterdir()).name  # the next backup has it too, and no second copy
            old = made.rename(folder / "bleu-museum-2026-02-01-120000")
            made = users_db.backup(folder)
            self.assertEqual((made / "uploads" / photo).stat().st_ino, (old / "uploads" / photo).stat().st_ino)
            (made / "uploads" / photo).write_bytes(b"")  # damaged there: the next backup has the good one
            made = made.rename(folder / "bleu-museum-2026-02-02-120000")
            with mock.patch.object(Path, "chmod", side_effect=PermissionError("a USB stick")):
                made = users_db.backup(folder)
            self.assertEqual((made / "uploads" / photo).read_bytes(), (users_db.UPLOADS / photo).read_bytes())
            left = sorted(d.name for d in folder.iterdir())
            with mock.patch.object(users_db.shutil, "copyfile", side_effect=OSError("disk full")), \
                    mock.patch.object(users_db.os, "link", side_effect=OSError("no links here")), self.assertRaises(OSError):
                users_db.backup(folder)
            self.assertEqual(sorted(d.name for d in folder.iterdir()), left)  # a failed one leaves nothing, and deletes nothing
            self.assertRefused(404, users_db.backup, folder / "not plugged in")
            for inside in (users_db.ROOT, users_db.ROOT / "tests"):
                self.assertRefused(400, users_db.backup, inside)


    def test_a_backup_a_day(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first = users_db.daily_backup(folder)
            self.assertIsNone(users_db.daily_backup(folder))
            stale = folder / "bleu-museum-2026-01-01-000000.partial"
            stale.mkdir()
            yesterday = time.time() - 90000
            for old in (first, stale):
                os.utime(old, (yesterday, yesterday))
            first = first.rename(folder / "bleu-museum-2026-01-01-120000")
            with mock.patch.object(users_db, "MIN_FREE", 10**18):
                self.assertRefused(507, users_db.daily_backup, folder)
            second = users_db.daily_backup(folder)
            self.assertEqual(sorted(folder.iterdir()), [first, second])  # and the one stopped halfway is gone
            self.assertRefused(404, users_db.daily_backup, folder / "not plugged in")
            next_year = time.time() + 3e7  # the clock was wrong that day
            second = second.rename(folder / "bleu-museum-2026-01-02-120000")
            os.utime(second, (next_year, next_year))
            self.assertIsNotNone(users_db.daily_backup(folder))


class People(Base):
    def test_a_name_finds_someone_and_only_their_public_things(self):
        users_db.update_profile(self.alice, "Zoé Martin", "")
        for name, public in (("Open", True), ("SECRET", False)):
            users_db.add_pic(self.alice, users_db.create_collection(self.alice, name, "", public), PNG)
            users_db.add_poem(self.alice, name, "x", public)
        for typed in ("alice", "ALI", "zoe", "Zoé mar", "martin alice"):
            self.assertEqual([p["username"] for p in server.people(typed)], ["alice"], typed)
        for typed in ("", "a", "lice", "zoe bob", "%", "__", "SECRET"):
            self.assertEqual(server.people(typed), [], typed)
        for uid in (None, self.bob, self.alice):
            r = FakeRequest("/api/people?q=alice")
            r.answer(lambda u, _: r.get(u, uid))
            self.assertEqual(r.status(), 200)
            self.assertNotIn(b"SECRET", r.wfile.getvalue())
        found = server.people("alice")[0]
        self.assertEqual(([p["name"] for p in found["pics"]], [p["title"] for p in found["poems"]]), (["Open"], ["Open"]))


    def test_the_exact_name_comes_first(self):
        names = [(i, f"lina{i}", f"Lina {i}") for i in range(1, 7)] + [(7, "lina", "L.")]
        with mock.patch.object(users_db, "names", lambda viewer=None: names), \
                mock.patch.object(users_db, "person", lambda uid: uid if uid != 2 else None):  # 2 was just deleted
            self.assertEqual(server.people("Lina"), [7, 1, 3, 4])
        self.assertIsNone(users_db.person(999))


class PoemsInTheFeed(TinyMuseum, Base):
    def test_works_with_a_poem_come_into_the_feed(self):
        self.build(*({"Object ID": i, "Title": f"Work {i}", "Is Highlight": "True" if i != 200 else "False"} for i in range(1, 201)))
        for art in (150, 160, 170, 180, 200):
            users_db.add_poem(self.bob, "Blue", "The sea", True, art)
        page = lambda uid, offset=0, hl="1": server.feed({"sort": ["foryou"], "hl": [hl], "seed": ["1"], "offset": [str(offset)]}, uid)["items"]
        written = lambda items: {w["id"] for w in items if w.get("reason") == "It inspired a poem"}
        for uid in (None, self.alice):
            first, second = page(uid), page(uid, server.PAGE)
            self.assertEqual(written(first), {150, 160, 170, 180, 200})  # also 200, which isn't a highlight: someone wrote about it
            self.assertEqual(written(second), set())  # never a second time
            self.assertEqual(len({w["id"] for w in first}), len(first))  # none twice
        self.assertIn(200, written(page(None, 0, "0")) | written(page(None, server.PAGE, "0")))
        users_db.hide(self.alice, 150)
        self.assertNotIn(150, written(page(self.alice)) | written(page(self.alice, server.PAGE)))

    def test_one_in_six_is_made_by_people(self):
        self.build(*({"Object ID": i, "Title": f"Work {i}", "Is Highlight": "True"} for i in range(1, 201)))
        for i in range(12):
            users_db.add_poem(self.bob, f"Poem {i}", "The sea", True, 150 + i if i % 2 else None)
        users_db.add_poem(self.bob, "Secret", "The sea", False)
        for n in range(6):
            cid = users_db.create_collection(self.alice, f"Saved {n}", "")
            users_db.add_art(self.alice, cid, 10 + n)
            hers = users_db.create_collection(self.alice, f"Hers {n}", "", n > 0)  # the first one is private
            with contextlib.closing(users_db.connect()) as con, con:
                con.execute("INSERT INTO pics (collection_id, filename, title) VALUES (?, ?, ?)", (hers, f"{n}.png", f"Picture {n}"))
        users_db.create_collection(self.alice, "Empty", "")
        feed = lambda uid, offset, **p: server.feed({"sort": ["foryou"], "hl": ["0"], "seed": ["1"], "offset": [str(offset)], **p}, uid)
        for uid in (None, self.alice):
            seen = []
            for offset in (0, server.PAGE):  # 23 things: two full pages, then what is left
                out = feed(uid, offset)
                poems = [w["id"] for w in out["items"] if w.get("reason") == "It inspired a poem"]
                self.assertGreaterEqual(6 * (len(out["made"]) + len(poems)), len(out["made"]) + len(out["items"]))
                self.assertLess(max(m["at"] for m in out["made"]), len(out["items"]) + 1)
                seen += poems + [(m["what"], m["id"]) for m in out["made"]]
            seen += [(m["what"], m["id"]) for m in feed(uid, 2 * server.PAGE)["made"]] + [
                w["id"] for w in feed(uid, 2 * server.PAGE)["items"] if w.get("reason") == "It inspired a poem"]
            self.assertEqual((len(seen), len(set(seen))), (23, 23))  # all of them, none twice
            self.assertEqual(feed(uid, 3 * server.PAGE)["made"], [])
        titles = {m["title"] for page in range(3) for m in feed(None, page * server.PAGE)["made"]}
        self.assertFalse(titles & {"Secret", "Picture 0", "Empty", "Hers 1"})
        self.assertNotIn("user_id", feed(None, 0)["made"][0])
        self.assertEqual({m["title"] for m in feed(None, 0, q=["picture 3"])["made"]}, {"Picture 3"})  # only what you search for
        self.assertEqual(feed(None, 0, dept=["Asian Art"])["made"], [])
        # the wall as you find it has them too; a search, a filter or an order of date doesn't
        wall = feed(self.alice, 0, sort=["best"], hl=["1"])
        self.assertEqual((len(wall["items"]) + len(wall["made"]), wall["total"]), (48, 200))
        self.assertTrue(all(server.is_feed(p) for p in ({}, {"sort": ["best"], "q": [" "]}, {"sort": ["mix"]}, {"sort": ["foryou"], "q": ["cat"]})))
        self.assertFalse(any(server.is_feed(p) for p in ({"q": ["cat"]}, {"dept": ["Asian Art"]}, {"sort": ["old"]}, {"to": ["1500"]})))


class PoemView(TinyMuseum, Base):
    def test_searching_the_words_of_the_poems(self):
        self.build({"Object ID": 7, "Title": "Vase"}, {"Object ID": 8, "Title": "Bowl of the sea"}, {"Object ID": 9, "Title": "Sea"})
        users_db.add_poem(self.alice, "La forêt", "Calme et verte", True, 7)
        users_db.add_poem(self.bob, "Other", "x", True, 8)
        users_db.add_poem(self.bob, "forêt", "SECRET", False, 8)
        ask = lambda q: [w["id"] for w in server.poem_view({"q": [q]}, "")["items"]]
        self.assertEqual((ask("foret verte"), ask("sea"), ask("secret"), ask(""), ask("nothing")), ([7], [8], [], [8, 7], []))
        users_db.add_poem(self.alice, "Sea", "x", True, 7)
        self.assertEqual((ask("sea"), server.poem_view({"q": ["sea"]}, "")["total"]), ([7, 8], 2))

    def test_the_card_shows_the_poem_that_was_searched(self):
        self.build({"Object ID": 7, "Title": "Vase"})
        for title in ("Forest", "Newest"):
            users_db.add_poem(self.alice, title, "x", True, 7)
        card = lambda q: server.poem_view({"q": [q]}, "")["items"][0]["poem"]
        self.assertEqual([(card(q)["title"], card(q)["count"]) for q in ("forest", "vase", "")], [("Forest", 2), ("Newest", 2), ("Newest", 2)])

    def test_works_with_a_poem_of_a_type(self):
        self.build(*({"Object ID": i, "Title": f"Work {i}"} for i in range(1, 61)))
        for art in range(1, 51):
            users_db.add_poem(self.bob, f"Free {art}", "x", True, art)
        users_db.add_poem(self.bob, "Pond", "x", True, 7, "haiku")
        users_db.add_poem(self.bob, "SECRET", "x", False, 60, "haiku")
        def view(sort, **p):
            r = FakeRequest("/api/search?" + urlencode({"sort": sort, **p}))
            r.answer(lambda u, _: r.get(u, None))
            return json.loads(r.wfile.getvalue().split(b"\r\n\r\n", 1)[1])
        everything = view("poems")
        self.assertEqual((everything["total"], len(everything["items"])), (50, server.PAGE))
        self.assertEqual([w["id"] for w in everything["items"][:3]], [7, 50, 49])  # the last written about first
        self.assertEqual([w["id"] for w in view("poems", offset=server.PAGE)["items"]][-1], 1)
        haiku = view("poems:haiku")
        self.assertEqual([(w["id"], w["poem"]["title"]) for w in haiku["items"]], [(7, "Pond")])
        users_db.add_poem(self.bob, "Newer, but free", "x", True, 7)
        self.assertEqual(view("poems:haiku")["items"][0]["poem"]["title"], "Pond")
        self.assertEqual([w["id"] for w in view("poems", q="50")["items"]], [50])
        self.assertEqual((view("poems:sonnet")["total"], view("poems:x")["total"]), (0, 0))


class Collections(Base):
    def test_private_collection_is_hidden_from_others(self):
        cid = users_db.create_collection(self.alice, "Secret", "", public=False)
        self.assertEqual(users_db.collection(cid, self.alice)["name"], "Secret")
        self.assertRefused(404, users_db.collection, cid, self.bob)
        self.assertRefused(404, users_db.collection, cid, None)
        self.assertEqual(users_db.profile("alice", self.bob)["collections"], [])
        self.assertEqual(len(users_db.profile("alice", self.alice)["collections"]), 1)

    def test_edit_needs_owner(self):
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.create_collection(self.alice, "B", "")
        self.assertRefused(404, users_db.update_collection, self.bob, cid, "Mine now", "", True)
        self.assertRefused(409, users_db.update_collection, self.alice, cid, "B", "", True)
        users_db.update_collection(self.alice, cid, "Renamed", "d", False)
        c = users_db.collection(cid, self.alice)
        self.assertEqual((c["name"], c["public"]), ("Renamed", 0))

    def test_captions_need_owner(self):
        cid = users_db.create_collection(self.alice, "A", "")
        pic = users_db.add_pic(self.alice, cid, PNG)
        self.assertRefused(404, users_db.caption_pic, self.bob, pic, "mine now")
        users_db.caption_pic(self.alice, pic, "  Sunset  ")
        self.assertEqual(users_db.collection(cid, None)["items"][0]["title"], "Sunset")

    def test_me_knows_where_each_work_is_saved(self):
        a = users_db.create_collection(self.alice, "A", "")
        b = users_db.create_collection(self.alice, "B", "")
        users_db.add_art(self.alice, a, 7)
        users_db.add_art(self.alice, b, 7)
        mine = users_db.me(self.alice)
        self.assertEqual(sorted(mine["saved"]["7"]), [a, b])
        self.assertEqual({"username", "display_name", "bio", "avatar", "mfa", "collections", "artists", "saved", "not_yours", "blocked", "news", "on_wall"}, set(mine))

    def order_of(self, cid):
        return [f'{i["type"]}:{i.get("art_id") or i["id"]}' for i in users_db.collection(cid, self.alice)["items"]]

    def test_drag_reorder(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for art in (10, 20, 30):
            users_db.add_art(self.alice, cid, art)
        pic = users_db.add_pic(self.alice, cid, PNG)
        self.assertEqual(self.order_of(cid), ["art:10", "art:20", "art:30", f"pic:{pic}"])
        new = [f"pic:{pic}", "art:30", "art:10", "art:20"]
        users_db.reorder(self.alice, cid, new)
        self.assertEqual(self.order_of(cid), new)
        self.assertIsNotNone(users_db.profile("alice", None)["collections"][0]["cover_pic"])
        # someone else, a missing item, or a duplicate: refused
        self.assertRefused(404, users_db.reorder, self.bob, cid, new)
        self.assertRefused(409, users_db.reorder, self.alice, cid, new[:3])
        self.assertRefused(409, users_db.reorder, self.alice, cid, new[:3] + ["art:10"])

    def test_undo_puts_a_work_back_in_its_place(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for art in (10, 20, 30):
            users_db.add_art(self.alice, cid, art)
        users_db.remove_art(self.alice, cid, 20)
        users_db.add_art(self.alice, cid, 40)
        users_db.add_art(self.alice, cid, 20, 2)  # Undo: back to place 2
        self.assertEqual(self.order_of(cid), ["art:10", "art:20", "art:30", "art:40"])

    def test_old_db_gets_positions_in_saved_order(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for art in (30, 10, 20):
            users_db.add_art(self.alice, cid, art)
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            con.execute("ALTER TABLE collection_items DROP COLUMN position")
            con.execute("ALTER TABLE pics DROP COLUMN position")
        users_db.init()
        self.assertEqual(self.order_of(cid), ["art:30", "art:10", "art:20"])

    def test_old_db_gets_public_column(self):
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            con.execute("ALTER TABLE collections DROP COLUMN public")
        users_db.init()
        cid = users_db.create_collection(self.alice, "A", "")
        self.assertEqual(users_db.collection(cid, None)["public"], 1)

    def test_an_upgrade_stopped_halfway_is_done_at_the_next_start(self):
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            for column in "last_login", "last_ip", "last_ua":
                con.execute(f"ALTER TABLE users DROP COLUMN {column}")

        class Stopped(sqlite3.Connection):
            def execute(self, sql, *args):
                if "ADD COLUMN last_ip" in sql:
                    raise KeyboardInterrupt  # Ctrl+C, a full disk…
                return super().execute(sql, *args)
        with mock.patch.object(sqlite3, "connect", functools.partial(sqlite3.connect, factory=Stopped)):
            self.assertRaises(KeyboardInterrupt, users_db.init)
        users_db.init()
        self.assertIsNone(users_db.note_login(self.alice))  # was "no such column: last_ip" at every login, for ever


class AdminCommands(unittest.TestCase):
    def test_a_mistyped_command_says_nothing_was_done(self):
        # a copy in a temp folder: the script uses the users.db next to it
        with tempfile.TemporaryDirectory() as folder:
            script = shutil.copy(users_db.__file__, folder)
            for words in (["lougout", "alice"], ["logout"], ["users", "x"]):
                run = subprocess.run([sys.executable, script, *words], capture_output=True, text=True)
                self.assertEqual(run.returncode, 1, words)
                self.assertIn("Nothing done", run.stderr)


class Settings(Base):
    def test_saving_the_form_unchanged_keeps_the_profile(self):
        users_db.update_profile(self.alice, "Alice", "I like cats")
        me = users_db.me(self.alice)  # what Settings fills its form with, and sends back
        users_db.update_profile(self.alice, me["display_name"], me["bio"])
        self.assertEqual(users_db.profile("alice", None)["bio"], "I like cats")


class Texts(unittest.TestCase):
    def test_names_can_be_seen_and_read_as_written(self):
        clean = lambda value: users_db.text(value, "Name", 1, 50)
        for blank in ("", "  ", "\u200b\u200b", "\u200d", "\u3164", "\u2800", "\u202e", "\0", None, 5):
            with self.assertRaises(Bad, msg=repr(blank)):
                clean(blank)
        self.assertEqual(clean("Tess\u202egnp.exe\0"), "Tessgnp.exe")
        for fine in ("فادي", "👨\u200d👩\u200d👧", "می\u200cخواهم", "北斎", "é", "🏺", "a"):
            self.assertEqual(clean(f" {fine} "), fine)
        self.assertEqual(users_db.text("one\r\ntwo\tthree\n", "Bio", 0, 500), "one\ntwo three")
        self.assertEqual(users_db.text("\u200b", "Bio", 0, 500), "\u200b")  # an empty bio is allowed anyway


class DiskFull(Base):
    @staticmethod
    def no_writes(real):
        def connect():
            con = real()
            con.execute("PRAGMA query_only = ON")  # every write fails, like on a full disk
            return con
        return connect

    def test_half_an_upload_is_removed(self):
        def half():
            yield PNG[:5]
            raise OSError(28, "No space left on device")
        with self.assertRaises(OSError):
            users_db.store(half(), ".png")
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])

    def test_uploads_stop_before_the_disk_is_full(self):
        cid = users_db.create_collection(self.alice, "A", "")
        with mock.patch.object(users_db, "MIN_FREE", 5 * 1024**3), \
                mock.patch.object(users_db.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=4 * 1024**3)):
            self.assertRefused(507, server.audited_upload, users_db.add_pic, self.alice, "6.6.6.6", cid, PNG)
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])
        self.assertIn("no room", json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["reason"])

    def test_a_logged_in_page_still_loads(self):
        token = users_db.login("alice", "alicepassword")
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE sessions SET seen = '2020-01-01 00:00:00'")  # due for its "last active" note
        with mock.patch.object(users_db, "connect", self.no_writes(users_db.connect)), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(users_db.user_of(token), self.alice)
        self.assertIn("last use", err.getvalue())


class Snapshot(Base):
    def test_a_picture_added_while_the_collection_is_read(self):
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.add_pic(self.alice, cid, PNG)
        real = users_db.ordered
        def late(con, *args):
            with mock.patch.object(users_db, "ordered", real):
                users_db.add_pic(self.alice, cid, PNG)  # lands between the two reads
            return real(con, *args)
        with mock.patch.object(users_db, "ordered", late):
            self.assertEqual(len(users_db.collection(cid, self.alice)["items"]), 1)  # the moment it started
        self.assertEqual(len(users_db.collection(cid, self.alice)["items"]), 2)


class Feed(Base):
    @needs_met
    def test_feed_mixes_artists_and_skips_saved(self):
        gogh = [w["id"] for w in server.search({"q": ["van gogh"], "hl": ["0"]})["items"][:3]]
        cid = users_db.create_collection(self.alice, "A", "")
        for art in gogh:
            users_db.add_art(self.alice, cid, art)
        out = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)
        self.assertEqual(out["taste"][0], "Vincent van Gogh")
        ids = [w["id"] for w in out["items"]]
        self.assertFalse(set(gogh) & set(ids))
        top = [w["artist"] for w in out["items"][:10]]
        self.assertLessEqual(top.count("Vincent van Gogh"), 2)

    @needs_met
    def test_feed_explains_itself_and_adds_surprises(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        items = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        reasons = [w["reason"] for w in items]
        self.assertTrue(any(r and r.startswith("Because you like") for r in reasons))
        self.assertIn("Something different", reasons)

    @needs_met
    def test_a_search_in_the_feed_reaches_every_result(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["van gogh"], "hl": ["1"], "sort": ["best"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        def everything(find):
            ids, offset, total = set(), 0, 1
            while offset < total:
                page = find({"q": ["teapot"], "hl": ["0"], "sort": ["best"], "offset": [str(offset)]})
                ids |= {w["id"] for w in page["items"]}
                offset, total = offset + page["page"], page["total"]
            return ids
        self.assertEqual(everything(lambda p: server.feed(p, self.alice)), everything(server.search))

    @needs_met
    def test_hidden_works_leave_the_feed(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        first = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"][0]["id"]
        users_db.hide(self.alice, first)
        again = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        self.assertNotIn(first, [w["id"] for w in again])

    @needs_met
    def test_opened_works_leave_the_feed(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        first = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"][0]["id"]
        users_db.record_view(self.alice, first)
        again = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        self.assertNotIn(first, [w["id"] for w in again])

    @needs_met
    def test_views_alone_start_a_feed_and_reset_forgets(self):
        art = server.search({"q": ["hokusai"], "hl": ["0"]})["items"][0]["id"]
        users_db.record_view(self.bob, art)
        self.assertIn("taste", server.feed({"sort": ["foryou"]}, self.bob))
        users_db.reset_feed(self.bob)
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, self.bob))

    def test_signals_weigh_recent_saves_more(self):
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.add_art(self.alice, cid, 1)
        users_db.add_art(self.alice, cid, 2)
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:  # pretend art 2 was saved 30 days ago
            con.execute("UPDATE collection_items SET created = datetime('now', '-30 days') WHERE art_id = 2")
        weights, skip = users_db.signals(self.alice)
        self.assertAlmostEqual(weights[2], weights[1] / 2, places=2)  # half-life: 30 days = half
        self.assertEqual(skip, [1, 2])

    @needs_met
    def test_taste_prefers_rare_terms(self):
        # "Men" scores more raw points (2 works x 2) than Hokusai (1 work x 3), but it's on thousands of works
        hokusai = server.as_work({"artist": "Katsushika Hokusai", "culture": "", "tags": "Men", "classification": ""})
        other = server.as_work({"artist": "", "culture": "", "tags": "Men", "classification": ""})
        self.assertEqual(server.taste([(hokusai, 1), (other, 1)])[0], "Katsushika Hokusai")

    @needs_met
    def test_name_variants_share_one_slot(self):
        a = server.as_work({"artist": "Katsushika Hokusai 葛飾北斎", "culture": "", "tags": "", "classification": ""})
        b = server.as_work({"artist": "Katsushika Hokusai", "culture": "", "tags": "", "classification": ""})
        self.assertEqual(server.taste([(a, 1), (b, 1)]), ["Katsushika Hokusai"])

    def test_uploads_lose_their_hidden_data(self):
        seg = lambda marker, body: b"\xff" + bytes([marker]) + (len(body) + 2).to_bytes(2, "big") + body
        jfif, exif = seg(0xE0, b"JFIF\0"), seg(0xE1, b"Exif\0\0GPS 48.85N 2.29E")
        pixels = b"\xff\xda" + b"\x00\x08pixels" + b"\xff\xd9"
        clean = users_db.strip_jpeg(b"\xff\xd8" + jfif + exif + seg(0xFE, b"a comment") + pixels)
        self.assertEqual(clean, b"\xff\xd8" + jfif + pixels)

        chunk = lambda kind, body: len(body).to_bytes(4, "big") + kind + body + b"crc!"
        head, end = chunk(b"IHDR", b"x" * 13), chunk(b"IEND", b"")
        png = b"\x89PNG\r\n\x1a\n" + head + chunk(b"eXIf", b"GPS") + chunk(b"tEXt", b"Author\0me") + end
        self.assertEqual(users_db.strip_png(png), b"\x89PNG\r\n\x1a\n" + head + end)

        self.assertNotIn(b"GPS", users_db.strip_jpeg(b"\xff\xd8\xff" + exif + pixels))  # padding doesn't hide it
        size = seg(0xC0, b"\x08\0\1\0\1\x03" + b"\0" * 9)
        name = users_db.save_upload(b"\xff\xd8" + exif + size + pixels)  # the saved file is the clean one
        self.assertNotIn(b"GPS", (users_db.UPLOADS / name).read_bytes())
        self.assertEqual(users_db.strip_jpeg(b"\xff\xd8\xff"), b"\xff\xd8\xff")  # too short: kept as is

    def test_pixel_bombs_are_refused(self):
        # tiny files that claim a huge picture: decoding one would freeze the tab of everyone who views it
        png = lambda w, h: (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
                            + w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"\x08\x02\0\0\0crc!")
        sof = lambda w, h: b"\xff\xc2\x00\x11\x08" + h.to_bytes(2, "big") + w.to_bytes(2, "big") + b"\x03" + b"\0" * 9
        jpeg = lambda w, h: b"\xff\xd8" + b"\xff\xe0\x00\x07JFIF\0" + sof(w, h) + b"\xff\xda\x00\x02\xff\xd9"
        self.assertEqual(users_db.picture_size(png(2400, 1600)), (2400, 1600))
        self.assertEqual(users_db.picture_size(jpeg(2400, 1600)), (2400, 1600))
        users_db.save_upload(png(2400, 1600))
        users_db.save_upload(jpeg(2400, 1600))
        self.assertRefused(413, users_db.save_upload, png(50000, 50000))
        self.assertRefused(413, users_db.save_upload, jpeg(65000, 65000))
        bomb = jpeg(65000, 65000)[2:]
        self.assertRefused(413, users_db.save_upload, b"\xff\xd8\xff\xff" + bomb)  # behind padding
        self.assertRefused(415, users_db.save_upload, b"\xff\xd8\xff\x01" + bomb)  # behind a block we can't read
        self.assertRefused(415, users_db.save_upload, b"\x89PNG\r\n\x1a\n" + b"\0" * 20)  # no size at all

    def test_activity_shows_only_your_own_events(self):
        users_db.audit("login_failed", "ALICE", "6.6.6.6")  # typed in capitals: still a try at alice
        users_db.audit("login_failed", "bob", "6.6.6.6")
        users_db.audit("unknown_path", None, "6.6.6.6", path="/.env")
        users_db.audit("login", "alice", "10.0.0.1", new_ip=True)
        with open(users_db.AUDIT_LOG, "a") as f:
            f.write("not json\n")
        mine = users_db.activity(self.alice)
        self.assertEqual([(e["event"], e["ip"]) for e in mine], [("login", "10.0.0.1"), ("login_failed", "6.6.6.6")])
        self.assertEqual([e["new_ip"] for e in mine], [True, False])
        self.assertRegex(mine[0]["time"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")  # the form the page parses
        for _ in range(30):
            users_db.audit("login", "alice", "10.0.0.1")
        self.assertEqual(len(users_db.activity(self.alice)), 20)

    def test_activity_survives_a_log_rotation(self):
        users_db.audit("login_failed", "alice", "6.6.6.6")
        saved, users_db.AUDIT_MAX = users_db.AUDIT_MAX, 10  # the next line rotates: a scan flood did it
        try:
            users_db.audit("unknown_path", None, "6.6.6.6", path="/.env")
        finally:
            users_db.AUDIT_MAX = saved
        users_db.audit("login", "alice", "10.0.0.1")
        self.assertEqual([e["event"] for e in users_db.activity(self.alice)], ["login", "login_failed"])

    def test_a_scan_cant_hide_a_login(self):
        users_db.audit("login", "alice", "6.6.6.6", new_ip=True)
        users_db.audit("unknown_path", None, "6.6.6.6", path='/"user": "alice"', ua="x" * 150)
        scan = users_db.AUDIT_LOG.read_text().splitlines()[-1] + "\n"
        with open(users_db.AUDIT_LOG, "a") as f:
            f.write(scan * (2 * 1024 * 1024 // len(scan)))  # 2 MB, a few seconds of gobuster
        self.assertEqual([e["ip"] for e in users_db.activity(self.alice)], ["6.6.6.6"])

    def test_the_page_has_words_for_every_event(self):
        page = (server.build_db.ROOT / "actions/app.js").read_text(encoding="utf-8")
        words, red = page.split("ACTIVITY_TEXT = {")[1].split("};")[0], page.split("WARNING_EVENTS = [")[1].split("]")[0]
        for event in users_db.ACTIVITY:
            self.assertRegex(words, rf"\b{event}: ")
            self.assertEqual(f"'{event}'" in red, event.endswith(("_failed", "_throttled")), event)

    def test_activity_of_an_old_account_with_your_name_isnt_yours(self):
        users_db.audit("login", "carol", "1.2.3.4")  # the first carol, who then deletes her account
        with contextlib.closing(users_db.connect()) as con, con:  # ...a second before the new carol signs up
            con.execute("UPDATE users SET created = datetime('now', '+1 second') WHERE id = ?", (self.alice,))
            con.execute("UPDATE users SET username = 'carol' WHERE id = ?", (self.alice,))
        self.assertEqual(users_db.activity(self.alice), [])

    def test_easy_passwords_are_refused(self):
        self.assertRefused(400, users_db.signup, "carol", "Password123")
        self.assertRefused(400, users_db.signup, "carol_99", "Carol_99")  # same as the username
        self.assertRefused(400, users_db.change_password, self.alice, "alicepassword", "azertyuiop")
        users_db.signup("carol", "carol's own words")
        users_db.signup("dave_1234", "dave's own words")
        dave = users_db.user_of(users_db.login("dave_1234", "dave's own words"))
        self.assertRefused(400, users_db.change_password, dave, "dave's own words", "DAVE_1234")  # its own username
        self.assertRefused(400, users_db.change_password, dave, "dave's own words", "Dave_1234!!")  # username + a bit
        self.assertRefused(400, users_db.signup, "erin", "erin2024!")
        users_db.signup("erin", "erin likes boats")  # the username inside a real sentence is fine

    def test_refused_uploads_are_logged(self):
        cid = users_db.create_collection(self.alice, "Mine", "")
        with self.assertRaises(Bad):
            server.audited_upload(users_db.add_pic, self.alice, "10.0.0.9", cid, b"<?php system($_GET[1]);")
        line = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
        self.assertEqual((line["event"], line["user"], line["ip"], line["head"]),
                         ("upload_rejected", "alice", "10.0.0.9", b"<?php sy".hex()))

    def test_touching_someone_elses_collection_is_logged(self):
        cid = users_db.create_collection(self.alice, "Mine", "")
        with self.assertRaises(Bad), server.denials_logged(self.bob, "10.0.0.7", f"/api/collections/{cid}/delete"):
            users_db.delete_collection(self.bob, cid)
        line = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
        self.assertEqual((line["event"], line["user"], line["ip"]), ("not_owner_or_missing", "bob", "10.0.0.7"))

    def test_private_pictures_are_for_the_owner(self):
        cid = users_db.create_collection(self.alice, "Secret", "", False)
        name = users_db.save_upload(PNG)
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            con.execute("INSERT INTO pics (collection_id, filename) VALUES (?, ?)", (cid, name))
        self.assertTrue(users_db.can_see_file(name, self.alice))
        self.assertFalse(users_db.can_see_file(name, self.bob))
        self.assertFalse(users_db.can_see_file(name, None))
        users_db.update_collection(self.alice, cid, "Secret", "", True)
        self.assertTrue(users_db.can_see_file(name, None))
        self.assertTrue(users_db.can_see_file("an-avatar.png", None))  # not in a collection

    def test_recent_views_newest_first(self):
        for art in (5, 6, 7):
            users_db.record_view(self.alice, art)
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:  # same second in the test: make the order clear
            con.execute("UPDATE views SET seen = datetime('now', '-' || (10 - art_id) || ' minutes')")
        self.assertEqual(users_db.recent_views(self.alice), [7, 6, 5])
        self.assertEqual(users_db.recent_views(self.bob), [])

    def test_logout_everywhere(self):
        phone, laptop = users_db.login("alice", "alicepassword"), users_db.login("alice", "alicepassword")
        bob = users_db.login("bob", "bobpassword1")
        users_db.logout_everywhere(self.alice)
        self.assertIsNone(users_db.user_of(phone))
        self.assertIsNone(users_db.user_of(laptop))
        self.assertEqual(users_db.user_of(bob), self.bob)  # nobody else

    def test_audit_log_rotates_and_resists_injection(self):
        users_db.audit("login_failed", 'ghost"}\n{"event": "login"', "1.2.3.4")
        lines = users_db.AUDIT_LOG.read_text().splitlines()
        self.assertEqual(json.loads(lines[-1])["event"], "login_failed")  # still one line, one event
        saved, users_db.AUDIT_MAX = users_db.AUDIT_MAX, 10
        try:
            users_db.audit("login", "alice", "1.2.3.4")
        finally:
            users_db.AUDIT_MAX = saved
        self.assertTrue(users_db.AUDIT_LOG.with_name("a.log.1").exists())
        self.assertEqual(len(users_db.AUDIT_LOG.read_text().splitlines()), 1)

    def test_limits_per_account(self):
        saved = users_db.MAX_PICS, users_db.MAX_COLLECTIONS
        users_db.MAX_PICS, users_db.MAX_COLLECTIONS = 1, 2
        try:
            cid = users_db.create_collection(self.alice, "One", "")
            users_db.create_collection(self.alice, "Two", "")
            self.assertRefused(403, users_db.create_collection, self.alice, "Three", "")
            users_db.add_pic(self.alice, cid, PNG)
            files = len(list(users_db.UPLOADS.iterdir()))
            self.assertRefused(403, users_db.add_pic, self.alice, cid, PNG)
            self.assertEqual(len(list(users_db.UPLOADS.iterdir())), files)  # refused before writing to disk
            users_db.create_collection(self.bob, "Bob's", "")  # someone else isn't affected
        finally:
            users_db.MAX_PICS, users_db.MAX_COLLECTIONS = saved

    def test_oldest_session_goes_past_the_limit(self):
        saved, users_db.MAX_SESSIONS = users_db.MAX_SESSIONS, 2
        try:
            first = users_db.login("alice", "alicepassword")
            users_db.login("alice", "alicepassword")
            users_db.login("alice", "alicepassword")
            self.assertIsNone(users_db.user_of(first))
            self.assertEqual(users_db.user_of(users_db.login("alice", "alicepassword")), self.alice)
            self.assertEqual(len(users_db.export_data(self.alice)["sessions"]), 2)
        finally:
            users_db.MAX_SESSIONS = saved

    def test_sessions_list_where_from_and_end_one(self):
        users_db.request.ip, users_db.request.ua = "10.0.0.7", "Mozilla/5.0 (iPhone)"
        try:
            phone = users_db.login("alice", "alicepassword")
        finally:
            users_db.request.ip = users_db.request.ua = None
        laptop = users_db.login("alice", "alicepassword")
        mine = users_db.sessions(self.alice, laptop)
        self.assertEqual([(s["ip"], s["current"]) for s in mine[:2]], [(None, True), ("10.0.0.7", False)])
        self.assertEqual(mine[1]["ua"], "Mozilla/5.0 (iPhone)")
        self.assertNotIn("token", json.dumps(mine))
        self.assertRefused(404, users_db.end_session, self.bob, mine[1]["id"])  # not bob's to end
        users_db.end_session(self.alice, mine[1]["id"])
        self.assertIsNone(users_db.user_of(phone))
        self.assertEqual(users_db.user_of(laptop), self.alice)

    def test_a_session_used_from_a_new_address_is_logged(self):
        users_db.request.ip = "10.0.0.7"
        try:
            token = users_db.login("alice", "alicepassword")
            users_db.user_of(token)  # same address: nothing to say
            self.assertNotIn("session_new_ip", users_db.AUDIT_LOG.read_text() if users_db.AUDIT_LOG.exists() else "")
            users_db.request.ip = "6.6.6.6"  # the cookie, somewhere else
            self.assertEqual(users_db.user_of(token), self.alice)
            users_db.user_of(token)  # once per move, not on every request
        finally:
            users_db.request.ip = None
        events = [json.loads(l) for l in users_db.AUDIT_LOG.read_text().splitlines()]
        moved = [e for e in events if e["event"] == "session_new_ip"]
        self.assertEqual([(e["user"], e["ip"], e["was"]) for e in moved], [("alice", "6.6.6.6", "10.0.0.7")])
        self.assertEqual(users_db.sessions(self.alice, token)[0]["ip"], "6.6.6.6")  # the list shows where it is now

    def test_one_move_is_logged_once_for_requests_sent_at_once(self):
        users_db.request.ip = "10.0.0.7"
        try:
            token = users_db.login("alice", "alicepassword")
        finally:
            users_db.request.ip = None
        for n in range(10):  # ten moves, each seen by 8 requests at the same time
            gate = threading.Barrier(8)
            def ask():
                users_db.request.ip = f"10.0.1.{n}"  # each thread has its own request
                gate.wait()
                users_db.user_of(token)
            threads = [threading.Thread(target=ask) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(users_db.AUDIT_LOG.read_text().count("session_new_ip"), 10)

    def test_picture_limit_holds_for_uploads_sent_at_once(self):
        saved, users_db.MAX_PICS = users_db.MAX_PICS, 3
        cid = users_db.create_collection(self.alice, "Many", "")
        results = []
        def upload():
            try:
                users_db.add_pic(self.alice, cid, PNG)
                results.append("ok")
            except Bad:
                results.append("refused")
        threads = [threading.Thread(target=upload) for _ in range(10)]
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            users_db.MAX_PICS = saved
        self.assertEqual(results.count("ok"), 3)
        self.assertEqual(len(list(users_db.UPLOADS.iterdir())), 3)  # no file left without its row

    def test_collection_and_save_limits_hold_for_requests_sent_at_once(self):
        saved = users_db.MAX_COLLECTIONS, users_db.MAX_SAVES
        users_db.MAX_COLLECTIONS, users_db.MAX_SAVES = 3, 3
        def run_at_once(fn, n=15):
            results = []
            def one(i):
                try:
                    fn(i)
                    results.append("ok")
                except Bad:
                    results.append("refused")
            threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            return results.count("ok")
        try:
            self.assertEqual(run_at_once(lambda i: users_db.create_collection(self.alice, f"c{i}", "")), 3)
            cid = users_db.me(self.alice)["collections"][0]["id"]
            self.assertEqual(run_at_once(lambda i: users_db.add_art(self.alice, cid, 1000 + i)), 3)
        finally:
            users_db.MAX_COLLECTIONS, users_db.MAX_SAVES = saved

    def test_avatars_sent_at_once_leave_one_file(self):
        threads = [threading.Thread(target=users_db.set_avatar, args=(self.alice, PNG)) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(list(users_db.UPLOADS.iterdir())), 1)  # the others were replaced and deleted

    def test_last_login_is_the_one_before(self):
        self.assertIsNone(users_db.note_login(self.alice))  # first time: nothing before
        users_db.request.ip, users_db.request.ua = "10.0.0.9", "curl/8.7.1"
        try:
            users_db.note_login(self.alice)
        finally:
            users_db.request.ip = users_db.request.ua = None
        last = users_db.note_login(self.alice)
        self.assertEqual((last["ip"], last["ua"]), ("10.0.0.9", "curl/8.7.1"))
        self.assertIsNone(users_db.note_login(self.bob))  # someone else's logins aren't yours

    def test_totp_matches_rfc_6238(self):
        secret = base64.b32encode(b"12345678901234567890").decode()  # the RFC's test key
        self.assertEqual(users_db.totp_code(secret, 59 // 30), "287082")            # T = 59 s
        self.assertEqual(users_db.totp_code(secret, 1111111109 // 30), "081804")    # T = 1111111109 s

    def test_two_step_login(self):
        now = lambda: int(time.time()) // users_db.TOTP_STEP
        secret = users_db.mfa_start(self.alice, "alicepassword")
        self.assertRefused(400, users_db.mfa_confirm, self.alice, "000000" if users_db.totp_code(secret, now()) != "000000" else "111111")
        self.assertIsNotNone(users_db.login("alice", "alicepassword"))  # not on until confirmed
        users_db.mfa_confirm(self.alice, users_db.totp_code(secret, now()))
        self.assertTrue(users_db.me(self.alice)["mfa"])
        with self.assertRaises(Bad) as asked:
            users_db.login("alice", "alicepassword")
        self.assertEqual(asked.exception.extra, {"mfa": True})
        self.assertRefused(401, users_db.login, "alice", "wrong-password", users_db.totp_code(secret, now() + 1))
        token = users_db.login("alice", "alicepassword", users_db.totp_code(secret, now() + 1))
        self.assertEqual(users_db.user_of(token), self.alice)
        self.assertRefused(401, users_db.login, "alice", "alicepassword", users_db.totp_code(secret, now() + 1))  # used: never twice
        self.assertRefused(403, users_db.mfa_disable, self.alice, "wrong-password", "123456")
        self.assertRefused(403, users_db.mfa_disable, self.alice, "alicepassword", "12345x")
        self.assertRefused(403, users_db.mfa_disable, self.alice, "alicepassword",
                           users_db.totp_code(secret, now()))  # older than the last code used: refused too
        real = users_db.time
        users_db.time = types.SimpleNamespace(time=lambda: real.time() + 90)  # 90 s later
        try:
            users_db.mfa_disable(self.alice, "alicepassword", users_db.totp_code(secret, now() + 3))
        finally:
            users_db.time = real
        self.assertFalse(users_db.me(self.alice)["mfa"])
        self.assertIsNotNone(users_db.login("alice", "alicepassword"))  # off: the password alone again

    def test_two_step_cant_be_moved_to_another_phone_without_a_code(self):
        # the thief has the password and a session, not the phone: setting it up "again" must not replace the owner's
        step = int(time.time()) // users_db.TOTP_STEP
        owner = users_db.mfa_start(self.alice, "alicepassword")
        users_db.mfa_confirm(self.alice, users_db.totp_code(owner, step))
        try:
            thief = users_db.mfa_start(self.alice, "alicepassword")
            users_db.mfa_confirm(self.alice, users_db.totp_code(thief, step + 1))
        except Bad as refused:
            self.assertEqual(refused.code, 409)
        with contextlib.closing(users_db.connect()) as con:
            self.assertEqual(con.execute("SELECT totp_secret FROM users WHERE id = ?", (self.alice,)).fetchone()[0], owner)

    def test_failed_two_step_changes_are_logged(self):
        server.fails.clear()
        for action, logged in (("start", "on"), ("disable", "off")):
            fake = FakeRequest(f"/api/mfa/{action}", "POST", b'{"password": "a wrong guess"}')
            fake.answer(lambda u, uid: fake.post(u, self.alice))
            line = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
            self.assertEqual((fake.status(), line["event"], line["user"], line["action"]),
                             (403, "mfa_change_failed", "alice", logged))
        self.assertIn("mfa_change_failed", [e["event"] for e in users_db.activity(self.alice)])  # the owner sees it too
        server.fails.clear()

    def test_the_code_that_turns_two_step_on_cant_be_guessed_without_limit(self):
        self.addCleanup(server.fails.clear)
        server.fails.clear()
        secret = users_db.mfa_start(self.alice, "alicepassword")
        def confirm(code):
            fake = FakeRequest("/api/mfa/confirm", "POST", json.dumps({"code": code}).encode())
            fake.answer(lambda u, uid: fake.post(u, self.alice))
            return fake.status()
        self.assertEqual([confirm("not it") for _ in range(6)], [400] * 5 + [429])
        self.assertEqual(users_db.AUDIT_LOG.read_text().count('"mfa_change_failed"'), 5)
        server.fails.clear()  # a minute later
        self.assertEqual(confirm(users_db.totp_code(secret, int(time.time()) // 30)), 200)
        self.assertEqual(server.fails, {})

    def test_only_a_few_wrong_codes_a_day(self):
        self.addCleanup(setattr, users_db.request, "ip", None)
        step = int(time.time()) // 30
        users_db.request.ip = "1.1.1.1"
        secret = users_db.mfa_start(self.alice, "alicepassword")
        spare = users_db.mfa_confirm(self.alice, users_db.totp_code(secret, step - 1))
        users_db.note_login(self.alice)  # her own address
        self.assertFalse(any(users_db.wrong_codes.values()))  # the right code didn't count
        good = users_db.totp_code(secret, step + 1)
        bad = next(c for c in ("000000", "111111", "222222", "333333", "444444") if c not in [users_db.totp_code(secret, step + n) for n in range(-2, 4)])
        def enter(ip, code):
            server.fails.clear()  # a minute later
            fake = FakeRequest("/api/login", "POST", json.dumps({"username": "alice", "password": "alicepassword", "code": code}).encode())
            fake.client_address = (ip, 1)
            users_db.request.ip = ip
            fake.answer(lambda u, uid: fake.post(u, None))
            return fake.status()
        self.addCleanup(server.fails.clear)
        self.assertEqual({enter(f"9.9.9.{n}", bad) for n in range(users_db.MAX_CODES)}, {401})  # each time from elsewhere
        self.assertEqual(enter("9.9.9.99", good), 429)  # even the right one
        self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["event"], "login_throttled")
        for path, spare_works in (("codes", False), ("disable", True)):  # with only her session: the same count
            fake = FakeRequest("/api/mfa/" + path, "POST", json.dumps({"password": "alicepassword", "code": bad}).encode())
            fake.answer(lambda u, uid: fake.post(u, self.alice))
            self.assertEqual((fake.status(), b"recovery code" in fake.wfile.getvalue()), (429, spare_works))
            last = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
            self.assertEqual((last["event"], last["path"]), ("login_throttled", "/api/mfa/" + path))
        self.assertEqual(enter("9.9.9.99", spare[0]), 200)  # she's travelling: a recovery code
        users_db.logout_everywhere(self.alice)
        with contextlib.closing(users_db.connect()) as con, con:
            con.execute("UPDATE users SET last_ip = '1.1.1.1'")
        self.assertEqual(enter("1.1.1.1", good), 200)  # at home the thief's tries don't count
        with mock.patch.object(users_db.time, "time", return_value=time.time() + 86401):
            self.assertEqual(enter("9.9.9.99", bad), 401)  # the next day

    def test_turning_on_two_step_needs_the_password(self):
        self.assertRefused(403, users_db.mfa_start, self.alice, "not-the-password")  # a stolen session alone can't

    def test_a_refused_code_says_which_kind(self):
        self.assertIn("each one works once", users_db.refused("lgvk-pqw5-3in4"))
        for code in ("123 456", "", None, 123456):
            self.assertNotIn("recovery", users_db.refused(code))

    def test_recovery_codes_work_once(self):
        secret = users_db.mfa_start(self.alice, "alicepassword")
        codes = users_db.mfa_confirm(self.alice, users_db.totp_code(secret, int(time.time()) // 30))
        self.assertEqual(len(set(codes)), users_db.RECOVERY_CODES)
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:  # only hashes are kept
            stored = [r[0] for r in con.execute("SELECT code_hash FROM recovery_codes")]
        self.assertFalse(set(codes) & set(stored))
        users_db.request.used_recovery = False
        token = users_db.login("alice", "alicepassword", codes[0].upper())  # case and dashes don't matter
        self.assertEqual(users_db.user_of(token), self.alice)
        self.assertTrue(users_db.request.used_recovery)
        users_db.request.used_recovery = False
        self.assertRefused(401, users_db.login, "alice", "alicepassword", codes[0])  # once only
        self.assertEqual(users_db.me(self.alice)["recovery_left"], users_db.RECOVERY_CODES - 1)
        users_db.mfa_disable(self.alice, "alicepassword", codes[1])  # lost phone: a code turns it off too
        self.assertIsNotNone(users_db.login("alice", "alicepassword"))
        with contextlib.closing(sqlite3.connect(users_db.DB_PATH)) as con, con:
            self.assertEqual(con.execute("SELECT count(*) FROM recovery_codes").fetchone()[0], 0)

    def test_an_app_code_sent_many_times_at_once_works_once(self):
        secret = users_db.mfa_start(self.alice, "alicepassword")
        step = int(time.time()) // 30
        users_db.mfa_confirm(self.alice, users_db.totp_code(secret, step - 1))
        self.assertRefused(401, users_db.login, "alice", "alicepassword", "٠١٢٣٤٥")  # digits, but not 0-9
        for n in range(6):
            with contextlib.closing(users_db.connect()) as con, con:
                con.execute("UPDATE users SET totp_last = 0")
            gate, wins = threading.Barrier(8), []
            def go():
                gate.wait()
                with contextlib.suppress(Bad):
                    wins.append(users_db.login("alice", "alicepassword", users_db.totp_code(secret, step)))
            threads = [threading.Thread(target=go) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(wins), 1)

    def test_an_old_password_login_cant_outlive_the_password_change(self):
        # the thief's login is still hashing when the owner's change goes through
        real, changed = users_db.hash_pw, []
        def slow_hash(password, salt):
            result = real(password, salt)
            if not changed:
                changed.append(1)
                users_db.change_password(self.alice, "alicepassword", "a brand new phrase")
            return result
        users_db.hash_pw = slow_hash
        try:
            self.assertRefused(401, users_db.login, "alice", "alicepassword")
        finally:
            users_db.hash_pw = real
        self.assertEqual(len(users_db.sessions(self.alice, None)), 1)  # only the owner's new one

    def test_new_recovery_codes_need_password_and_app_code(self):
        self.assertRefused(409, users_db.mfa_new_codes, self.alice, "alicepassword", "000000")  # 2-step is off
        secret = users_db.mfa_start(self.alice, "alicepassword")
        step = int(time.time()) // 30
        old = users_db.mfa_confirm(self.alice, users_db.totp_code(secret, step))
        self.assertRefused(403, users_db.mfa_new_codes, self.alice, "wrong password", users_db.totp_code(secret, step + 1))
        self.assertRefused(403, users_db.mfa_new_codes, self.alice, "alicepassword", old[0])  # not a recovery code
        new = users_db.mfa_new_codes(self.alice, "alicepassword", users_db.totp_code(secret, step + 1))
        self.assertEqual(len(new), users_db.RECOVERY_CODES)
        self.assertFalse(set(old) & set(new))
        self.assertRefused(401, users_db.login, "alice", "alicepassword", old[1])  # the old ones stop working
        self.assertIsNotNone(users_db.login("alice", "alicepassword", new[0]))

    def test_admin_logout_ends_every_session_only(self):
        token = users_db.login("alice", "alicepassword")
        users_db.admin_reset("alice", "sessions")
        self.assertIsNone(users_db.user_of(token))
        self.assertIsNotNone(users_db.login("alice", "alicepassword"))  # the password still works
        self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["event"], "admin_reset_sessions")

    def test_list_users_has_no_secrets(self):
        users_db.login("alice", "alicepassword")
        rows = users_db.list_users()
        self.assertEqual([(r["username"], r["mfa"], r["devices"]) for r in rows], [("alice", 0, 2), ("bob", 0, 1)])
        self.assertNotIn("hash", json.dumps(rows))

    def test_admin_reset(self):
        secret = users_db.mfa_start(self.alice, "alicepassword")
        users_db.mfa_confirm(self.alice, users_db.totp_code(secret, int(time.time()) // 30))
        token = users_db.login("alice", "alicepassword", users_db.totp_code(secret, int(time.time()) // 30 + 1))
        users_db.admin_reset("alice", "2fa")
        self.assertIsNone(users_db.user_of(token))  # logged out everywhere
        self.assertIsNotNone(users_db.login("alice", "alicepassword"))  # no code needed now
        self.assertRefused(400, users_db.admin_reset, "alice", "password", "password123")  # still no easy ones
        users_db.admin_reset("alice", "password", "a brand new phrase")
        self.assertRefused(401, users_db.login, "alice", "alicepassword")
        self.assertIsNotNone(users_db.login("alice", "a brand new phrase"))
        self.assertRefused(404, users_db.admin_reset, "nobody", "2fa")
        self.assertEqual(json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])["event"], "admin_reset_password")

    def test_remove_avatar_deletes_the_file(self):
        name = users_db.set_avatar(self.alice, PNG)
        users_db.set_avatar(self.alice, None)
        self.assertFalse((users_db.UPLOADS / name).exists())
        self.assertIsNone(users_db.me(self.alice)["avatar"])
        users_db.set_avatar(self.alice, None)  # nothing to remove: fine

    def test_a_picture_for_an_account_just_deleted_isnt_kept(self):
        users_db.delete_account(self.alice, "alicepassword")
        self.assertRefused(401, users_db.set_avatar, self.alice, PNG)
        self.assertEqual(list(users_db.UPLOADS.glob("*")), [])

    def test_saved_works_limit(self):
        saved, users_db.MAX_SAVES = users_db.MAX_SAVES, 2
        try:
            one = users_db.create_collection(self.alice, "One", "")
            two = users_db.create_collection(self.alice, "Two", "")
            users_db.add_art(self.alice, one, 1)
            users_db.add_art(self.alice, two, 2)  # counted across all your collections
            self.assertRefused(403, users_db.add_art, self.alice, one, 3)
            users_db.add_art(self.alice, one, 1)  # already there: not a new row, still fine
            users_db.remove_art(self.alice, one, 1)
            users_db.add_art(self.alice, one, 3)  # room again
        finally:
            users_db.MAX_SAVES = saved

    def test_hidden_works_newest_first(self):
        users_db.hide(self.alice, 5)
        users_db.hide(self.alice, 9)
        self.assertEqual(users_db.hidden_works(self.alice), [9, 5])
        self.assertEqual(users_db.hidden_works(self.bob), [])
        users_db.hide(self.bob, 5)
        with mock.patch.object(users_db, "MAX_SAVES", 3):
            for art in (1, 2, 3):
                users_db.hide(self.alice, art)
        self.assertEqual(users_db.hidden_works(self.alice), [3, 2, 1])  # the newest stay
        self.assertEqual(users_db.hidden_works(self.bob), [5])

    def test_the_feed_reads_only_the_works_that_say_most(self):
        read = []
        weights = {art: art % 7 - 3 for art in range(2000)}
        with mock.patch.object(users_db, "signals", lambda uid: (weights, [])), \
                mock.patch.object(server, "arts", lambda ids: read.extend(ids) or []):
            server.my_taste(self.alice)
        self.assertEqual((len(read), {abs(weights[art]) for art in read}), (500, {3}))

    def test_export_has_your_data_and_no_secrets(self):
        cid = users_db.create_collection(self.alice, "Blues", "")
        users_db.add_art(self.alice, cid, 42)
        users_db.hide(self.alice, 7)
        users_db.add_artist(self.alice, "Hokusai")
        users_db.add_poem(self.alice, "Blue", "The sea")
        users_db.add_art(self.bob, users_db.create_collection(self.bob, "Bob's", ""), 99)
        users_db.audit("login", "alice", "10.0.0.1")
        users_db.audit("login", "bob", "10.0.0.2")
        data = users_db.export_data(self.alice)
        self.assertEqual([e["ip"] for e in data["security_events"]], ["10.0.0.1"])  # hers, not bob's
        self.assertEqual(data["account"]["username"], "alice")
        self.assertEqual([(c["name"], [w["art_id"] for w in c["works"]]) for c in data["collections"]], [("Blues", [42])])
        self.assertEqual([h["art_id"] for h in data["not_interested"]], [7])
        self.assertEqual((data["favorite_artists"][0]["name"], data["poems"][0]["body"]), ("Hokusai", "The sea"))
        text = json.dumps(data)
        self.assertNotIn("pw_hash", text)
        self.assertEqual(data["account"]["two_step_login"], 0)
        self.assertNotIn("token", text)
        self.assertNotIn("Bob", text)

    def test_unhide_undoes_hide(self):
        users_db.hide(self.alice, 7)
        self.assertIn(7, users_db.signals(self.alice)[1])
        users_db.unhide(self.alice, 7)
        self.assertNotIn(7, users_db.signals(self.alice)[1])

    def test_throttle_forgets_old_tries(self):
        now = server.time.time()
        store = {"old": [now - 120], "new": [now - 120, now - 5]}
        self.assertEqual(server.recent_times(store, "new", 60), [now - 5])
        self.assertNotIn("old", store)  # nothing in the last minute: gone, so memory stays small
        self.assertEqual(server.recent_times(store, "nobody", 60), [])

    @needs_met
    def test_feed_skips_other_prints_of_saved_works(self):
        prints = server.arts([45434, 39799])  # two prints of Hokusai's Great Wave
        if len(prints) < 2:
            self.skipTest("these works aren't in this met.db")
        cid = users_db.create_collection(self.alice, "Waves", "")
        users_db.add_art(self.alice, cid, prints[0]["id"])
        shown = {w["id"] for w in server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]}
        self.assertFalse(shown & {w["id"] for w in prints})

    def test_same_work_ignores_title_tails(self):
        a = {"artist": "Hokusai", "title": "Under the Wave off Kanagawa (Kanagawa oki nami ura), or The Great Wave"}
        b = {"artist": "Hokusai", "title": "Under the Wave off Kanagawa (Kanagawa oki nami ura), also known as..."}
        self.assertEqual(server.same_work(a), server.same_work(b))
        self.assertIsNone(server.same_work({"artist": "", "title": "Bowl"}))

    @needs_met
    def test_did_you_mean(self):
        for typed, meant in (("rembrant", "rembrandt"), ("Hokusay wave", "hokusai wave"), ("renior", "renoir"),
                             ("Cézane", "cezanne"), ("portait", "portrait"),
                             # spelled the way it sounds
                             ("elefant", "elephant"), ("vaze", "vase"), ("sfinx", "sphinx"), ("rodan", "rodin"),
                             ("croun", "crown"), ("bote", "boat"),
                             ("vangogh", "van gogh"), ("greatwave", "great wave"), ("ancient greek vase", ""), ("rembrandt", ""), ("zzzzqq", ""), ("", ""), ('"NEAR( or', "")):
            self.assertEqual(server.did_you_mean(typed), meant, typed)

    @needs_met
    def test_little_words_do_not_count(self):
        total = lambda q: server.search({"q": [q]}, limit=1)["total"]
        self.assertEqual(total("the cat"), total("cat"))
        self.assertEqual(total("van gogh's"), total("van gogh"))
        self.assertGreater(total("the"), 0)  # alone, it's what you typed

    @needs_met
    def test_suggest_artists(self):
        names = server.suggest("hoku")
        self.assertEqual(names[0], "Katsushika Hokusai")
        self.assertEqual(sum(n.startswith("Katsushika Hokusai") for n in names), 1)  # variants once
        self.assertIn("Katsushika Hokusai", server.suggest("katsushika hok"))
        self.assertIn("Leonardo da Vinci", server.suggest("leo"))  # few works, but highlights
        for typed, name in (("miro", "Joan Miró"), ("klee", "Paul Klee"), ("gris", "Juan Gris"), ("hopper", "Edward Hopper"), ("braque", "Georges Braque")):
            self.assertIn(name, server.suggest(typed)[:3])  # the word whole goes first
        self.assertEqual([n for n in server.suggest("win") if ", " in n], [])  # one name each, no joint credits
        self.assertEqual(server.suggest("h"), [])
        for typed in ("un", "an", "anonymous british"):  # "no name" placeholders aren't suggested
            self.assertFalse([n for n in server.suggest(typed) if n.split()[0].lower() in ("unknown", "unidentified", "anonymous")])
        self.assertEqual(server.suggest('"*) : ('), [])  # only symbols: nothing to look up
        self.assertIsInstance(server.suggest('"NEAR( or'), list)  # FTS words are quoted: no syntax error

    @needs_met
    def test_feed_without_saves_is_a_shuffle(self):
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, self.bob))
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, None))


if __name__ == "__main__":
    unittest.main()

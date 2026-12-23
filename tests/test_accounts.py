"""Tests for accounts, collections, privacy and the feed.  Run:  python3 -m unittest discover tests

Each test uses a throwaway users.db, uploads/ and auth.log in a temp folder:
your real accounts are never touched. The feed tests read met.db (read-only).
"""
import base64
import contextlib
import csv
import gzip
import io
import itertools
import http.client
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
import users_db  # noqa: E402
from users_db import Bad  # noqa: E402

def met_db_ready():
    """met.db is built from the Met's CSV (a big Git LFS download): CI doesn't have it."""
    try:  # mode=ro: opening a missing file must not create an empty one
        with contextlib.closing(sqlite3.connect(f"file:{server.build_db.DB}?mode=ro", uri=True)) as con, con:
            return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name = 'art'").fetchone())
    except sqlite3.Error:
        return False


needs_met = unittest.skipUnless(met_db_ready(), "needs met.db (python3 server.py builds it from the Met's CSV)")

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\0\1\0\0\0\1\x08\x02\0\0\0crc!"  # a 1 x 1 header: all the upload check reads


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
        self.assertEqual(about(kind=""), "This is a work of art. It's in the Met's Asian Art collection.")

    @needs_met
    def test_every_work_has_a_clean_paragraph(self):
        with contextlib.closing(server.connect()) as con:
            for row in con.execute("SELECT * FROM art WHERE id % 97 = 0"):
                text = server.as_work(row)["about"]
                self.assertGreaterEqual(text.count(". "), 1, row["id"])
                self.assertNotRegex(text, r"None|<|&\w+;|\(\(|\)\)|made made", row["id"])

    def test_long_queries_are_cut_to_ten_different_words(self):
        same = server.search({"q": ["e"], "hl": ["0"]})["total"]
        self.assertEqual(server.search({"q": [" ".join(["e"] * 200)], "hl": ["0"]})["total"], same)
        ten = server.search({"q": ["b c e f g h i j k m"], "hl": ["0"]})["total"]
        self.assertGreater(ten, 0)
        # an 11th word that matches nothing is dropped, so it can't empty the results
        self.assertEqual(server.search({"q": ["b c e f g h i j k m zzzzqqqq"], "hl": ["0"]})["total"], ten)


class Build(unittest.TestCase):
    """build_db on a tiny CSV: no download needed, so these run in CI too."""
    COLUMNS = ["Object ID", "Title", "Object Name", "Artist Display Name", "Object Date", "Object Begin Date",
               "Object End Date", "Department", "Culture", "Medium", "Classification", "Dimensions", "Credit Line",
               "Gallery Number", "Tags", "Is Highlight", "Is Public Domain"]

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, file in (("ROOT", ""), ("CSV", "MetObjects.csv"), ("DB", "met.db")):
            patch = mock.patch.object(server.build_db, name, Path(folder.name) / file)
            patch.start()
            self.addCleanup(patch.stop)

    def build(self, *works):
        with server.build_db.CSV.open("w", encoding="utf-8", newline="") as f:
            out = csv.DictWriter(f, self.COLUMNS, restval="")
            out.writeheader()
            out.writerows({"Is Public Domain": "True", **work} for work in works)
        with contextlib.redirect_stdout(io.StringIO()):
            server.build_db.build()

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
        # a met.db from before: its search has no department, server.py makes it again
        with contextlib.closing(server.connect()) as con:
            con.executescript("""DROP TABLE fts; CREATE VIRTUAL TABLE fts USING fts5(title, content='art', content_rowid='id');
                                 INSERT INTO fts(fts) VALUES ('rebuild')""")
            server.build_db.index(con)
        self.assertEqual(found("egyptian"), [2, 1])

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

    def test_french_words_are_found(self):
        self.build({"Object ID": 1, "Title": "Sword"}, {"Object ID": 2, "Title": "Two swords"}, {"Object ID": 3, "Title": "Black cat", "Culture": "Japan"},
                   {"Object ID": 4, "Title": "Tissue box"}, {"Object ID": 5, "Title": "Textile"})
        found = lambda q: sorted(w["id"] for w in server.search({"q": [q]})["items"])
        self.assertEqual(found("épée"), [1, 2])
        self.assertEqual(found("Épées"), [1, 2])
        self.assertEqual(found("e\u0301pe\u0301e"), [1, 2])  # accents that are a character of their own
        self.assertEqual(found("le chat noir japonais"), [3])
        self.assertEqual(found("tissue"), [4])  # an English word is only itself

    def test_a_rebuild_keeps_the_image_links(self):
        self.build({"Object ID": 1}, {"Object ID": 2})
        with contextlib.closing(server.connect()) as con, con:
            con.executemany("INSERT INTO images VALUES (?, 's', 'l', '[]')", [(1,), (2,)])
        self.build({"Object ID": 2}, {"Object ID": 3})  # work 1 left the collection
        with contextlib.closing(server.connect()) as con:
            self.assertEqual([tuple(r) for r in con.execute("SELECT * FROM images")], [(2, "s", "l", "[]")])

    def test_a_broken_old_database_does_not_stop_a_rebuild(self):
        server.build_db.DB.write_bytes(b"not a database, just some text" * 100)
        self.build({"Object ID": 1, "Title": "Vase"})
        self.assertEqual(server.search({"q": ["vase"]})["total"], 1)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.saved = users_db.DB_PATH, users_db.UPLOADS, users_db.AUDIT_LOG
        users_db.DB_PATH, users_db.UPLOADS, users_db.AUDIT_LOG = tmp / "u.db", tmp / "up", tmp / "logs" / "a.log"
        users_db.init()
        users_db.signup("alice", "alicepassword")
        users_db.signup("bob", "bobpassword1")
        self.alice, self.bob = 1, 2

    def tearDown(self):
        users_db.DB_PATH, users_db.UPLOADS, users_db.AUDIT_LOG = self.saved
        self.tmp.cleanup()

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

    def test_delete_account_removes_files(self):
        cid = users_db.create_collection(self.alice, "A", "")
        users_db.add_pic(self.alice, cid, PNG)
        avatar = users_db.set_avatar(self.alice, PNG)
        self.assertRefused(403, users_db.delete_account, self.alice, "wrong")
        users_db.delete_account(self.alice, "alicepassword")
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])
        self.assertRefused(404, users_db.profile, "alice", None)
        self.assertFalse((users_db.UPLOADS / avatar).exists())

    def test_audit_log_is_json_lines(self):
        users_db.audit("login_failed", "alice", "127.0.0.1")
        line = json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])
        self.assertEqual((line["event"], line["user"], line["ip"]), ("login_failed", "alice", "127.0.0.1"))
        self.assertNotIn("ua", line)  # no request (a script calling audit directly): no ua key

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
    def last_line(self):
        return json.loads(users_db.AUDIT_LOG.read_text().splitlines()[-1])

    def test_unknown_path_is_logged(self):
        fake = FakeRequest("/.env")
        fake.answer(fake.get)
        line = self.last_line()
        self.assertEqual((fake.status(), line["event"], line["path"], line["ip"]), (404, "unknown_path", "/.env", "10.0.0.5"))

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
                     b'{"bio": ' + b"[" * 200_000 + b"]" * 200_000 + b"}"):
            server.fails.clear()
            r = FakeRequest("/api/login", "POST", body)
            r.answer(r.post)
            self.assertEqual(r.status(), 400)

    def test_a_malformed_request_is_answered_and_logged(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            for request, status in ((b"GET http://[bad/ HTTP/1.1\r\n", 400),
                                    (b"POST /api/login HTTP/1.1\r\nOrigin: http://[bad\r\n", 403),
                                    (b"POST /api/login HTTP/1.1\r\nContent-Length: \xb2\r\n", 400)):
                with socket.create_connection(httpd.server_address, timeout=5) as sock:
                    sock.sendall(request + b"Host: x\r\n\r\n")
                    self.assertTrue(sock.recv(65536).startswith(b"HTTP/1.1 %d " % status), request)
        finally:
            httpd.shutdown()
            httpd.server_close()
        access = users_db.AUDIT_LOG.with_name("access.log").read_text().splitlines()
        self.assertEqual(len(access), 3)  # a probe leaves a trace
        self.assertIn('"blocked_origin"', users_db.AUDIT_LOG.read_text())

    def test_only_our_own_pages_may_post(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        def status(origin):
            con = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
            con.request("POST", "/api/logout", b"{}", {"Host": "art:1", **({"Origin": origin} if origin else {})})
            code = con.getresponse().status
            con.close()
            return code
        try:
            for https, allowed in ((False, {"http://art:1", "https://art:1", None}),  # https: behind nginx
                                   (True, {"https://art:1", None})):                  # None: curl, not a browser
                with mock.patch.object(server, "HTTPS", https):
                    for origin in ("http://art:1", "https://art:1", None, "https://evil", "null", "https://art:1.evil", "ftp://art:1"):
                        self.assertEqual(status(origin), 200 if origin in allowed else 403, (https, origin))
        finally:
            httpd.shutdown()
            httpd.server_close()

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
        def login(ip, password):
            r = FakeRequest("/api/login", "POST", json.dumps({"username": "alice", "password": password}).encode())
            r.client_address = (ip, 1)
            users_db.request.ip = ip  # what handle_one_request does
            r.answer(r.post)
            return r.status()
        server.fails.clear()
        self.addCleanup(server.fails.clear)
        self.addCleanup(setattr, users_db.request, "ip", None)
        self.assertEqual(login("10.0.0.1", "alicepassword"), 200)  # her own computer
        self.assertEqual([login(f"6.6.6.{i}", "guess-number-x") for i in range(7)], [401] * 5 + [429] * 2)
        self.assertEqual(login("10.0.0.1", "alicepassword"), 200)  # she still gets in
        self.assertEqual(login("6.6.6.99", "alicepassword"), 429)  # a new address doesn't
        self.assertEqual([login("10.0.0.1", "guess-number-x") for _ in range(6)], [401] * 5 + [429])  # hers has a limit too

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


class ConnectionCap(Base):
    def test_one_address_cant_hold_every_thread(self):
        saved, server.MAX_CONNECTIONS = server.MAX_CONNECTIONS, 3
        httpd = server.Server(("127.0.0.1", 0), server.Handler)  # port 0: any free one
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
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
            httpd.shutdown()
            httpd.server_close()
            server.MAX_CONNECTIONS = saved
            server.refused_logged.clear()


class Head(Base):
    def test_head_is_get_without_the_body(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            answers = {}
            for method in ("GET", "HEAD"):
                con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
                con.request(method, "/")
                r = con.getresponse()
                answers[method] = (r.status, r.getheader("Content-Length"), r.read())
                con.close()
            self.assertEqual(answers["HEAD"][:2], answers["GET"][:2])  # same status, same length
            self.assertEqual(answers["HEAD"][2], b"")
            self.assertGreater(len(answers["GET"][2]), 0)
            log = users_db.AUDIT_LOG.read_text() if users_db.AUDIT_LOG.exists() else ""
            self.assertNotIn("bad_method", log)  # a HEAD isn't a probe
            con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
            con.request("PUT", "/")  # Python's own error page: it gets the security headers too
            r = con.getresponse()
            self.assertEqual((r.status, r.getheader("X-Content-Type-Options")), (501, "nosniff"))
            self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
            con.close()
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_our_files_are_compressed_and_private_answers_are_not(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def get(path, **headers):
            con = http.client.HTTPConnection(*httpd.server_address, timeout=5)
            con.request("GET", path, headers=headers)
            r = con.getresponse()
            body = r.read()
            con.close()
            return r, body

        try:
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
                for sort in ("foryou", "f%6Fryou"):  # yours only
                    private, _ = get("/api/search?sort=" + sort, **{"Accept-Encoding": "gzip"})
                    self.assertIsNone(private.getheader("Content-Encoding"))
        finally:
            httpd.shutdown()
            httpd.server_close()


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
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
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
        finally:
            httpd.shutdown()
            httpd.server_close()


class KeepAlive(Base):
    def test_an_unread_body_is_never_taken_for_the_next_request(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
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
                con.request("GET", "/")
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
        finally:
            httpd.shutdown()
            httpd.server_close()


class Ownership(Base):
    def test_no_route_lets_an_outsider_touch_private_things(self):
        cid = users_db.create_collection(self.alice, "SECRET", "SECRET", False)
        pic = users_db.add_pic(self.alice, cid, PNG)
        users_db.login("alice", "alicepassword")
        def everything():
            with contextlib.closing(users_db.connect()) as con:
                return [[tuple(r) for r in con.execute(f"SELECT * FROM {table}")]
                        for table in ("collections", "collection_items", "pics", "sessions")]
        before = everything()
        session = users_db.sessions(self.alice, None)[0]["id"]
        filename = next(users_db.UPLOADS.iterdir()).name
        # a new route on someone's things? add it here
        posts = [(f"/api/collections/{cid}/{action}", {"name": "x", "order": [], "public": True})
                 for action in ("delete", "edit", "order")]
        posts += [(f"/api/pics/{pic}/delete", {}), (f"/api/pics/{pic}/caption", {"title": "x"}),
                  (f"/api/sessions/{session}/end", {})]
        for uid, refused in ((self.bob, 404), (None, 401)):
            for path, form in posts:
                r = FakeRequest(path, "POST", json.dumps(form).encode())
                r.answer(lambda u, _: r.post(u, uid))
                self.assertEqual(r.status(), refused, path)
            for path in (f"/api/collections/{cid}", f"/uploads/{filename}"):
                r = FakeRequest(path)
                r.answer(lambda u, _: r.get(u, uid))
                self.assertEqual(r.status(), 404, path)
            r = FakeRequest("/api/profile/alice")
            r.answer(lambda u, _: r.get(u, uid))
            self.assertNotIn(b"SECRET", r.wfile.getvalue())
        self.assertEqual(everything(), before)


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
        self.assertEqual({"username", "display_name", "bio", "avatar", "mfa", "collections", "saved"}, set(mine))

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
        cid = users_db.create_collection(self.alice, "A", "")
        def half(path, data):
            with open(path, "wb") as f:
                f.write(data[:5])
            raise OSError(28, "No space left on device")
        with mock.patch.object(Path, "write_bytes", half), self.assertRaises(OSError):
            users_db.add_pic(self.alice, cid, PNG)
        self.assertEqual(list(users_db.UPLOADS.iterdir()), [])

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
        hokusai = {"artist": "Katsushika Hokusai", "culture": "", "tags": "Men", "classification": ""}
        other = {"artist": "", "culture": "", "tags": "Men", "classification": ""}
        self.assertEqual(server.taste([(hokusai, 1), (other, 1)])[0], "Katsushika Hokusai")

    @needs_met
    def test_name_variants_share_one_slot(self):
        a = {"artist": "Katsushika Hokusai 葛飾北斎", "culture": "", "tags": "", "classification": ""}
        b = {"artist": "Katsushika Hokusai", "culture": "", "tags": "", "classification": ""}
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

    def test_turning_on_two_step_needs_the_password(self):
        self.assertRefused(403, users_db.mfa_start, self.alice, "not-the-password")  # a stolen session alone can't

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
        users_db.remove_avatar(self.alice)
        self.assertFalse((users_db.UPLOADS / name).exists())
        self.assertIsNone(users_db.me(self.alice)["avatar"])
        users_db.remove_avatar(self.alice)  # nothing to remove: fine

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

    def test_export_has_your_data_and_no_secrets(self):
        cid = users_db.create_collection(self.alice, "Blues", "")
        users_db.add_art(self.alice, cid, 42)
        users_db.hide(self.alice, 7)
        users_db.add_art(self.bob, users_db.create_collection(self.bob, "Bob's", ""), 99)
        users_db.audit("login", "alice", "10.0.0.1")
        users_db.audit("login", "bob", "10.0.0.2")
        data = users_db.export_data(self.alice)
        self.assertEqual([e["ip"] for e in data["security_events"]], ["10.0.0.1"])  # hers, not bob's
        self.assertEqual(data["account"]["username"], "alice")
        self.assertEqual([(c["name"], [w["art_id"] for w in c["works"]]) for c in data["collections"]], [("Blues", [42])])
        self.assertEqual([h["art_id"] for h in data["not_interested"]], [7])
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
                             ("vangogh", "van gogh"), ("greatwave", "great wave"), ("ancient greek vase", "greek vase"), ("rembrandt", ""), ("zzzzqq", ""), ("", ""), ('"NEAR( or', "")):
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

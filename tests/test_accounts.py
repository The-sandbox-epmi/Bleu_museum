"""Tests for accounts, collections, privacy and the feed.  Run:  python3 -m unittest discover tests

Each test uses a throwaway users.db, uploads/ and auth.log in a temp folder:
your real accounts are never touched. The feed tests read met.db (read-only).
"""
import base64
import contextlib
import io
import http.client
import json
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
import users_db  # noqa: E402
from users_db import Bad  # noqa: E402

def met_db_ready():
    """met.db is built from the Met's CSV (a big Git LFS download): CI doesn't have it."""
    try:  # mode=ro: opening a missing file must not create an empty one
        with sqlite3.connect(f"file:{server.build_db.DB}?mode=ro", uri=True) as con:
            return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name = 'art'").fetchone())
    except sqlite3.Error:
        return False


needs_met = unittest.skipUnless(met_db_ready(), "needs met.db (python3 server.py builds it from the Met's CSV)")

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20  # starts like a PNG: that's all the upload check looks at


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


class Search(unittest.TestCase):
    @needs_met
    def test_long_queries_are_cut_to_ten_different_words(self):
        same = server.search({"q": ["e"], "hl": ["0"]})["total"]
        self.assertEqual(server.search({"q": [" ".join(["e"] * 200)], "hl": ["0"]})["total"], same)
        ten = server.search({"q": ["a b c d e f g h i j"], "hl": ["0"]})["total"]
        self.assertGreater(ten, 0)
        # an 11th word that matches nothing is dropped, so it can't empty the results
        self.assertEqual(server.search({"q": ["a b c d e f g h i j zzzzqqqq"], "hl": ["0"]})["total"], ten)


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
        with sqlite3.connect(users_db.DB_PATH) as con:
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
        finally:
            httpd.shutdown()
            httpd.server_close()


class AccessLog(Base):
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
        self.assertEqual({"username", "display_name", "avatar", "mfa", "collections", "saved"}, set(mine))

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
        with sqlite3.connect(users_db.DB_PATH) as con:
            con.execute("ALTER TABLE collection_items DROP COLUMN position")
            con.execute("ALTER TABLE pics DROP COLUMN position")
        users_db.init()
        self.assertEqual(self.order_of(cid), ["art:30", "art:10", "art:20"])

    def test_old_db_gets_public_column(self):
        with sqlite3.connect(users_db.DB_PATH) as con:
            con.execute("ALTER TABLE collections DROP COLUMN public")
        users_db.init()
        cid = users_db.create_collection(self.alice, "A", "")
        self.assertEqual(users_db.collection(cid, None)["public"], 1)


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
        with sqlite3.connect(users_db.DB_PATH) as con:  # pretend art 2 was saved 30 days ago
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

        name = users_db.save_upload(b"\xff\xd8" + exif + pixels)  # the saved file is the clean one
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
        with sqlite3.connect(users_db.DB_PATH) as con:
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
        with sqlite3.connect(users_db.DB_PATH) as con:  # same second in the test: make the order clear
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

    def test_turning_on_two_step_needs_the_password(self):
        self.assertRefused(403, users_db.mfa_start, self.alice, "not-the-password")  # a stolen session alone can't

    def test_recovery_codes_work_once(self):
        secret = users_db.mfa_start(self.alice, "alicepassword")
        codes = users_db.mfa_confirm(self.alice, users_db.totp_code(secret, int(time.time()) // 30))
        self.assertEqual(len(set(codes)), users_db.RECOVERY_CODES)
        with sqlite3.connect(users_db.DB_PATH) as con:  # only hashes are kept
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
        with sqlite3.connect(users_db.DB_PATH) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM recovery_codes").fetchone()[0], 0)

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
        data = users_db.export_data(self.alice)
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
    def test_suggest_artists(self):
        names = server.suggest("hoku")
        self.assertEqual(names[0], "Katsushika Hokusai")
        self.assertEqual(sum(n.startswith("Katsushika Hokusai") for n in names), 1)  # variants once
        self.assertIn("Katsushika Hokusai", server.suggest("katsushika hok"))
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

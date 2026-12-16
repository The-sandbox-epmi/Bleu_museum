"""Tests for accounts, collections, privacy and the feed.  Run:  python3 -m unittest discover tests

Each test uses a throwaway users.db, uploads/ and auth.log in a temp folder:
your real accounts are never touched. The feed tests read met.db (read-only).
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
import users_db  # noqa: E402
from users_db import Bad  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20  # starts like a PNG: that's all the upload check looks at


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
        self.assertEqual({"username", "display_name", "avatar", "collections", "saved"}, set(mine))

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

    def test_feed_explains_itself_and_adds_surprises(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        items = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        reasons = [w["reason"] for w in items]
        self.assertTrue(any(r and r.startswith("Because you like") for r in reasons))
        self.assertIn("Something different", reasons)

    def test_hidden_works_leave_the_feed(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        first = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"][0]["id"]
        users_db.hide(self.alice, first)
        again = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        self.assertNotIn(first, [w["id"] for w in again])

    def test_opened_works_leave_the_feed(self):
        cid = users_db.create_collection(self.alice, "A", "")
        for w in server.search({"q": ["hokusai"], "hl": ["0"]})["items"][:3]:
            users_db.add_art(self.alice, cid, w["id"])
        first = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"][0]["id"]
        users_db.record_view(self.alice, first)
        again = server.feed({"sort": ["foryou"], "hl": ["0"]}, self.alice)["items"]
        self.assertNotIn(first, [w["id"] for w in again])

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

    def test_taste_prefers_rare_terms(self):
        # "Men" scores more raw points (2 works x 2) than Hokusai (1 work x 3), but it's on thousands of works
        hokusai = {"artist": "Katsushika Hokusai", "culture": "", "tags": "Men", "classification": ""}
        other = {"artist": "", "culture": "", "tags": "Men", "classification": ""}
        self.assertEqual(server.taste([(hokusai, 1), (other, 1)])[0], "Katsushika Hokusai")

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

    def test_easy_passwords_are_refused(self):
        self.assertRefused(400, users_db.signup, "carol", "Password123")
        self.assertRefused(400, users_db.signup, "carol_99", "Carol_99")  # same as the username
        self.assertRefused(400, users_db.change_password, self.alice, "alicepassword", "azertyuiop")
        users_db.signup("carol", "carol's own words")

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

    def test_hidden_works_newest_first(self):
        users_db.hide(self.alice, 5)
        users_db.hide(self.alice, 9)
        self.assertEqual(users_db.hidden_works(self.alice), [9, 5])
        self.assertEqual(users_db.hidden_works(self.bob), [])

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

    def test_suggest_artists(self):
        names = server.suggest("hoku")
        self.assertEqual(names[0], "Katsushika Hokusai")
        self.assertEqual(sum(n.startswith("Katsushika Hokusai") for n in names), 1)  # variants once
        self.assertIn("Katsushika Hokusai", server.suggest("katsushika hok"))
        self.assertEqual(server.suggest("h"), [])
        self.assertEqual(server.suggest('"*) : ('), [])  # only symbols: nothing to look up
        self.assertIsInstance(server.suggest('"NEAR( or'), list)  # FTS words are quoted: no syntax error

    def test_feed_without_saves_is_a_shuffle(self):
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, self.bob))
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, None))


if __name__ == "__main__":
    unittest.main()

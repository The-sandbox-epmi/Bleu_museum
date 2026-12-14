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
        self.assertEqual(sorted(users_db.me(self.alice)["saved"]["7"]), [a, b])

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

    def test_feed_without_saves_is_a_shuffle(self):
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, self.bob))
        self.assertNotIn("taste", server.feed({"sort": ["foryou"]}, None))


if __name__ == "__main__":
    unittest.main()

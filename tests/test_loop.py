"""The script that makes the reviews go round (.claude/new-tasks.py), on a small project of its own."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / ".claude" / "new-tasks.py"


class Loop(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / ".claude").mkdir()
        shutil.copy(SCRIPT, self.root / ".claude")
        self.git("init", "-q")
        self.list()
        self.change()
        self.assertEqual(self.stop(), "")  # the first time: nothing to compare with

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.root, check=True, capture_output=True)

    def list(self, *tasks):
        lines = "".join(f"- [ ] **{task}** (S): x\n" for task in tasks)
        (self.root / "TASK.md").write_text(f"# Tasks\n{lines}\n## Ideas\n- [ ] **An idea** waits\n", encoding="utf-8")

    def change(self, name="server.py"):
        with (self.root / name).open("a") as file:
            file.write("# x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def stop(self, *args):
        said = subprocess.run([sys.executable, ".claude/new-tasks.py", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout
        said = json.loads(said) if said else {}
        if "decision" not in said:
            return said.get("systemMessage", "")
        return said["reason"].split("Round ")[1][:6] if "Round" in said["reason"] else "tasks"

    def test_it_goes_round_three_times_at_most(self):
        for turn in range(2):  # a list that was never committed, or that nobody stopped on, counts too
            for number in 1, 2, 3:
                self.change()
                self.assertEqual(self.stop(), f"{number} of 3")
                self.assertEqual(self.stop(), "")  # the reviewer works
                if number == 2:
                    self.list(f"Bug {turn}")
                    self.assertEqual((self.stop(), self.stop()), ("tasks", ""))
                    self.list()
            self.change()
            self.assertIn("the last fixes have none", self.stop())
            self.assertEqual(self.stop(), "")

    def test_a_review_that_finds_nothing_ends_the_row(self):
        for _ in range(5):
            self.change()
            self.assertEqual(self.stop(), "1 of 3")
            self.assertEqual(self.stop("nothing"), "")
        self.list("From another session")
        self.assertEqual((self.stop("nothing"), self.stop(), self.stop()), ("", "tasks", ""))

    def test_what_starts_nothing(self):
        self.change("README.md")
        self.assertEqual(self.stop(), "")
        self.list("Hard, waits for the owner")
        self.assertEqual(self.stop(), "")
        self.change()
        self.assertEqual(self.stop(), "1 of 3")

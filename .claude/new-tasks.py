"""Runs each time Claude is about to stop in this project (see "By itself" in CLAUDE.md). Two reasons to go on:
1. tasks in TASK.md that weren't there last time: fix them. Each task starts it once.
2. the list is empty, and code has changed since the last review: the reviewer looks at it.
Its findings are new tasks, so it goes round, until ROUNDS reviews in a row, or a review that finds nothing:
    python3 .claude/new-tasks.py nothing
says so, and the next change is round 1. Forgotten, it only stops earlier: it never goes round for ever."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROUNDS = 3

ROOT = Path(__file__).resolve().parent.parent


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def go_on(reason):
    print(json.dumps({"decision": "block", "reason": reason}))


SEEN = Path(git("rev-parse", "--absolute-git-dir")) / "tasks-seen.json"  # in .git: never committed
seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}
if isinstance(seen, list):  # from before the reviews
    seen = {"tasks": seen}
head = git("rev-parse", "HEAD")

todo = (ROOT / "TASK.md").read_text(encoding="utf-8").split("\n## Ideas")[0]  # ideas wait for the owner's yes
lines = [line for line in re.findall(r"^- \[ \] (.+)", todo, re.M) if "waits for the owner" not in line]
tasks = [bold[1] if (bold := re.match(r"\*\*(.+?)\*\*", line)) else line for line in lines]
new = [task for task in tasks if task not in seen.get("tasks", [])]

since = seen.setdefault("reviewed", head)
if git("cat-file", "-t", since) != "commit":  # the history was rewritten
    since = seen["reviewed"] = head
changed = git("diff", "--name-only", since, head, "--", ".", ":!*.md", ":!.claude")

if sys.argv[1:] == ["nothing"]:
    seen["rounds"] = 0
    tasks = seen.get("tasks", [])  # a new one, from another session: the next stop says it
elif new:
    go_on(f"TASK.md has {len(new)} new open task(s), and the owner asked for the workflow to start by itself when that happens. "
          "Run the loop in CLAUDE.md on the tasks in TASK.md, from the top: one change, one commit, never a push. "
          "If a reviewer is still writing the list, wait for it. If the owner just asked you to wait or stop, do that instead. "
          "Stop when the list is empty, or when what is left needs the owner.")
elif changed and not tasks:
    seen["reviewed"] = head
    if seen.get("rounds", 0) < ROUNDS:
        seen["rounds"] = seen.get("rounds", 0) + 1
        go_on(f"The list is empty and the code has changed: the owner asked for a review each time. Round {seen['rounds']} of {ROUNDS}. "
              f"Start the reviewer agent on `git log {since[:7]}..{head[:7]}`, and tell it which round it is. Its findings go in TASK.md, then you fix them. "
              "It finds nothing: run `python3 .claude/new-tasks.py nothing`, report and stop. If the owner just asked you to wait or stop, do that instead.")
    else:  # enough for now: the last fixes stay without a review, and the report says so
        seen["rounds"] = 0
        print(json.dumps({"systemMessage": f"{ROUNDS} reviews in a row: the last fixes have none."}))
seen["tasks"] = tasks
SEEN.write_text(json.dumps(seen), encoding="utf-8")

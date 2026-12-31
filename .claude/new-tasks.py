"""Runs each time Claude is about to stop in this project (see "By itself" in CLAUDE.md).
Tasks in TASK.md that weren't there last time? Claude goes on, with them. Each task starts it once: it can't go round forever."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
git = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
SEEN = Path(git) / "tasks-seen.json"  # in .git: never committed

todo = (ROOT / "TASK.md").read_text(encoding="utf-8").split("\n## Ideas")[0]  # ideas wait for the owner's yes
tasks = re.findall(r"^- \[ \] (?:\*\*(.+?)\*\*|(.+))", todo, re.M)
tasks = [bold or line for bold, line in tasks]
seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else []
new = [task for task in tasks if task not in seen]
SEEN.write_text(json.dumps(tasks), encoding="utf-8")
if new:
    print(json.dumps({"decision": "block", "reason":
        f"TASK.md has {len(new)} new open task(s), and the owner asked for the workflow to start by itself when that happens. "
        "Run the loop in CLAUDE.md on the tasks in TASK.md, from the top: one change, one commit, never a push. "
        "If a reviewer is still writing the list, wait for it. If the owner just asked you to wait or stop, do that instead. "
        "Stop when the list is empty, or when what is left needs the owner."}))

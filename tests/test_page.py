"""The page in a real browser: tests/page.js is a whole visit, from a shared link to the feed.

Needs Chrome (nothing else to install). It visits twice at once: on a computer, and on an upright tablet that
blocks storage and pinches like an iPad. On a small museum of its own, and offline: the Met is never asked.

The same visits in Safari's engine and Firefox too, with Playwright (npm install playwright-core, npx playwright-core install webkit firefox):
    PLAYWRIGHT=/its/folder/node_modules/playwright-core python3 -m unittest tests.test_page
"""
import ast
import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_accounts  # noqa: E402  (the module, not its classes: they would run twice)
from test_accounts import server, users_db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CHROME = next(filter(None, map(shutil.which, (
    "google-chrome", "chromium", "chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))), None)

# note every error. The tablet blocks storage, and has Safari's own pinch events
BEFORE = b"""
const visit = new URLSearchParams(location.search).get('visit'), wrong = [];
addEventListener('error', event => {  // "ResizeObserver loop": the browser puts some of that work off to the next frame. Normal
  if (!event.message.startsWith('ResizeObserver loop')) wrong.push(event.message);
});
addEventListener('unhandledrejection', event => wrong.push('not caught: ' + event.reason));
document.addEventListener('securitypolicyviolation', event => wrong.push('the CSP blocked ' + event.blockedURI));
if (visit === 'tablet') {
  for (const store of ['localStorage', 'sessionStorage'])
    Object.defineProperty(window, store, { get() { throw new DOMException('blocked', 'SecurityError'); } });
  window.GestureEvent = class {};
}
"""
ended = queue.Queue()  # (visit, what went wrong)
lines = {}  # for Visited.sound(): name -> its line

PLAYWRIGHT = os.environ.get("PLAYWRIGHT")
# node -e OTHERS playwright-core browser width height address: opens the page and stays, until it is stopped
OTHERS = """
const [folder, browser, width, height, address] = process.argv.slice(1);
require(folder)[browser].launch().then(async open => {
  const page = await open.newPage({ viewport: { width: +width, height: +height }, locale: 'en-US' });
  await page.route(url => url.hostname !== 'localhost', route => route.abort());
  page.on('console', line => console.error(line.text()));
  await page.goto(address);
});
"""


class Visited(server.Handler):
    """The real site, with two more scripts: BEFORE all the others, and the visit after them."""
    def get(self, u, uid):
        if u.path == "/":
            page = (ROOT / "index.html").read_bytes().replace(b"<head>", b'<head><script src="before.js"></script>')
            self.send(200, page.replace(b"</head>", b'<script src="page.js" defer></script></head>'), "text/html")
        elif u.path == "/before.js":
            self.send(200, BEFORE, "text/javascript")
        elif u.path == "/page.js":
            self.send(200, (ROOT / "tests" / "page.js").read_bytes(), "text/javascript")
        elif u.path == "/line":  # ?NAME=how the line to that sound is from now on: see sound()
            lines.update(urllib.parse.parse_qsl(u.query))
            self.send(200, b"", "text/plain")
        elif u.path.startswith("/uploads/line-"):
            self.sound(u.path[len("/uploads/line-"):])
        else:
            return super().get(u, uid)
        return server.SENT

    def sound(self, name):
        """200 seconds of silence, on a line that is "good", "slow" (5 seconds late), "short" (it starts, then nothing comes),
        "silent" (nothing comes), "cut" or "gone" (404)."""
        if lines[name] == "slow":
            time.sleep(5)
        end = time.time() + 40
        while lines[name] == "silent" and time.time() < end:
            time.sleep(.05)
        if lines[name] == "gone":
            return self.send(404, b"", "text/plain")
        sound = (b"\xff\xfb\x90\x00" + bytes(413)) * 7656
        start = int(re.search(r"bytes=(\d+)", self.headers.get("Range", "bytes=0-"))[1])
        self.close_connection = True
        if lines[name] == "cut":
            return
        self.send_response(206)
        for header in ("Content-Type", "audio/mpeg"), ("Accept-Ranges", "bytes"), ("Content-Length", len(sound) - start), ("Content-Range", f"bytes {start}-{len(sound) - 1}/{len(sound)}"):
            self.send_header(*header)
        self.end_headers()
        with contextlib.suppress(OSError):  # the page doesn't want it any more
            self.wfile.write(sound[start:start + 200_000])
            while lines[name] in ("short", "silent") and time.time() < end:
                time.sleep(.05)
            if lines[name] not in ("cut", "gone"):
                self.wfile.write(sound[start + 200_000:])

    def receive(self, size):
        if size > 5_000_000:  # a slow line: there is time to press Cancel
            time.sleep(1.5)
        return super().receive(size)

    def post(self, u, uid):
        if u.path != "/test-done":
            return super().post(u, uid)
        ended.put((u.query, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))


# in English only: the page never sends what gets these answers, or they are for the terminal
NOT_SHOWN = {'Nobody reported that', "Nothing removed: that number is someone else's now. keep takes the old report away",
    "bad JSON", "bad Content-Length", "No user called {}", "No such folder: {}", "Less than 5 GB free on this disk", "Five years, from 1400 to 1950",
    "Choose a folder outside the project: git could publish this one", "users.db is damaged: the backups before are kept"}


class Names(unittest.TestCase):
    def test_no_two_functions_with_one_name(self):
        """The second one silently takes the place of the first."""
        for file, start in (("server.py", r"^def (\w+)"), ("users_db.py", r"^def (\w+)"), ("actions/app.js", r"^(?:async )?function (\w+)")):
            names = re.findall(start, (Path(__file__).parent.parent / file).read_text(), re.M)
            self.assertEqual({name for name in names if names.count(name) > 1}, set(), file)


class French(unittest.TestCase):
    def test_every_sentence_has_its_french(self):
        read = lambda name: (server.build_db.ROOT / name).read_text(encoding="utf-8")
        table = read("actions/french.js").split("const FRENCH = {")[1].split("\n};")[0]
        text = r"'((?:[^'\\]|\\.)*)'"
        french = {key.replace("\\'", "'"): value for key, value in re.findall(rf"^  {text}: {text},$", table, re.M)}
        self.assertEqual(len(french), len(re.findall(r"^  '", table, re.M)))  # none written twice, none missed by this regex
        app = read("actions/app.js")
        said = {key.replace("\\'", "'") for key in re.findall(rf"\bt\({text}\)", app)}
        said |= {re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", "{}", key) for key in re.findall(r"\bt`([^`]*)`", app)}
        page = re.sub(r"<!--.*?-->|<h1[^>]*>.*?</h1>", "", read("index.html").split("<body>")[1], flags=re.S)
        said |= {key.strip() for key in re.findall(r">([^<>]*[A-Za-z]{2}[^<>]*)<", page)}
        said |= set(re.findall(r'(?:title|label|placeholder)="([^"]+)"', page))
        said |= {key for key in re.findall(r"^    '([A-Z][\w ]+)': ", app.split("const facts = {")[1].split("};")[0], re.M)}
        self.assertGreater(len(said), 300)
        self.assertEqual(said - set(french) - {"100%", "–", "Aa", "Bleu Museum"}, set())
        for key, value in french.items():
            self.assertEqual(key.count("{}"), value.count("{}"), key)
        self.server_messages(french, read)

    def server_messages(self, french, read):
        """What users_db.py and server.py refuse with, found like fromServer() in french.js does."""
        said = set()
        for name in ("users_db.py", "server.py"):
            for node in ast.walk(ast.parse(read(name))):
                called = isinstance(node, ast.Call) and (getattr(node.func, "id", None) or getattr(node.func, "attr", None))
                if called == "Bad" and node.args:
                    message = node.args[1]
                    for part in (message.body, message.orelse) if isinstance(message, ast.IfExp) else (message,):
                        if isinstance(part, ast.JoinedStr):
                            said.add("".join(v.value if isinstance(v, ast.Constant) else "{}" for v in part.values))
                        elif isinstance(part, ast.Constant):
                            said.add(part.value)
                elif called == "text" and len(node.args) == 4:  # the name of a field: "Title: 1 to 100 characters"
                    said.add(node.args[1].value)
                elif isinstance(node, ast.FunctionDef) and node.name == "refused":  # the messages about a code
                    said |= {r.value.value for r in ast.walk(node) if isinstance(r, ast.Return)}
        self.assertGreater(len(said), 50)

        def in_french(message):
            box, _, rule = message.partition(": ")
            return message in french or re.sub(r"\d[\d,]*", "{}", message) in french or (rule and (box in french or box == "{}") and in_french(rule))
        self.assertEqual({message for message in said if not in_french(message)} - NOT_SHOWN, set())


class Page(test_accounts.TinyMuseum, test_accounts.Base):
    maxDiff = None
    browser = "chrome"

    def open(self, visit, width, height, address):
        """The browser, started on that page. What it says goes in the file that comes back."""
        said = tempfile.TemporaryFile()
        self.addCleanup(said.close)
        if self.browser == "chrome":
            profile = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, profile, ignore_errors=True)
            command = [CHROME, "--headless=new", f"--user-data-dir={profile}", f"--window-size={width},{height}", "--no-first-run",
                       "--autoplay-policy=no-user-gesture-required", "--mute-audio",  # a script presses play, and nobody hears it
                       "--use-mock-keychain", "--password-store=basic",  # it must not ask for your keychain
                       "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost",  # offline
                       address]
        else:
            command = ["node", "-e", OTHERS, os.path.abspath(PLAYWRIGHT), self.browser, str(width), str(height), address]
        running = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=said,
                                   env={**os.environ, "LANGUAGE": "en", "LANG": "en_US.UTF-8"})  # page.js reads the English page
        self.addCleanup(running.wait)
        self.addCleanup(running.kill if self.browser == "chrome" else running.terminate)  # node closes its browser first
        return said

    def test_a_visit(self):
        if not (CHROME if self.browser == "chrome" else PLAYWRIGHT):
            self.skipTest(f"no {self.browser} here: see the top of this file")
        for tries in server.signups, server.fails:  # the visits share an address: 10 accounts an hour, 5 wrong passwords a minute
            tries.clear()
        cat = {"Title": "Sleeping cat", "Artist Display Name": "Utagawa Kuniyoshi|Hobbs, Brockunier and Company", "Tags": "Cats", "Is Highlight": "True"}
        self.build({"Object ID": 1, **cat}, {"Object ID": 2, **cat, "Title": "Two cats"},
                   {"Object ID": 3, "Title": "Vase", "Is Highlight": "True"}, {"Object ID": 4, "Title": "Bowl", "Is Highlight": "True"},
                   {"Object ID": 5, "Title": "Without a picture", "Is Highlight": "True"},
                   {"Object ID": 6, **cat, "Title": "Cat in the snow", "Is Highlight": "False"},
                   {"Object ID": 7, "Title": "Sword"}, {"Object ID": 8, "Title": "Helmet"})
        with contextlib.closing(server.connect()) as con, con:  # every picture's link is known already: the Met isn't asked
            con.executemany("INSERT INTO images VALUES (?, ?, '', '[]')", [(i, "" if i == 5 else "/icon.png") for i in range(1, 9)])
            con.execute("UPDATE images SET large = '/icon.png?front', extra = '[\"/icon.png?back\"]' WHERE id = 1")
        with contextlib.closing(users_db.connect()) as con, con:  # the work of the day: never one of the 4 on the wall
            con.executemany("INSERT INTO days VALUES (date('now', ?), 8)", [("+0 days",), ("+1 days",)])
        site = self.serve(Visited)

        # visit -> what the browser prints: only worth reading when its visit never ends
        said = {visit: self.open(visit, *size, f"http://localhost:{site.server_port}/?visit={visit}#work/3")  # a link to a work, as someone shares it
                for visit, *size in (("computer", 1280, 900), ("tablet", 820, 1180))}
        found = {}
        with contextlib.suppress(queue.Empty):
            while len(found) < len(said):
                visit, wrong = ended.get(timeout=240)  # about 150 on a quiet computer
                found[visit] = wrong
        for visit, output in said.items():
            if visit not in found:
                output.seek(0)
                found[visit] = "never ended. The browser said: " + output.read().decode(errors="replace")[-1000:]
        self.assertEqual(found, dict.fromkeys(said, []))
        self.assertNotIn("server_error", users_db.AUDIT_LOG.read_text(encoding="utf-8"))


class Safari(Page, test_accounts.Base):  # its engine
    browser = "webkit"


class Firefox(Page, test_accounts.Base):
    browser = "firefox"

"""The page in a real browser: tests/page.js is a whole visit, from a shared link to the feed.

Needs Chrome (nothing else to install). It visits twice at once: on a computer, and on an upright tablet that
blocks storage and pinches like an iPad. On a small museum of its own, and offline: the Met is never asked.
"""
import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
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
        else:
            return super().get(u, uid)
        return server.SENT

    def post(self, u, uid):
        if u.path != "/test-done":
            return super().post(u, uid)
        ended.put((u.query, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))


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


class Page(test_accounts.TinyMuseum, test_accounts.Base):
    @unittest.skipUnless(CHROME, "needs Chrome")
    def test_a_visit(self):
        cat = {"Title": "Sleeping cat", "Artist Display Name": "Utagawa Kuniyoshi|Hobbs, Brockunier and Company", "Tags": "Cats", "Is Highlight": "True"}
        self.build({"Object ID": 1, **cat}, {"Object ID": 2, **cat, "Title": "Two cats"},
                   {"Object ID": 3, "Title": "Vase", "Is Highlight": "True"}, {"Object ID": 4, "Title": "Bowl", "Is Highlight": "True"},
                   {"Object ID": 5, "Title": "Without a picture", "Is Highlight": "True"},
                   {"Object ID": 6, **cat, "Title": "Cat in the snow", "Is Highlight": "False"},
                   {"Object ID": 7, "Title": "Sword"}, {"Object ID": 8, "Title": "Helmet"})
        with contextlib.closing(server.connect()) as con, con:  # every picture's link is known already: the Met isn't asked
            con.executemany("INSERT INTO images VALUES (?, ?, '', '[]')", [(i, "" if i == 5 else "/icon.png") for i in range(1, 9)])
            con.execute("UPDATE images SET large = '/icon.png?front', extra = '[\"/icon.png?back\"]' WHERE id = 1")
        site = self.serve(Visited)

        said = {}  # visit -> what Chrome prints: only worth reading when its visit never ends
        for visit, size in ("computer", "1280,900"), ("tablet", "820,1180"):
            profile = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, profile, ignore_errors=True)
            said[visit] = tempfile.TemporaryFile()
            self.addCleanup(said[visit].close)
            chrome = subprocess.Popen(
                [CHROME, "--headless=new", f"--user-data-dir={profile}", f"--window-size={size}", "--no-first-run",
                 "--use-mock-keychain", "--password-store=basic",  # it must not ask for your keychain
                 "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost",  # offline
                 f"http://localhost:{site.server_port}/?visit={visit}#work/3"],  # a link to a work, as someone shares it
                stdout=subprocess.DEVNULL, stderr=said[visit],
                env={**os.environ, "LANGUAGE": "en", "LANG": "en_US.UTF-8"})  # page.js reads the English page
            self.addCleanup(chrome.wait)
            self.addCleanup(chrome.kill)
        found = {}
        with contextlib.suppress(queue.Empty):
            while len(found) < len(said):
                visit, wrong = ended.get(timeout=60)
                found[visit] = wrong
        for visit, output in said.items():
            if visit not in found:
                output.seek(0)
                found[visit] = "never ended. Chrome said: " + output.read().decode(errors="replace")[-1000:]
        self.assertEqual(found, {"computer": [], "tablet": []})
        self.assertNotIn("server_error", users_db.AUDIT_LOG.read_text(encoding="utf-8"))

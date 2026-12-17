# Security design: Bleu Museum accounts

Bleu Museum is the "defended org" of my SOC home lab: a small web app with real accounts, so there is something worth attacking and something worth monitoring. This page lists what it protects, how, and what it logs.

## What needs protecting

| Asset | Threat |
|---|---|
| Passwords | stolen `users.db`, brute force, credential stuffing |
| Sessions | cookie theft (XSS), a stolen database, cross-site requests (CSRF) |
| Private collections | another user reading or changing them (IDOR) |
| The server's disk | malicious uploads, path traversal |
| The server's time and space | floods, slow clients, expensive searches, endless rows from a script |

## Controls

**Passwords**
- Hashed with `scrypt` (n=2¹⁴, r=8, p=1) and a random 16-byte salt per user. No plain text, no fast hash.
- Compared with `hmac.compare_digest` (constant time).
- New passwords can't be one of the ~30 that credential-stuffing lists try first (`password123`, `azertyuiop`…), or the username itself.
- A failed login does the same scrypt work when the username doesn't exist, so response time doesn't reveal which usernames are real.
- One generic error, "Wrong username or password", for both cases.
- Throttling: 5 failed logins per minute, counted per address **and** per username, so a botnet can't hammer one account. Refused attempts get `429`. A try is counted before its password is checked, in one locked step, so tries sent all at once can't slip past the limit while the first ones are still hashing (that race let 30 parallel guesses through before). **Change password** and **Delete account** check your password too, so they share the same limit: a stolen session can't be used to guess the real password (to reuse it elsewhere). Those throttles are logged as `login_throttled` with a `path`.
- Signups: 10 tries per hour per address. That stops account farms, and guessing which usernames exist from "already taken".

**Sessions**
- 32-byte random tokens (`secrets.token_urlsafe`). The database stores only their SHA-256, so a leaked `users.db` contains no usable session.
- Cookie flags: `HttpOnly` (page scripts can't read it) and `SameSite=Strict` (other sites can't send it). Sessions expire after 30 days.
- Changing your password logs out every other device.
- **Log out everywhere** (Settings) ends every session of the account, for when a cookie may have been stolen.
- After you log in, the page shows your **last login** (browser, IP, time): if it wasn't you, someone has your password.
- Settings lists your devices logged in (browser, IP address, since when) with **Log out** for each: a device you don't know means someone has your password. Sessions keep the IP and User-Agent they logged in with only for that; they go when the session ends.
- At most 20 sessions (devices logged in) per account: a new login logs out the oldest, so scripted logins can't grow the table.

**Requests**
- **CSRF:** `SameSite=Strict`, plus a POST with a foreign `Origin` header is refused (`403`) and logged. JSON and image bodies also force a CORS preflight, which this server never approves.
- **Authorization:** every change checks ownership in SQL (`WHERE id = ? AND user_id = ?`). Someone else's collection answers `404`, the same as a missing one, so its existence isn't revealed. A private collection also answers `404` to everyone but its owner.
- **SQL injection:** every query uses `?` parameters. The only SQL built as text is fixed column names, and `?` placeholders counted from a list length.
- **Input limits:** username `[A-Za-z0-9_]{3,20}`, password 8–200 characters, length limits on every text field, and a 5 MB cap on request bodies.
- **Expensive searches:** a search uses at most 10 different words (200 took the server 3 s each; 10 take 0.2 s).
- **Image lookups** only go to the Met's API for ids that are works in `met.db`, so nobody can use the server to flood the Met with made-up ids (and get it blocked) or fill the image cache.
- **No version leak:** the `Server` header says `bleu-museum`, not `BaseHTTP Python/3.x`.
- **Slow clients:** a connection that sends nothing for 30 seconds is closed, so open-and-wait clients (slowloris) can't tie up the server's threads.

**Uploads**
- The file type comes from the file's first bytes (JPEG or PNG magic numbers), never from its name or the browser's `Content-Type`.
- Files are saved under a random 128-bit name. Users never choose a path.
- They're served only if the URL matches `^/uploads/[0-9a-f]{32}\.(jpg|png)$`, which rules out `../` tricks.
- A picture in a private collection is served only to its owner (`404` to everyone else), so a leaked link shows nothing.
- Deleting a picture, collection or account also deletes the files on disk.
- Each account can have at most 500 pictures, 200 collections and 10,000 saved works, so one account can't fill the disk (500 × 5 MB of pictures at most, and no script saving every work into every collection). The limits hold for requests sent all at once too: the count and the insert happen in one locked step (`BEGIN IMMEDIATE`, and one upload at a time). Before, 10 parallel uploads all got past a limit of 3.
- **Hidden data:** photos can carry EXIF (the GPS place, the camera, the time), which anyone viewing the picture could read. The page redraws every picture on a canvas before upload, which drops it (and shrinks photos to 2400 px; WebP, HEIC and the like become JPEG, so the server still only ever accepts JPEG and PNG). The server also strips EXIF/XMP/IPTC/comment blocks from JPEGs and eXIf/text/time chunks from PNGs, in case someone skips the page.

**Browser hardening (every response)**
- `Content-Security-Policy`: scripts only from this site, images only from this site, `*.metmuseum.org` (the Met redirects to images2.) and `data:` (the small SVG icons in style.css; an image can't run scripts), no plugins, and no framing (`frame-ancestors 'none'`, which blocks clickjacking).
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: same-origin`
- `Permissions-Policy`: no camera, microphone, location or payment, even for an injected script.
- `Cross-Origin-Opener-Policy: same-origin`: a window this page opens, or that opens it, can't script it.
- `Cache-Control: no-store` on API answers.
- The front end builds HTML with `textContent` only (no `innerHTML`), so user-written names and bios can't inject markup.
- Server errors return a generic message. Details go to the terminal, not the browser.

## Audit log (for the SOC side)

Security events go to `logs/auth.log`, one JSON object per line, ready for Wazuh or any SIEM. Values are JSON-encoded, so a username with a newline in it can't forge a log line (log injection). At 10 MB the file becomes `auth.log.1` (one old file kept), so a flood can't fill the disk:

```json
{"time": "2026-12-22T21:09:55+00:00", "event": "login_failed", "user": "ghost", "ip": "127.0.0.1", "ua": "curl/8.7.1"}
```

`ua` is the request's User-Agent (cut at 200 characters, left out when empty). Browsers send `Mozilla/5.0 …`; attack scripts often send `curl/…`, `python-requests/…` or nothing.

| Event | Meaning |
|---|---|
| `signup`, `login`, `logout` | normal activity. `login` has `new_ip`: true when it's not the address of that user's last login (an attacker's login usually is) |
| `logout_everywhere` | the user ended all their sessions: they may think the account was taken over |
| `login_failed` | wrong password or unknown user |
| `login_throttled` | the rate limit kicked in: likely brute force |
| `signup_throttled` | one address tried more than 10 signups in an hour: an account farm or username guessing |
| `password_changed`, `password_change_failed` | account takeover attempts show up here |
| `account_deleted`, `account_delete_failed` | |
| `blocked_origin` | a cross-site POST was refused: likely CSRF |
| `not_owner_or_missing` | a change to a collection or picture that isn't yours (or doesn't exist). The user sees a plain `404`; many in a row = someone trying other people's ids (IDOR) |
| `unknown_path` | a page that doesn't exist (`method`, `path` with its query). The app never asks for one, so a burst from one IP (`/.env`, `/wp-admin`, `/phpmyadmin`…) is a scanner, and `'` or `OR 1=1` in a path is an injection try |
| `bad_method` | `PUT`, `DELETE`, `TRACE`… (answered `501`). The app only sends GET and POST: a scanner or someone probing by hand |
| `server_error` | the server hit a bug (`502` for the user; `error` = the Python exception's name, details only in the terminal). A burst from one IP = someone fuzzing for a crash |
| `session_ended` | the user logged out one device from Settings (`session` = its id): they likely saw one they don't know |
| `data_exported` | the user downloaded their data. Normal once in a while; right after a login from a new IP, it looks like a stolen session grabbing everything |
| `upload_rejected` | a file that isn't a JPEG or PNG (or is too big). `head` = its first 8 bytes in hex: `3c3f706870` is `<?php`, `3c68746d6c` is `<html` |

**Detection ideas for phase 2:** many `login_failed` events for one user from many IPs (credential stuffing), any `login_throttled`, a `login` right after a burst of failures (a successful brute force), any `blocked_origin`, a burst of `not_owner_or_missing` from one user (IDOR probing), any `upload_rejected` whose `head` looks like a script, `login_failed` from a `ua` that isn't a browser, and many `unknown_path` from one IP in a minute (a directory scan: try `gobuster` or `nikto` against it).

## Privacy of the feed

The "For you" feed learns from what you save, what you open (the last 500 works, not counting the slideshow flipping by itself) and what you mark "Not interested". That data is visible only to you (your profile shows your taste and your last 12 opened works to you alone). It's deleted with your account (cascade), and **Reset my feed** in Settings erases opens and hides at any time (or bring back single works from the "Not interested" list). **Download my data** in Settings gives you a JSON copy of everything stored about you (account, profile, sessions, collections, opens, hides), without the password hash or session tokens.

## Known limits

- It's served over plain HTTP on `127.0.0.1`. Put it online only behind HTTPS, and then add the `Secure` cookie flag.
- One thread per connection, with no cap. A client that trickles a byte every few seconds still holds one (the 30 s timeout is per read). Online, a reverse proxy (nginx) in front handles that.
- The log keeps 10 MB plus one old file, so a flood (a scan is ~180 bytes a line) can push older events out on disk. Ship it as it's written (the Wazuh agent does) so nothing is lost there.
- The login and signup throttles live in memory, so restarting the server resets them.
- There's no email verification and no password reset.
- There's no MFA.
- Pictures are cached by the browser for a year (their names never change). Someone who saw a picture while its collection was public keeps that copy after it's made private.

## Tests

```
python3 -m unittest discover tests
```
The tests cover hashing, hashed session storage, password change, account deletion with file cleanup, upload metadata stripping, privacy (`404` for others), ownership checks, the schema migration, the audit log format, and the feed.

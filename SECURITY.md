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
- New passwords can't be one of the ~30 that credential-stuffing lists try first (`password123`, `azertyuiop`…), or built from the username (`alice2024`, `Alice_123!`: what's left without the username must still be 8 characters).
- A failed login does the same scrypt work when the username doesn't exist, so response time doesn't reveal which usernames are real.
- One generic error, "Wrong username or password", for both cases.
- Throttling: 5 failed logins per minute, counted per address **and** per username, so a botnet can't hammer one account. An address you've logged in from before has its own count for your username, so strangers guessing at your account can't lock you out of it (from a new address, you may have to wait until they stop). A right password clears the count for that username, but not the address's other tries: logging in to your own account doesn't buy more guesses at other people's. Refused attempts get `429`. A try is counted before its password is checked, in one locked step, so tries sent all at once can't slip past the limit while the first ones are still hashing (that race let 30 parallel guesses through before). **Change password**, **Delete account** and the two-step settings check your password or a code too, so they share the same limit: a stolen session can't be used to guess the real password (to reuse it elsewhere). Those throttles are logged as `login_throttled` with a `path`.
- Signups: 10 tries per hour per address. That stops account farms. (Usernames aren't secret: see Known limits.)

**Two-step login (optional, Settings)**
- After the password, a 6-digit code from an authenticator app (TOTP, RFC 6238, built from `hmac` and `base64`: no extra library). A stolen password alone isn't enough.
- Turning it on needs the password (a stolen session alone could otherwise turn it on with the thief's phone and lock the owner out), then a right code, so a typo in the key can't lock you out either. Turning it off needs the password **and** a code, and while it's on it can't be set up again: otherwise a thief with the password could swap in their own phone.
- Each code works once, even when it's sent many times at the same moment (the last used 30-second step is stored, checked and updated in one step), so a code seen over your shoulder is useless after you used it. Codes from 30 s either side are accepted (phone clocks drift).
- Wrong codes count against the same 5-per-minute login limit, and only 20 a day are allowed per account. Three codes are valid at any moment, so a thief who has the password gets in with a 0.006% chance a day (it was 2% with 5 a minute all day). An address you've logged in from before has its own 20, and a recovery code still works. The count starts again when the server restarts.
- Turning it on gives 8 **recovery codes** (60 random bits each), shown once. Each works once instead of the app's code (to log in, or to turn two-step login off after losing the phone). **Get new recovery codes** (Settings) replaces them all; it needs the password and the app's code, not a recovery code, so someone who found one code can't swap them for their own. Only their SHA-256 is stored.

**Sessions**
- 32-byte random tokens (`secrets.token_urlsafe`). The database stores only their SHA-256, so a leaked `users.db` contains no usable session.
- Cookie flags: `HttpOnly` (page scripts can't read it) and `SameSite=Strict` (other sites can't send it). Sessions expire after 30 days.
- Changing your password logs out every other device. A login with the old password that was still being checked at that moment is refused too.
- **Log out everywhere** (Settings) ends every session of the account, for when a cookie may have been stolen.
- After you log in, the page shows your **last login** (browser, IP, time): if it wasn't you, someone has your password.
- Settings lists your devices logged in (browser, IP address, since when) with **Log out** for each: a device you don't know means someone has your password. Each shows its latest address and when it was last active (updated at most every 5 minutes). Sessions keep the IP and User-Agent only for that; they go when the session ends.
- Settings also shows your **recent activity**: your last 20 security events from `auth.log` (logins, wrong passwords, two-step changes…), with browser, IP and time. Wrong passwords you didn't type mean someone is guessing. Only events with your username (as typed, any case) since your account was made are shown: never other people's, nor those of a deleted account that had your name. The whole of `auth.log` and `auth.log.1` is read, so a scan right after a stolen login can't hide it (only a flood of 20 MB can: see Known limits).
- At most 20 sessions (devices logged in) per account: a new login logs out the oldest, so scripted logins can't grow the table.

**Requests**
- **CSRF:** `SameSite=Strict`, plus a POST with a foreign `Origin` header is refused (`403`) and logged (with HTTPS on, the site's own `http://` address counts as foreign too). JSON and image bodies also force a CORS preflight, which this server never approves.
- **Authorization:** every change checks ownership in SQL (`WHERE id = ? AND user_id = ?`). Someone else's collection answers `404`, the same as a missing one, so its existence isn't revealed. A private collection also answers `404` to everyone but its owner.
- **SQL injection:** every query uses `?` parameters. The only SQL built as text is fixed column names, and `?` placeholders counted from a list length.
- **Input limits:** username `[A-Za-z0-9_]{3,20}`, password 8–200 characters, length limits on every text field, no names people can't see (only zero-width characters), no characters that flip the direction of the text after them (they disguise names), and a cap on request bodies: 5 MB for a picture, 256 KB for the rest (unpacked, JSON can take 30 times its size in memory: six 5 MB logins at once took 865 MB). A request's first line has at most 4,000 characters (`414` after that): what doesn't fit in `access.log` isn't answered, so an attack can't hide at the end of a long address.
- **Expensive searches:** a search uses at most 10 different words (200 took the server 3 s each; 10 take 0.3 s).
- **Image lookups** only go to the Met's API for ids that are works in `met.db`, so nobody can use the server to flood the Met with made-up ids (and get it blocked) or fill the image cache. One address can have at most 100 works waiting for the Met's answer: more come back empty, and the page asks again later. Before, one visitor asking for 1,800 made everyone else wait 47 s.
- **No version leak:** the `Server` header says `bleu-museum`, not `BaseHTTP Python/3.x`.
- **Slow clients:** a connection that sends nothing for 30 seconds is closed (or takes nothing: answers go out in 64 KB pieces, with 30 seconds for each), and one address can hold at most 32 connections at once (more are closed straight away), so open-and-wait clients (slowloris) can't tie up the server's threads.
- **Request smuggling:** connections are reused (HTTP/1.1 keep-alive), except after a request that may carry a body: the server closes those, so bytes it refused to read can never be taken for the next request.

**Drafts of poems** stay in the browser (`localStorage`) until the poem is saved or cancelled. Logging out erases them there. A session that ended by itself, or from another device, doesn't: on a shared computer, log out.

**Uploads**
- The file type comes from the file's first bytes (JPEG or PNG magic numbers), never from its name or the browser's `Content-Type`.
- At most 25 million pixels per picture, read from the file's header. A few KB can claim 50000 × 50000 px (a *pixel bomb*), and every browser that shows it would try to decode gigabytes. The page shrinks real uploads to 2400 px a side anyway. If the size can't be read, the picture is refused.
- `uploads/` (private pictures), `users.db` (two-step keys) and `logs/` (IP addresses, and what people type as a username, sometimes their password by mistake) can only be opened by the account that runs the server (`700` / `600`, set again at every start).
- Files are saved under a random 128-bit name. Users never choose a path.
- They're served only if the URL matches `^/uploads/[0-9a-f]{32}\.(jpg|png|mp3|m4a)$`, which rules out `../` tricks.
- A picture in a private collection is served only to its owner (`404` to everyone else), so a leaked link shows nothing. Browsers keep a copy but must ask again each time (`no-cache` + `ETag`: an unchanged picture is a tiny `304`), so a picture made private disappears even for someone who saw it while it was public.
- Deleting a picture, collection or account also deletes the files on disk.
- Each account can have at most 500 pictures, 200 collections, 10,000 saved works, 1,000 notes, 5,000 choices "side by side" and the newest 10,000 "Not interested", so one account can't fill the disk (500 × 5 MB of pictures at most, and no script saving every work into every collection). The limits hold for requests sent all at once too: the count and the insert happen in one locked step (`BEGIN IMMEDIATE`, and one upload at a time). Before, 10 parallel uploads all got past a limit of 3. Ten new accounts together could still fill it, so with less than 5 GB free the server takes no more pictures (`507`).
- A picture that arrives only in part (the tab was closed) is refused, not saved as half a picture.
- **Small copies:** the page sends one with each picture, for the wall. Its first bytes and its size are checked, its hidden data is taken out, and it answers only through the picture's own address: a private one stays private.
- **Recordings:** MP3 or M4A, told by their content and not by their name, 20 MB each and 30 per account. A stranger's upload is refused before it is read. From an MP3 only the pieces of sound are kept, so every tag goes, whatever its format (title, comments, cover). In an M4A the tags, the dates and the place some voice memos keep are blanked. While they arrive they wait on the disk, not in the memory. A video is refused. The file of a private recording answers `404` to everyone else.
- **Who follows whom is private.** A profile shows a number only. "People to discover" uses only what is public of the others (never a private collection or poem), so it can't tell their secrets.
- **News tells how many, not who**, for hearts and followers, like the rest of the site. An answer under a poem that went private, or by someone you blocked, isn't in it.
- **Shared collections:** an invitation gives nothing until it's accepted, except looking at the collection. Someone in it can only save works, and take out their own. Leaving, being removed or a block (either way) closes a private one at once, its pictures too.
- **Blocking is quiet.** The other one isn't told, and gets the same refusal whichever of the two blocked. It isn't a wall: what is public can still be read by anyone, logged out too.
- **Reports go to the console only** (`python3 users_db.py reports`). No page shows them, and no account has more power than another: a stolen one can't take anything away. 20 a day at most per account; each is in the audit log (`reported`, then `admin_removed` or `admin_kept`).
- **Invitations** to a shared collection: 20 an hour. After a no nobody is asked again for a month, and for a day after the owner took them out. Whoever is invited can report a private collection; to everyone else it stays a 404. Outside a collection, its voices have no name.
- **Comments:** 1,000 characters, 30 in 10 minutes, 5,000 per account. The lines of "Your turn" count in the same 30. Those of a private poem give a 404 like the poem.
- **Hidden data:** photos can carry EXIF (the GPS place, the camera, the time), which anyone viewing the picture could read. The page redraws every picture on a canvas before upload, which drops it (and shrinks photos to 2400 px, profile pictures to 384; WebP, HEIC and the like become JPEG, and so does a PNG still over 5 MB, so the server still only ever accepts JPEG and PNG). The server also strips EXIF/XMP/IPTC/comment blocks from JPEGs and eXIf/text/time chunks from PNGs, in case someone skips the page.

**Browser hardening (every response)**
- `Content-Security-Policy`: scripts only from this site, images only from this site, `*.metmuseum.org` (the Met redirects to images2.), `blob:` (a picture you picked, shown before it's uploaded) and `data:` (the small SVG icons in style.css; an image can't run scripts), styles and fonts only from this site, no plugins, and no framing (`frame-ancestors 'none'`, which blocks clickjacking).
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: same-origin`
- `Permissions-Policy`: no camera, microphone, location or payment, even for an injected script.
- `Cross-Origin-Opener-Policy: same-origin`: a window this page opens, or that opens it, can't script it.
- `Cache-Control: no-store` on API answers.
- With HTTPS on: `Strict-Transport-Security` (the browser refuses plain HTTP for a year) and the `Secure` cookie flag.
- The front end builds HTML with `textContent` only (no `innerHTML`), so user-written names and bios can't inject markup.
- Server errors return a generic message. Details go to the terminal, not the browser.

## Audit log (for the SOC side)

Security events go to `logs/auth.log`, one JSON object per line, ready for Wazuh or any SIEM. Values are JSON-encoded, so a username with a newline in it can't forge a log line (log injection). At 10 MB the file becomes `auth.log.1` (one old file kept), so a flood can't fill the disk. The same event from the same address and account is written at most 60 times a minute: a scan shows, but can't push everyone's logins out of the file (before, 11 seconds of `gobuster` did). If a log can't be written (disk full), the site keeps running and the line goes to the terminal instead:

```json
{"time": "2026-12-22T21:09:55+00:00", "event": "login_failed", "user": "ghost", "ip": "127.0.0.1", "ua": "curl/8.7.1"}
```

**Every request** also goes to `logs/access.log`, in Apache's "combined" format (same 10 MB rotation). Wazuh decodes that format out of the box, so its built-in web rules (SQL injection and XSS in URLs, scanners like Nikto, floods of 400/404s) work with no custom decoder. Quotes and control characters are escaped (`\"`, `\n`), so a request can't fake a line. The size field is always `-`. Only the request line, Referer and User-Agent (500 characters at most of those two) are kept: never a body or a cookie, so no password or session token lands in it (the app never puts one in a URL).

```
127.0.0.1 - - [23/Dec/2026:03:03:06 +0000] "GET /.env HTTP/1.1" 404 - "-" "curl/8.7.1"
```

Wazuh agent (`ossec.conf`), with the real path:

```xml
<localfile><log_format>json</log_format><location>/path/to/bleu_museum/logs/auth.log</location></localfile>
<localfile><log_format>syslog</log_format><location>/path/to/bleu_museum/logs/access.log</location></localfile>
```

`ua` is the request's User-Agent (cut at 200 characters, left out when empty). Browsers send `Mozilla/5.0 …`; attack scripts often send `curl/…`, `python-requests/…` or nothing.

| Event | Meaning |
|---|---|
| `signup`, `login`, `logout` | normal activity. `login` has `new_ip`: true when it's not the address of that user's last login (an attacker's login usually is) |
| `logout_everywhere` | the user ended all their sessions: they may think the account was taken over |
| `login_failed` | wrong password or unknown user |
| `login_throttled` | the rate limit kicked in: likely brute force |
| `signup_throttled` | one address tried more than 10 signups in an hour: an account farm, or guessing names from "already taken" |
| `password_changed`, `password_change_failed` | account takeover attempts show up here |
| `account_deleted`, `account_delete_failed` | |
| `blocked_origin` | a cross-site POST was refused: likely CSRF |
| `not_owner_or_missing` | a change to a collection or picture that isn't yours (or doesn't exist). The user sees a plain `404`; many in a row = someone trying other people's ids (IDOR) |
| `unknown_path` | a page that doesn't exist (`method`, `path` with its query). The app never asks for one, so a burst from one IP (`/.env`, `/wp-admin`, `/phpmyadmin`…) is a scanner, and `'` or `OR 1=1` in a path is an injection try |
| `bad_method` | `PUT`, `DELETE`, `TRACE`… (answered `501`). The app only answers GET, HEAD and POST: a scanner or someone probing by hand |
| `server_error` | the server hit a bug (`502` for the user; `error` = the Python exception's name, details only in the terminal). A burst from one IP = someone fuzzing for a crash |
| `session_ended` | the user logged out one device from Settings (`session` = its id): they likely saw one they don't know |
| `mfa_enabled`, `mfa_disabled` | two-step login turned on or off. Off right after a `login` from a `new_ip` = an attacker removing it |
| `mfa_asked` | the password was right, and the site asked for the app's code. Normal just before a `login`; with no `login` after it, **someone has the password** and not the phone |
| `mfa_change_failed` | a refused try to turn two-step login on or off (`action`): a wrong password or code, or setting it up when it's already on (a thief with the password swapping in their own phone). Several in a row = a stolen session guessing the password, or trying to take the protection off |
| `recovery_code_used` | someone logged in with a recovery code: the phone is lost, or the codes were stolen. Worth a call to the user |
| `session_new_ip` | a session cookie used from another address than last time (`was`). A phone switching networks, or a **stolen cookie**: worth a look when `was` and `ip` are far apart, or right before a `password_changed` / `mfa_disabled` |
| `recovery_codes_renewed`, `recovery_codes_failed` | new recovery codes made (the old ones stop working), or a try with the wrong password or app code |
| `mfa_failed` | the password was right but the code wasn't: **someone has the password** |
| `admin_reset_2fa`, `admin_reset_password`, `admin_reset_sessions` | done from the server's console (`ip`: console): a locked-out user, or (`sessions`) throwing an attacker out of a taken-over account. Unexpected ones = someone has the server |
| `backup_made` | a copy of every account, poem and picture was made (`folder`: where). `ip` = `server`: the one of each day. `ip` = `console`: made by hand; if it wasn't you, someone on this computer has the whole database |
| `backup_failed` | the backup of the day wasn't made (`reason`: a full disk, a USB stick that isn't there). It tries again every hour |
| `too_many_connections` | one address tried to hold more than 32 connections: a slowloris or a flood |
| `data_exported` | the user downloaded their data. Normal once in a while; right after a login from a new IP, it looks like a stolen session grabbing everything |
| `upload_rejected` | a file that isn't a JPEG or PNG (or an MP3 or M4A, for a recording), or is too big, or a disk with less than 5 GB left (`reason`: someone may be filling it). `head` = its first 8 bytes in hex, left out for a file over 5 MB (20 MB for a recording), which is refused before it's read: `3c3f706870` is `<?php`, `3c68746d6c` is `<html` |

**Detection ideas for phase 2:** many `login_failed` events for one user from many IPs (credential stuffing), any `login_throttled`, a `login` right after a burst of failures (a successful brute force), any `blocked_origin`, a burst of `not_owner_or_missing` from one user (IDOR probing), any `upload_rejected` whose `head` looks like a script, `login_failed` from a `ua` that isn't a browser, many `404`s on `/api/profile/` or `/api/collections/` in `access.log` (listing usernames before a password spraying, or looking for collections), one IP with `login_failed` for many different users (the spraying itself), and many `unknown_path` from one IP in a minute (a directory scan: try `gobuster` or `nikto` against it).

## Privacy of the feed

A public poem about a work shows to everyone, next to that work, with its writer's name; a private one only to its writer. The same goes for the songs and books on a profile. Their links may only be `http(s)` addresses without an `@` (no `javascript:`, no `https://met.org@evil.com`), and the page says which site a link goes to.

The "For you" feed learns from your favorite artists (public, on your profile), what you save, what you open (the last 500 works, not counting the slideshow flipping by itself), and what you mark "Not interested". That data is visible only to you (your profile shows your taste and your last 12 opened works to you alone). "Your year" needs more: every work you opened, with the year and how many times, 50,000 at most, kept until you reset the feed or delete your account. Hearts (on poems, comments, songs, books, recordings and collections), the @names in comments and postcards are kept too: everyone sees how many hearts, never who; a postcard is only for the one it was sent to, and stays in the data of who wrote it, thrown away or not. Your games of "Guess the year" are only for you, except with a challenge: who you challenge sees your guesses after playing, and you see theirs only if they press "Show them yours". What "the others" said is a middle to the nearest 50 years, from five people on, without those you play against. All of it is deleted with your account (cascade), and **Reset my feed** in Settings erases opens and hides at any time (or bring back single works from the "Not interested" list). **Download my data** in Settings gives you a zip: your pictures, your recordings, and a JSON copy of everything stored about you (account, profile, sessions, collections, favorite artists, songs and books, poems, opens, hides, and your events in the audit log), without the password hash or session tokens. Deleting the account doesn't edit the audit log: a security log has to stay as it was written.

## Known limits

- Only this computer can connect, unless you start it with `HOST=0.0.0.0` (for the lab's attacker VM). Then anyone on the network can, so turn on HTTPS first.
- Plain HTTP unless `cert.pem` and `key.pem` are there (README). With them: TLS 1.2+, `Secure` cookies and HSTS. A self-signed certificate is fine for the lab; online, use a real one (Let's Encrypt).
- At most 32 connections at once per address: a slowloris from many addresses (a botnet) can still use up threads, and many people behind one router share the 32.
- **Not ready for a reverse proxy (nginx).** Behind one, the server sees the proxy's address for everybody: a stranger's wrong passwords would lock everyone out, all visitors would share the 32 connections, and both logs would only say `127.0.0.1`. First, it would have to read the visitor's address from the proxy (`X-Forwarded-For`), and only believe it when the request comes from the proxy: anyone can send that header.
- `access.log` has every request, and keeps 10 MB plus one old file: a flood pushes older lines out. That's 700 requests and a tenth of a second for a script that makes each one as long as the server allows (~110,000 and 15 seconds with normal ones). `auth.log` holds out longer: a day and a half for a scan, but 3 minutes for someone who knows this code and writes to it from 10 accounts at once. So ship both as they're written, with the Wazuh agent: what has left this computer can't be pushed out. The agent sends 500 events a second by default, so in a flood it loses some lines too.
- The login and signup throttles live in memory, so restarting the server resets them.
- **Usernames can be listed.** `/api/people?q=` finds accounts from the first two letters of a name, with only their public pictures and poems. Profiles are public too, so `/api/profile/NAME` says who exists (`200` or `404`), as fast as a script can ask. The login page gives nothing away, but the password and two-step login have to hold on their own. It leaves no line in `auth.log`; in `access.log` it's many `404`s on `/api/profile/` from one IP. Guessing collection numbers (`/api/collections/1`, `2`, `3`…) looks the same there: it finds public ones, and private ones answer like missing ones.
- There's no email verification.
- Lose the phone **and** the recovery codes, and only whoever runs the server can help: `python3 users_db.py reset-2fa USER` (or `reset-password USER`). Both end every session of that user and are audited. There's no self-service reset (no email).
- The app keys (`totp_secret`) are stored as they are, since the server must read them to check codes. A stolen `users.db` gives them, but not the passwords (those are hashed).

## Tests

```
python3 -m unittest discover tests
```
The tests cover:
- **Passwords and logins:** hashing (slow enough, a salt each, and the same time for a name that doesn't exist), easy passwords, the login throttle (also for tries sent all at once, and strangers can't lock the owner out), the same limit on change password / delete account / two-step, last login, a new address.
- **Two-step login:** the RFC 6238 test vectors, codes working once and only for now (30 s either side), recovery codes, turning it on and off, the admin reset.
- **Sessions:** hashed storage, the cookie's flags, the end after 30 days, the 20-per-account limit, the devices list, recent activity (only your own events), logging out one or all.
- **Privacy and ownership:** another user, then nobody at all, tries the routes that read or change someone's private things; `404` for others' collections and pictures, IDOR logging, Download my data (no secrets in it), and that a deleted account or picture leaves nothing behind.
- **Abuse:** the per-account limits (also under parallel requests), new accounts per hour, the size of a request, a nearly full disk, half an upload, orphan files, upload metadata stripping, pixel bombs, image lookups (one address can't take them all), search word cap, the per-address connection cap, quiet connections, huge requests, a second server on the same port.
- **The browser's rules:** the security headers on every kind of answer.
- **The audit log:** JSON lines, rotation, injection, a scan that can't push the logins out, what happens to an account, the access log's format (and escaping), the User-Agent, `unknown_path`, `bad_method`, `server_error`, and `HEAD` not counted as a probe.
- **The feed** (most of these need `met.db`, so CI skips them).
- **The page**, in a real Chrome (skipped if there is none): a whole visit, from a shared link to the feed, on a computer and on a tablet that blocks storage and pinches like an iPad. The CSP stays on: anything it blocks fails the test. `tests/page.js` is the visitor.

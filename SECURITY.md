# Security design: Bleu Museum accounts

Bleu Museum is the "defended org" of my SOC home lab: a small web app with real accounts, so there is something worth attacking and something worth monitoring. This page lists what it protects, how, and what it logs.

## What needs protecting

| Asset | Threat |
|---|---|
| Passwords | stolen `users.db`, brute force, credential stuffing |
| Sessions | cookie theft (XSS), a stolen database, cross-site requests (CSRF) |
| Private collections | another user reading or changing them (IDOR) |
| The server's disk | malicious uploads, path traversal |

## Controls

**Passwords**
- Hashed with `scrypt` (n=2¹⁴, r=8, p=1) and a random 16-byte salt per user. No plain text, no fast hash.
- Compared with `hmac.compare_digest` (constant time).
- A failed login does the same scrypt work when the username doesn't exist, so response time doesn't reveal which usernames are real.
- One generic error, "Wrong username or password", for both cases.
- Throttling: 5 failed logins per minute, counted per address **and** per username, so a botnet can't hammer one account. Refused attempts get `429`.

**Sessions**
- 32-byte random tokens (`secrets.token_urlsafe`). The database stores only their SHA-256, so a leaked `users.db` contains no usable session.
- Cookie flags: `HttpOnly` (page scripts can't read it) and `SameSite=Strict` (other sites can't send it). Sessions expire after 30 days.
- Changing your password logs out every other device.

**Requests**
- **CSRF:** `SameSite=Strict`, plus a POST with a foreign `Origin` header is refused (`403`) and logged. JSON and image bodies also force a CORS preflight, which this server never approves.
- **Authorization:** every change checks ownership in SQL (`WHERE id = ? AND user_id = ?`). Someone else's collection answers `404`, the same as a missing one, so its existence isn't revealed. A private collection also answers `404` to everyone but its owner.
- **SQL injection:** every query uses `?` parameters. The only SQL built as text is fixed column names, and `?` placeholders counted from a list length.
- **Input limits:** username `[A-Za-z0-9_]{3,20}`, password 8–200 characters, length limits on every text field, and a 5 MB cap on request bodies.

**Uploads**
- The file type comes from the file's first bytes (JPEG or PNG magic numbers), never from its name or the browser's `Content-Type`.
- Files are saved under a random 128-bit name. Users never choose a path.
- They're served only if the URL matches `^/uploads/[0-9a-f]{32}\.(jpg|png)$`, which rules out `../` tricks.
- Deleting a picture, collection or account also deletes the files on disk.

**Browser hardening (every response)**
- `Content-Security-Policy`: scripts only from this site, images only from this site and `*.metmuseum.org` (the Met redirects to images2.), no plugins, and no framing (`frame-ancestors 'none'`, which blocks clickjacking).
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: same-origin`
- `Cache-Control: no-store` on API answers.
- The front end builds HTML with `textContent` only (no `innerHTML`), so user-written names and bios can't inject markup.
- Server errors return a generic message. Details go to the terminal, not the browser.

## Audit log (for the SOC side)

Security events go to `logs/auth.log`, one JSON object per line, ready for Wazuh or any SIEM:

```json
{"time": "2026-12-22T21:09:55+00:00", "event": "login_failed", "user": "ghost", "ip": "127.0.0.1"}
```

| Event | Meaning |
|---|---|
| `signup`, `login`, `logout` | normal activity |
| `login_failed` | wrong password or unknown user |
| `login_throttled` | the rate limit kicked in: likely brute force |
| `password_changed`, `password_change_failed` | account takeover attempts show up here |
| `account_deleted`, `account_delete_failed` | |
| `blocked_origin` | a cross-site POST was refused: likely CSRF |

**Detection ideas for phase 2:** many `login_failed` events for one user from many IPs (credential stuffing), any `login_throttled`, a `login` right after a burst of failures (a successful brute force), and any `blocked_origin`.

## Privacy of the feed

The "For you" feed learns from what you save, what you open (the last 500 works, not counting the slideshow flipping by itself) and what you mark "Not interested". That data is visible only to you. It's deleted with your account (cascade), and **Reset my feed** on your profile erases opens and hides at any time.

## Known limits

- It's served over plain HTTP on `127.0.0.1`. Put it online only behind HTTPS, and then add the `Secure` cookie flag.
- The login throttle lives in memory, so restarting the server resets it.
- There's no email verification and no password reset.
- There's no MFA.

## Tests

```
python3 -m unittest discover tests
```
The tests cover hashing, hashed session storage, password change, account deletion with file cleanup, privacy (`404` for others), ownership checks, the schema migration, the audit log format, and the feed.

# Tasks

Bugs first, then from the top of each group. S = minutes, M = an hour, L = a day.
Done = its "Done when" is true, tested and committed. Then delete its line: `git log` remembers it.

## To do

### Bugs
- [ ] **Logging out leaves the Following wall on the screen** (S): on "Following", Settings > Log out, then close: the things of the people you follow stay there, with "From the people you follow". Who you follow is private, and the next person at the computer sees it. (Chrome and WebKit, `actions/app.js`.) Done when: after a log out on that wall, no card of it is left and it offers "Log in"; a test in `tests/page.js`.
- [ ] **Following still says "Log in" when you are logged in** (S): logged out, open `/?sort=following`, open `#user/NAME`, press Follow, log in, close the profile: the wall still shows "See what your friends make" and "Log in", though the person is followed. Its brother: open `/?sort=foryou` logged out, log in with the button at the top, close: the wall isn't loaded again with your taste. Done when: after a login, both walls are the ones of that account without a reload.
- [ ] **Follow someone from the empty Following wall, and nothing comes** (S): press Follow on a suggestion there: the button changes, but "Nothing here yet" stays until you reload. `wallIsOld` (`followButton()` in `actions/app.js`) is only read when the account page closes. Done when: after a Follow there, what they made can be seen without a reload, and you can still follow a second suggestion.
- [ ] **A friend's poem is missing when another friend wrote about the same work** (M): follow two people, each with a public poem about work 1: the wall has only the newest, "total" says 1, and the first friend's poem is nowhere on it. The `max(id) … GROUP BY art_id` in `made_by_people()` (`users_db.py`) is right for the main wall, not for this one. Done when: a test with two followed people and one work finds both poems.
- [ ] **"Use a recovery code" where none works** (S): after 20 wrong codes, "Too many wrong codes: wait a day, or use a recovery code" also shows in Settings when you turn two-step login on (you have no recovery code yet) and for "Get new recovery codes" (it refuses them). To see it: send 20 wrong codes to `/api/mfa/confirm` (5 a minute), then one more. `totp_ok()` in `users_db.py`. Done when: these two only say to wait a day, in French too, with a test; the login and "Turn off" keep the sentence.

### Speed

### Finish and ease
- [ ] **1,000 people you follow make a profile 82,000 px long** (M): on a phone every one has a row (1,005 rows, 3.3 s to open in WebKit), and "People to discover", "Recently opened" and "Your taste" are under them. The other long lists fold. `followingSection()` in `actions/app.js`. Done when: with 1,000 follows the section shows a few and a button for the rest, and the profile opens in under 1 s.
- [ ] **On a phone in French, "Poèmes" is pushed off the screen** (S): 390 px wide, page just opened: "Abonnements" is cut at the edge (271 to 427 px) and "Poèmes" starts at 433, with "Mélanger" after it. Before c97abb2 "Poèmes" was in "Abonnements"' place, in full. Nothing says they are there. Done when: at 390 px in French, a part of "Poèmes" can be seen without sliding.
- [ ] **"Highlights only" does nothing on Following** (S): press it there: it turns blue, the address changes, and the same 9 cards come back. Done when: it filters, or can't be pressed there.
- [ ] **"Nobody yet" beside someone you just followed** (S): your profile, "People to discover", press Follow: "People you follow", just above, still says "Nobody yet" (or misses them) until you open the profile again. Done when: the person is in the list at once, and the keyboard stays on the button.
- [ ] **"That's everything they made" isn't true** (S): the wall stops at 1,000 things (`limit=1000` in `made_by_people()`). Following 1,000 people who made more than 7,000, the total is 1,000, and the end of the wall says that's all. Done when: at the limit it says something true, or goes on.

### Code and docs
- [ ] **Too many wrong codes in Settings isn't logged as `login_throttled`** (S): `SECURITY.md` ("Throttling") and `GLOSSARY.md` say it is. After 20 wrong codes, `/api/mfa/disable` and `/api/mfa/codes` answer 429 but write `mfa_change_failed` or `recovery_codes_failed`, like one wrong code: an alert on "any `login_throttled`" misses a stolen session guessing there. `refusal_logged()` in `server.py`. Done when: a 429 there writes `login_throttled` with its `path`, with a test.

## Ideas (not decided)
- HTTPS for the site.
- Backups on another computer.
- Start the site by itself after a restart.
- Pictures of the site in the README.
- Dark mode (today: only "Lights off" around one work).
- Play a recording from its card on the wall.
- A song tied to a work shows that work's picture on the wall.
- "Download my data" with your pictures and recordings in it: today only their file names.
- A "Report" button, and a console command to remove one poem, recording or account.
- Smaller Met pictures kept here: the first 14 of the wall weigh 2 MB. It needs a picture tool that Python doesn't have.
- **Hang my poem** (M): press a button on a poem, and each line gets a work from the museum that answers its words: the poem becomes a small exhibition you walk through, line by line, while Listen reads it. People would love it because the 260,000 works answer *them*, not the other way round. Smallest version: a haiku, 3 lines, 3 works found with the search and French words we have, and "Another one" under each picture.
- **Never answered** (S): one work a day that nobody here has written, sung or said anything about: "You would be the first in the museum to answer it." People would love being the first one, on one of 260,000 works. Smallest version: one card on the wall, the same work for everyone that day, with "Write", "Record" and "Add a song".
- **The visit with your voices** (M): Play on a collection plays the recordings tied to its works, one per work, and the next picture comes when the voice ends: an audio guide made by friends or a class. People would love sending one link that is a whole visit in their own voice. Smallest version: only the collection owner's own recordings, after the slideshow fix above.

## Done
- **The feed, at least 1 in 6 made by people:** see `git log`, "Feed: at least 1 in 6".
- **Songs and books:** on your profile, or next to a work or an artist.
- **Your recordings:** MP3 or M4A, on your profile or next to a work.
- **Your stories:** longer than a poem, with the same page, drafts, Listen and hearts.

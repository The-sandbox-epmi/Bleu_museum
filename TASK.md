# Tasks

Bugs first, then from the top of each group. S = minutes, M = an hour, L = a day.
Done = its "Done when" is true, tested and committed. Then delete its line: `git log` remembers it.

## To do

### Bugs

### Speed
- [ ] **A profile sends every story whole** (M): 100 long stories = 3.4 MB for one page, not compressed. The limit was planned for poems of 5,000 letters. `users_db.py:739`. Goal: under 200 KB (the start only, the rest when you open it). Done when: that profile weighs less than 200 KB.

### Finish and ease
- [ ] **Choosing a recording looks unfinished** (S): the browser's own grey button, with its own language ("Choisir un fichier" on the English page). Your profile picture has a nice one. `app.js:3096`. Done when: both look the same, and the file's name shows.
- [ ] **Nothing says a recording is going up** (S): up to 20 MB with only a paler button. `app.js:3103`. Done when: the button says "Sending… 40%" (or at least "Sending…").
- [ ] **"New poem" and "New story" look torn** (S): two white pieces with square corners and a 12 px gap, on your own profile. The three "Add a…" rows above are one box. `style.css:2605`. Done when: they are one box too.
- [ ] **Your poems are far down your profile** (M): on a phone they start at 2,700 px, after 5 songs and books at about 220 px each. Done when: with 5 songs, they start before 1,800 px (smaller rows, or 3 songs and "Show more").
- [ ] **The song's link is hidden** (S): the most useful box is folded under "Link, note, the art it goes with". `app.js:3137`. Done when: Link shows under the singer.
- [ ] **The player says "0:00 / 0:00"** (S): you can't see how long a recording is before you press play. `app.js:3039`. Done when: its length shows, without downloading it all.
- [ ] **The player looks different in each browser** (M): it's the browser's own, the only control on the site that isn't ours. Done when: play, time and bar look the same in the three browsers, with keyboard and names for screen readers.
- [ ] **Buttons fall on a second line** (S): on a phone, "Supprimer" is alone under "Modifier" on a song or book that goes with an artist. `app.js:3067`. Done when: Edit and Delete are always on one line together.
- [ ] **Links don't look alike** (S): "Listen on youtube.com" is underlined, the links beside it aren't. `app.js:3051`. Done when: one style in the row, and an arrow for another site, like "See it on metmuseum.org".
- [ ] **Four empty lists, four looks** (S): on a new profile, Collections has an icon and centred text, Artists and Poems small text, Music bigger text in a separate box. Done when: the four use one size and one shape.
- [ ] **"Add a song" and "New poem" don't match** (S): the title is 72 px lower on one page, and the work's picture is 48 px on one, 96 or more on the other. `app.js:3297` and `3762`. Done when: same height, same picture.
- [ ] **The counts take three tall lines** (S): under your name on a phone, "3 collections, 9 works…" is spread over 130 px. Done when: two lines at most with all nine counts, each still easy to tap.
- [ ] **Words that forgot stories and recordings** (S): logging in to add a recording says "To add a song or a book"; a work with a story says "It inspired a poem"; "Poems you like" and "Delete your account…" don't name them. `app.js:3285`, `server.py:761`, `app.js:3350`, `3904`. Done when: each says the right thing, in French too.

### Code and docs
- [ ] **The new pages have no test in a browser** (M): `tests/page.js` never opens `#add/song/…` from a work, nor sends a recording. Done when: it does both.
- [ ] **README says your poems come first on a profile** (S): they come after collections, artists and music. `README.md:56`. Done when: the order is the real one.
- [ ] **The same code twice** (S): choosing the work a poem or a song goes with is written two times. `app.js:2937` and `3118`. Done when: one function for both.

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

## Done
- **The feed, at least 1 in 6 made by people:** see `git log`, "Feed: at least 1 in 6".
- **Songs and books:** on your profile, or next to a work or an artist.
- **Your recordings:** MP3 or M4A, on your profile or next to a work.
- **Your stories:** longer than a poem, with the same page, drafts, Listen and hearts.

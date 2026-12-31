# Tasks

Bugs first, then from the top of each group. S = minutes, M = an hour, L = a day.
Done = its "Done when" is true, tested and committed. Then delete its line: `git log` remembers it.

## To do

### Bugs
- [ ] **Listening jumps to another work** (S): in the viewer, → or ← on a recording's player (to move in the sound) opens the next work and stops it. Chrome, Safari, Firefox. `app.js:1496`, the player isn't in the exceptions. Done when: → on the player keeps the address the same, tested.
- [ ] **What you typed is lost, 1** (M): on your profile, change a song, then delete (or save) another one: the first form disappears with your text, no question. The list is drawn again, `app.js:3150` and `3192`. Done when: an open form is still there after another row changes, tested.
- [ ] **What you typed is lost, 2** (S): reload or close the tab with a song, book, recording or bio half typed: gone, and the browser doesn't ask. Only poems do, `app.js:4730`. Done when: the browser asks for those forms too.
- [ ] **A recording you cancelled stays** (S): the sound arrives, the second step fails (server away), you press Cancel: a private recording is on your profile after a reload, and trying again adds another. `app.js:3103`. Done when: Cancel after a failed second step leaves no new row and no file.
- [ ] **Hidden data stays in some MP3s** (M): tags at the end in the "APE" format (title, comments, maybe a place) aren't removed, though SECURITY.md says tags are. Shown with a made-up tag. `users_db.py:1089`. Done when: a test with an APE tag finds nothing of it in the saved file.
- [ ] **A link to a work is lost when the server restarts** (S): open `#work/436535` while it's away: the address becomes the plain wall, with "That work isn't here (or the server is away)". It never tries again. `app.js:1912`. Done when: only a 404 drops the address; anything else keeps it and offers "Try again".
- [ ] **Arrow keys in the voice menus change the poem** (S): on a poem's page, press Listen, then → in the Speed or Voice menu: the next poem opens. All three browsers. `app.js:3668`. Done when: → in a menu leaves the address alone, tested.
- [ ] **Two sounds at once** (S): press Listen while a recording plays: the voice speaks over the music. The other way round is fine. `app.js:947`. Done when: Listen pauses every recording.
- [ ] **20 uploads fill the memory** (M): each 20 MB recording is held whole in memory: 20 at once took the server from 140 to 384 MB, and one address may open 32. `server.py:1146`. Done when: 20 at once add less than 60 MB.
- [ ] **Not only sounds are accepted** (S): a file with 4 right bytes and then anything (a web page) is saved as an MP3. Browsers don't run it, but the site can store any file. `users_db.py:1099`. Done when: several sound frames in a row are checked, tested with a false one.
- [ ] **Undo puts a song in the wrong place** (S): delete the last song, press Undo: it comes back first. `app.js:3185`. Done when: Undo gives the same order as before.

### Speed
- [ ] **Opening a work downloads the biggest picture** (M): "Wheat Field with Cypresses" is 8.3 MB, even on a phone, even without zooming. `app.js:1138`. Now 8.3 MB, goal under 0.5 MB on a phone until you zoom. Done when: a 390 wide visit asks for no `/original/` picture before a zoom.
- [ ] **A profile sends every story whole** (M): 100 long stories = 3.4 MB for one page, not compressed. The limit was planned for poems of 5,000 letters. `users_db.py:739`. Goal: under 200 KB (the start only, the rest when you open it). Done when: that profile weighs less than 200 KB.
- [ ] **The poems beside a work send whole stories** (S): 20 long ones = 680 KB each time you open that work, to show 14 lines. `users_db.py:891`. Goal: under 40 KB.
- [ ] **The wall reads every text at each page** (M): with 1,050 long stories a page of the wall takes 420 ms, not 18. `users_db.py:920` takes up to 1,000 whole texts for 8 cards. Goal: under 60 ms with the same stories.
- [ ] **A search in Poems is slow with many stories** (M): 1.8 s with 1,050 long ones, 25 ms today. `users_db.py:944`. Goal: under 200 ms.
- [ ] **Your pictures have no small copy** (M): the wall and the lists download the full one: a test photo of 2.6 MB for a card 266 px wide. `app.js:372`, `users_db.py:1137`. Goal: under 150 KB per card (the page can make the small one when it shrinks the photo).
- [ ] **"For you" is the slowest page** (M): 230 ms and 43 KB, not compressed; the main wall takes 18 ms and 10 KB. `server.py:772`. Goal: under 100 ms.
- [ ] **A recording is downloaded again each time** (S): its answer has no version tag (ETag), so the browser can't check that its copy is still good: up to 20 MB again. `server.py:963`. Done when: asking again with the tag gives a tiny 304, and a private one still says 404 to others.
- [ ] **The letters come from Google** (S): 3 files, 155 KB, from 2 other sites, and Google sees each visitor's address. `index.html:20`. Done when: the fonts are served from here and no request goes to Google.

### Finish and ease
- [ ] **The top bar is broken on laptops** (S): between about 1,221 and 1,536 px wide, your name (or "Log in") is in the middle of the page and the right half is empty: it ends at 643 of 1,280, 648 of 1,440. The search box is limited to 480 px (`style.css:491`) while the bar is on two rows (`style.css:510`). Done when: the button touches the right margin at 1280, 1440 and 1536.
- [ ] **"For you" is hidden** (S): it's inside the order menu, and on a phone behind Filters too. Done when: a "For you" button sits next to "Poems", at both sizes.
- [ ] **Listen is at the end of a story** (S): on a phone you scroll 8,900 px (10 screens) to find it (a story of 9,000 letters), with Share and the heart. `app.js:3738`. Done when: Listen shows without scrolling on a story, at both sizes.
- [ ] **Choosing a recording looks unfinished** (S): the browser's own grey button, with its own language ("Choisir un fichier" on the English page). Your profile picture has a nice one. `app.js:3096`. Done when: both look the same, and the file's name shows.
- [ ] **Nothing says a recording is going up** (S): up to 20 MB with only a paler button. `app.js:3103`. Done when: the button says "Sending… 40%" (or at least "Sending…").
- [ ] **"New poem" and "New story" look torn** (S): two white pieces with square corners and a 12 px gap, on your own profile. The three "Add a…" rows above are one box. `style.css:2605`. Done when: they are one box too.
- [ ] **A long story in the viewer stops without a way on** (S): it's cut after 14 lines with "…", and only the title, which doesn't look like a link, opens it. `app.js:2816`. Done when: "Read it all" is under a cut text.
- [ ] **Adding something to a work is far and scattered** (M): "Write a poem" is a button at the top, "Write a story", "Add a song", "a book" and "a recording" are four blue links at the very bottom, 10 px under a card. `app.js:3265`. Done when: one "Add" button near the top opens the five choices.
- [ ] **Your poems are far down your profile** (M): on a phone they start at 2,700 px, after 5 songs and books at about 220 px each. Done when: with 5 songs, they start before 1,800 px (smaller rows, or 3 songs and "Show more").
- [ ] **The song's link is hidden** (S): the most useful box is folded under "Link, note, the art it goes with". `app.js:3137`. Done when: Link shows under the singer.
- [ ] **The player says "0:00 / 0:00"** (S): you can't see how long a recording is before you press play. `app.js:3039`. Done when: its length shows, without downloading it all.
- [ ] **The player looks different in each browser** (M): it's the browser's own, the only control on the site that isn't ours. Done when: play, time and bar look the same in the three browsers, with keyboard and names for screen readers.
- [ ] **Buttons fall on a second line** (S): on a phone, "Supprimer" is alone under "Modifier" on a song or book that goes with an artist. `app.js:3067`. Done when: Edit and Delete are always on one line together.
- [ ] **Links don't look alike** (S): "Listen on youtube.com" is underlined, the links beside it aren't. `app.js:3051`. Done when: one style in the row, and an arrow for another site, like "See it on metmuseum.org".
- [ ] **Four empty lists, four looks** (S): on a new profile, Collections has an icon and centred text, Artists and Poems small text, Music bigger text in a separate box. Done when: the four use one size and one shape.
- [ ] **"Add a song" and "New poem" don't match** (S): the title is 72 px lower on one page, and the work's picture is 48 px on one, 96 or more on the other. `app.js:3297` and `3762`. Done when: same height, same picture.
- [ ] **The counts take three tall lines** (S): under your name on a phone, "3 collections, 9 works…" is spread over 130 px. Done when: two lines at most with all nine counts, each still easy to tap.
- [ ] **The voice menu is cut** (S): "Voix automatiq" on a phone in French. `app.js:1043`. Done when: the words fit, or end with "…".
- [ ] **Poems found with a person have uneven boxes** (S): a short title makes a narrow box, so on a phone the right side is ragged. `app.js:554`. Done when: they have one width in a column.
- [ ] **Words that forgot stories and recordings** (S): logging in to add a recording says "To add a song or a book"; a work with a story says "It inspired a poem"; "Poems you like" and "Delete your account…" don't name them. `app.js:3285`, `server.py:761`, `app.js:3350`, `3904`. Done when: each says the right thing, in French too.
- [ ] **« alone at the end of a line** (S): in French texts people write, a line can end with « and the word goes to the next one. `app.js:2776`. Done when: « and » stay with their word on screen (the saved text doesn't change).

### Code and docs
- [ ] **Only Chrome is tested** (M): CLAUDE.md asks for Safari's engine and Firefox too, but `tests/` only opens Chrome, so it's done by hand. Done when: one command makes the same visit in the three.
- [ ] **The new pages have no test in a browser** (M): `tests/page.js` never opens `#add/song/…` from a work, nor sends a recording. Done when: it does both.
- [ ] **A test that fails sometimes, to confirm** (S): "the wall has the new search" (tablet) failed once with 3 test programs and Chrome running, then passed alone. Done when: it passes 5 times in a row with 4 at a time, or its wait is fixed.
- [ ] **README says your poems come first on a profile** (S): they come after collections, artists and music. `README.md:56`. Done when: the order is the real one.
- [ ] **Two notes in the code are old** (S): "5,000 characters each" for the 100 poems (`users_db.py:47`, a story is 30,000), and the list of what people make forgets recordings (`users_db.py:924`). Done when: both are right.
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

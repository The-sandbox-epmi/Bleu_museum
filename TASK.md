# Tasks

Bugs first, then from the top of each group. S = minutes, M = an hour, L = a day.
Done = its "Done when" is true, tested and committed. Then delete its line: `git log` remembers it.

## To do

### Bugs
- [ ] **`remove` can delete an innocent poem** (S): SQLite gives a deleted poem's number to the next one. Shown: Xavier's poem 3 is reported, he deletes it, Yann's new poem gets number 3, `python3 users_db.py remove poem 3` deletes Yann's. The question only says "Remove poem 3 for good?" (`settle()` and the end of `users_db.py`). Also: someone who reported the first one can't report the new one, they read "Thank you" but nothing is kept (`INSERT OR IGNORE` in `report()`). Same for comments, songs and collections. Done when: a test does exactly this, Yann's poem stays, his own report is in the list, and the question shows who made it and its first words.
- [ ] **Your half-written comment goes to the next person** (S): Clara types under a work and doesn't post. In another tab she logs out and Boris logs in. In the first tab, once it knows Boris, the work opens with Clara's words in the box, and Post publishes them under his name. `halfSaid` is only emptied by the log out buttons of the same tab (`actions/app.js`, `refreshMe()` knows when the person changed). Done when: a test changes the account from another tab, and the box is empty for the second person. What someone logged out typed must still wait for them after they log in.
- [ ] **Block someone, and their rude comment stays under your poem** (M): everyone still reads it, except you: you don't see it any more, so you can't delete it (`comments()` in `users_db.py`). Done when: after a block, the comments of that person under your poems are gone for everyone, or you can still see and delete them, with a test.
- [ ] **30 comments in 10 minutes isn't a real limit** (S): only the comments still there count. Shown: post then delete, 60 times in a row, all accepted (`add_comment()` in `users_db.py`). Done when: the 31st in 10 minutes gets a 429, even when the others were deleted.
- [ ] **A comment under a private poem can be reported** (S): by its number, by someone who can't see that poem. The answer is "ok", so it says the comment exists, and it fills the owner's list. The other kinds check that you can see the thing (`REPORTABLE` in `users_db.py`). Done when: it answers 404, with a test.

### Speed

### Finish and ease
- [ ] **"All poems" shows works with no poem after a block** (M): the page takes the blocked person's poem off the card and leaves the bare work, even when someone else wrote a poem about it too (`hideBlocked()` in `actions/app.js`). Shown: a blocked writer's 2 poems leave 2 bare works and "2 works". Done when: on "All poems", such a work shows the next person's poem, or isn't there.
- [ ] **The French question before a block says something else** (S): "Vous ne verrez plus vos commentaires" means you won't see your own comments (`actions/french.js`, "Block {}? You won’t see…"). Done when: it says neither sees the other's comments ("les commentaires l'un de l'autre").
- [ ] **After "Block", no way to report** (S): the profile of someone you blocked has no "Report" any more, and their comments are hidden. You must unblock first (`showProfile()` in `actions/app.js`; the server accepts it). Done when: "Report" is still at the bottom of a blocked person's profile.
- [ ] **Small buttons in the comments** (S): on a phone (390 wide), "Signaler" is 58 x 32 px, the name 26 px high, "Annuler" of a report 56 x 32, and "Envoyer le signalement" is written in 13 px where "Publier" is in 17 (`.comments .quiet` and `.comments .soft` in `style.css`). Done when: each is at least 44 px high to the finger, and the two main buttons have the same text size.
- [ ] **The keyboard gets lost after a report or a block** (S): "Send the report" and "Block" go away and the focus falls on the page's body: with Tab or a screen reader you lose your place (`reportButton()`, `blockButton()` in `actions/app.js`). Done when: the focus is on "Reported", and on "Unblock" after a block.
- [ ] **A posted comment is silent for a screen reader** (S): the box empties and nothing is said: did it work? No live region changes (`fillComments()` in `actions/app.js`). Done when: "Posted" is said in a `role="status"` or the like.

### Code and docs
- [ ] **An idea that is done** (S): "A Report button, and a console command…" is still under "Ideas" below, and it was made in bb77c53. Done when: the line is gone.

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
- **Your turn** (M): under a haiku, someone else writes the next 2 lines, then someone the next 3, and so on: one poem made by many people about one work, like the Japanese renga. People would love opening the museum to see how a stranger went on from their 3 lines, and today the only answer to a poem is a comment. Smallest version: a "Go on from here" button under a public haiku, 5 turns at most, never 2 in a row by the same person, and the writer of the first lines can delete any turn.

## Done
- **The feed, at least 1 in 6 made by people:** see `git log`, "Feed: at least 1 in 6".
- **Songs and books:** on your profile, or next to a work or an artist.
- **Your recordings:** MP3 or M4A, on your profile or next to a work.
- **Your stories:** longer than a poem, with the same page, drafts, Listen and hearts.

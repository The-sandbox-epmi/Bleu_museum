 # Bleu_museum

This is my personal SOC project devolepped in The SandBox .

The goal of this project is to try security implementations and to architect and build a solid SOC.

The first step is to create the defended org. In this case it's a gallery application that makes art more accessible while protecting the artists. This project uses the MET Open Access art collection.

The second phase will be building a log-monitoring app.

To the members of The SandBox: if you're reading this and you're curious about the project, please don't hesitate to contact me @fadi-ri.



## Run it

You need Python 3.9 or newer (standard library only, nothing to install). On a Mac, not Apple's own `python3`, which can't hash passwords: get one from python.org or `brew install python`.

```
git clone https://github.com/The-sandbox-epmi/Bleu_museum.git
cd Bleu_museum
git lfs install                                          # once: the Met's CSV is stored with Git LFS
git clone https://github.com/metmuseum/openaccess.git   # the Met's CSV (big)
python3 server.py                                        # first run builds met.db (~30 s)
```

Then open http://localhost:8765. When a `.py` file changes, the server restarts by itself within a few seconds (if the new code doesn't start, the version before stays up and the terminal says why). Run the tests with `python3 -m unittest discover tests` (about 2 minutes; one of them visits the site in Chrome, if you have it, without opening a window). GitHub runs them on every push too; without `met.db` there, the tests that need it are skipped (here too, when it's from an older version: start `server.py` once, it updates it).

**From another machine (the lab's attacker VM):** `HOST=0.0.0.0 python3 server.py`, then open `http://<this computer's IP>:8765`. By default only this computer can connect. `PORT=8080` picks another port. Turn on HTTPS (below) first: passwords cross the network.

**Admin commands** (run next to `users_db.py`; each one is written to the audit log, except `users`):
- `python3 users_db.py users`: every account, with last login, two-step on or off, and devices.
- `python3 users_db.py reset-password NAME`: a forgotten password (asks for the new one, twice).
- `python3 users_db.py reports`: what people reported, the most reported first. Then `remove KIND NUMBER` (poem, comment, turn, thing, collection or account) takes it away for good, `keep KIND NUMBER` says it's fine.
- `python3 users_db.py reset-2fa NAME`: a lost phone **and** lost recovery codes.
- `python3 users_db.py logout NAME`: an account looks taken over. End all its sessions, then reset its password.
- `python3 users_db.py backup FOLDER`: a copy of every account, poem and picture, safe while the site runs. The folder must exist; the last 7 backups are kept. **The site makes one by itself every day** while it runs, in `bleu_museum-backups/` next to the project. That saves you from a mistake, not from a dead disk: `BACKUPS=/media/usb python3 server.py` puts them on a USB stick instead (`BACKUPS=` turns them off). Most sticks have no file permissions: whoever holds it can read everything on it. Keep it private: it holds the two-step keys and the private pictures.

**To restore a backup:** stop the site, move `users.db`, `users.db-wal`, `users.db-shm` and `uploads/` somewhere else, copy `users.db` and `uploads/` from the backup here, start the site.

**HTTPS (optional):** make a certificate next to `server.py`, then restart. The browser will warn once (it's self-signed); accept it for `localhost`.

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj /CN=localhost \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"   # browsers read the name here; with HOST=0.0.0.0 add ,IP:<this computer's IP>
chmod 600 key.pem   # Apple's openssl lets every account on this computer read it
```

Then share the `https://` address: old `http://` links stop answering. With a certificate browsers trust, they also remember for a year to use HTTPS for that name, on every port: another plain-HTTP site on the same name stops opening.

## What it does

- **In French or English:** your browser's language first, then the one you pick at the top of the page or in Settings (`actions/french.js`). The Met's own texts, and the paragraph about each work, stay in English.
- **Easy reading:** the **Aa** button gives plain, bigger letters with more space, for tired eyes and dyslexia. This browser remembers it.

- **Gallery:** search the Met's public-domain works in English, or with common French words ("épée", "XIXe siècle": the list is in `french.py`), with artist suggestions as you type, the highlights first and then everything else, filter by department and period, shuffle, slideshow (F for full screen, L for lights off), zoom (pinch on phones, swipe for the next work, pull the picture down to close; zoomed in, the arrow keys move around). On a phone, **Add to Home Screen** gives it its own icon. Arrow keys also move between works on the wall, and / jumps to the search. Click an artist or a subject to see more of the same. Every work comes with a short paragraph that explains it: built from its own record plus hand-written notes on materials, objects and periods (`explain.py`), because the Met's free data has no descriptions. **Listen** reads it out loud, and in the slideshow it reads every work, like an audio guide. The facts (medium, size, credit…) are folded under **More about it**. Searches and works have their own links (`?q=cat`, `#work/436535`), and Back closes the viewer.
- **Finding your way on a profile:** collections first, then favorite artists, music and books, then your poems and stories (**Pin** puts one on top, and one you left half written says so). What only you see comes last. The counts under the name take you to each part, long lists fold, and coming back from a poem puts you where you were. Printed, everything unfolds (a long story you haven't opened: its start, and all of it from its own page).
- **Accounts:** profiles with your **favorite artists** (the star next to a name in the viewer, or on someone else's profile; they also teach the "For you" feed; drag them into your order) and your own **poems** (public or private, about a work if you like, with drafts that survive a closed tab; each has its own page, with a link, a picture to save, **Listen**, and the arrow keys for the next one; press the **heart** on someone else's, and it waits for you on your own profile, where only you see it), collections (public or private) with drag-to-reorder (on phones: **Arrange**, then the arrows), your own uploaded pictures with captions (cleaned of hidden GPS data before upload). Optional **two-step login** with an authenticator app. Settings lists your **devices logged in** (log out any one) and your **recent activity** (logins, wrong passwords, changes), and has **Download my data** (a zip: a JSON copy, your pictures and your recordings) and **Log out everywhere**. Each login shows the one before, so a stranger's stands out.
- **Follow people:** follow someone, and what they make is on your **Following** wall, the newest first. Your profile suggests people who like the same artists. Everyone sees how many follow someone, never who.
- **Talk:** say something under a poem, a story or a work. You can delete what you said, and anything under your own poem. A private poem's comments are as private as it is.
- **News:** a number on your name says what happened: a comment under your poem, an answer after yours, new hearts, new followers (how many, never who). Your profile lists the last 30 days. **Following** has its own number: what they made since you last looked.
- **Answer** a comment, give it a **heart**, or **edit** yours: it then says "edited". Answers stand under the comment, one level deep.
- **@name** in a comment is a link to that person, and their news says you spoke of them. Names come as you type.
- **Look here:** under a work, "Point at a spot" puts a ring on the picture, and it goes with your comment. "See the spot" takes others there.
- **Memories:** what you made here 1, 3 or 6 months ago, or some years ago today, waits on your profile. **Your year in the museum** counts what you opened, saved, wrote and recorded. Only you see them.
- **The work of the day:** a highlight nobody here has written, sung or said anything about, the same for everyone. Whoever answers first gets their name on it until midnight (UTC).
- **Exhibitions:** write a few words under each work of a collection: they show on its wall and during the visit. Give titles to its rooms, and let people sign its guest book. Collections get hearts, and a work's page says where it hangs.
- **Shared collections:** invite people by username at the bottom of a collection. They save works in it and can take out their own; its pictures, name and order stay yours. Everyone sees how many fill it, only those in it see who. Someone who says no can be asked again after a month.
- **The visit with your voices:** press Play on a collection, and what its people recorded about each work is played with it. The next work comes when the voice ends.
- **The visit:** Play on a collection says when you come into one of its rooms. A booklet remembers your page, on your device only.
- **Through time:** a masterpiece for each century, from the oldest to today, to walk through. Or type a year: what was made then, and the poems about it.
- **Your notebook:** a note under any work, for you only. All of them on one page, to search, to print, or to make a poem of.
- **Side by side:** two works on one page, and which one people prefer (how many, never who). **A minute with it:** only the work, in the dark, then your words.
- **The word of the day:** one word for everyone, in French and English. Write a poem from it, and read what the others made of it.
- **Booklets:** gather your poems in a little book, read it page by page, hear it, print it.
- **Your museum card:** the rooms you visited, the ones you never did, and stamps to show on your profile.
- **Real voices:** lend one of your recordings to a poem. When a haiku is written by several people, hear each one read their own lines.
- **A poem for a poem:** answer someone's poem with yours, and each shows the other. Dedicate one to somebody, and put your heart on the line you love most.
- **Your turn:** under a public haiku, go on from it: 2 lines, then someone 3, up to 5 turns. Never two in a row by the same person. Once others went on from it, the haiku's lines stay as they are.
- **Two looks at one picture:** an answer can point at the picture too: both spots show. From three spots on, see them all at once.
- **Who woke it:** a masterpiece that is awake says who answered it first.
- **A detail a day:** above the wall, a piece of a picture someone pointed at, with their words. Press it, and find it in the whole picture.
- **An artist's room:** press an artist's name: their best known works, and what people here wrote, played and read about them.
- **At the same time, elsewhere:** under a work, others made in the same years in other rooms of the museum.
- **Postcards:** send a work, or one detail of it, and a few words to one person. Only the two of you can read it. They can have to find the detail first, and it can arrive on the day you choose.
- **You both love:** on someone's profile, the artists and works you share.
- **Hearts** for songs, books and recordings too.
- **Guess the year:** five works a day, the same for everyone. 100 points each, one less for every 2 years off. You see how many people you beat, never who. Challenge someone: same five works, then you compare.
- **The theme of the week:** a subject (cats, snow, boats...) that changes each Monday, above the wall.
- **Give me a first line:** in an empty poem, a line to go on from.
- **The museum wakes up** (the way in is above the wall): a small square for each highlight, hollow until someone here answers it with a poem, a song or a few words. Yours have a dot. Be the first to answer one, and you see it light up.
- **Dark colors:** like the computer's setting, or with the moon at the top (Settings has it too).
- **Hang it:** each line of a poem gets a work that answers its words (8 lines at most, English and French). "Another one" changes a work, "Keep these works" makes the writer's choice stay for everyone, "Walk through it" shows them one after the other with their line.
- **Recordings on the wall** play at the bottom of the page while you go on looking. A song, a book or a recording about a work shows that work.
- **Block** someone from the bottom of their profile: you don't see each other's comments, and can't follow or answer each other. They aren't told. **Report** what shouldn't be here: whoever runs the server hears of it.
- **Songs and books:** on your profile, the ones you like, with a link and a word about why. Tie one to a work or an artist, and it shows next to that art in the viewer (**Add…** there). Public or private. **Edit**, beside the title on your profile, shows Edit and Delete on each. A link opens the other site in a new tab: nothing plays by itself.
- **Your stories:** longer writing, up to 30,000 characters (about ten pages), beside your poems: the same drafts, page, link, hearts and **Listen**.
- **Your recordings:** an MP3 or M4A of up to 20 MB, next to your songs and books, or tied to a work. Its hidden data (names, dates, places) is taken out, and nobody can open a private one. The player shows how long it is; the arrow keys move 5 seconds, and the space bar plays or stops it.
- **Poems beside the art:** pick a type (free verse, haiku, tanka, quatrain, cinquain, limerick, sonnet, acrostic); the form says its rules and counts lines, and syllables roughly. A public poem about a work shows next to it on the wall and in the viewer, and the feed brings some of them (below). The **Poems** button shows only works with a poem, and the order menu only one type of poem; a search there also looks in the poems' own words and their writer. In the form, search for the work your poem is about. Arabic and Hebrew poems start on the right, and **Listen** picks its voice from the letters, if your device has that voice.
- **Listen** reads with the most natural voice your browser has. Under the button: pause, speed and which voice. Some of those (Google's in Chrome, Microsoft's in Edge) send the words to that company to be read; a private poem is only read by a voice on your own device listed by your browser, or not at all.
- **People:** search someone's name or username, and they show above the art with their latest public pictures and poems.
- **For you:** a feed that learns from what you save, open and mark "Not interested", and says why it shows each work. On this feed and on the wall you arrive on, at least 1 in 6 is something people here made (a public poem, story, uploaded picture, collection, song, book or recording), until there are no more: then the Met’s works go on.
- **Security:** see [SECURITY.md](SECURITY.md) for the controls and the logs: `logs/auth.log` (security events, JSON lines) and `logs/access.log` (every request, Apache format), both ready for Wazuh.

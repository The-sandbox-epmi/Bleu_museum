# Glossary

The words of Bleu Museum: what each one means here, in French and English, and its name in the code. `—` = the page doesn't show it.

## 1. The art

| English | French | What it means | In the code |
|---|---|---|---|
| Artist | Artiste | Who made a work, as the Met writes it; one work can have several. | `art.artist`, `makers()` in `build_db.py` |
| Audio guide | — | Press Listen during a slideshow, and every work is read out loud until you press Stop. | `guide` in `actions/app.js` |
| BCE | Avant notre ère | The choice in the period menu for everything made before year 1. | `era` in `index.html` |
| Card | — | One work on the wall: its picture, title, artist and date, and sometimes a poem. | `makeCard()` in `actions/app.js` |
| Credit | Mention | The Met's line that says who gave or paid for the work. | `art.credit` |
| Culture | Culture | The people or place a work comes from, like Greek or Japan. | `art.culture` |
| Department | Département | One of the Met's sections, like Asian Art or Egyptian Art. | `art.department` |
| Easy reading | Lecture facile | The Aa button: bigger, simpler letters and more space; this browser remembers it. | `setEasy()` in `actions/app.js` |
| Highlights | Chefs-d’œuvre | About 1,500 masterpieces chosen by the Met: the wall you arrive on shows these, and what people made. | `art.highlight`, `hl` in `server.py` |
| Lights off | Éteindre | Makes the room dark around the one work you look at; it isn't a dark mode. | `setLights()` in `actions/app.js` |
| Listen | Écouter | A voice of your browser reads the text about a work, or a poem or story, out loud. | `readAloud()` in `actions/app.js` |
| Medium | Technique | What a work is made of or with, like oil on canvas. | `art.medium` |
| More about it | Plus de détails | The folded part of the viewer with the facts: size, credit, subjects… | `work-details` in `index.html` |
| On view in gallery | Exposée en salle | The number of the room in New York where you can see the work. | `art.gallery` |
| Open Access | libre accès | The Met's works that are free for everyone to use; only these are here. | `Is Public Domain` in `build_db.py` |
| Paragraph | — | The short text about each work, built from its facts and our own notes, not written by the Met. | `explain()` in `explain.py` |
| Slideshow | Diaporama | The viewer goes to the next work by itself, every 8 seconds. | `startSlideshow()` in `actions/app.js` |
| Subjects | Sujets | What the picture shows, like cats or boats; press one to find more. | `art.tags` |
| The Met | le Met | The Metropolitan Museum of Art, in New York: all the art here comes from its free data. | `build_db.py` |
| Time period | Époque | The menu that keeps only works from some years, like 1600–1800. | `era` in `index.html`, `art.y0`, `art.y1` |
| View | Vue | One of several photos of the same work, under the big picture. | `showOtherViews()` in `actions/app.js` |
| Viewer | — | The window that opens on one work, with zoom, facts and buttons. | `openWork()` in `actions/app.js` |
| Wall | — | The page of cards you scroll; a collection has its own too. | `makeWall()` in `actions/app.js` |
| Withheld | — | Works of an artist that the Met doesn't share freely: we only show how many. | `withheld.works` |
| Work | œuvre | One thing from the Met: a painting, a sword, a dress… What people make has other names. | `art.id`, `art_id` in `users_db.py` |

## 2. What people make

| English | French | What it means | In the code |
|---|---|---|---|
| Add… | Ajouter… | The button in the viewer to add a poem, story, song, book or recording to that work. | `openAddMenu()` in `actions/app.js` |
| Arrange | Organiser | On a touch screen, shows the arrows that change the order of your collection. | `showCollection()` in `actions/app.js` |
| Book | Livre | A title you like, with its author, a link and a note: not the text itself. | `shelf.kind` |
| Caption | Légende | The words under a picture you uploaded, 120 characters at most. | `pics.title` |
| Collection | Collection | A named group of saved works and your own pictures; 200 at most per account. | `collections.name` |
| Cover | couverture | The first thing in a collection: its picture shows in the lists. | `COVER` in `users_db.py` |
| Draft | Brouillon | A poem or story you haven't saved: it stays only in this browser; logging out erases it. | `keepDraft()` in `actions/app.js` |
| Favorite artists | Artistes préférés | The names you marked with the star: public on your profile, 50 at most. | `favorite_artists.name` |
| Favorites | Favoris | The name offered for your first collection; you can change it. | `askName()` in `actions/app.js` |
| Goes with | Va avec | Ties a song, book or recording to a work or an artist, so it shows there too. | `shelf.art_id`, `shelf.artist` |
| Like | J’aime | The heart on someone else's poem or story; everyone sees how many, never who. | `poem_likes.user_id` |
| Made | — | Anything public by people here, mixed into the wall and the feed with the Met's works. | `made_by_people()` in `users_db.py` |
| Music and books | Musique et livres | The part of a profile with songs, books and recordings; 200 in all. | `shelf.kind` |
| Note | Note | A few words on why you like a song or book, or about your recording. | `shelf.note` |
| Picture | Image | A photo or drawing you upload into a collection; 500 at most per account. | `pics.filename` |
| Pin | Épingler | Puts one of your poems or stories first on your profile; only one at a time. | `poems.pinned` |
| Poem | Poème | Your own text, up to 5,000 characters, alone or about a work. | `poems.body` |
| Private | Privé | Only you can see it: to others, it looks like it doesn't exist. | `poems.public`, `collections.public`, `shelf.public` |
| Public | Public | Everyone can see it, even without an account; new things start this way. | `poems.public`, `collections.public`, `shelf.public` |
| Read it all | Tout lire | Opens a long text that is cut after its first 800 characters. | `POEM_START` in `users_db.py` |
| Recording | Enregistrement | Your own sound, MP3 or M4A: 20 MB each, 30 at most. | `shelf.file`, `MAX_SOUNDS` in `users_db.py` |
| Save | Enregistrer | Puts the open work in one of your collections; press again to take it out. | `collection_items.art_id` |
| Save it as a picture | L’enregistrer en image | Turns a poem into an image file you can keep or send. | `posterOf()` in `actions/app.js` |
| Small copy | — | A lighter version of an uploaded picture, for the wall and the lists. | `small_name()` in `users_db.py` |
| Song | Chanson | A title you like, with its singer, a link and a note: not the sound itself. | `shelf.kind` |
| spoken / in verse | à l’oral / en vers | Two counts of French syllables: as you say them, and as poetry counts them. | `versesCount()` in `actions/app.js` |
| Story | Récit | A longer text, up to 30,000 characters; the code keeps it with the poems. | `poems.kind`, `MAX_STORY` in `users_db.py` |
| Type | Forme | The rules a poem follows: free verse, haiku, tanka, quatrain, cinquain, limerick, sonnet or acrostic. | `poems.kind`, `POEM_KINDS` in `users_db.py` |

## 3. The feed and the search

| English | French | What it means | In the code |
|---|---|---|---|
| Because you like | Parce que vous aimez | Says why the feed shows a work: an artist, culture, subject or kind of object from your taste. | `reason()` in `server.py` |
| Best match | Pertinence | The normal order: closest to your words first. With no words, it's a shuffle. | `search()` in `server.py` |
| Bring back | Remettre | Lets a work you hid come back in your feed. | `unhide()` in `users_db.py` |
| Did you mean | Vouliez-vous dire | Offers a better spelling when a search finds nothing, or only one or two works. | `did_you_mean()` in `server.py` |
| Feed | Fil | The works picked for one person; the page calls it For you. | `taste_feed()` in `server.py` |
| For you | Pour vous | The button for works chosen from what you save, open, hide and star. | `foryou` in `server.py` |
| Follow | Suivre | The button that puts what someone makes on your Following wall; 1,000 people at most. Everyone sees how many follow someone, never who. | `follows`, `follow()` in `users_db.py` |
| Follower | Abonné | Someone who follows you: your profile says how many, not who. | `follows.follower` |
| Following | Suivis | The wall with only what the people you follow make, the newest first. | `following_feed()` in `server.py` |
| Half-life | — | After 30 days, something you saved or opened counts half as much in your feed. | `HALF_LIFE` in `users_db.py` |
| Not interested | Ça ne m’intéresse pas | Hides a work from your feed, and shows you fewer like it. | `hidden.art_id` |
| People | Personnes | Accounts found by name when you search, shown above the art; 5 at most. | `people()` in `server.py` |
| People to discover | Personnes à découvrir | Up to 5 people to follow, and why: a poem of theirs you liked, or an artist or a work you share. Only from what is public. | `people_for()` in `users_db.py` |
| Comment | Commentaire | What someone says under a poem, a story or a work. Deleted by who said it, or by who wrote the poem. | `comments`, `add_comment()` in `users_db.py` |
| Block | Bloquer | Neither sees the other's comments, nor follows, likes or answers the other. They aren't told. | `blocks`, `apart_from()` in `users_db.py` |
| Report | Signaler | Tells whoever runs the server that something shouldn't be here, and why. | `reports`, `REPORTABLE` in `users_db.py` |
| News | Nouveautés | What happened to you in the last 30 days: comments, answers, hearts and followers. The number on your name counts what you haven't seen. | `news()` in `users_db.py`, `profiles.news_seen` |
| Work of the day | Œuvre du jour | A highlight nobody here said anything about before today; then who was the first. | `never_answered()` in `server.py` |
| Shared collection | Collection partagée | A collection its owner fills with people they invited, 20 at most. | `members`, `invite()`, `join()`, `leave()` in `users_db.py` |
| The visit | La visite | Play on a collection: the slideshow with what its people recorded about each work. | `voices` in `collection()`, `tell()` in `actions/app.js` |
| Your turn | À vous | 2 or 3 lines by someone else after a public haiku, 5 turns with the first. | `turns`, `add_turn()` in `users_db.py` |
| Hang it | Exposer | A poem on the walls: a work for each of its lines, and a walk through them. | `hang()` in `server.py`, `showHung()` in `actions/app.js` |
| The museum wakes up | Le musée se réveille | The highlights as squares; awake = someone here said something about it, for everyone to see. | `awake()` in `server.py`, `showAwake()` in `actions/app.js` |
| See the spots | Voir les endroits | All the places people point at on a work, a light each. | `spots()`, `showLights()` |
| … woke it up | Réveillée par … | Who answered a masterpiece first. | `woken()`, `sayWoken()` |
| The detail of the day | Le détail du jour | A spot someone pointed at, above the wall, the same all day. | `detail_of_the_day()`, `showDetail()` |
| Postcard | Carte postale | A work and a few words, for one person. | table `postcards`, `send_postcard()`, `showPostcard()` |
| You both love | Vos goûts en commun | Artists and works two people share, from what is public. | `in_common()`, `commonSection()` |
| Words on the wall | Mots au mur | A few words under a work in a collection, by who saved it there. | `collection_items.words`, `set_words()`, `wordsUnder()` |
| Through time | À travers le temps | A masterpiece for each century, and the works of a year. | `centuries()`, `made_in()`, `#time` |
| Notebook | Carnet | Your private notes about works. | `notes`, `#notebook` |
| Side by side | Côte à côte | Two works on one page, and the one you prefer. | `preferred`, `#pair/1/2` |
| Word of the day | Mot du jour | One word a day, the same for everyone, until midnight UTC. | `words.py`, `poems.word`, `#word` |
| Booklet | Recueil | Your poems in an order you chose. Others read the public ones. | tables `booklets`, `booklet_poems`, `showBooklet()` |
| Museum card | Carte du musée | Your numbers, rooms and stamps. Only you see it. | `#card`, `museum_card()` |
| Stamp | Tampon | A first, kept for good. 3 at most on your profile. | table `stamps`, `STAMPS` |
| Room | Salle | A part of a collection, with a title. It starts with a work and follows it. | `collection_items.room`, `pics.room`, `set_room()` |
| Guest book | Livre d’or | A page each, under a collection. | table `guests`, `write_in()`, `tear_out()` |
| Reading | Lecture | A recording of someone's profile that reads a poem, or their own lines after a haiku. | table `readings`, `lend_voice()`, `hearAll()` |
| Find this | Trouvez ceci | A postcard whose detail you find before you read it. | `postcards.hunt`, `found_postcard()` |
| Postcards you sent | Vos cartes envoyées | Also the ones on their way to a chosen day: those can be taken back. | `#sent`, `sent_postcards()`, `take_back()` |
| The loved line | Le vers aimé | The line with the most hearts in a poem, one heart per person. | table `line_hearts`, `love_line()`, `lovedLines()` |
| A poem for a poem | Un poème pour un poème | A poem that answers another one. | `poems.answers`, `answer_poem()`, `#reply/N` |
| An artist's room | La salle d’un artiste | The page of an artist: works, poems, music and books. | `#artist/NAME`, `artist_room()`, `showArtist()` |
| The hunt | La recherche du détail | Finding the detail of the day in the whole picture. | `#hunt`, `startHunt()` |
| Hung in | Accrochée dans | The public collections a work is in. | `hung_in()`, `showHungIn()` |
| Challenge | Défi | You ask someone to play your five works of today. They see your guesses after playing; you see theirs when they show them. | table `challenges`, `challenge()`, `show_game()`, `rivals()` |
| Guess the year | Devinez l’année | Five works a day, played once. | table `games`, `guess_game()`, `showGuess()` |
| The theme of the week | Le thème de la semaine | A subject, the same for everyone, until Sunday evening (UTC). | `THEMES`, `theme_of_the_week()` |
| A first line | Un premier vers | A line to begin a poem with. | `FIRST_LINES` |
| You woke up “…” | Vous avez réveillé « … » | You were the first to answer a highlight. | `waking()` in `server.py`, `wokeUp()` |
| @name | @nom | Someone named in a comment: a link, and a line in their news. | table `mentions` |
| Answer | Répondre | A comment under another one, one level deep. | `comments.answers` |
| edited | modifié | The words of a comment changed after it was posted. | `comments.edited`, `edit_comment()` |
| Heart on a comment | Cœur sur un commentaire | How many like it, never who. | table `comment_hearts`, `like_comment()` |
| Keep these works | Garder ces œuvres | The writer's own choice of works for "Hang it". | `poems.hung`, `keep_hung()` |
| Point at a spot, See the spot | Montrer un endroit, Voir l’endroit | A ring on the picture that goes with a comment. | `comments.spot`, `showSpot()` in `actions/zoom.js` |
| On this day, Looking back | Ce jour-là, Souvenirs | What you made here some months or years ago today. Only you see it. | `memories()` in `users_db.py` |
| Your year in the museum | Votre année au musée | What you did here in a year. Only you see it. | `year_of()`, `showYear()` |
| Dark colors | Couleurs sombres | The site at night. | `html.dark`, `actions/night.js` |
| Recently opened | Vues récemment | The last 12 works you looked at in the viewer; only you see them. | `recent_views()` in `users_db.py`, `views.seen` |
| Reset my feed | Réinitialiser mon fil | Forgets what you opened and hid; your collections and favorite artists stay. | `reset_feed()` in `users_db.py` |
| Shuffle | Mélanger | Puts the works in a new random order. | `seed` in `actions/app.js` |
| Signal | — | Something you did that teaches the feed: a save, an open, or Not interested. | `signals()` in `users_db.py` |
| Something different | Pour changer | A random highlight from outside your taste: about 1 in 5 works in the feed. | `EXPLORE_PER_PAGE` in `server.py` |
| Works with a poem | Œuvres avec un poème | Shows only works that people wrote about; stories count too. | `poem_view()` in `server.py` |
| Your taste | Vos goûts | Up to 8 artists, cultures, subjects and kinds of object the feed thinks you like; only you see them. | `taste()`, `FEED_FIELDS` in `server.py` |

## 4. Accounts and security

| English | French | What it means | In the code |
|---|---|---|---|
| Access log | — | The file with every request to the site, one line each, in Apache's format. | `access.log`, `log_request()` in `server.py` |
| Admin | administrateur | Whoever runs the server: they can reset a password from its terminal, not from the site. | `admin_reset()` in `users_db.py` |
| Audit log | — | The file with the security events only (group 5), one JSON line each. | `auth.log`, `audit()` in `users_db.py` |
| Authenticator app | application d’authentification | The app on your phone that shows a new 6-digit code every 30 seconds. | `totp_code()` in `users_db.py` |
| Avatar | Photo de profil | The round picture of an account; everyone can see it. | `profiles.avatar` |
| Backup | — | A copy of the accounts and uploads, made every day; the last 7 are kept. | `backup()` in `users_db.py` |
| Brute force | — | An attack that tries many passwords on an account until one works. | `take_try()` in `server.py` |
| Credential stuffing | — | An attack that tries passwords stolen from other sites. | `COMMON_PASSWORDS` in `users_db.py` |
| CSRF | — | An attack where another website makes your browser send a request here without you knowing. | `blocked_origin` in `server.py` |
| Defended org | — | This site's role in the project: the place to attack, protect and watch. | `README.md` |
| Device | appareil | A browser logged in to your account; 20 at most, then the oldest is logged out. | `sessions.ua`, `MAX_SESSIONS` in `users_db.py` |
| Display name | Nom affiché | The name people see on your page; you can change it, and two people can share one. | `profiles.display_name` |
| Download my data | Télécharger mes données | Gives you a zip: a JSON file of what the site keeps about you, with your pictures and recordings. | `export_data()` in `users_db.py` |
| Fuzzing | — | Sending strange requests to find one that breaks the server. | `server_error` in `server.py` |
| Hidden data | données cachées | What a photo or sound file says without showing it, like the GPS place: we remove it. | `strip_jpeg()`, `strip_m4a()` in `users_db.py` |
| IDOR | — | An attack that changes the number in an address to reach someone else's things. | `denials_logged()` in `server.py` |
| Last login | Dernière connexion | Shown when you come in: when, where and with which browser the account was used before. | `users.last_login`, `note_login()` in `users_db.py` |
| Log out everywhere | Se déconnecter partout | Ends your account's access on every device, this one too. | `logout_everywhere()` in `users_db.py` |
| Password spraying | — | An attack that tries one or two passwords on many accounts. | `login_failed` in `server.py` |
| Pixel bomb | — | A tiny file that claims a giant picture, to freeze the browsers that open it. | `MAX_PIXELS` in `users_db.py` |
| Recent activity | Activité récente | Your account's last 20 security events, shown in Settings. | `activity()` in `users_db.py` |
| Recovery code | Code de secours | One of 8 spare codes for when you lose your phone; each works once. | `recovery_codes.code_hash` |
| Scanner | — | A program that tries hundreds of addresses, looking for a weak page. | `unknown_path()` in `server.py` |
| Session | session | One login on one device; it ends after 30 days, or when you log out. | `sessions.token`, `SESSION_DAYS` in `users_db.py` |
| Slowloris | — | An attack that opens many connections and leaves them waiting, to block the server. | `MAX_CONNECTIONS` in `server.py` |
| SOC | — | A team and its tools that watch logs to find attacks; this project builds a small one. | `README.md` |
| Throttle | — | A pause after too many tries: 5 passwords a minute, 20 wrong two-step codes a day, or 10 new accounts an hour. | `MAX_FAILS`, `MAX_SIGNUPS` in `server.py`, `MAX_CODES` in `users_db.py` |
| TOTP | — | The standard way to make the 6-digit codes, from a shared key and the time. | `users.totp_secret` |
| Two-step login | Connexion en deux étapes | Logging in asks for your password, then a code from your phone; you choose to turn it on. | `mfa_confirm()` in `users_db.py` |
| User-Agent | — | What a browser or script says it is: `curl/8.7.1` is a script. | `ua` in `users_db.py` |
| Username | Nom d’utilisateur | The name you log in with, after the @ on your profile; nobody else can have it. | `users.username` |
| Wazuh | — | The free program that will read our two logs and raise alerts. | `SECURITY.md` |

## 5. Events of `auth.log`

| Event | What it means | In the code |
|---|---|---|
| `account_delete_failed` | Someone tried to delete the account with a wrong password. | `post()` in `server.py` |
| `account_deleted` | The user deleted their account and everything in it. | `post()` in `server.py` |
| `admin_reset_2fa` | The admin turned off two-step login for someone, from the terminal. | `admin_reset()` in `users_db.py` |
| `admin_reset_password` | The admin gave someone a new password, from the terminal. | `admin_reset()` in `users_db.py` |
| `admin_reset_sessions` | The admin logged someone out of every device, from the terminal. | `admin_reset()` in `users_db.py` |
| `backup_failed` | The copy of the day wasn't made; `reason` says why. | `backup_every_day()` in `server.py` |
| `backup_made` | A copy of the accounts and uploads was made, by the server or by hand (`console`). | `backup()` in `users_db.py` |
| `bad_method` | A request type the site never uses, like PUT or DELETE: often a scanner. | `send_error()` in `server.py` |
| `blocked_origin` | Another website tried to send a request here: likely CSRF. | `do_POST()` in `server.py` |
| `data_exported` | The user downloaded their data; from a new address, it may be a thief. | `get()` in `server.py` |
| `login` | Someone got in; `new_ip` is true when the address isn't the one of last time. | `post()` in `server.py` |
| `login_failed` | Wrong password, or a username that doesn't exist. | `post()` in `server.py` |
| `login_throttled` | Too many password or code tries in a minute, or wrong codes in a day: likely brute force. | `post()` in `server.py` |
| `logout` | The user left, on this device only. | `post()` in `server.py` |
| `logout_everywhere` | The user ended every session: maybe they saw a stranger. | `post()` in `server.py` |
| `mfa_asked` | The password was right, and the site asked for the app's code. | `post()` in `server.py` |
| `mfa_change_failed` | Turning two-step login on or off was refused: wrong password, wrong code, or already on. | `refusal_logged()` in `server.py` |
| `mfa_disabled` | The user turned two-step login off. | `post()` in `server.py` |
| `mfa_enabled` | The user turned two-step login on. | `post()` in `server.py` |
| `mfa_failed` | Right password but wrong code at login: someone may have the password. | `post()` in `server.py` |
| `not_owner_or_missing` | A try to change something that isn't yours, or doesn't exist: many in a row is IDOR. | `denials_logged()` in `server.py` |
| `password_change_failed` | Someone tried to change the password, but the current one was wrong. | `refusal_logged()` in `server.py` |
| `password_changed` | The user has a new password; their other devices are logged out. | `post()` in `server.py` |
| `recovery_code_used` | Someone got in with a spare code: a lost phone, or stolen codes. | `post()` in `server.py` |
| `recovery_codes_failed` | New spare codes were refused: wrong password or wrong code. | `refusal_logged()` in `server.py` |
| `recovery_codes_renewed` | The user made 8 new spare codes; the old ones stop working. | `post()` in `server.py` |
| `server_error` | A bug in our server; many from one address may be fuzzing. | `answer()` in `server.py` |
| `session_ended` | The user logged out one of their other devices, in Settings. | `post()` in `server.py` |
| `session_new_ip` | A logged-in device came from a new address: a phone that moved, or a stolen cookie. | `user_of()` in `users_db.py` |
| `signup` | Someone made an account. | `post()` in `server.py` |
| `signup_throttled` | One address tried more than 10 new accounts in an hour. | `post()` in `server.py` |
| `too_many_connections` | One address wanted more than 32 connections at once: a slowloris or a flood. | `process_request()` in `server.py` |
| `unknown_path` | Someone asked for a page that doesn't exist: many in a row is a scanner. | `unknown_path()` in `server.py` |
| `upload_rejected` | A file was refused: wrong kind, too big, or the disk is nearly full. | `audited_upload()` and `too_heavy()` in `server.py` |

## 6. How we work

| English | French | What it means | In the code |
|---|---|---|---|
| Builder | — | The agent that makes the changes; it never reviews its own work. | `CLAUDE.md` |
| Copy | — | A second folder of the project, to work and test without touching the live site. | `CLAUDE.md` |
| Designer | — | The agent that redesigns one page, when the owner asks. | `.claude/agents/designer.md` |
| Done when | — | The end of each task line: a check anyone can run to know it's finished. | `.claude/agents/reviewer.md` |
| Idea | — | A new feature nobody asked for: it waits until the owner says yes. | `TASK.md` |
| Lesson | — | One line about a mistake, with the rule that stops it from coming back. | `LESSONS.md` |
| Live site | — | The one on port 8765: a file saved in its folder shows there at once. | `PORT` in `server.py` |
| Loop | — | The four steps of every change: context, act, verify, repeat. | `CLAUDE.md` |
| Owner | — | The person who runs this project and decides. | `CLAUDE.md` |
| Pass | — | One turn of the loop; after 3 that fail, stop and ask the owner. | `CLAUDE.md` |
| Reviewer | — | The agent that tests the site and lists every problem, but never fixes one. | `.claude/agents/reviewer.md` |
| Round | — | One review, then its fixes; 3 in a row at most. | `ROUNDS` in `.claude/new-tasks.py` |
| S / M / L | — | How long a task takes: minutes, an hour, or a day. | `TASK.md` |
| Task | — | One line of the list of things to fix; it's deleted when finished. | `TASK.md` |
| The SandBox | — | The group where this project started. | `README.md` |
| Trial | — | The server tests new code on the side before restarting with it. | `trial()` in `server.py` |
| Waits for the owner | — | Words on a task that failed 3 times: it no longer blocks the others. | `CLAUDE.md` |

## Two words for one thing

Only a list: the owner decides what to rename.

**One thing, several names**
- **Two-step login:** "Two-step login" on the page, `mfa` in the events, `2fa` in the admin command, `totp` in the table. Keep **two-step login** on the page, `mfa` in the code.
- **Songs, books and recordings:** "Music and books" on the page, "songs, books and recordings" in its error messages, "songs and books" in `README.md`, `shelf` and `thing` in the code. Keep **Music and books** and `shelf`.
- **Not interested:** that name on the button, `hidden` and `hide` in the code, "hid" in Reset my feed. Keep **Not interested** and `hidden`.
- **The feed:** "For you" on the button, "Feed" in Settings, `foryou` in the code; in French, "Pour vous" and "Fil". Keep **For you**.
- **Device or session:** "Devices logged in" on the page, `sessions` in the code, "No such session" in one error message. Keep **device** on the page.
- **Type of poem:** "Type" on the page, "Forme" in French, but "poème de ce genre" when none is found; `kind` in the code. Keep **Type** and **Forme**.
- **Avatar:** "Avatar" then "Change picture" on the English page, "Photo de profil" in French. Keep **Avatar** in English, **Photo de profil** in French.
- **Subjects:** "Subjects" on the page, `tags` in the code. Keep **Subjects**.
- **Artist or maker:** "Artist" on the page, `artist` and `makers` for works, `maker` for a song's singer. Keep **artist** for works.
- **Highlights:** "Highlights" on the page, `hl` in the address, "masterpieces" in the comments. Keep **highlights**.
- **Wall, grid or gallery:** "wall" in the docs, `grid` in the code, "the gallery" on the page. Keep **wall**.
- **The person in charge:** "owner" in `CLAUDE.md`, "the admin" and "whoever runs this server" on the page, `console` in the log. Keep **admin** on the site, **owner** for the project.
- **Before year 1, in French:** "Avant notre ère" in the menu, "av. J.-C." in the dates. Keep **av. J.-C.**

**One name, several things**
- **Collection:** your own group of works, but also all of the Met's art in "Search the collection". Keep it for **your own group**.
- **Poem:** only the poem on the page, but stories are saved in the `poems` table too. Keep **Poems and stories** in the messages.
- **Enregistrer / Enregistrement:** in French, saving a work and a sound file have almost the same name. Keep **Enregistrer** for saving; the sound needs another word.
- **Annuler:** in French, both "Cancel" (stop writing) and "Undo" (take it back). Keep **Annuler** for Cancel.
- **Écouter:** in French, both "Listen" (a voice reads) and "Play" (a recording starts). Keep **Écouter** for Listen.
- **Play:** starts a slideshow in a collection, and a sound on a recording. Keep it for **sounds**; "Slideshow" exists already.
- **Picture:** a photo you upload, your avatar, and a poem saved as an image. Keep it for **the photo you upload**.
- **Like:** the heart on a poem, but "Liked by" on a song names who put it on their profile. Keep it for **the heart**.
- **View:** another photo of the same work on the page, a work you opened in the `views` table. Keep it for **the photo**; "opened" for the rest.
- **`kind`:** the object's name in `art`, the type of poem in `poems`, song, book or recording in `shelf`. Keep it for **`shelf`**.

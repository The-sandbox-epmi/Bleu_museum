// The page in French. The English sentence in the code is the key: t('Save') -> "Enregistrer", and t`${3} of ${5} lines`
// looks for '{} of {} lines'. No French for it: the English shows. What people write, and the Met's own texts
// (titles, descriptions), stay as they are. A new sentence in app.js: wrap it in t, and add it here (a test checks).

const language = (() => {
  const asked = new URLSearchParams(location.search).get('lang');  // see switchLanguage()
  if (['fr', 'en'].includes(asked)) return asked;
  let chosen;  // with the button next to the name of the gallery, or in Settings
  try { chosen = JSON.parse(localStorage.getItem('language')); } catch { /* storage blocked */ }
  return chosen || (/^fr\b/i.test(navigator.language) ? 'fr' : 'en');
})();
const LOCALE = language === 'fr' ? 'fr-FR' : 'en-GB';  // dates and numbers

// plural(2, 'work') -> "2 œuvres"
const PLURALS = {
  work: ['œuvre', 'œuvres'], picture: ['image', 'images'], poem: ['poème', 'poèmes'], collection: ['collection', 'collections'],
  song: ['chanson', 'chansons'], book: ['livre', 'livres'], recording: ['enregistrement', 'enregistrements'], story: ['récit', 'récits'], word: ['mot', 'mots'],
  artist: ['artiste', 'artistes'], line: ['vers', 'vers'], like: ['j’aime', 'j’aime'],
  'recovery code': ['code de secours', 'codes de secours'],
};

const FRENCH = {
  // --- index.html ---
  'Skip to the art': 'Aller aux œuvres',
  'Easy reading': 'Lecture facile',
  'Easy reading: bigger, simpler letters, more space': 'Lecture facile : lettres plus grandes et plus simples, plus d’espace',
  'Easy reading: on': 'Lecture facile : activée',
  'Easy reading: off': 'Lecture facile : désactivée',
  'Language and reading': 'Langue et lecture',
  'Open Access works from The Met': 'Les œuvres en libre accès du Met',
  'Try cat, Van Gogh, armor, Japan…': 'Essayez chat, Van Gogh, armure, Japon…',
  'Search the collection': 'Chercher dans la collection',
  'Search (press /)': 'Chercher (touche /)',
  'Filters': 'Filtres',
  'Chosen filters': 'Filtres choisis',
  'Remove the filter {}': 'Retirer le filtre {}',
  'Department': 'Département',
  'All departments': 'Tout le musée',
  'Time period': 'Époque',
  'Any time': 'Toute époque',
  'BCE': 'Avant notre ère',
  '1900 onward': 'Depuis 1900',
  'Order': 'Ordre',
  'Best match': 'Pertinence',
  'For you': 'Pour vous',
  'Picked for you, from what you open and save': 'Choisi pour vous, d’après ce que vous ouvrez et enregistrez',
  'Shuffled': 'Au hasard',
  'Oldest first': 'Les plus anciennes',
  'Newest first': 'Les plus récentes',
  'Works with a poem': 'Œuvres avec un poème',
  'All poems': 'Tous les poèmes',
  'Highlights only': 'Chefs-d’œuvre',
  'Shuffle': 'Mélanger',
  'Shuffle the works': 'Mélanger les œuvres',
  'Slideshow': 'Diaporama',
  'Start a slideshow': 'Lancer un diaporama',
  'Log in': 'Se connecter',
  'People': 'Personnes',
  'Lights off': 'Éteindre',
  'Lights off: a dark room around the art (L)': 'Éteindre : une salle sombre autour de l’œuvre (L)',
  'Zoom out': 'Dézoomer',
  'Zoom out (−)': 'Dézoomer (−)',
  'Back to 100% (0)': 'Revenir à 100 % (0)',
  'Zoom in': 'Zoomer',
  'Zoom in (+). Zoomed in, the arrow keys move around': 'Zoomer (+). Ensuite, les flèches du clavier déplacent l’image',
  'Previous work': 'Œuvre précédente',
  'Previous (←)': 'Précédente (←)',
  'Next work': 'Œuvre suivante',
  'Next (→)': 'Suivante (→)',
  'Slideshow (F: full screen)': 'Diaporama (F : plein écran)',
  'Close': 'Fermer',
  'Close (Esc)': 'Fermer (Échap)',
  'Collection': 'Collection',
  'Save (S)': 'Enregistrer (S)',
  'Save': 'Enregistrer',
  'Name of the collection': 'Nom de la collection',
  'Name of the new collection': 'Nom de la nouvelle collection',
  'Create': 'Créer',
  'Log in to save it': 'Se connecter pour enregistrer',
  'Text in English': 'Texte en anglais',
  'Works with a poem, newest poem first': 'Les œuvres avec un poème, le plus récent d’abord',
  'Not interested': 'Ça ne m’intéresse pas',
  'Listen': 'Écouter',
  'This device has no voice of its own for this language': 'Cet appareil n’a pas de voix à lui pour cette langue',
  'Write a poem': 'Écrire un poème',
  'Add…': 'Ajouter…',
  'Add a poem, a story, a song, a book or a recording': 'Ajouter un poème, un récit, une chanson, un livre ou un enregistrement',
  'More about it': 'Plus de détails',
  'Poems about it': 'Poèmes sur cette œuvre',
  'Full-size image (public domain)': 'Image en taille réelle (domaine public)',
  'See it on metmuseum.org': 'La voir sur metmuseum.org',
  'Account': 'Compte',

  // --- the Met's departments ---
  'Ancient West Asian Art': 'Asie occidentale ancienne',
  'Arms and Armor': 'Armes et armures',
  'Arts of Africa, Oceania, and the Americas': 'Afrique, Océanie et Amériques',
  'Asian Art': 'Art asiatique',
  'Costume Institute': 'Costume Institute (mode)',
  'Drawings and Prints': 'Dessins et estampes',
  'Egyptian Art': 'Art égyptien',
  'European Paintings': 'Peintures européennes',
  'European Sculpture and Decorative Arts': 'Sculpture et arts décoratifs européens',
  'Greek and Roman Art': 'Art grec et romain',
  'Islamic Art': 'Art islamique',
  'Medieval Art': 'Art médiéval',
  'Modern and Contemporary Art': 'Art moderne et contemporain',
  'Musical Instruments': 'Instruments de musique',
  'Photographs': 'Photographies',
  'Robert Lehman Collection': 'Collection Robert Lehman',
  'The American Wing': 'L’aile américaine',
  'The Cloisters': 'The Cloisters (Moyen Âge)',
  'The Libraries': 'Les bibliothèques',

  // --- the gallery ---
  'Could not reach the local server. Is server.py still running?': 'Le serveur local ne répond pas. server.py tourne-t-il encore ?',
  'The pictures come from the Met, and its site is slow or not answering.': 'Les images viennent du Met, et son site est lent ou ne répond pas.',
  'Image did not load': 'L’image ne s’est pas chargée',
  'The gallery did not load': 'La galerie ne s’est pas chargée',
  'It carries on by itself when the server is back.': 'Elle reprendra toute seule au retour du serveur.',
  'Loading…': 'Chargement…',
  ' · highlights first': ' · chefs-d’œuvre d’abord',
  'For you · because you like {}': 'Pour vous · parce que vous aimez {}',
  'Because you like {}': 'Parce que vous aimez {}',
  'It inspired a poem': 'Elle a inspiré un poème',
  'Something different': 'Pour changer',
  'A picture in “{}”': 'Une image de « {} »',
  'A collection': 'Une collection',
  'For you learns from what you open and save. For now, a shuffle.': '« Pour vous » apprend de ce que vous ouvrez et enregistrez. Pour l’instant, c’est au hasard.',
  'Log in, and For you learns what you like. For now, a shuffle.': 'Connectez-vous, et « Pour vous » apprendra vos goûts. Pour l’instant, c’est au hasard.',
  'No poem like this yet': 'Pas encore de poème de ce genre',
  'Yours can be the first: open a work, then “Add…”.': 'Le vôtre peut être le premier : ouvrez une œuvre, puis « Ajouter… ».',
  'See all the art': 'Voir toutes les œuvres',
  'That’s every highlight.': 'Vous avez vu tous les chefs-d’œuvre.',
  'That’s everything.': 'C’est tout.',
  'No art found': 'Aucune œuvre trouvée',
  'Not among the highlights.': 'Rien parmi les chefs-d’œuvre.',
  'Not with these filters.': 'Rien avec ces filtres.',
  '{}: the Met has {} works it doesn’t share freely, so they aren’t here.': '{} : le Met a {} œuvres qu’il ne partage pas librement, elles ne sont donc pas ici.',
  'The Met’s free collection doesn’t have it. Try another word: a thing, an artist, a place.': 'La collection libre du Met ne l’a pas. Essayez un autre mot : un objet, un artiste, un lieu.',
  'Did you mean “{}”?': 'Vouliez-vous dire « {} » ?',
  'Did you mean:': 'Vouliez-vous dire :',
  'Or press Add again to keep “{}”.': 'Ou appuyez encore sur Ajouter pour garder « {} ».',
  'See {} outside the highlights': 'Voir {} hors des chefs-d’œuvre',
  'See {} without the filters': 'Voir {} sans les filtres',
  'Search the whole collection': 'Chercher dans toute la collection',
  'Clear the search': 'Effacer la recherche',

  // --- the viewer ---
  'Loading the picture…': 'Chargement de l’image…',
  'This picture did not load. Trying again…': 'L’image ne s’est pas chargée. Nouvel essai…',
  'Loading full detail…': 'Chargement des détails…',
  'Loading this view…': 'Chargement de cette vue…',
  'This view did not load. Click it to try again.': 'Cette vue ne s’est pas chargée. Cliquez dessus pour réessayer.',
  'View {} of {}': 'Vue {} sur {}',
  'Medium': 'Technique',
  'Culture': 'Culture',
  'Size': 'Dimensions',
  'On view in gallery': 'Exposée en salle',
  'Subjects': 'Sujets',
  'Credit': 'Mention',
  'See more: ': 'Voir aussi : ',
  'Stop': 'Arrêter',
  'Reading aloud': 'Lecture à voix haute',
  'Pause': 'Pause',
  'Go on': 'Continuer',
  'Speed': 'Vitesse',
  'Voice': 'Voix',
  'Automatic voice': 'Voix automatique',
  '{} (online)': '{} (en ligne)',
  'Copy the address bar': 'Copiez la barre d’adresse',
  'Share': 'Partager',
  'Link copied ✓': 'Lien copié ✓',
  'You won\'t see “{}” again': 'Vous ne verrez plus « {} »',
  'It can come back in your feed': 'Elle peut revenir dans votre fil',
  'Undo': 'Annuler',
  'Saved ✓': 'Enregistrée ✓',
  'Click to remove it from this collection (S)': 'Cliquez pour la retirer de cette collection (S)',
  'In: {}': 'Dans : {}',
  '+ New collection…': '+ Nouvelle collection…',
  'Favorites': 'Favoris',

  // --- pages, and the login ---
  'Try again': 'Réessayer',
  'This page did not load': 'Cette page ne s’est pas chargée',
  'Not loaded': 'Non chargée',
  'Back to the gallery': 'Retour à la galerie',
  'Not found': 'Introuvable',
  'You were logged out': 'Votre session est terminée',
  'Show': 'Afficher',
  'Hide': 'Masquer',
  'Show password': 'Afficher le mot de passe',
  'Caps Lock is on': 'Verr. Maj est activé',
  'Username': 'Nom d’utilisateur',
  'Password': 'Mot de passe',
  'address not recorded': 'adresse inconnue',
  'Last login: {} · {} · {}': 'Dernière connexion : {} · {} · {}',
  'Recovery code used, {} left. {}': 'Code de secours utilisé, il en reste {}. {}',
  'Settings': 'Réglages',
  '3 to 20 letters, numbers or _': '3 à 20 lettres, chiffres ou _',
  '8 characters or more': '8 caractères ou plus',
  'Create an account': 'Créer un compte',
  'Sign up': 'S’inscrire',
  'Have an account? Log in': 'Déjà un compte ? Se connecter',
  'New here? Create an account': 'Première visite ? Créer un compte',
  'Forgot your password? Ask whoever runs this server: they can set a new one.': 'Mot de passe oublié ? La personne qui gère ce serveur peut vous en donner un nouveau.',
  'Error ': 'Erreur ',

  // --- a profile ---
  'Nobody here': 'Personne ici',
  'There is no “{}” in this museum.': 'Il n’y a pas de « {} » dans ce musée.',
  '@{} · joined {}': '@{} · ici depuis {}',
  'Your collections': 'Vos collections',
  'Collections': 'Collections',
  'Edit profile': 'Modifier le profil',
  'Recently opened': 'Vues récemment',
  'Your taste': 'Vos goûts',
  'Read the whole bio': 'Lire toute la bio',
  'No poems yet. Write your first one: a haiku is only 3 lines.': 'Pas encore de poème. Écrivez le premier : un haïku ne fait que 3 lignes.',
  'Open ': 'Ouvrir ',
  'Open': 'Ouvrir',
  'The For you feed thinks you like': 'Votre fil « Pour vous » pense que vous aimez',
  'Private': 'Privé',
  'No collections yet. Make one, then press Save on any work you like.': 'Pas encore de collection. Créez-en une, puis « Enregistrer » sur une œuvre qui vous plaît.',
  'No public collections yet.': 'Pas encore de collection publique.',
  'Edit': 'Modifier',
  'Arrange': 'Organiser',
  'Done': 'Terminé',
  'No favorite artists yet. Add one here, or press the star next to a name when you look at a work.': 'Pas encore d’artiste préféré. Ajoutez-en un ici, ou touchez l’étoile à côté d’un nom quand vous regardez une œuvre.',
  'Move earlier': 'Avancer',
  'Move later': 'Reculer',
  '{}: {}': '{} : {}',
  'Remove {} from your favorite artists': 'Retirer {} de vos artistes préférés',
  'Removed “{}”': '« {} » : retiré',
  'Artist': 'Artiste',
  'Add': 'Ajouter',
  'Edit your favorite artists': 'Modifier vos artistes préférés',
  'Favorite artists': 'Artistes préférés',
  '+ Add an artist…': '+ Ajouter un artiste…',
  'Not in the museum': 'Pas dans le musée',
  'Favorite artist': 'Artiste préféré',
  '{}: favorite artist': '{} : artiste préféré',
  '“{}” is on your profile': '« {} » est sur votre profil',

  // --- songs and books ---
  'Music and books': 'Musique et livres',
  'Song': 'Chanson',
  'Book': 'Livre',
  ' by {}': ' · {}',
  'Singer or composer (optional)': 'Chanteur, chanteuse ou compositeur (facultatif)',
  'Author (optional)': 'Auteur ou autrice (facultatif)',
  '+ Add a song…': '+ Ajouter une chanson…',
  '+ Add a book…': '+ Ajouter un livre…',
  'Add a song': 'Ajouter une chanson',
  'Add a book': 'Ajouter un livre',
  'Listen on ': 'Écouter sur ',
  'See it on ': 'Voir sur ',
  'Liked by {}': 'Aimé par {}',
  'Shared by {}': 'Partagé par {}',
  'Recording': 'Enregistrement',
  'Who plays or sings (optional)': 'Qui joue ou chante (facultatif)',
  '+ Add a recording…': '+ Ajouter un enregistrement…',
  'Add a recording': 'Ajouter un enregistrement',
  'Your recording': 'Votre enregistrement',
  'MP3 or M4A, 20 MB at most. A voice memo on an iPhone: Share, then Save to Files.': 'MP3 ou M4A, 20 Mo au plus. Un dictaphone sur iPhone : Partager, puis Enregistrer dans Fichiers.',
  'Note, the art it goes with': 'Note, l’œuvre qui va avec',
  'About it (optional)': 'À propos (facultatif)',
  'This browser can’t play it': 'Ce navigateur ne peut pas le lire',
  'Goes with {}': 'Va avec {}',
  'Link (optional)': 'Lien (facultatif)',
  'Why you like it (optional)': 'Pourquoi vous aimez (facultatif)',
  'An artist it goes with (optional)': 'Un artiste qui va avec (facultatif)',
  'A work it goes with (optional)': 'Une œuvre qui va avec (facultatif)',
  'Link, note, the art it goes with': 'Lien, note, l’œuvre qui va avec',
  'Public: on your profile, in the feed, and next to the art it goes with': 'Public : sur votre profil, dans le fil, et à côté de l’œuvre qui va avec',
  'Nothing here yet. A song that goes with a painting, a book you love…': 'Rien pour l’instant. Une chanson qui va avec un tableau, un livre que vous aimez…',
  'Show {} more': 'Afficher {} de plus',
  'Added to your profile': 'Ajouté à votre profil',
  'So there is nothing to add to it.': 'Donc rien à lui ajouter.',
  'To add a song or a book to “{}”': 'Pour ajouter une chanson ou un livre à « {} »',

  // --- poems ---
  'Free verse': 'Vers libres',
  'No rules: any length, any rhythm.': 'Aucune règle : la longueur et le rythme que vous voulez.',
  'Haiku': 'Haïku',
  'One moment, often in nature, in 5, 7 and 5 syllables.': 'Un instant, souvent dans la nature, en 5, 7 et 5 syllabes.',
  'Tanka': 'Tanka',
  'A haiku, then two lines of 7 syllables for what you feel.': 'Un haïku, puis deux vers de 7 syllabes pour ce que vous ressentez.',
  'Quatrain': 'Quatrain',
  'Four lines that rhyme: ABAB, AABB or ABBA.': 'Quatre vers qui riment : ABAB, AABB ou ABBA.',
  'Cinquain': 'Cinquain',
  'It grows, then stops short: 2, 4, 6, 8 and 2 syllables.': 'Il grandit, puis s’arrête net : 2, 4, 6, 8 et 2 syllabes.',
  'Limerick': 'Limerick',
  'A joke that rhymes AABBA. Lines 3 and 4 are shorter.': 'Une blague qui rime en AABBA. Les vers 3 et 4 sont plus courts.',
  'Sonnet': 'Sonnet',
  'Fourteen lines, with a turn near the end.': 'Quatorze vers, avec un tournant vers la fin.',
  'Acrostic': 'Acrostiche',
  'The first letters of the lines spell a word.': 'Les premières lettres des vers forment un mot.',
  'It spells ': 'On lit ',
  '{} of {} lines': '{} vers sur {}',
  '{} · about {} syllables': '{} · environ {} syllabes',
  '(spoken / in verse)': '(à l’oral / en vers)',
  'Type': 'Forme',
  '{} by {}': '{} par {}',
  ' by ': ' par ',
  ' · {} more': ' · et {} de plus',
  'Title': 'Titre',
  'Poem': 'Poème',
  'Public: anyone can see it on your profile, and next to the work it’s about': 'Public : tout le monde peut le voir sur votre profil, et à côté de l’œuvre dont il parle',
  'Your draft is back, as you left it.': 'Votre brouillon est de retour, comme vous l’aviez laissé.',
  'Remove': 'Retirer',
  'Remove the link to {}': 'Retirer le lien vers {}',
  'Cancel': 'Annuler',
  'Discard what you typed?': 'Abandonner ce que vous avez écrit ?',
  'A work it’s about (optional)': 'L’œuvre dont il parle (facultatif)',
  'Search: wave, Van Gogh, cat…': 'Chercher : vague, Van Gogh…',
  'Choose {}, {}': 'Choisir {}, {}',
  'Nothing found': 'Rien trouvé',
  'The search did not answer. Try again.': 'La recherche n’a pas répondu. Réessayez.',
  'See the work: ': 'Voir l’œuvre : ',
  'Like {}: {}': 'J’aime {} : {}',
  'Like': 'J’aime',
  'To like the poem “{}”': 'Pour aimer le poème « {} »',
  'Poems you like': 'Poèmes que vous aimez',
  'No poem with “{}”': 'Aucun poème avec « {} »',
  'Neither in the poems, nor in the works they are about.': 'Ni dans les poèmes, ni dans les œuvres dont ils parlent.',
  'Finish “{}”': 'Finir « {} »',
  'Untitled': 'Sans titre',
  'Another account logged in from another tab: reload this page': 'Un autre compte s’est connecté dans un autre onglet : rechargez cette page',
  'Reload': 'Recharger',
  'Changes not saved': 'Changements non enregistrés',
  'Draft, only on this device': 'Brouillon, sur cet appareil seulement',
  'Pin': 'Épingler',
  'Unpin': 'Détacher',
  'Pin ': 'Épingler ',
  'Unpin ': 'Détacher ',
  ' · Pinned': ' · Épinglé',
  'First on your profile now': 'En premier sur votre profil',
  'Not pinned any more': 'Plus épinglé',
  'Show {} more artists': 'Afficher {} autres artistes',
  'Show {} more collections': 'Afficher {} autres collections',
  'Delete': 'Supprimer',
  'Delete ': 'Supprimer ',
  'Delete “{}”? This cannot be undone.': 'Supprimer « {} » ? C’est définitif.',
  'Deleted “{}”': '« {} » : supprimé',
  ' · Private': ' · Privé',
  'Edit ': 'Modifier ',
  'Save changes': 'Enregistrer',
  'Saved': 'Enregistré',
  'Your poems and stories': 'Vos poèmes et récits',
  'Read it all': 'Tout lire',
  'Read it all: {}': 'Tout lire : {}',
  'Poems and stories': 'Poèmes et récits',
  'Poems and stories · {}': 'Poèmes et récits · {}',
  'Story': 'Récit',
  'Stories': 'Récits',
  'A story, a memory, an essay: up to about ten pages.': 'Une histoire, un souvenir, un essai : jusqu’à dix pages environ.',
  '+ New story…': '+ Nouveau récit…',
  'New story': 'Nouveau récit',
  'Write a story': 'Écrire un récit',
  'To write a story about “{}”': 'Pour écrire un récit sur « {} »',
  'Poems': 'Poèmes',
  '+ New poem…': '+ Nouveau poème…',
  'Add poem': 'Ajouter le poème',
  'About “{}”': 'Sur « {} »',
  'This poem is too long for one picture': 'Ce poème est trop long pour une seule image',
  'Picture': 'Image',
  'Save it as a picture': 'L’enregistrer en image',
  'Picture: save the poem as one': 'Image : enregistrer le poème en image',
  'More poems': 'Autres poèmes',
  'Previous': 'Précédent',
  'Next': 'Suivant',
  'This poem isn’t here': 'Ce poème n’est pas ici',
  'It was deleted, or it’s private.': 'Il a été supprimé, ou il est privé.',
  'Your profile': 'Votre profil',
  ' · Private, only you can see it': ' · Privé, visible par vous uniquement',
  'That work isn’t here': 'Cette œuvre n’est pas ici',
  'So there is nothing to write about.': 'Il n’y a donc rien sur quoi écrire.',
  'New poem': 'Nouveau poème',
  'To write a poem about “{}”': 'Pour écrire un poème sur « {} »',

  // --- Settings ---
  'Two-step login': 'Connexion en deux étapes',
  'Devices logged in': 'Appareils connectés',
  'Recent activity': 'Activité récente',
  'Feed': 'Fil « Pour vous »',
  'Your data': 'Vos données',
  'Public: anyone can see it on your profile': 'Public : tout le monde peut la voir sur votre profil',
  'Name': 'Nom',
  'Description (optional)': 'Description (facultative)',
  'New collection': 'Nouvelle collection',
  'Display name': 'Nom affiché',
  'Bio': 'Bio',
  'Avatar': 'Photo de profil',
  'avatar preview': 'aperçu de la photo',
  'Change picture': 'Changer la photo',
  'Choose a picture': 'Choisir une photo',
  'Save profile': 'Enregistrer le profil',
  'Remove picture': 'Retirer la photo',
  'Picture removed': 'Photo retirée',
  'Current password': 'Mot de passe actuel',
  'New password (8+ characters)': 'Nouveau mot de passe (8 caractères ou plus)',
  'Change password': 'Changer le mot de passe',
  'Password changed. Other devices are logged out.': 'Mot de passe changé. Les autres appareils sont déconnectés.',
  'Type your password to confirm': 'Tapez votre mot de passe pour confirmer',
  'Delete account': 'Supprimer le compte',
  'Delete my account forever': 'Supprimer mon compte pour toujours',
  'Delete your account, all your collections, pictures and poems? This cannot be undone.': 'Supprimer votre compte, vos collections, vos images et vos poèmes ? C’est définitif.',
  'Your account and everything in it are deleted': 'Votre compte et tout ce qu’il contenait sont supprimés',
  'Works you said “Not interested” to': 'Œuvres qui ne vous intéressent pas',
  'Could not load them. Close and open again to retry.': 'Impossible de les charger. Fermez puis rouvrez pour réessayer.',
  'None. The feed shows you everything it finds.': 'Aucune. Le fil vous montre tout ce qu’il trouve.',
  'Bring back': 'Remettre',
  'Bring back ': 'Remettre ',
  '“{}” can come back in your feed': '« {} » peut revenir dans votre fil',
  'Reset my feed: forget what I opened and hid': 'Réinitialiser mon fil : oublier ce que j’ai ouvert et masqué',
  'Forget every work you opened and every "Not interested"? Your collections stay.': 'Oublier toutes les œuvres ouvertes et toutes celles qui ne vous intéressent pas ? Vos collections restent.',
  'Feed reset ✓': 'Fil réinitialisé ✓',
  'Download my data (JSON)': 'Télécharger mes données (JSON)',
  '6-digit code from your authenticator app': 'Code à 6 chiffres de votre application d’authentification',
  'Lost your phone? Use a recovery code': 'Téléphone perdu ? Utilisez un code de secours',
  'Recovery code': 'Code de secours',
  'Turn off two-step login': 'Désactiver la connexion en deux étapes',
  'Two-step login is off': 'La connexion en deux étapes est désactivée',
  'Get new recovery codes instead': 'Obtenir plutôt de nouveaux codes de secours',
  'New recovery codes: the old ones no longer work': 'Nouveaux codes de secours : les anciens ne marchent plus',
  '{} left. Type your password and the app\'s code below for new ones.': 'Il vous reste {}. Pour en avoir de nouveaux, tapez votre mot de passe et le code de l’application ci-dessous.',
  'On: logging in asks for a code from your authenticator app.': 'Activée : la connexion demande un code de votre application d’authentification.',
  'Turn on two-step login': 'Activer la connexion en deux étapes',
  'On this phone? Add it to your app': 'Sur ce téléphone ? Ajoutez-la à votre application',
  'Turn on': 'Activer',
  'Two-step login is on': 'La connexion en deux étapes est activée',
  'In your authenticator app (Aegis, Google Authenticator, 1Password…), add an account with this key, then type the code it shows:': 'Dans votre application d’authentification (Aegis, Google Authenticator, 1Password…), ajoutez un compte avec cette clé, puis tapez le code affiché :',
  'Off: your password alone logs you in.': 'Désactivée : votre mot de passe suffit pour se connecter.',
  'Copy the codes': 'Copier les codes',
  'Copied ✓': 'Copiés ✓',
  'Select them and copy': 'Sélectionnez-les et copiez',
  'Recovery codes: if you lose your phone, each one works once instead of the app’s code. Save them somewhere safe now (a password manager): they won’t be shown again.': 'Codes de secours : si vous perdez votre téléphone, chacun remplace une fois le code de l’application. Gardez-les maintenant en lieu sûr (un gestionnaire de mots de passe) : ils ne seront plus affichés.',
  '{} · {} · active {}': '{} · {} · actif le {}',
  'This device': 'Cet appareil',
  'Log out': 'Se déconnecter',
  'Log out {}, {}': 'Déconnecter {}, {}',
  'That device is logged out': 'Cet appareil est déconnecté',
  'Could not load your devices.': 'Impossible de charger vos appareils.',
  'Account created': 'Compte créé',
  'Logged in': 'Connexion',
  'Wrong password': 'Mot de passe incorrect',
  'Wrong app code': 'Code de l’application incorrect',
  'Too many wrong tries: paused a minute': 'Trop d’essais ratés : pause d’une minute',
  'Logged in with a recovery code': 'Connexion avec un code de secours',
  'Password changed': 'Mot de passe changé',
  'Wrong current password': 'Mot de passe actuel incorrect',
  'Two-step login turned on': 'Connexion en deux étapes activée',
  'Two-step login turned off': 'Connexion en deux étapes désactivée',
  'Two-step login not changed (refused)': 'Connexion en deux étapes inchangée (refusé)',
  'Wrong password (delete account)': 'Mot de passe incorrect (supprimer le compte)',
  'A device was logged out': 'Un appareil a été déconnecté',
  'Logged out everywhere': 'Sessions fermées partout',
  'Data downloaded': 'Données téléchargées',
  'Two-step login reset by the admin': 'Connexion en deux étapes réinitialisée par l’administrateur',
  'Password reset by the admin': 'Mot de passe réinitialisé par l’administrateur',
  'Logged out everywhere by the admin': 'Sessions fermées partout par l’administrateur',
  'New recovery codes': 'Nouveaux codes de secours',
  'Wrong password or code (new recovery codes)': 'Mot de passe ou code incorrect (nouveaux codes de secours)',
  'Device moved to a new address': 'Appareil passé à une nouvelle adresse',
  'Nothing yet.': 'Rien pour l’instant.',
  'no address': 'sans adresse',
  ' (new)': ' (nouvelle)',
  'Wrong passwords you didn’t type? Someone is guessing: use a long password, and turn on two-step login.': 'Des mots de passe faux que vous n’avez pas tapés ? Quelqu’un essaie de deviner : prenez un mot de passe long, et activez la connexion en deux étapes.',
  'Could not load your activity.': 'Impossible de charger votre activité.',
  'Unknown browser': 'Navigateur inconnu',
  '{} on {}': '{} sur {}',
  'Logged out': 'Session fermée',
  'Log out everywhere': 'Se déconnecter partout',
  'Log out on every device, this one too?': 'Se déconnecter de tous les appareils, celui-ci aussi ?',

  // --- a collection ---
  'This collection isn’t here': 'Cette collection n’est pas ici',
  'Uploaded by {}': 'Ajoutée par {}',
  'by {}': 'par {}',
  '{}, in {}': '{}, dans {}',
  'Private: only you can see it': 'Privée : visible par vous uniquement',
  'Play': 'Lancer le diaporama',
  'Empty for now. Open any work and press Save, or add your own pictures below.': 'Vide pour l’instant. Ouvrez une œuvre et enregistrez-la, ou ajoutez vos images ci-dessous.',
  'Nothing here yet.': 'Rien ici pour l’instant.',
  'Use the arrows on a work to change the order.': 'Les flèches sur une œuvre changent l’ordre.',
  'Drag works to change their order.': 'Faites glisser les œuvres pour changer leur ordre.',
  ' The first one is the cover.': ' La première sert de couverture.',
  'New order saved': 'Nouvel ordre enregistré',
  'Uploaded picture {}': 'Image ajoutée {}',
  'Remove ': 'Retirer ',
  'Delete this picture? This cannot be undone.': 'Supprimer cette image ? C’est définitif.',
  'Add a caption': 'Ajouter une légende',
  'Caption of uploaded picture {}': 'Légende de l’image ajoutée {}',
  'Caption saved': 'Légende enregistrée',
  'Add your pictures': 'Ajouter vos images',
  'Drop your pictures anywhere on this page, or click to choose': 'Déposez vos images n’importe où sur cette page, ou cliquez pour choisir',
  'Photos and pictures. Big ones are made smaller, and their hidden data (like the GPS place) removed.': 'Photos et images. Les grandes sont réduites, et leurs données cachées (comme la position GPS) retirées.',
  'Uploading {} of {}…': 'Envoi {} sur {}…',
  '1 picture added': '1 image ajoutée',
  '{} pictures added': '{} images ajoutées',
  'Edit collection': 'Modifier la collection',
  'Description': 'Description',
  'Delete this collection': 'Supprimer cette collection',
  'Delete “{}” and everything in it? This cannot be undone.': 'Supprimer « {} » et tout son contenu ? C’est définitif.',
  'Your draft is kept': 'Votre brouillon est gardé',
  'Your changes weren’t saved': 'Vos changements n’ont pas été enregistrés',
  'Go back': 'Y revenir',

  // --- what the server says: see fromServer() ---
  '{} to {} characters': '{} à {} caractères',
  'use characters people can see': 'utilisez des caractères visibles',
  'Caption': 'Légende',
  'That password is too easy to guess: pick another': 'Ce mot de passe est trop facile à deviner : choisissez-en un autre',
  'Too close to your username: pick something else': 'Trop proche de votre nom d’utilisateur : choisissez autre chose',
  'That username is taken': 'Ce nom d’utilisateur est déjà pris',
  'Wrong username or password': 'Nom d’utilisateur ou mot de passe incorrect',
  'Enter the 6-digit code from your authenticator app': 'Tapez le code à 6 chiffres de votre application d’authentification',
  'Wrong recovery code, or already used: each one works once': 'Code de secours incorrect, ou déjà utilisé : chacun marche une seule fois',
  'Wrong code: use the newest one in your app': 'Code incorrect : prenez le plus récent dans votre application',
  'Wrong code: check the key in your app and use the newest code': 'Code incorrect : vérifiez la clé dans votre application et prenez le code le plus récent',
  'Password is wrong': 'Mot de passe incorrect',
  'Current password is wrong': 'Mot de passe actuel incorrect',
  'Two-step login is already on: turn it off first': 'La connexion en deux étapes est déjà activée : désactivez-la d’abord',
  'Start again: no key is being set up': 'Recommencez : aucune clé n’est en cours de création',
  'No such session': 'Cette session n’existe pas',
  'No such user': 'Cette personne n’existe pas',
  'You have {} favorite artists, the most there can be: remove one first': 'Vous avez {} artistes préférés, c’est le maximum : retirez-en un d’abord',
  'Already in your favorite artists': 'Déjà dans vos artistes préférés',
  'Your favorite artists changed: reload the page and try again': 'Vos artistes préférés ont changé : rechargez la page et réessayez',
  'Link': 'Lien',
  'By': 'De',
  'Note': 'Note',
  'a web address, like https://example.com': 'une adresse web, comme https://example.com',
  'A song or a book': 'Une chanson ou un livre',
  'It isn\'t on your profile any more': 'Ce n’est plus sur votre profil',
  'You have {} songs and books, the most there can be: delete one first': 'Vous avez {} chansons et livres, c’est le maximum : supprimez-en d’abord',
  'No such type of poem': 'Cette forme de poème n’existe pas',
  'No such poem': 'Ce poème n’existe pas',
  'You have {} poems, the most there can be: delete one first': 'Vous avez {} poèmes, c’est le maximum : supprimez-en un d’abord',
  'You can\'t like your own poem': 'Vous ne pouvez pas aimer votre propre poème',
  'Recordings must be under 20 MB': 'Les enregistrements doivent faire moins de 20 Mo',
  'Only MP3 or M4A recordings': 'Seulement des enregistrements MP3 ou M4A',
  'You have {} recordings, the most there can be: delete one first': 'Vous avez {} enregistrements, c’est le maximum : supprimez-en un d’abord',
  'Pictures must be under 5 MB': 'Les images doivent faire moins de 5 Mo',
  'Only JPEG or PNG pictures': 'Seulement des images JPEG ou PNG',
  'That picture can\'t be read: save it again as JPEG or PNG': 'Cette image est illisible : enregistrez-la à nouveau en JPEG ou PNG',
  'That picture is too big: at most {} million pixels': 'Cette image est trop grande : {} millions de pixels au maximum',
  'The server has no room for more pictures': 'Le serveur n’a plus de place pour d’autres images',
  'Collection not found': 'Collection introuvable',
  'You have {} collections, the most there can be: delete one first': 'Vous avez {} collections, c’est le maximum : supprimez-en une d’abord',
  'You already have a collection with that name': 'Vous avez déjà une collection avec ce nom',
  'You have {} saved works, the most there can be: remove some first': 'Vous avez {} œuvres enregistrées, c’est le maximum : retirez-en d’abord',
  'The collection changed: reload it and try again': 'La collection a changé : rechargez-la et réessayez',
  'You have {} pictures, the most there can be: delete some first': 'Vous avez {} images, c’est le maximum : supprimez-en d’abord',
  'Picture not found': 'Image introuvable',
  'No such artwork': 'Cette œuvre n’existe pas',
  'not found': 'introuvable',
  'Log in first': 'Connectez-vous d’abord',
  'Request too big': 'Demande trop grande',
  'Only part of it arrived': 'Une partie seulement est arrivée',
  'Too many new accounts from here: try again in an hour': 'Trop de nouveaux comptes depuis ici : réessayez dans une heure',
  'Too many tries: wait a minute': 'Trop d’essais : attendez une minute',
  'Something went wrong on the server': 'Un problème est survenu sur le serveur',
};

// French puts a space that never breaks before : ; ! ? » and after «
const spaced = text => text.replace(/ (?=[:;!?»])/g, '\u00a0').replace(/« /g, '«\u00a0');

function t(text, ...values) {
  const english = Array.isArray(text) ? text.join('{}') : text;
  let i = 0;
  return (language === 'fr' && FRENCH[english] ? spaced(FRENCH[english]) : english).replace(/\{\}/g, () => values[i++]);
}

// The server answers in English: "You have 50 favorite artists, …", "Title: 1 to 100 characters", "Because you like Degas"
function fromServer(text) {
  if (language !== 'fr' || FRENCH[text]) return t(text);
  const liked = text.match(/^Because you like (.+)$/);
  if (liked) return t`Because you like ${liked[1]}`;
  const numbers = text.match(/\d[\d,]*/g) || [];
  const sentence = text.replace(/\d[\d,]*/g, '{}');
  if (FRENCH[sentence]) return t(sentence, ...numbers.map(n => Number(n.replaceAll(',', '')).toLocaleString(LOCALE)));
  const [, box, rule] = text.match(/^([^:]+): (.+)$/) || [];
  return box && FRENCH[box] ? spaced(`${FRENCH[box]} : ${fromServer(rule)}`) : text;
}

const MONTHS = { january: 'janvier', february: 'février', march: 'mars', april: 'avril', may: 'mai', june: 'juin', july: 'juillet',
  august: 'août', september: 'septembre', october: 'octobre', november: 'novembre', december: 'décembre' };
const DATE_WORDS = new Set(`début fin milieu des du au les le la moitié quart tiers dernier années siècle siècles millénaire millénaires
  av apr J C vers daté après avant sans doute peut être ou et plus tard tôt à e er re AH`.split(/\s+/).concat(Object.values(MONTHS)));

// The Met's dates: "ca. 332–30 BCE" -> "vers 332–30 av. J.-C.", "late 18th century" -> "fin du 18e siècle".
// A word it doesn't know: the whole date stays in English, never half and half
function dateText(date, to = language) {
  if (to !== 'fr' || !date) return date || '';
  const months = Object.keys(MONTHS).join('|');
  const part = { early: 'début', late: 'fin', mid: 'milieu' };
  const rank = { first: '1er', second: '2e', third: '3e', fourth: '4e', last: 'dernier' };
  const french = date
    .replace(/^[A-Z](?=[a-z])/, letter => letter.toLowerCase())
    .replace(new RegExp(`\\b(${months})(?: (\\d{1,2}))?,? (?=\\d{4}\\b)`, 'gi'), (_, month, day) =>
      (day ? (day === '1' ? '1er' : day) + ' ' : '') + MONTHS[month.toLowerCase()] + ' ')  // April 5, 1860
    .replace(/\b(?:CE|A\.D\.?) (\d+(?:th|st|nd|rd)? (?:century|millennium)|\d+(?:[-–‒]\d+)?)\b/g, '$1 CE')  // CE 400
    .replace(/\b(\d+) (?=century)/g, '$1th ')
    // "late 1400s": the end of the 15th century, not of ten years
    .replace(/\b(early|late|mid|middle|half of the|quarter of the)([- ]+)(\d\d)00['’]?s\b/g, (_, when, gap, n) => `${when}${gap}${Number(n) + 1}th century`)
    .replace(/\b(\d+0)['’]?s( ?[-–⁠]+ ?| or | to )(\d+0)['’]?s\b/g, (_, from, dash, to) => `années ${from}${dash}${to}`)  // 1860s–70s
    .replace(/\b(\d+0)['’]?s\b/g, 'années $1')
    .replace(/\b(\d+)(st|nd|rd|th)\b/g, (_, n) => n + (n === '1' ? 'er' : 'e'))
    .replace(/\b(first|second|third|fourth|last) quarter (of )?(the )?/g, (_, which) => rank[which] + ' quart du ')
    .replace(/\b(first|1er|second|2e|last) half (of )?(the )?/g, (_, which) => ({ first: '1re', '1er': '1re', second: '2e', '2e': '2e', last: '2e' })[which] + ' moitié du ')
    .replace(/\b(first|second|last) third (of )(the )?/g, (_, which) => rank[which] + ' tiers du ')
    .replace(/\b(early|late|mid|middle)( to |[-–\/])(early|late|mid)[- ](the )?(?=\d|années)/g, (_, a, between, b) => (part[a] || 'milieu') + (between === ' to ' ? ' à ' : between) + part[b] + ' du ')
    .replace(/\bmilieu à fin du/g, 'du milieu à la fin du').replace(/\bdébut à (milieu|fin) du/g, (_, end) => `du début ${end === 'fin' ? 'à la fin' : 'au milieu'} du`)
    .replace(/\b(early|late|mid)[- ]+(the )?(?=\d|années)/g, (_, when) => part[when] + ' du ')
    .replace(/\bdu (?=années)/g, 'des ')
    .replace(/\bcentury\b/g, 'siècle').replace(/\bcenturies\b/g, 'siècles')
    .replace(/\bmillennium\b/g, 'millénaire').replace(/\bmillennia\b/g, 'millénaires')
    .replace(/\bB\.?C\.?(E\.?)?(?!\w)/g, 'av. J.-C.').replace(/\b(CE\b|A\.D\b\.?)/g, 'apr. J.-C.')
    .replace(/\bca\. ?/g, 'vers ').replace(/\bdated /g, 'daté ').replace(/\bafter /g, 'après ').replace(/\bbefore /g, 'avant ')
    .replace(/\bprobably /g, 'sans doute ').replace(/\bpossibly /g, 'peut-être ')
    .replace(/ (or|and) (later|after)\b/g, (_, or) => (or === 'or' ? ' ou' : ' et') + ' plus tard').replace(/ or earlier\b/g, ' ou plus tôt')
    .replace(/ or /g, ' ou ').replace(/ to /g, ' à ').replace(/ à (?=milieu)/g, ' au ')
    .replace(/\b(vers|après|avant) du début (au milieu|à la fin) du/g, (_, when, end) => `${when} le début ou ${end === 'au milieu' ? 'le milieu' : 'la fin'} du`)
    .replace(/\b(vers|après|avant) du milieu à la fin du/g, '$1 le milieu ou la fin du')
    .replace(/\b(vers|après|avant) (the )?(?=fin\b|\d+r?e moitié)/g, '$1 la ')
    .replace(/\b(vers|après|avant) (the )?(?=années)/g, '$1 les ')
    .replace(new RegExp(`\\b(vers|après|avant) (?:the )?(?=(?:début|milieu|dernier)\\b|\\d+(?:er|e)\\b|\\d+ (?:${Object.values(MONTHS).join('|')}))`, 'g'), '$1 le ')
    .replace(/(du \d+er?) siècles/g, '$1 siècle');
  // "second half or early 20th century" would make no sense, and "1400s" may be ten years or a hundred
  const lost = /\b(du|des) (ou|et)\b|années \d\d00\b/.test(french);
  return lost || french.match(/\p{L}+/gu)?.some(word => !DATE_WORDS.has(word)) ? date : french;
}

// index.html is in English: its words and labels, once, before app.js reads them
document.documentElement.lang = language;
if (language === 'fr') {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const { data } = walk.currentNode;
    if (FRENCH[data.trim()]) walk.currentNode.data = data.replace(data.trim(), () => t(data.trim()));
  }
  for (const label of ['title', 'aria-label', 'placeholder', 'label']) {
    for (const element of document.body.querySelectorAll(`[${label}]`)) element.setAttribute(label, t(element.getAttribute(label)));
  }
}

function switchLanguage() {
  const other = language === 'fr' ? 'en' : 'fr';
  const address = new URL(location);
  address.searchParams.delete('lang');
  try {
    localStorage.setItem('language', JSON.stringify(other));
  } catch {  // storage blocked: the address remembers it
    address.searchParams.set('lang', other);
  }
  history.replaceState(history.state, '', address);
  location.reload();
}

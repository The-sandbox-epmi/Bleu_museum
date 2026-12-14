// CONTENTS
//   1. Settings and state
//   2. Small helpers
//   3. Grid: show the works
//   4. Loading: ask the server for more works
//   5. Viewer: one work, big
//   6. Slideshow
//   7. Buttons and events
//   8. Start
//   9. Accounts: log in, profiles, collections


// ========== 1. SETTINGS AND STATE ==========

const SLIDE_TIME = 8000;       // milliseconds per slide
const TYPING_PAUSE = 300;      // wait this long after typing before searching
const LOAD_AHEAD = 1200;       // pixels before the bottom where we load more (early = no waiting)
const MAX_OTHER_VIEWS = 11;
const BATCH_SIZE = 8;          // image lookups sent together (small: one slow lookup holds up its whole batch)
const BATCH_WAIT = 30;         // ms to wait for more lookups before sending a batch
const RETRY_AFTER = 8000;      // ms: the Met API blocks bursts for a while, so try again later

let works = [];                // every work loaded so far
let offset = 0;                // where the next page starts
let total = 0;                 // how many works match the search
let loading = false;
let waitingIds = new Map();    // work id -> who waits for its image links (sent by sendBatch)
let batchTimer = null;
let searchAbort = new AbortController();  // cancels the requests of a search you moved on from
let searchNumber = 0;          // goes up at each new search, to ignore old answers
let seed = newSeed();          // same seed = same shuffle order

let current = -1;              // position of the work open in the viewer
let direction = 1;             // 1 = forward, -1 = backward
let slideTimer = null;         // null = slideshow is off
let viewing = null;            // a collection's works while the viewer walks through it, else null (= the grid)
let backTo = null;             // collection id to reopen when the viewer closes

// The list the viewer walks through: a collection, or the grid's works.
function shown() {
  return viewing || works;
}


// ========== 2. SMALL HELPERS ==========

function $(id) {
  return document.getElementById(id);
}

function newSeed() {
  return 1 + Math.floor(Math.random() * 900000);
}

// Create an element:  make('span', 'label', 'some text')
function make(tag, className = '', text = '') {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

async function getJSON(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(response.status);
  return response.json();
}

function makerOf(work) {
  return work.artist || work.culture || work.department;
}

function isOn(button) {
  return button.ariaPressed === 'true';
}

// Find the image links of a work. Asked once, then remembered in work.images.
// The work waits in waitingIds; sendBatch() asks for all the waiting works in one request.
function getImages(work) {
  if (!work.images) {
    work.images = new Promise((resolve, reject) => {
      if (!waitingIds.has(work.id)) waitingIds.set(work.id, []);
      waitingIds.get(work.id).push({ resolve, reject });
      if (waitingIds.size >= BATCH_SIZE) sendBatch();
      else if (!batchTimer) batchTimer = setTimeout(sendBatch, BATCH_WAIT);
    }).catch(error => {
      work.images = null;      // failed: allow another try later
      throw error;
    });
  }
  return work.images;
}

async function sendBatch() {
  clearTimeout(batchTimer);
  batchTimer = null;
  const batch = waitingIds;
  waitingIds = new Map();
  let answer = {};
  try {
    answer = await getJSON('/api/images?ids=' + [...batch.keys()].join(','));
  } catch {
    // the whole request failed: everyone below is told so
  }
  for (const [id, askers] of batch) {
    for (const asker of askers) {
      if (answer[id]) asker.resolve(answer[id]);
      else asker.reject(new Error('no image info'));
    }
  }
}

// Warm up a work's picture before you get to it (next ones in the viewer).
function prefetch(work) {
  if (!work || work.gone) return;
  getImages(work).then(images => {
    if (images.small) new Image().src = images.small;
  }).catch(() => {});
}


// ========== 3. GRID ==========

// Load a card's image well before it reaches the screen, so it's there when you scroll to it.
const cardWatcher = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    cardWatcher.unobserve(entry.target);
    showCardImage(entry.target);
  }
}, { rootMargin: '700px 0px' });  // not more: far cards would slow down the ones on screen

// Masonry: each card spans as many 8px grid rows as it is tall (+ the gap under it).
// Runs when a card is first drawn, when its image loads, and when the window resizes.
const CARD_GAP = 48;           // px under each work
const cardSizer = new ResizeObserver(entries => {
  for (const entry of entries) {
    const height = entry.borderBoxSize[0].blockSize;
    // round UP: rounding down cuts the card short and the next one overlaps it
    entry.target.style.gridRowEnd = 'span ' + Math.ceil((height + CARD_GAP) / 8);
  }
});

function addCard(work) {
  const card = make('button', 'work');
  const frame = make('span', 'frame');
  const label = make('span', 'label');

  label.append(
    make('b', '', work.title),
    make('span', '', makerOf(work)),
    make('span', '', work.date),
  );
  if (work.reason) label.append(make('span', 'reason', work.reason));  // feed: why it's here
  card.append(frame, label);

  card.work = work;
  card.onclick = () => openWork(works.indexOf(work));

  $('grid').append(card);
  cardWatcher.observe(card);
  cardSizer.observe(card);
}

async function showCardImage(card) {
  const frame = card.querySelector('.frame');
  try {
    const images = await getImages(card.work);
    if (!images.small) {
      removeCard(card);
      return;
    }
    const image = make('img');
    image.alt = card.work.title;
    image.decoding = 'async';  // decode off the main thread: scrolling stays smooth
    // on screen now: download first. Coming up later: after those.
    const box = card.getBoundingClientRect();
    image.fetchPriority = box.top < innerHeight && box.bottom > 0 ? 'high' : 'low';
    image.onload = () => image.classList.add('loaded');
    image.onerror = () => removeCard(card);
    image.src = images.small;
    frame.append(image);
  } catch {
    // Met API busy: keep the breathing plate and try again later (twice), then say so
    card.tries = (card.tries || 0) + 1;
    if (card.tries <= 2) {
      setTimeout(() => card.isConnected && showCardImage(card), card.tries * RETRY_AFTER);
      return;
    }
    frame.append(make('span', '', 'Image did not load'));
  }
}

// No picture: hide the work.
function removeCard(card) {
  card.work.gone = true;
  cardSizer.unobserve(card);
  card.remove();
  loadIfNearBottom();
}


// ========== 4. LOADING ==========

function searchURL() {
  const [from = '', to = ''] = $('era').value.split(',');
  const params = new URLSearchParams({
    q: $('search').value,
    dept: $('department').value,
    from,
    to,
    sort: $('sort').value,
    hl: isOn($('highlights')) ? 1 : 0,
    seed,
    offset,
  });
  return '/api/search?' + params;
}

async function loadMore() {
  const reachedEnd = offset > 0 && offset >= total;
  if (loading || reachedEnd) return;

  loading = true;
  const mySearch = searchNumber;
  const isOld = () => mySearch !== searchNumber;
  $('message').textContent = 'Loading…';

  try {
    const page = await getJSON(searchURL(), searchAbort.signal);
    if (isOld()) return;

    if (offset === 0) clearGrid();  // first page of a new search: now swap the old results out
    total = page.total;
    offset += page.page;
    works.push(...page.items);
    page.items.forEach(addCard);

    $('count').textContent = page.taste
      ? 'For you · because you like ' + page.taste.slice(0, 5).join(', ')
      : total.toLocaleString() + (total === 1 ? ' work' : ' works');
    $('message').textContent = endMessage();
  } catch {
    if (!isOld()) {
      if (offset === 0) clearGrid();
      $('message').textContent = 'Could not reach the local server. Is server.py still running?';
    }
  } finally {
    if (!isOld()) {
      loading = false;
      requestAnimationFrame(() => {
        if (offset > 0 && !isOld()) loadIfNearBottom();
      });
    }
  }
}

function endMessage() {
  if (total === 0) return 'Nothing found. Try another word, or turn off “Highlights only”.';
  if (offset >= total) return 'That’s everything.';
  return '';
}

function loadIfNearBottom() {
  const bottom = $('message').getBoundingClientRect().top;
  if (bottom < window.innerHeight + LOAD_AHEAD) loadMore();
}

// Search again. The old results stay (dimmed) until the new ones arrive: no blank flash.
function newSearch() {
  searchNumber++;
  searchAbort.abort();         // the old search's request is no longer needed
  searchAbort = new AbortController();
  loading = false;
  works = [];
  offset = 0;
  total = 0;
  $('grid').classList.add('stale');
  loadMore();
}

function clearGrid() {
  cardWatcher.disconnect();
  cardSizer.disconnect();
  $('grid').replaceChildren();
  $('grid').classList.remove('stale');
  const gridTop = $('grid').getBoundingClientRect().top + window.scrollY;
  if (window.scrollY > gridTop) window.scrollTo({ top: 0 });  // scrolled down: back to the top
}


// ========== 5. VIEWER ==========

async function openWork(position) {
  const work = shown()[position];
  if (!work) return;

  current = position;
  if (!$('viewer').open) {
    $('big-image').removeAttribute('src');  // fresh open: don't flash the last work you saw
    $('viewer').showModal();
  }

  // the feed learns from what you open (not from the slideshow flipping by itself)
  if (me && !slideTimer && !work.isPicture) post('/api/view', { art_id: work.id }).catch(() => {});
  $('hide').hidden = !me || viewing !== null || $('sort').value !== 'foryou';
  $('hide').textContent = 'Not interested';
  // an uploaded picture: no Met page, nothing to save
  $('viewer-layout').classList.toggle('picture', Boolean(work.isPicture));
  paintSave();

  showText(work);
  $('other-views').replaceChildren();
  $('big-image').classList.add('changing');  // the old picture fades back until the new one is ready
  $('detail-status').textContent = '';
  $('big-image').alt = work.title;

  let images = null;
  try {
    images = await getImages(work);
  } catch {
    // handled just below: no images
  }

  // The user moved on while we were waiting.
  const movedOn = () => current !== position || shown()[position] !== work || !$('viewer').open;
  if (movedOn()) return;

  if (!images || !images.small) {
    work.gone = true;
    goTo(direction);           // nothing to show: skip it
    return;
  }
  // decode the picture first, then swap: no blank frame between two works
  const ready = new Image();
  ready.src = images.small;
  await ready.decode().catch(() => {});
  if (movedOn()) return;

  resetZoom();                 // in zoom.js
  showBigImage(work, images);
  $('big-image').classList.remove('changing');
  showOtherViews(images);
  // the next two in the direction you're going are probably next: get them ready now
  prefetch(shown()[position + direction]);
  prefetch(shown()[position + 2 * direction]);
}

function showText(work) {
  $('work-title').textContent = work.title;
  $('work-maker').textContent = [makerOf(work), work.date].filter(Boolean).join(', ');
  $('met-link').href = 'https://www.metmuseum.org/art/collection/search/' + work.id;

  const facts = {
    'Medium': work.medium,
    'Culture': work.culture,
    'Size': work.dimensions,
    'Department': work.department,
    'On view in gallery': work.gallery,
    'Subjects': work.tags,
    'Credit': work.credit,
  };
  $('work-facts').replaceChildren();
  for (const [name, value] of Object.entries(facts)) {
    if (value) $('work-facts').append(make('dt', '', name), make('dd', '', value));
  }
}

// Show the small image right away, then swap in the full-size one.
function showBigImage(work, images) {
  const bigImage = $('big-image');
  bigImage.src = images.small;
  if (!images.large) return;

  const stillHere = () => shown()[current] === work && bigImage.src === images.small;
  const fullSize = new Image();
  fullSize.onload = () => {
    if (!stillHere()) return;
    bigImage.src = images.large;
    $('detail-status').textContent = '';
  };
  fullSize.onerror = () => {
    if (stillHere()) $('detail-status').textContent = '';
  };
  $('detail-status').textContent = 'Loading full detail…';
  fullSize.src = images.large;
}

function showOtherViews(images) {
  if (images.extra.length === 0) return;

  const links = [images.large, ...images.extra.slice(0, MAX_OTHER_VIEWS)].filter(Boolean);
  for (const link of links) {
    const thumbnail = make('img');
    thumbnail.loading = 'lazy';
    thumbnail.alt = 'Another view';
    thumbnail.src = link.replace('/original/', '/web-large/');

    const button = make('button');
    button.append(thumbnail);
    button.onclick = () => {
      $('big-image').src = link;
      $('detail-status').textContent = '';
      resetZoom();
    };
    $('other-views').append(button);
  }
}

// Go to the next (1) or previous (-1) work that has an image.
async function goTo(step) {
  direction = step;
  let position = current + step;
  while (shown()[position]?.gone) position += step;

  if (!viewing && position >= works.length && offset < total) {
    await loadMore();
    while (works[position]?.gone) position++;
  }

  if (shown()[position]) openWork(position);
  else stopSlideshow();
}


// ========== 6. SLIDESHOW ==========

function startSlideshow() {
  stopSlideshow();
  slideTimer = setInterval(() => {
    if (!isZoomed()) goTo(1);  // wait while the user looks closely
  }, SLIDE_TIME);
  $('play').ariaPressed = 'true';
  $('viewer-layout').classList.add('slideshow');
}

function stopSlideshow() {
  clearInterval(slideTimer);
  slideTimer = null;
  $('play').ariaPressed = 'false';
  $('viewer-layout').classList.remove('slideshow');
}


// ========== 7. BUTTONS AND EVENTS ==========

// Top bar
let typingTimer;
$('search').oninput = () => {
  clearTimeout(typingTimer);
  typingTimer = setTimeout(newSearch, TYPING_PAUSE);
};

$('department').onchange = newSearch;
$('era').onchange = newSearch;
$('sort').onchange = newSearch;

$('highlights').onclick = () => {
  $('highlights').ariaPressed = isOn($('highlights')) ? 'false' : 'true';
  newSearch();
};

$('shuffle').onclick = () => {
  seed = newSeed();
  $('sort').value = 'mix';
  newSearch();
};

$('start-slideshow').onclick = async () => {
  const first = works.findIndex(work => !work.gone);
  if (first === -1) return;
  await openWork(first);
  startSlideshow();
};

// Viewer
$('previous').onclick = () => goTo(-1);
$('next').onclick = () => goTo(1);
$('close').onclick = () => $('viewer').close();

$('play').onclick = () => {
  if (slideTimer) stopSlideshow();
  else startSlideshow();
};

$('viewer').onclose = () => {
  stopSlideshow();
  current = -1;
  viewing = null;
  if (backTo) showCollection(backTo);  // came from a collection: go back to it
  backTo = null;
};

$('viewer').onkeydown = event => {
  if (event.target.matches('input, select, textarea')) return;
  if (event.key === 'ArrowRight') goTo(1);
  if (event.key === 'ArrowLeft') goTo(-1);
  if (event.key.toLowerCase() === 's' && !$('save-box').hidden) $('save').click();  // S = save
};

// "/" anywhere on the gallery: jump to the search box
document.addEventListener('keydown', event => {
  if (event.key !== '/' || event.target.matches?.('input, select, textarea') || document.querySelector('dialog[open]')) return;
  event.preventDefault();
  $('search').focus();
  $('search').select();
});

// Page
window.addEventListener('scroll', loadIfNearBottom, { passive: true });
window.addEventListener('resize', loadIfNearBottom);


// ========== 8. START ==========

async function fillDepartments() {
  const departments = await getJSON('/api/departments');
  for (const [name] of departments) {
    const option = make('option', '', name);
    option.value = name;
    $('department').append(option);
  }
}

$('grid').classList.add('masonry');
fillDepartments().catch(() => {});   // the page still works without this menu
loadMore();
refreshMe().then(route).catch(() => {});


// ========== 9. ACCOUNTS ==========

const MAX_PICTURE = 5 * 1024 * 1024;   // same limit as the server

let me = null;                 // your profile when logged in, else null

// POST to the server. body = an object (sent as JSON) or a picture file (sent as it is).
async function post(url, body = {}) {
  const isFile = body instanceof Blob;
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': isFile ? body.type : 'application/json' },
    body: isFile ? body : JSON.stringify(body),
  });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error || 'Error ' + response.status);
  return answer;
}

function postPicture(url, file) {
  if (file.size > MAX_PICTURE) return Promise.reject(new Error('Pictures must be under 5 MB'));
  return post(url, file);
}

async function refreshMe() {
  me = await getJSON('/api/me');
  const button = $('account-button');
  button.replaceChildren();
  if (me?.avatar) button.append(miniAvatar(me.avatar));
  button.append(me ? me.display_name : 'Log in');
  fillSaveBox();
}

// --- links and the Back button ---
// Every account page has its own address (#user/alice, #collection/3, #settings),
// so you can share it, and the browser's Back button goes to the page before.

function go(hash) {
  if (location.hash !== hash) history.pushState(null, '', hash);
}

function route() {
  const match = location.hash.match(/^#(user|collection)\/(\w+)$/);
  if (match?.[1] === 'user') showProfile(match[2]);
  else if (match?.[1] === 'collection') showCollection(Number(match[2]));
  else if (location.hash === '#settings') me ? showSettings() : showLogin();
  else if ($('account').open) $('account').close();
}

window.addEventListener('popstate', route);

// --- small builders ---

function miniAvatar(file) {
  const face = make('img', 'mini-avatar');
  face.alt = '';
  face.src = '/uploads/' + file;
  return face;
}

// Copies the link; shows `fallback` (or the link) when there's no clipboard
function shareButton(link, fallback = link) {
  const share = make('button', '', 'Share');
  share.onclick = async () => {
    try {
      await navigator.clipboard.writeText(link);
      share.textContent = 'Link copied ✓';
    } catch {
      share.textContent = fallback;
    }
    setTimeout(() => { share.textContent = 'Share'; }, 2000);
  };
  return share;
}

function openAccount(...parts) {
  clearTimeout(loadingTimer);
  $('account-body').replaceChildren(...parts);
  if (!$('account').open) $('account').showModal();
}

// A page is on its way: if it takes more than a blink, open with "Loading…" so the click
// is answered at once. Fast answers never show it.
let loadingTimer = null;
function fetchPage(url) {
  clearTimeout(loadingTimer);
  loadingTimer = setTimeout(() => openAccount(make('p', 'loading', 'Loading…')), 150);
  return getJSON(url).finally(() => clearTimeout(loadingTimer));
}

// A label with an input inside:  field('Name')  ->  { label, input }
function field(text, type = 'text', value = '') {
  const label = make('label', 'field', text);
  const input = make(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') input.type = type;
  if (type !== 'file') input.value = value;
  label.append(input);
  return { label, input };
}

// A form that runs action() on submit and shows its error, if any.
function makeForm(title, fields, buttonText, action) {
  const form = make('form', 'stack');
  const error = make('p', 'error');
  error.setAttribute('role', 'alert');
  const button = make('button', '', buttonText);
  form.append(...(title ? [make('h3', '', title)] : []), ...fields.map(f => f.label), error, button);
  form.onsubmit = async event => {
    event.preventDefault();
    error.textContent = '';
    button.disabled = true;
    try {
      await action();
    } catch (problem) {
      error.textContent = problem.message;
    } finally {
      button.disabled = false;
    }
  };
  return form;
}

// --- log in / sign up ---

function showLogin() {
  const name = field('Username');
  const password = field('Password', 'password');
  name.input.autocomplete = 'username';
  password.input.autocomplete = 'current-password';
  const enter = async url => {
    await post(url, { username: name.input.value, password: password.input.value });
    await refreshMe();
    showProfile(me.username);
  };

  const form = makeForm('Log in', [name, password], 'Log in', () => enter('/api/login'));

  // same fields, other button: make the account instead
  const signup = make('button', 'quiet', 'New here? Sign up with these');
  signup.type = 'button';
  signup.onclick = async () => {
    const error = form.querySelector('.error');
    try {
      await enter('/api/signup');
    } catch (problem) {
      error.textContent = problem.message;
    }
  };
  form.append(signup);
  openAccount(form);
}

// --- profile page ---

async function showProfile(username) {
  let profile;
  try {
    profile = await fetchPage('/api/profile/' + encodeURIComponent(username));
  } catch {
    return openAccount(make('p', '', 'No such user.'));
  }

  const head = make('div', 'profile-head');
  const avatar = make('img', 'avatar');
  avatar.alt = '';
  if (profile.avatar) avatar.src = '/uploads/' + profile.avatar;
  const names = make('div');
  names.append(make('h2', '', profile.display_name),
               make('p', 'soft', `@${profile.username} · joined ${monthYear(profile.joined)}`));
  head.append(avatar, names, statsLine(profile.collections));
  if (profile.mine) head.append(profileActions(profile));

  const parts = [head, make('p', 'bio', profile.bio || '')];
  if (profile.mine && profile.taste?.length) parts.push(tasteCard(profile.taste));
  parts.push(make('h3', '', profile.mine ? 'Your collections' : 'Collections'), collectionList(profile));
  if (profile.mine) parts.push(newCollectionButton());
  openAccount(...parts);
  go('#user/' + profile.username);
}

// "2026-12-18 17:35:18" (UTC, from SQLite) -> "December 2026"
function monthYear(sqliteTime) {
  const date = new Date(sqliteTime.replace(' ', 'T') + 'Z');
  return date.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
}

// "A very long title that goes on" -> "A very long title th…"
function short(text, max = 40) {
  return text.length > max ? text.slice(0, max - 1).trimEnd() + '…' : text;
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function statsLine(collections) {
  const sum = key => collections.reduce((total, c) => total + c[key], 0);
  const parts = [plural(collections.length, 'collection'), plural(sum('art_count'), 'work')];
  if (sum('pic_count')) parts.push(plural(sum('pic_count'), 'picture'));
  return make('p', 'stats', parts.join(' · '));
}

function profileActions(profile) {
  const row = make('div', 'profile-actions');
  const edit = make('button', '', 'Edit profile');
  edit.onclick = () => showSettings();
  row.append(edit, shareButton(location.origin + '/#user/' + profile.username));
  return row;
}

// What the For you feed thinks you like. Click one: search for it.
function tasteCard(terms) {
  const card = make('div', 'taste');
  card.append(make('p', 'soft', 'The For you feed thinks you like'));
  const chips = make('div', 'chips');
  for (const term of terms) {
    const chip = make('button', 'chip', term);
    chip.onclick = () => {
      $('account').close();
      $('search').value = term;
      $('sort').value = 'best';
      $('highlights').ariaPressed = 'false';  // the whole collection, not only highlights
      newSearch();
    };
    chips.append(chip);
  }
  card.append(chips);
  return card;
}

function collectionList(profile) {
  const list = make('ul', 'collections');
  for (const collection of profile.collections) {
    const button = make('button', 'quiet');
    const cover = make('img', 'cover');
    cover.alt = '';
    cover.onerror = () => cover.remove();  // dead picture link: the plain icon comes back
    if (collection.cover_art) {
      getImages({ id: collection.cover_art }).then(images => { cover.src = images.small; }).catch(() => {});
      button.append(cover);
    } else if (collection.cover_pic) {
      cover.src = '/uploads/' + collection.cover_pic;
      button.append(cover);
    }
    const meta = [plural(collection.art_count, 'work')];
    if (collection.pic_count) meta.push(plural(collection.pic_count, 'picture'));
    if (!collection.public) meta.push('Private');
    const text = make('span', 'row-text');
    text.append(make('b', '', collection.name), make('span', 'soft', meta.join(' · ')));
    button.append(text);
    button.onclick = () => showCollection(collection.id);
    const item = make('li');
    item.append(button);
    list.append(item);
  }
  if (profile.collections.length === 0) {
    list.append(make('li', 'soft', profile.mine
      ? 'No collections yet. Make one, then press Save on any work you like.'
      : 'No public collections yet.'));
  }
  return list;
}

// "+ New collection": the form only opens when you want it
function newCollectionButton() {
  const button = make('button', 'quiet add', '+ New collection');
  button.onclick = () => {
    const form = newCollectionForm();
    button.replaceWith(form);
    form.querySelector('input').focus();
  };
  return button;
}

// Settings: your own account. Edit profile, password, feed, log out, delete.
function showSettings() {
  const back = make('button', 'quiet', '← Your profile');
  back.onclick = () => showProfile(me.username);
  openAccount(back, make('h2', '', 'Settings'), editProfileForm(me), passwordForm(),
              make('h3', '', 'Feed'), resetFeedButton(), make('h3', '', 'Session'), logoutButton(),
              deleteAccountForm());
  go('#settings');
}

// A checkbox field: "Public" (others can see it on your profile)
function publicField(on) {
  const box = field('Public: anyone can see it on your profile', 'checkbox');
  box.label.classList.add('check');
  box.input.checked = on;
  box.label.prepend(box.input);   // box first, then its text
  return box;
}

function newCollectionForm() {
  const name = field('Name');
  const description = field('Description (optional)');
  const isPublic = publicField(true);
  return makeForm('New collection', [name, description, isPublic], 'Create', async () => {
    const { id } = await post('/api/collections', {
      name: name.input.value, description: description.input.value, public: isPublic.input.checked,
    });
    await refreshMe();
    showCollection(id);
  });
}

function editProfileForm(profile) {
  const name = field('Display name', 'text', profile.display_name);
  const bio = field('Bio', 'textarea', profile.bio || '');
  const avatar = field('Avatar (JPEG or PNG, under 5 MB)', 'file');
  name.input.maxLength = 50;
  bio.input.maxLength = 500;
  avatar.input.accept = 'image/jpeg,image/png';

  // see the new picture before saving it
  const preview = make('img', 'avatar preview');
  preview.alt = '';
  if (profile.avatar) preview.src = '/uploads/' + profile.avatar;
  avatar.input.onchange = () => {
    const file = avatar.input.files[0];
    if (!file) return;
    if (preview.src.startsWith('blob:')) URL.revokeObjectURL(preview.src);
    preview.src = URL.createObjectURL(file);
  };
  avatar.label.prepend(preview);

  return makeForm('Edit profile', [name, bio, avatar], 'Save profile', async () => {
    await post('/api/profile', { display_name: name.input.value, bio: bio.input.value });
    const file = avatar.input.files[0];
    if (file) await postPicture('/api/avatar', file);
    await refreshMe();
    showProfile(profile.username);
  });
}

function passwordForm() {
  const old = field('Current password', 'password');
  const fresh = field('New password (8+ characters)', 'password');
  old.input.autocomplete = 'current-password';
  fresh.input.autocomplete = 'new-password';
  const form = makeForm('Change password', [old, fresh], 'Change password', async () => {
    await post('/api/password', { old: old.input.value, new: fresh.input.value });
    old.input.value = fresh.input.value = '';
    form.querySelector('.error').textContent = 'Done. Other devices are logged out.';
  });
  return form;
}

function deleteAccountForm() {
  const password = field('Type your password to confirm', 'password');
  password.input.autocomplete = 'current-password';
  const form = makeForm('Delete account', [password], 'Delete my account forever', async () => {
    if (!confirm('Delete your account, all your collections and pictures? This cannot be undone.')) return;
    await post('/api/account/delete', { password: password.input.value });
    await refreshMe();
    showLogin();
  });
  form.querySelector('button').classList.add('danger');
  return form;
}

function resetFeedButton() {
  const button = make('button', 'quiet', 'Reset my feed: forget what I opened and hid');
  button.onclick = async () => {
    await post('/api/feed/reset');
    button.textContent = 'Feed reset ✓';
    if ($('sort').value === 'foryou') newSearch();
  };
  return button;
}

function logoutButton() {
  const button = make('button', 'quiet', 'Log out');
  button.onclick = async () => {
    await post('/api/logout');
    await refreshMe();
    showLogin();
  };
  return button;
}

// --- one collection ---

async function showCollection(id) {
  let collection;
  try {
    collection = await fetchPage('/api/collections/' + id);
  } catch {
    return openAccount(make('p', '', 'This collection is gone.'));
  }
  go('#collection/' + id);
  const reload = () => showCollection(id);

  // everything in the owner's order, as viewer-ready works (pictures have their links already)
  const everything = collection.items.map(item => item.type === 'art'
    ? Object.assign(item.art, { position: item.position })
    : {
        id: 'picture-' + item.id,
        isPicture: true,
        picture: item,
        position: item.position,
        title: item.title || 'Picture',
        artist: 'Uploaded by ' + collection.display_name,
        images: Promise.resolve({ small: '/uploads/' + item.filename, large: '', extra: [] }),
      });
  const metWorks = everything.filter(work => !work.isPicture);
  const openAt = work => {
    viewing = everything;
    backTo = id;
    $('account').close();
    openWork(everything.indexOf(work));
  };

  // --- header, on the petrol band ---
  const owner = make('button', 'quiet owner');
  if (collection.avatar) owner.append(miniAvatar(collection.avatar));
  owner.append('by ' + collection.display_name);
  owner.onclick = () => showProfile(collection.username);

  const meta = [plural(metWorks.length, 'work')];
  if (everything.length > metWorks.length) meta.push(plural(everything.length - metWorks.length, 'picture'));
  if (!collection.public) meta.push('Private: only you can see it');

  const actions = make('div', 'collection-actions');
  if (everything.length) {
    const play = make('button', '', '▶ Play');
    play.onclick = () => {
      openAt(everything[0]);
      startSlideshow();
    };
    actions.append(play);
  }
  if (collection.public) actions.append(shareButton(location.origin + '/#collection/' + id, 'Copy the address bar'));

  // --- the wall ---
  const grid = make('div', 'mini-grid');
  for (const work of everything) grid.append(miniCard(work));
  if (everything.length === 0) {
    grid.append(make('p', 'soft', collection.mine
      ? 'Empty for now. Open any work and press Save, or drop your own pictures below.'
      : 'Nothing here yet.'));
  }
  const canMove = collection.mine && everything.length > 1;
  if (canMove) enableDragging(grid, saveOrder);

  openAccount(owner, make('h2', '', collection.name), make('p', 'bio', collection.description || ''),
              make('p', 'collection-meta', meta.join(' · ')), actions,
              ...(canMove ? [make('p', 'hint', 'Drag works to change their order. The first one is the cover.')] : []),
              grid, ...(collection.mine ? [dropZone(id, reload), editCollection(collection, reload)] : []));

  // the order you see on the wall becomes the order on the server (and in the viewer)
  async function saveOrder() {
    const cards = [...grid.querySelectorAll('.mini')];
    if (cards.every((card, i) => card.work === everything[i])) return;  // nothing moved
    everything.splice(0, everything.length, ...cards.map(card => card.work));
    everything.forEach((work, i) => { work.position = i + 1; });
    try {
      await post(`/api/collections/${id}/order`, { order: everything.map(keyOf) });
      toast('New order saved');
    } catch (problem) {
      toast(problem.message);
      reload();
    }
  }

  function miniCard(work) {
    const card = make('figure', 'mini');
    card.work = work;
    const image = make('img');
    image.alt = work.isPicture ? (work.picture.title || 'Uploaded picture') : work.title;
    image.loading = 'lazy';
    image.draggable = false;  // drag the whole card, not just the picture
    getImages(work).then(images => { image.src = images.small; }).catch(() => {});  // pictures have theirs already

    const opener = make('button', 'open-work');
    opener.setAttribute('aria-label', 'Open ' + image.alt);
    opener.append(image);
    opener.onclick = () => openAt(work);
    card.append(opener);

    if (!work.isPicture) card.append(make('figcaption', '', work.title));
    else if (collection.mine) card.append(captionField(work));
    else if (work.picture.title) card.append(make('figcaption', '', work.picture.title));

    if (collection.mine) {
      const tools = make('div', 'mini-tools');
      if (everything.length > 1) {
        // keyboard and touch can't drag: these move the card one step
        for (const [label, glyph, step] of [['Move earlier', '←', -1], ['Move later', '→', 1]]) {
          const move = make('button', 'quiet', glyph);
          move.setAttribute('aria-label', label);
          move.title = label;
          move.onclick = () => {
            const other = step < 0 ? card.previousElementSibling : card.nextElementSibling;
            if (!other?.classList.contains('mini')) return;
            if (step < 0) other.before(card);
            else other.after(card);
            move.focus();
            saveOrder();
          };
          tools.append(move);
        }
      }
      const remove = make('button', 'quiet danger', 'Remove');
      remove.onclick = () => removeItem(work);
      tools.append(remove);
      card.append(tools);
    }
    return card;
  }

  async function removeItem(work) {
    try {
      if (work.isPicture) {
        if (!confirm('Delete this picture? This cannot be undone.')) return;
        await post(`/api/pics/${work.picture.id}/delete`);
      } else {
        await post(`/api/collections/${id}/unart`, { art_id: work.id });
        toast(`Removed “${short(work.title)}”`, {
          label: 'Undo',
          run: async () => {  // back in the same place
            await post(`/api/collections/${id}/art`, { art_id: work.id, position: work.position });
            await Promise.all([refreshMe(), reload()]);
          },
        });
      }
    } catch (problem) {
      return toast(problem.message);
    }
    await Promise.all([work.isPicture || refreshMe(), reload()]);  // pictures aren't in me.saved
  }
}

// "art:436535" or "pic:7": how the server names an item of a collection
function keyOf(work) {
  return work.isPicture ? 'pic:' + work.picture.id : 'art:' + work.id;
}

// Drag cards to reorder them. onDone runs once you let go.
function enableDragging(grid, onDone) {
  let dragged = null;
  for (const card of grid.querySelectorAll('.mini')) {
    card.draggable = true;
    card.ondragstart = event => {
      dragged = card;
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', card.work.title);
      requestAnimationFrame(() => card.classList.add('dragging'));  // after the browser took its snapshot
    };
    card.ondragend = () => {
      card.classList.remove('dragging');
      dragged = null;
      onDone();
    };
    card.ondragover = event => {
      if (!dragged || dragged === card) return;
      event.preventDefault();
      // top half of a card: go before it; bottom half: after it
      const box = card.getBoundingClientRect();
      const after = event.clientY > box.top + box.height / 2;
      if (after ? card.nextElementSibling !== dragged : card.previousElementSibling !== dragged) {
        card[after ? 'after' : 'before'](dragged);
      }
    };
    card.ondrop = event => event.preventDefault();
  }
}

// Owner: a caption under your own picture, saved when you leave the box or press Enter
function captionField(work) {
  const picture = work.picture;
  const input = make('input', 'caption');
  input.placeholder = 'Add a caption';
  input.maxLength = 120;
  input.value = picture.title || '';
  input.setAttribute('aria-label', 'Caption');
  const save = async () => {
    if (input.value === (picture.title || '')) return;
    try {
      await post(`/api/pics/${picture.id}/caption`, { title: input.value });
      picture.title = input.value;
      work.title = input.value || 'Picture';  // the viewer shows it right away
      toast('Caption saved');
    } catch (problem) {
      toast(problem.message);
    }
  };
  input.onchange = save;
  input.onkeydown = event => { if (event.key === 'Enter') input.blur(); };
  return input;
}

// Owner: drop pictures here (or click to choose). Several at once, one after the other.
function dropZone(id, reload) {
  const zone = make('label', 'dropzone');
  const input = make('input');
  input.type = 'file';
  input.accept = 'image/jpeg,image/png';
  input.multiple = true;
  const text = make('span', '', 'Drop your pictures here, or click to choose');
  const hint = make('span', 'soft', 'JPEG or PNG, under 5 MB each');
  zone.append(input, text, hint);

  const upload = async files => {
    const list = [...files];
    if (!list.length) return;
    const failed = [];
    for (const [i, file] of list.entries()) {
      text.textContent = `Uploading ${i + 1} of ${list.length}…`;
      try {
        await postPicture(`/api/collections/${id}/pics`, file);
      } catch (problem) {
        failed.push(`${file.name}: ${problem.message}`);
      }
    }
    await reload();
    const added = list.length - failed.length;
    toast([added ? plural(added, 'picture') + ' added' : '', ...failed].filter(Boolean).join(' · '));
  };
  input.onchange = () => upload(input.files);
  zone.ondragover = event => {
    event.preventDefault();
    zone.classList.add('over');
  };
  zone.ondragleave = () => zone.classList.remove('over');
  zone.ondrop = event => {
    event.preventDefault();
    zone.classList.remove('over');
    upload(event.dataTransfer.files);
  };
  return zone;
}

// Owner: rename, describe, public/private, delete. Folded away until you ask for it.
function editCollection(collection, reload) {
  const details = make('details', 'edit-collection');
  details.append(make('summary', '', 'Edit collection'));
  const name = field('Name', 'text', collection.name);
  const description = field('Description', 'text', collection.description || '');
  const isPublic = publicField(Boolean(collection.public));
  name.input.maxLength = 60;
  description.input.maxLength = 300;
  const form = makeForm('', [name, description, isPublic], 'Save changes', async () => {  // the summary is its title
    await post(`/api/collections/${collection.id}/edit`, {
      name: name.input.value, description: description.input.value, public: isPublic.input.checked,
    });
    await Promise.all([refreshMe(), reload()]);  // the Save menu shows the new name
    toast('Saved');
  });
  const remove = make('button', 'quiet danger', 'Delete this collection');
  remove.onclick = async () => {
    if (!confirm(`Delete “${collection.name}” and everything in it? This cannot be undone.`)) return;
    await post(`/api/collections/${collection.id}/delete`);
    await refreshMe();
    showProfile(collection.username);
    toast(`Deleted “${short(collection.name)}”`);
  };
  form.append(remove);
  details.append(form);
  return details;
}

// --- "Save" in the viewer ---

function fillSaveBox() {
  const chosen = $('save-to').value;
  $('save-box').hidden = !me;
  const options = (me ? me.collections : []).map(collection => {
    const option = make('option', '', collection.name);
    option.value = collection.id;
    return option;
  });
  const add = make('option', '', '+ New collection…');
  add.value = 'new';
  $('save-to').replaceChildren(...options, add);
  // the collection you used last time (this visit or the last one) comes first
  const remembered = chosen && chosen !== 'new' ? chosen : localStorage.getItem('lastCollection');
  if (remembered && options.some(o => o.value === remembered)) $('save-to').value = remembered;
  paintSave();
}

// Is the open work already in the chosen collection? Then the button says so, and removes it.
function isSavedHere(work) {
  return Boolean(me && work && me.saved[work.id]?.includes(Number($('save-to').value)));
}

function paintSave() {
  const work = shown()[current];
  const saved = isSavedHere(work);
  $('save').textContent = saved ? 'Saved ✓' : 'Save';
  $('save').ariaPressed = saved ? 'true' : 'false';
  $('save').title = saved ? 'Click to remove it from this collection (S)' : 'Save (S)';
  // "In: Prints, Waves": every collection of yours this work is already in
  const names = (me && work ? me.saved[work.id] || [] : [])
    .map(cid => me.collections.find(c => c.id === cid)?.name).filter(Boolean);
  $('saved-in').textContent = names.length ? 'In: ' + names.join(', ') : '';
}

// "+ New collection…": name it, make it, save the work in it
$('save-to').onchange = async () => {
  if ($('save-to').value !== 'new') {
    localStorage.setItem('lastCollection', $('save-to').value);
    return paintSave();
  }
  const name = prompt('Name of the new collection');
  if (!name) {
    fillSaveBox();
    return;
  }
  try {
    const { id } = await post('/api/collections', { name });
    localStorage.setItem('lastCollection', String(id));
    await refreshMe();
    $('save-to').value = String(id);
    $('save').click();
  } catch (problem) {
    toast(problem.message);
    fillSaveBox();
  }
};

$('save').onclick = async () => {
  const work = shown()[current];
  const cid = Number($('save-to').value);
  if (!work || !cid) return;
  const saved = isSavedHere(work);
  // change the button at once, then tell the server (and undo the change if it says no)
  const list = me.saved[work.id] ||= [];
  if (saved) list.splice(list.indexOf(cid), 1);
  else list.push(cid);
  paintSave();
  try {
    await post(`/api/collections/${cid}/${saved ? 'unart' : 'art'}`, { art_id: work.id });
  } catch (problem) {
    await refreshMe();
    toast(problem.message);
  }
};

// A short message at the bottom, with an optional button (Undo). It goes in the open dialog,
// because everything outside a modal dialog can't be clicked.
let toastTimer = null;
function toast(message, action) {
  document.querySelector('.toast')?.remove();
  const box = make('div', 'toast');
  box.setAttribute('role', 'status');
  box.append(make('span', '', message));
  if (action) {
    const button = make('button', '', action.label);
    button.onclick = () => {
      box.remove();
      action.run();
    };
    box.append(button);
  }
  const host = [...document.querySelectorAll('dialog[open]')].pop() || document.body;
  host.append(box);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.remove(), action ? 10000 : 5000);  // more time to reach Undo
}

// "Not interested": the feed hides this work and leans away from its artist and tags
$('hide').onclick = async () => {
  const work = shown()[current];
  if (!work) return;
  try {
    await post('/api/hide', { art_id: work.id });
  } catch (problem) {
    $('hide').textContent = problem.message;
    return;
  }
  const card = [...$('grid').children].find(c => c.work === work);
  if (card) removeCard(card);
  else work.gone = true;
  goTo(1);
};

$('account-button').onclick = () => (me ? showProfile(me.username) : showLogin());
$('account-close').onclick = () => $('account').close();
// closing the account page: the address goes back to the plain gallery
$('account').addEventListener('close', () => {
  if (location.hash) history.pushState(null, '', location.pathname + location.search);
});

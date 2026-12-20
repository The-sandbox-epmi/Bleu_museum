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
let saveCount = 0;             // grows when a save starts and ends: an answer from /api/me asked before is then too old
let backTo = null;             // the page to reopen when the viewer closes (a function), or null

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

const SERVER_DOWN = 'Could not reach the local server. Is server.py still running?';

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

// The same on a collection's wall (it scrolls inside the account dialog). All at once, a collection of
// 1,000 works was 1,000 questions to the Met in a few seconds, and it blocks bursts.
const miniWatcher = new IntersectionObserver(entries => {
  for (const { isIntersecting, target } of entries) {
    if (!isIntersecting) continue;
    miniWatcher.unobserve(target);
    getImages(target.work).then(images => { target.querySelector('img').src = images.small; }).catch(() => {});
  }
}, { root: $('account'), rootMargin: '700px 0px' });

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
    image.src = images.small;
    frame.append(image);
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => {
        image.remove();
        reject(new Error('picture did not load'));
      };
    });
    image.classList.add('loaded');
  } catch {
    // Met busy or no network: keep the breathing plate and try again later (twice), then say so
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

const RETRY_TIME = 5000;  // ms between tries while the server is away
let retryTimer = null;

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
    // the feed can send a work twice: as a match and as a surprise, or because opening works changed your taste
    const here = new Set(works.map(work => work.id));
    const fresh = page.items.filter(work => !here.has(work.id));
    works.push(...fresh);
    fresh.forEach(addCard);

    $('count').textContent = page.taste
      ? 'For you · because you like ' + page.taste.slice(0, 5).join(', ')
      : $('sort').value === 'foryou' && !$('search').value.trim()  // nothing to learn from yet: a shuffle, and say how to change that
        ? (me ? 'For you learns from what you open and save. For now, a shuffle.'
              : 'Log in, and For you learns what you like. For now, a shuffle.')
        : total.toLocaleString() + (total === 1 ? ' work' : ' works');
    $('message').textContent = endMessage();
  } catch {
    if (!isOld()) {
      if (offset === 0) clearGrid();
      $('message').textContent = SERVER_DOWN;
      // try again by itself: restart server.py and the page carries on, no reload or scroll needed
      clearTimeout(retryTimer);
      retryTimer = setTimeout(() => {
        retryTimer = null;
        if (!isOld()) loadMore();
      }, RETRY_TIME);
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
  if (total === 0) {
    // name only the filters that are on: those are what to loosen
    const on = [$('department').value && 'the department', $('era').value && 'the era',
                isOn($('highlights')) && '“Highlights only”'].filter(Boolean);
    return 'Nothing found. Try another word' + (on.length ? ', or turn off ' + on.join(', ') : '') + '.';
  }
  if (offset >= total) {
    return isOn($('highlights')) && $('sort').value !== 'foryou'  // 1,559 highlights out of 260,000 works: "everything" would mislead
      ? 'That’s every highlight. Turn off “Highlights only” for the whole collection.'
      : 'That’s everything.';
  }
  return '';
}

function loadIfNearBottom() {
  if (retryTimer) return;  // the server is away: wait for the retry, not a request per frame or scroll
  const bottom = $('message').getBoundingClientRect().top;
  if (bottom < window.innerHeight + LOAD_AHEAD) loadMore();
}

// Search again. The old results stay (dimmed) until the new ones arrive: no blank flash.
function newSearch() {
  rememberSearch();
  searchNumber++;
  searchAbort.abort();         // the old search's request is no longer needed
  searchAbort = new AbortController();
  loading = false;
  clearTimeout(retryTimer);    // the old search's retry isn't needed either
  retryTimer = null;
  works = [];
  offset = 0;
  total = 0;
  $('grid').classList.add('stale');
  loadMore();
}

// The search lives in the address (?q=cat&sort=old): a reload keeps it, and you can share it.
// Only what differs from the start page is written.
function rememberSearch() {
  const params = new URLSearchParams();
  if ($('search').value.trim()) params.set('q', $('search').value.trim());
  if ($('department').value) params.set('dept', $('department').value);
  if ($('era').value) params.set('era', $('era').value);
  if ($('sort').value !== 'best') params.set('sort', $('sort').value);
  if (!isOn($('highlights'))) params.set('hl', '0');
  const query = params.toString();
  history.replaceState(history.state, '', (query ? '?' + query : location.pathname) + location.hash);
}

// pick an option only if the menu has it (a select given an unknown value shows nothing)
function choose(select, value) {
  if ([...select.options].some(option => option.value === value)) select.value = value;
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
  // every work has an address: the link opens it, and Back (a phone's too) closes the viewer
  const hash = '#work/' + work.id;
  const flipping = $('viewer').open;  // next / previous / slideshow, not a fresh open
  if (!flipping) {
    leavePage();  // a profile still loading must not open over the work
    $('big-image').removeAttribute('src');  // fresh open: don't flash the last work you saw
    $('viewer').showModal();
    if (location.hash !== hash) history.pushState(null, '', hash);
  } else {
    history.replaceState(null, '', hash);  // next / previous: one history entry for the whole visit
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
  // a screen reader says the new title (a fresh open already reads it: the dialog is named after it)
  $('now-showing').textContent = flipping ? [work.title, makerOf(work)].filter(Boolean).join(', ') : '';

  // The user moved on while we were waiting.
  const movedOn = () => current !== position || shown()[position] !== work || !$('viewer').open;

  let images = null;
  while (!images) {
    try {
      images = await getImages(work);
    } catch {
      // server or Met away: that's not "no picture". Skipping would run through every work and lose them all
      if (movedOn()) return;
      $('big-image').removeAttribute('src');  // not the last work's picture next to this title
      $('full-image').removeAttribute('href');
      $('detail-status').textContent = 'This picture did not load. Trying again…';
      await new Promise(resolve => setTimeout(resolve, RETRY_AFTER));
    }
    if (movedOn()) return;
  }
  $('detail-status').textContent = '';

  if (!images.small) {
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
  setTitle(short(work.title));
  $('work-title').textContent = work.title;
  $('work-maker').textContent = [makerOf(work), work.date].filter(Boolean).join(', ');
  $('work-reason').textContent = work.reason || '';  // feed: why it's here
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
  $('full-image').href = images.large || images.small;  // the Met's works here are public domain: yours to keep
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
  for (const [i, link] of links.entries()) {
    const thumbnail = make('img');
    thumbnail.loading = 'lazy';
    thumbnail.alt = `View ${i + 1} of ${links.length}`;  // the button's name: each one different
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
  keepScreenOn();
}

function stopSlideshow() {
  clearInterval(slideTimer);
  slideTimer = null;
  $('play').ariaPressed = 'false';
  $('viewer-layout').classList.remove('slideshow');
  wakeLock?.release().catch(() => {});
  wakeLock = null;
}

// during a slideshow the screen stays on (where the browser allows it; nothing happens elsewhere)
let wakeLock = null;
async function keepScreenOn() {
  wakeLock = await navigator.wakeLock?.request('screen').catch(() => null) ?? null;
  if (!slideTimer) wakeLock?.release().catch(() => {});  // stopped while we were asking
}
// the browser drops the lock when you switch tabs: take it again when you come back
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && slideTimer) keepScreenOn();
});


// ========== 7. BUTTONS AND EVENTS ==========

// Top bar
let typingTimer;
$('search').oninput = () => {
  clearTimeout(typingTimer);
  typingTimer = setTimeout(newSearch, TYPING_PAUSE);
  suggestArtists();
};
// Enter: search now. On a phone it also puts the keyboard away, so the results can be seen.
$('search').onkeydown = event => {
  if (event.key !== 'Enter' || event.isComposing) return;  // composing = picking a Japanese/Chinese character
  clearTimeout(typingTimer);
  newSearch();
  if (matchMedia('(hover: none)').matches) $('search').blur();
};

// artists whose name matches what you type, in the search box's own drop-down (a <datalist>)
let suggestAbort = new AbortController();
async function suggestArtists() {
  suggestAbort.abort();  // an older, slower answer must not replace this one
  suggestAbort = new AbortController();
  const text = $('search').value.trim();
  const names = text.length < 2 ? [] : await getJSON('/api/suggest?q=' + encodeURIComponent(text), suggestAbort.signal)
    .catch(() => null);
  if (!names) return;  // stopped by a newer one, or the server is away: keep what's shown
  $('suggestions').replaceChildren(...names.filter(name => name !== text).map(name => {
    const option = make('option');
    option.value = name;
    return option;
  }));
}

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
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});  // closed with X while full screen
  setTitle();
  if (location.hash.startsWith('#work/')) history.replaceState(null, '', location.pathname + location.search);
  stopSlideshow();
  // back on the gallery at the work you ended on, not the one you opened (keyboard users keep their place)
  const last = viewing ? null : works[current];
  if (last) [...$('grid').children].find(card => card.work === last)?.focus();
  current = -1;
  viewing = null;
  if (backTo) backTo();  // came from a collection or a profile: go back to it
  backTo = null;
};

$('viewer').onkeydown = event => {
  // with Cmd/Ctrl/Alt it's the browser's shortcut (Cmd+← = Back, Cmd+S = save the page), not ours
  if (event.target.matches('input, select, textarea') || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === 'ArrowRight' && !isZoomed()) goTo(1);  // zoomed: the arrows move the picture (zoom.js)
  if (event.key === 'ArrowLeft' && !isZoomed()) goTo(-1);
  if (event.repeat) return;  // a key held down: S and F would flip on and off
  // F = full screen (a slideshow on the big screen); Esc or F again to leave
  if (event.key.toLowerCase() === 'f') {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else $('viewer-layout').requestFullscreen?.().catch(() => {});  // not the <dialog>: Chrome refuses dialogs
  }
  // S = save (not on your own pictures: nothing to save)
  if (event.key.toLowerCase() === 's' && !$('save-box').hidden &&
      !$('viewer-layout').classList.contains('picture')) $('save').click();
};

// phones: swipe the picture left for the next work, right for the one before
// (not while zoomed: then a drag moves the picture; not with a second finger: that's a pinch)
let swipe = null;
$('stage').addEventListener('pointerdown', event => {
  swipe = event.pointerType !== 'mouse' && event.isPrimary && !isZoomed() ? { x: event.clientX, y: event.clientY } : null;
});
$('stage').addEventListener('pointerup', event => {
  if (!swipe || !event.isPrimary) return;
  const dx = event.clientX - swipe.x;
  const dy = event.clientY - swipe.y;
  swipe = null;
  if (Math.abs(dx) > 50 && Math.abs(dx) > 2 * Math.abs(dy)) goTo(dx < 0 ? 1 : -1);  // clearly sideways
});
$('stage').addEventListener('pointercancel', () => { swipe = null; });

// "Skip to the art": focus the first work (not the address: "#grid" would go through route())
$('skip').onclick = event => {
  event.preventDefault();
  (document.querySelector('#grid .work') || $('grid')).focus();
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

// viewer: copy this work's link (its address is #work/id)
const shareWork = shareButton(() => location.href, 'Copy the address bar');
shareWork.id = 'share-work';
shareWork.className = 'quiet';
$('full-image').before(shareWork);

$('grid').classList.add('masonry');
const linked = new URLSearchParams(location.search);  // a shared search, or this one before a reload
$('search').value = linked.get('q') || '';
choose($('era'), linked.get('era'));
choose($('sort'), linked.get('sort'));
if (linked.get('hl') === '0') $('highlights').ariaPressed = 'false';
// the page opened while the server was restarting: ask again until it answers, like the gallery does
async function untilItWorks(ask) {
  for (;;) {
    try {
      return await ask();
    } catch {
      if (!works.length) $('message').textContent = SERVER_DOWN;
      await new Promise(resolve => setTimeout(resolve, RETRY_TIME));
    }
  }
}
const departmentsReady = untilItWorks(fillDepartments);
if (linked.has('dept')) departmentsReady.then(() => { choose($('department'), linked.get('dept')); loadMore(); });
else loadMore();
untilItWorks(refreshMe).then(() => $('account').open || route());  // open already: you're logging in, stay there


// ========== 9. ACCOUNTS ==========

const MAX_PICTURE = 5 * 1024 * 1024;   // same limit as the server
const MAX_SIDE = 2400;                 // px, the long side of an uploaded picture: plenty for the viewer

let me = null;                 // your profile when logged in, else null

// POST to the server. body = an object (sent as JSON) or a picture file (sent as it is).
async function post(url, body = {}) {
  const isFile = body instanceof Blob;
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': isFile ? body.type : 'application/json' },
    body: isFile ? body : JSON.stringify(body),
  }).catch(() => { throw new Error(SERVER_DOWN); });  // not the browser's "Failed to fetch"
  const answer = await response.json().catch(() => ({}));
  if (response.status === 401 && me) {  // the session ended elsewhere ("Log out everywhere", expired)
    refreshMe().catch(() => {});        // the header shows "Log in" again
    answer.error = 'You were logged out: log in again';
  }
  // the whole answer rides along: a login can say "now the app's code" (answer.mfa)
  if (!response.ok) throw Object.assign(new Error(answer.error || 'Error ' + response.status), { answer });
  return answer;
}

async function postPicture(url, file) {
  const clean = await cleanPicture(file);
  if (clean.size > MAX_PICTURE) throw new Error('Pictures must be under 5 MB');
  return post(url, clean);
}

// Redraw a picture before it leaves the computer. That drops its hidden data (EXIF: the GPS
// place, the camera, the time), keeps phone photos upright, and shrinks big ones under 5 MB.
async function cleanPicture(file) {
  const bitmap = await createImageBitmap(file).catch(() => null);  // upright, like the photo app shows it
  if (!bitmap) return file;  // not a picture this browser can read: the server explains why not
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = make('canvas');
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  // PNG stays PNG (see-through parts); anything else (WebP, HEIC on Safari, GIF…) becomes JPEG
  const type = file.type === 'image/png' ? 'image/png' : 'image/jpeg';
  const context = canvas.getContext('2d');
  if (type === 'image/jpeg') {
    context.fillStyle = '#fff';  // JPEG has no see-through: white, not black, behind a transparent WebP
    context.fillRect(0, 0, canvas.width, canvas.height);
  }
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const blob = await new Promise(done => canvas.toBlob(done, type, 0.9));
  return blob || file;
}

async function refreshMe() {
  let fresh, asked;
  do {
    asked = saveCount;
    fresh = await getJSON('/api/me');
  } while (asked !== saveCount);  // you pressed Save meanwhile: this one doesn't know it, and would undo the button
  me = fresh;
  const button = $('account-button');
  button.replaceChildren();
  if (me?.avatar) button.append(miniAvatar(me.avatar));
  button.append(me ? me.display_name : 'Log in');
  fillSaveBox();
}

// --- links and the Back button ---
// Every account page has its own address (#user/alice, #collection/3, #settings),
// so you can share it, and the browser's Back button goes to the page before.

function go(hash, title) {
  if (location.hash !== hash) history.pushState(null, '', hash);
  setTitle(title);  // the tab and the Back button's history menu name the page
}

function setTitle(name) {
  document.title = name ? name + ' · Bleu Museum' : 'Bleu Museum';
}

function route() {
  const work = location.hash.match(/^#work\/(\d+)$/);
  if (work) return openLinkedWork(Number(work[1]));
  if ($('viewer').open) $('viewer').close();  // Back from a work
  const match = location.hash.match(/^#(user|collection)\/(\w+)$/);
  if (match?.[1] === 'user') showProfile(match[2]);
  else if (match?.[1] === 'collection') showCollection(Number(match[2]));
  else if (location.hash === '#settings') me ? showSettings() : showLogin(showSettings);  // log in, then on to Settings
  else {
    leavePage();  // Back while a page was loading
    if ($('account').open) $('account').close();
  }
}

window.addEventListener('popstate', route);

// Back on this tab or window: another one may have logged out, changed account or saved works meanwhile.
// An open page of the account before goes away, or its Settings would be saved onto the new account.
window.addEventListener('focus', async () => {
  const before = me?.username;
  await refreshMe().catch(() => {});
  if (me?.username !== before && $('account').open) route();
});

async function openLinkedWork(id) {
  if ($('viewer').open && shown()[current]?.id === id) return;
  try {
    viewing = [await getJSON('/api/work/' + id)];
    openWork(0);
  } catch {
    history.replaceState(null, '', location.pathname + location.search);  // no such work: just the gallery
    $('account').close();  // the address is the gallery now: no account page left over it
    toast('That work isn’t here (or the server is away)');
  }
}

// --- small builders ---

function miniAvatar(file) {
  const face = make('img', 'mini-avatar');
  face.alt = '';
  face.src = '/uploads/' + file;
  return face;
}

// Copies the link (a function = read it at click time); shows `fallback` (or the link) when there's no clipboard
function shareButton(link, fallback = link) {
  const share = make('button', '', 'Share');
  share.onclick = async () => {
    try {
      await navigator.clipboard.writeText(typeof link === 'function' ? link() : link);
      share.textContent = 'Link copied ✓';
    } catch {
      share.textContent = fallback;
    }
    setTimeout(() => { share.textContent = 'Share'; }, 2000);
  };
  return share;
}

let pageNumber = 0;  // grows when you open or close a page: an answer still on its way is then too late

function leavePage() {
  pageNumber++;
  clearTimeout(loadingTimer);
}

function openAccount(...parts) {
  leavePage();
  $('account-body').replaceChildren(...parts);
  if (!$('account').open) $('account').showModal();
}

// A page is on its way: if it takes more than a blink, open with "Loading…" so the click
// is answered at once. Fast answers never show it.
// Gives null when you went elsewhere meanwhile: a late page must not cover the one you're on.
let loadingTimer = null;
async function fetchPage(url) {
  leavePage();
  let mine = pageNumber;
  loadingTimer = setTimeout(() => {
    openAccount(make('p', 'loading', 'Loading…'));
    mine = pageNumber;  // that was us, not you
  }, 150);
  try {
    const page = await getJSON(url);
    return mine === pageNumber ? page : null;
  } catch (problem) {
    if (mine !== pageNumber) return null;
    throw problem;
  } finally {
    if (mine === pageNumber) clearTimeout(loadingTimer);  // else it's the next page's timer
  }
}

// A label with an input inside:  field('Name')  ->  { label, input }
function field(text, type = 'text', value = '') {
  const label = make('label', 'field', text);
  const input = make(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') input.type = type;
  if (type !== 'file') input.value = value;
  label.append(input);
  if (type === 'password') {
    // see what you typed (a typo in a password is invisible otherwise)
    const eye = make('button', 'show-password', 'Show');
    eye.type = 'button';  // not the form's submit
    eye.setAttribute('aria-pressed', 'false');
    eye.setAttribute('aria-label', 'Show password');
    eye.onclick = event => {
      event.preventDefault();  // a click inside a label would also move focus around
      const shown = input.type === 'password';
      input.type = shown ? 'text' : 'password';
      eye.textContent = shown ? 'Hide' : 'Show';
      eye.setAttribute('aria-pressed', String(shown));
      input.focus();
    };
    const box = make('span', 'eye-box');  // the button sits on the input, whatever comes below it
    input.replaceWith(box);
    box.append(input, eye);
    // Caps Lock: the usual reason a right password "doesn't work"
    const caps = make('span', 'caps-warning', 'Caps Lock is on');
    caps.hidden = true;
    caps.setAttribute('role', 'status');
    input.addEventListener('keyup', event => { caps.hidden = !event.getModifierState?.('CapsLock'); });
    input.addEventListener('blur', () => { caps.hidden = true; });
    label.append(caps);
  }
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

// then = what to do once you're in (default: your profile)
function showLogin(then = () => showProfile(me.username)) {
  setTitle('Log in');
  const name = field('Username');
  const password = field('Password', 'password');
  name.input.autocomplete = 'username';
  name.input.autocapitalize = 'none';  // phones would make "tester" into "Tester"
  name.input.spellcheck = false;
  name.input.maxLength = 20;           // the server's limits
  password.input.maxLength = 200;
  password.input.autocomplete = 'current-password';
  const code = codeField();
  code.label.hidden = true;  // shown when the server asks for it (two-step login is on)
  const enter = async url => {
    let last;
    try {
      ({ last } = await post(url, { username: name.input.value, password: password.input.value,
                                    ...(code.label.hidden ? {} : { code: code.input.value }) }));
    } catch (problem) {
      if (problem.answer?.mfa) {
        code.label.hidden = false;
        lostPhone.hidden = false;
        code.input.value = '';
        code.input.focus();
      }
      throw problem;  // its message says what to do: "Enter the 6-digit code…" or "Wrong code…"
    }
    await refreshMe();
    then();
    // the login before this one: if it wasn't you, someone has your password
    if (last) toast(`Last login: ${deviceName(last.ua)} · ${last.ip || 'address not recorded'} · ${shortDate(last.time)}`);
  };

  const form = makeForm('Log in', [name, password, code], 'Log in', () => enter('/api/login'));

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
  // the phone's number pad can't type a recovery code: switch to letters
  const lostPhone = make('button', 'quiet', 'Lost your phone? Use a recovery code');
  lostPhone.type = 'button';
  lostPhone.hidden = true;
  lostPhone.onclick = () => {
    code.input.inputMode = 'text';
    code.input.autocomplete = 'off';
    code.label.firstChild.textContent = 'Recovery code';
    lostPhone.hidden = true;
    code.input.focus();
  };
  // no email here, so no reset link: say who can help instead of leaving people stuck
  const forgot = make('p', 'soft', 'Forgot your password? Ask whoever runs this server: they can set a new one.');
  form.append(lostPhone, signup, forgot);
  openAccount(form);
}

// --- profile page ---

async function showProfile(username) {
  let profile;
  try {
    profile = await fetchPage('/api/profile/' + encodeURIComponent(username));
  } catch (problem) {
    // only a 404 means it's gone; anything else (server stopped, a crash) is worth another try
    if (problem.message !== '404') {
      setTitle('Not loaded');
      return openAccount(make('p', '', SERVER_DOWN));
    }
    setTitle('Not found');  // not the last page's name
    return openAccount(make('p', '', 'No such user.'));
  }
  if (!profile) return;

  const head = make('div', 'profile-head');
  const avatar = make('img', 'avatar');
  avatar.alt = '';
  if (profile.avatar) avatar.src = '/uploads/' + profile.avatar;
  const names = make('div');
  names.append(make('h2', '', profile.display_name),
               make('p', 'soft', `@${profile.username} · joined ${monthYear(profile.joined)}`));
  head.append(avatar, names, statsLine(profile.collections));
  head.append(profileActions(profile));

  const parts = [head, make('p', 'bio', profile.bio || '')];
  if (profile.mine && profile.recent?.length) parts.push(recentCard(profile.recent));
  if (profile.mine && profile.taste?.length) parts.push(tasteCard(profile.taste));
  parts.push(make('h3', '', profile.mine ? 'Your collections' : 'Collections'), collectionList(profile));
  if (profile.mine) parts.push(newCollectionButton());
  openAccount(...parts);
  go('#user/' + profile.username, profile.display_name);
}

// SQLite writes UTC as "2026-12-18 17:35:18" (no zone): say so, or the browser reads it as local time
function fromSqlite(sqliteTime) {
  return new Date(sqliteTime.replace(' ', 'T') + 'Z');
}

// -> "December 2026"
function monthYear(sqliteTime) {
  return fromSqlite(sqliteTime).toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
}

// -> "22 Dec, 18:35" (your time zone)
function shortDate(sqliteTime) {
  return fromSqlite(sqliteTime).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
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
  if (profile.mine) {
    const edit = make('button', '', 'Edit profile');
    edit.onclick = () => showSettings();
    row.append(edit);
  }
  row.append(shareButton(location.origin + '/#user/' + profile.username));  // anyone can pass a profile on
  return row;
}

// Only you: the works you opened last. Click one: the viewer, with Back to your profile.
function recentCard(works) {
  const card = make('div', 'taste');
  card.append(make('p', 'soft', 'Recently opened'));
  const row = make('div', 'recent-row');
  for (const work of works) {
    const button = make('button', 'recent-work');
    button.title = work.title;
    button.setAttribute('aria-label', 'Open ' + work.title);
    const image = make('img');
    image.alt = '';
    getImages(work).then(images => {
      if (images.small) image.src = images.small;
      else button.remove();  // no picture any more
    }).catch(() => {});
    button.append(image);
    button.onclick = () => {
      viewing = works;
      backTo = () => showProfile(me.username);
      $('account').close();
      openWork(works.indexOf(work));
    };
    row.append(button);
  }
  card.append(row);
  return card;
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
  // you first, then keeping the account safe, then the feed, then your data (and leaving)
  openAccount(back, make('h2', '', 'Settings'),
              editProfileForm(me),
              passwordForm(),
              make('h3', '', 'Two-step login'), mfaSection(),
              make('h3', '', 'Devices logged in'), sessionList(), logoutButton(),
              make('h3', '', 'Recent activity'), activityList(),
              make('h3', '', 'Feed'), hiddenList(), resetFeedButton(),
              make('h3', '', 'Your data'), exportButton(), deleteAccountForm());
  go('#settings', 'Settings');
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
  name.input.maxLength = 60;           // the server's limits
  description.input.maxLength = 300;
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
  const avatar = field('Avatar', 'file');
  name.input.maxLength = 50;
  bio.input.maxLength = 500;
  avatar.input.accept = 'image/*';  // cleanPicture turns what the browser can read into JPEG or PNG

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

  const form = makeForm('Edit profile', [name, bio, avatar], 'Save profile', async () => {
    await post('/api/profile', { display_name: name.input.value, bio: bio.input.value });
    const file = avatar.input.files[0];
    if (file) await postPicture('/api/avatar', file);
    await refreshMe();
    showProfile(profile.username);
  });
  if (profile.avatar) {
    // your face off the site: the file is deleted, not just hidden
    const remove = make('button', 'quiet', 'Remove picture');
    remove.type = 'button';
    remove.onclick = async () => {
      try {
        await post('/api/avatar/remove');
      } catch (problem) {
        return toast(problem.message);
      }
      await refreshMe();
      preview.removeAttribute('src');
      remove.remove();
      toast('Picture removed');
    };
    avatar.label.after(remove);
  }
  return form;
}

function passwordForm() {
  const old = field('Current password', 'password');
  const fresh = field('New password (8+ characters)', 'password');
  old.input.autocomplete = 'current-password';
  fresh.input.autocomplete = 'new-password';
  return makeForm('Change password', [old, fresh], 'Change password', async () => {
    await post('/api/password', { old: old.input.value, new: fresh.input.value });
    old.input.value = fresh.input.value = '';
    toast('Password changed. Other devices are logged out.');  // good news: not in the red error line
  });
}

function deleteAccountForm() {
  const password = field('Type your password to confirm', 'password');
  password.input.autocomplete = 'current-password';
  const form = makeForm('Delete account', [password], 'Delete my account forever', async () => {
    if (!confirm('Delete your account, all your collections and pictures? This cannot be undone.')) return;
    await post('/api/account/delete', { password: password.input.value });
    await refreshMe();
    showLogin();
    toast('Your account and everything in it are deleted');
  });
  form.querySelector('button').classList.add('danger');
  return form;
}

// "Not interested" works, each with a way back. Folded away: most people never need it.
function hiddenList() {
  const details = make('details', 'hidden-works');
  const summary = make('summary', '', 'Works you said "Not interested" to');
  const list = make('ul');
  details.append(summary, list);
  details.ontoggle = async () => {
    if (!details.open) return;
    let works;
    try {
      works = await getJSON('/api/hidden');  // fresh at every open: a failed load gets its retry, new hides show up
    } catch {
      return list.replaceChildren(make('li', 'soft', 'Could not load them. Close and open again to retry.'));
    }
    list.replaceChildren();
    if (!works.length) return list.append(make('li', 'soft', 'None. The feed shows you everything it finds.'));
    for (const work of works) {
      const item = make('li');
      const back = make('button', 'quiet', 'Bring back');
      back.setAttribute('aria-label', 'Bring back ' + work.title);
      back.onclick = async () => {
        try {
          await post('/api/unhide', { art_id: work.id });
          item.remove();
          toast(`“${short(work.title)}” can come back in your feed`);
        } catch (problem) {
          toast(problem.message);
        }
      };
      item.append(make('span', '', short(work.title, 60)), back);
      list.append(item);
    }
  };
  return details;
}

function resetFeedButton() {
  const button = make('button', 'quiet', 'Reset my feed: forget what I opened and hid');
  button.onclick = async () => {
    if (!confirm('Forget every work you opened and every "Not interested"? Your collections stay.')) return;
    try {
      await post('/api/feed/reset');
    } catch (problem) {
      return toast(problem.message);
    }
    button.textContent = 'Feed reset ✓';
    if ($('sort').value === 'foryou') newSearch();
  };
  return button;
}

// your copy of everything stored about you, as a JSON file (the server sends it as a download)
function exportButton() {
  const button = make('button', 'quiet', 'Download my data (JSON)');
  button.onclick = () => { location.href = '/api/export'; };
  return button;
}

// The authenticator app's 6-digit code (the phone's keyboard shows numbers, and can fill it from a text)
function codeField() {
  const code = field('6-digit code from your authenticator app');
  code.input.inputMode = 'numeric';
  code.input.autocomplete = 'one-time-code';
  code.input.maxLength = 20;  // "123 456", or a recovery code "k3j9-x2pq-7mzt"
  return code;
}

// Two-step login: after the password, a code from an app on your phone. A stolen password isn't enough.
function mfaSection() {
  const box = make('div', 'mfa');
  const redraw = async message => {
    await refreshMe();
    box.replaceChildren(...(me.mfa ? whenOn() : whenOff()));
    toast(message);
  };
  const whenOn = () => {
    const password = field('Password', 'password');
    password.input.autocomplete = 'current-password';
    const code = codeField();
    // turning it off needs both: someone with only your session (or only your phone) can't
    const form = makeForm('', [password, code], 'Turn off two-step login', async () => {
      await post('/api/mfa/disable', { password: password.input.value, code: code.input.value });
      await redraw('Two-step login is off');
    });
    form.querySelector('button').classList.add('danger');
    // same password and code, other button: 8 new recovery codes (the old ones stop working)
    const renew = make('button', 'quiet', 'Get new recovery codes instead');
    renew.type = 'button';
    renew.onclick = async () => {
      try {
        const { recovery } = await post('/api/mfa/codes', { password: password.input.value, code: code.input.value });
        await redraw('New recovery codes: the old ones no longer work');
        box.prepend(recoveryCard(recovery));
      } catch (problem) {
        form.querySelector('.error').textContent = problem.message;
      }
    };
    form.append(renew);
    const left = make('p', me.recovery_left < 3 ? 'error' : 'soft',  // running out: say it in red
      `${me.recovery_left} recovery code${me.recovery_left === 1 ? '' : 's'} left. Type your password and the app's code below for new ones.`);
    return [make('p', '', 'On: logging in asks for a code from your authenticator app.'), left, form];
  };
  const whenOff = () => {
    // your password first: a stolen session must not turn it on with the thief's phone (you'd be locked out)
    const password = field('Password', 'password');
    password.input.autocomplete = 'current-password';
    const start = makeForm('', [password], 'Turn on two-step login', async () => {
      const setup = await post('/api/mfa/start', { password: password.input.value });
      const key = make('code', 'mfa-key', setup.secret.match(/.{1,4}/g).join(' '));
      const link = make('a', '', 'On this phone? Add it to your app');
      link.href = setup.uri;  // otpauth://… opens the authenticator app
      const code = codeField();
      const form = makeForm('', [code], 'Turn on', async () => {
        const { recovery } = await post('/api/mfa/confirm', { code: code.input.value });
        await redraw('Two-step login is on');
        box.prepend(recoveryCard(recovery));
      });
      box.replaceChildren(
        make('p', '', 'In your authenticator app (Aegis, Google Authenticator, 1Password…), add an account with this key, then type the code it shows:'),
        key, link, form);
      code.input.focus();
    });
    return [make('p', 'soft', 'Off: your password alone logs you in.'), start];
  };
  box.append(...(me.mfa ? whenOn() : whenOff()));
  return box;
}

// Shown once, right after turning two-step login on: the way back in without the phone
function recoveryCard(codes) {
  const card = make('div', 'taste');
  const list = make('code', 'mfa-key recovery-codes', codes.join('\n'));
  const copy = make('button', '', 'Copy the codes');
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(codes.join('\n'));
      copy.textContent = 'Copied ✓';
    } catch {
      copy.textContent = 'Select them and copy';  // no clipboard here: the box selects all on click
    }
  };
  card.append(make('p', '', 'Recovery codes: if you lose your phone, each one works once instead of the app’s code. Save them somewhere safe now (a password manager): they won’t be shown again.'),
              list, copy);
  return card;
}

// Your devices logged in now. One you don't know means someone has your password:
// log it out here, then change the password (that logs out every other device too).
function sessionList() {
  const list = make('ul', 'session-list');
  list.setAttribute('aria-label', 'Devices logged in');
  getJSON('/api/sessions').then(sessions => {
    for (const session of sessions) {
      const item = make('li');
      item.append(make('span', '', `${deviceName(session.ua)} · ${session.ip || 'address not recorded'} · active ${shortDate(session.seen)}`));
      if (session.current) {
        item.append(make('span', 'soft', 'This device'));
      } else {
        const end = make('button', 'quiet', 'Log out');
        end.setAttribute('aria-label', `Log out ${deviceName(session.ua)}, ${session.ip || ''}`);  // which one, for screen readers
        end.onclick = async () => {
          try {
            await post(`/api/sessions/${session.id}/end`);
          } catch (problem) {
            return toast(problem.message);
          }
          item.remove();
          toast('That device is logged out');
        };
        item.append(end);
      }
      list.append(item);
    }
  }).catch(() => list.append(make('li', 'soft', 'Could not load your devices.')));
  return list;
}

// your account's last logins, wrong passwords and changes (from the server's audit log)
const ACTIVITY_TEXT = {
  signup: 'Account created', login: 'Logged in', login_failed: 'Wrong password', mfa_failed: 'Wrong app code',
  login_throttled: 'Too many wrong tries: paused a minute', recovery_code_used: 'Logged in with a recovery code',
  password_changed: 'Password changed', password_change_failed: 'Wrong current password',
  mfa_enabled: 'Two-step login turned on', mfa_disabled: 'Two-step login turned off',
  mfa_change_failed: 'Two-step login not changed (refused)',
  account_delete_failed: 'Wrong password (delete account)',
  session_ended: 'A device was logged out', logout_everywhere: 'Logged out everywhere',
  data_exported: 'Data downloaded', admin_reset_2fa: 'Two-step login reset by the admin',
  admin_reset_password: 'Password reset by the admin', admin_reset_sessions: 'Logged out everywhere by the admin', recovery_codes_renewed: 'New recovery codes',
  recovery_codes_failed: 'Wrong password or code (new recovery codes)',
  session_new_ip: 'Device moved to a new address',
};
const WARNING_EVENTS = ['login_failed', 'mfa_failed', 'login_throttled', 'password_change_failed', 'recovery_codes_failed'];

function activityList() {
  const list = make('ul', 'session-list activity-list');
  list.setAttribute('aria-label', 'Recent activity');
  getJSON('/api/activity').then(events => {
    if (!events.length) return list.append(make('li', 'soft', 'Nothing yet.'));
    for (const event of events) {
      const item = make('li');
      const text = make('span');
      text.append(make('b', WARNING_EVENTS.includes(event.event) ? 'warning' : '', ACTIVITY_TEXT[event.event] || event.event),
                  ` · ${deviceName(event.ua)} · ${event.ip || 'no address'}${event.new_ip ? ' (new)' : ''} · ${shortDate(event.time)}`);
      item.append(text);
      list.append(item);
    }
    if (events.some(event => WARNING_EVENTS.includes(event.event))) {
      list.append(make('li', 'soft', 'Wrong passwords you didn’t type? Someone is guessing: use a long password, and turn on two-step login.'));
    }
  }).catch(() => list.append(make('li', 'soft', 'Could not load your activity.')));
  return list;
}

// "Mozilla/5.0 (Macintosh; Intel Mac OS X …) … Chrome/131 Safari/537" -> "Chrome on Mac"
function deviceName(ua) {
  if (!ua) return 'Unknown browser';
  const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\/|FxiOS/.test(ua) ? 'Firefox'
    : /Chrome\/|CriOS/.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari'
    : ua.split(/[\s/]/)[0];  // a script: "curl", "python-requests"
  const system = /iPhone|iPad/.test(ua) ? 'iPhone' : /Android/.test(ua) ? 'Android'  // before Mac: iPhones say "like Mac OS X"
    : /Mac OS X/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : '';
  return system ? `${browser} on ${system}` : browser;
}

function logoutButton() {
  const button = make('button', 'quiet', 'Log out');
  button.onclick = async () => {
    try {
      await post('/api/logout');
      await refreshMe();
    } catch (problem) {
      return toast(problem.message);
    }
    showLogin();
    toast('Logged out');
  };
  // someone else may be logged in as you (a shared computer, a stolen cookie): end every session
  const everywhere = make('button', 'quiet', 'Log out everywhere');
  everywhere.onclick = async () => {
    if (!confirm('Log out on every device, this one too?')) return;
    try {
      await post('/api/logout/all');
    } catch (problem) {
      return toast(problem.message);
    }
    await refreshMe();
    showLogin();
    toast('Logged out everywhere');
  };
  const row = make('div', 'session-buttons');
  row.append(button, everywhere);
  return row;
}

// --- one collection ---

async function showCollection(id) {
  let collection;
  try {
    collection = await fetchPage('/api/collections/' + id);
  } catch (problem) {
    // only a 404 means it's gone; anything else (server stopped, a crash) is worth another try
    if (problem.message !== '404') {
      setTitle('Not loaded');
      return openAccount(make('p', '', SERVER_DOWN));
    }
    setTitle('Not found');  // not the last page's name
    return openAccount(make('p', '', 'This collection is gone.'));
  }
  if (!collection) return;
  go('#collection/' + id, collection.name);
  // after a change; not if you left during it (a long upload): that would pull you back here
  const reload = async () => {
    if ($('account').open && location.hash === '#collection/' + id) await showCollection(id);
  };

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
    backTo = () => showCollection(id);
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
  miniWatcher.disconnect();  // the last wall's cards are gone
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
              ...(canMove ? [make('p', 'hint', (matchMedia('(hover: none)').matches  // touch screens can't drag
                ? 'Use ← → on a work to change the order.' : 'Drag works to change their order.') +
                ' The first one is the cover.')] : []),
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
    image.alt = work.isPicture ? (work.picture.title || `Uploaded picture ${work.position}`) : work.title;  // a number: several have no caption
    image.loading = 'lazy';
    image.draggable = false;  // drag the whole card, not just the picture
    miniWatcher.observe(card);  // its picture, when it's near the screen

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
          move.setAttribute('aria-label', `${label}: ${image.alt}`);  // every card has these: say which work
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
      remove.setAttribute('aria-label', 'Remove ' + image.alt);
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
  input.setAttribute('aria-label', `Caption of uploaded picture ${work.position}`);  // one box per picture: say which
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
  input.accept = 'image/*';
  input.multiple = true;
  const text = make('span', '', 'Drop your pictures here, or click to choose');
  const hint = make('span', 'soft', 'Photos and pictures. Big ones are made smaller, and their hidden data (like the GPS place) removed.');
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
    try {
      await post(`/api/collections/${collection.id}/delete`);
    } catch (problem) {
      return toast(problem.message);
    }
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
  $('login-to-save').hidden = Boolean(me);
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

const saving = new Set();  // "work/collection" with a request on its way
$('save').onclick = async () => {
  // no collection yet (a new account) or "+ New collection…" picked: make one, then save there
  if ($('save-to').value === 'new') return $('save-to').onchange();
  const work = shown()[current];
  const cid = Number($('save-to').value);
  const key = work && work.id + '/' + cid;
  // one at a time: a double click's two requests could arrive in the other order
  if (!work || !cid || saving.has(key)) return;
  const saved = isSavedHere(work);
  const mark = on => {
    if (!me) return;  // logged out meanwhile
    me.saved[work.id] = (me.saved[work.id] || []).filter(other => other !== cid).concat(on ? cid : []);
    paintSave();
  };
  // change the button at once, then tell the server (and undo the change if it says no)
  mark(!saved);
  saving.add(key);
  saveCount++;
  try {
    await post(`/api/collections/${cid}/${saved ? 'unart' : 'art'}`, { art_id: work.id });
    mark(!saved);  // again: me may have been read just before the server had it
  } catch (problem) {
    mark(saved);  // here first: with the server away, refreshMe can't
    toast(problem.message);
    refreshMe().catch(() => {});  // maybe the collection was deleted on another device
  } finally {
    saving.delete(key);
    saveCount++;
  }
};

// A short message at the bottom, with an optional button (Undo). It goes in the full-screen part or
// the open dialog, because everything outside them can't be seen or clicked.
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
      Promise.resolve(action.run()).catch(problem => toast(problem.message));  // an Undo that fails says so
    };
    box.append(button);
  }
  const host = document.fullscreenElement || [...document.querySelectorAll('dialog[open]')].pop() || document.body;
  host.append(box);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.remove(), action ? 10000 : 5000);  // more time to reach Undo
}

// logged out in the viewer: log in, then come straight back to this work, ready to save it
$('login-to-save').onclick = () => {
  const list = viewing;
  const position = current;
  backTo = null;  // closing the viewer must not reopen a collection over the login page
  $('viewer').close();
  showLogin(() => {
    $('account').close();
    viewing = list;
    openWork(position);
  });
};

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
  toast(`You won't see “${short(work.title)}” again`, {
    label: 'Undo',
    run: () => post('/api/unhide', { art_id: work.id }).then(() => toast('It can come back in your feed')),
  });
};

$('account-button').onclick = () => (me ? showProfile(me.username) : showLogin());
$('account-close').onclick = () => $('account').close();
// closing the account page: the address goes back to the plain gallery
$('account').addEventListener('close', () => {
  leavePage();
  if ($('viewer').open) return;  // opening a work from a collection: the viewer has the address and the tab now
  if (location.hash) history.pushState(null, '', location.pathname + location.search);
  setTitle();
});

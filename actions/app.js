// CONTENTS
//   1. Settings and state
//   2. Small helpers
//   3. Grid: show the works
//   4. Loading: ask the server for more works
//   5. Viewer: one work, big
//   6. Slideshow
//   7. Buttons and events
//   8. Start


// ========== 1. SETTINGS AND STATE ==========

const SLIDE_TIME = 8000;       // milliseconds per slide
const TYPING_PAUSE = 300;      // wait this long after typing before searching
const LOAD_AHEAD = 900;        // pixels before the bottom where we load more
const MAX_OTHER_VIEWS = 11;
const BATCH_SIZE = 10;         // most works per /api/images request: small = images appear sooner
const BATCH_WAIT = 30;         // milliseconds to wait for more works before sending

let works = [];                // every work loaded so far
let offset = 0;                // where the next page starts
let total = 0;                 // how many works match the search
let loading = false;
let waitingIds = new Map();    // work id -> list of {resolve, reject} waiting for its images
let batchTimer = null;         // null = no batch is scheduled
let searchNumber = 0;          // goes up at each new search, to ignore old answers
let seed = newSeed();          // same seed = same shuffle order

let current = -1;              // position of the work open in the viewer
let direction = 1;             // 1 = forward, -1 = backward
let slideTimer = null;         // null = slideshow is off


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

async function getJSON(url) {
  const response = await fetch(url);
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
// The work waits in waitingIds; sendBatch() asks for all the waiting works at once.
function getImages(work) {
  if (!work.images) {
    work.images = new Promise((resolve, reject) => {
      // save resolve/reject: sendBatch() calls them later, when the answer is here
      if (!waitingIds.has(work.id)) waitingIds.set(work.id, []);
      waitingIds.get(work.id).push({ resolve, reject });

      if (waitingIds.size >= BATCH_SIZE) sendBatch();                      // full: send now
      else if (!batchTimer) batchTimer = setTimeout(sendBatch, BATCH_WAIT); // else soon
    }).catch(error => {
      work.images = null;      // failed: allow another try later
      throw error;
    });
  }
  return work.images;
}

// Ask the server for every waiting work in ONE request, then answer each one.
async function sendBatch() {
  clearTimeout(batchTimer);
  batchTimer = null;
  const batch = waitingIds;
  waitingIds = new Map();      // the next works start a new list

  let answer = {};
  try {
    answer = await getJSON('/api/images?ids=' + [...batch.keys()].join(','));
  } catch {
    // the whole request failed: every work below gets rejected
  }
  for (const [id, askers] of batch) {
    for (const asker of askers) {
      if (answer[id]) asker.resolve(answer[id]);       // found: the buzzer rings
      else asker.reject(new Error('no image info'));   // null (Met failed) or missing
    }
  }
}


// ========== 3. GRID ==========

// Load a card's image only when the card gets close to the screen.
  const cardWatcher = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        cardWatcher.unobserve(entry.target);
        showCardImage(entry.target);
      }
    }, { rootMargin: '500px' });

function addCard(work) {
  const card = make('button', 'work');
  const frame = make('span', 'frame');
  const label = make('span', 'label');

  label.append(
    make('b', '', work.title),
    make('span', '', makerOf(work)),
    make('span', '', work.date),
  );
  card.append(frame, label);

  card.work = work;
  card.onclick = () => openWork(works.indexOf(work));

  $('grid').append(card);
  cardWatcher.observe(card);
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
    image.onload = () => image.classList.add('loaded');
    image.onerror = () => removeCard(card);
    image.src = images.small;
    frame.append(image);
  } catch {
    frame.append(make('span', '', 'Image did not load'));
  }
}

// No picture: hide the work.
function removeCard(card) {
  card.work.gone = true;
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
    const page = await getJSON(searchURL());
    if (isOld()) return;

    total = page.total;
    offset += page.page;
    works.push(...page.items);
    page.items.forEach(addCard);

    $('count').textContent = total.toLocaleString() + (total === 1 ? ' work' : ' works');
    $('message').textContent = endMessage();
  } catch {
    if (!isOld()) {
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

// Empty the grid and search again.
function newSearch() {
  searchNumber++;
  loading = false;
  works = [];
  offset = 0;
  total = 0;
  cardWatcher.disconnect();
  $('grid').replaceChildren();
  window.scrollTo(0, 0);
  loadMore();
}


// ========== 5. VIEWER ==========

async function openWork(position) {
  const work = works[position];
  if (!work) return;

  current = position;
  if (!$('viewer').open) $('viewer').showModal();

  showText(work);
  $('other-views').replaceChildren();
  $('big-image').removeAttribute('src');
  $('detail-status').textContent = '';
  resetZoom();                 // in zoom.js
  $('big-image').alt = work.title;

  let images = null;
  try {
    images = await getImages(work);
  } catch {
    // handled just below: no images
  }

  // The user moved on while we were waiting.
  if (current !== position || works[position] !== work || !$('viewer').open) return;

  if (!images || !images.small) {
    work.gone = true;
    goTo(direction);           // nothing to show: skip it
    return;
  }
  showBigImage(work, images);
  showOtherViews(images);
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

  const stillHere = () => works[current] === work && bigImage.src === images.small;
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
  while (works[position]?.gone) position += step;

  if (position >= works.length && offset < total) {
    await loadMore();
    while (works[position]?.gone) position++;
  }

  if (works[position]) openWork(position);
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
};

$('viewer').onkeydown = event => {
  if (event.key === 'ArrowRight') goTo(1);
  if (event.key === 'ArrowLeft') goTo(-1);
};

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

fillDepartments().catch(() => {});   // the page still works without this menu
loadMore();

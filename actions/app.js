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
const SLOW_SLIDE = 30000;      // ms: a picture that isn't here by then is skipped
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
let pageHash = '';             // the address of the account page that's open ('' = none, or it's out of date)

// The list the viewer walks through: a collection, or the grid's works.
function shown() {
  return viewing || works;
}


// ========== 2. SMALL HELPERS ==========

function $(id) {
  return document.getElementById(id);
}

// a copy of the icon in one of the page's buttons
function iconOf(id) {
  return $(id).querySelector('svg').cloneNode(true);
}

function newSeed() {
  return 1 + Math.floor(Math.random() * 900000);
}

// Create an element:  make('span', 'label', 'some text')
function make(tag, className = '', text = '') {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  if (tag === 'button') element.type = 'button';  // else it sends the form it's in: only makeForm()'s own button may
  return element;
}

const SERVER_DOWN = t('Could not reach the local server. Is server.py still running?');

async function getJSON(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(response.status);
  return response.json();
}

function makerOf(work) {
  return work.artist || work.culture || work.department;
}

const NEXT_PLACE = /, (?![^(]*\)|[a-z\d])/;  // "Greek, Attic" is two places, "India (Gujarat, Patan)" one. Like server.py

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
    showMiniPicture(target);
  }
}, { root: $('account'), rootMargin: '700px 0px' });

async function showMiniPicture(card, tries = 1) {
  const images = await getImages(card.work).catch(() => null);
  if (images && !images.small) return;
  const ready = images && await loadPicture(images.small);  // the plate keeps its room until the picture can take it over
  if (!ready) {  // Met busy or no network: try again, waiting longer each time
    setTimeout(() => card.isConnected && showMiniPicture(card, tries + 1), tries * RETRY_AFTER);
    return;
  }
  rememberShape(card.work, ready);
  const picture = card.querySelector('img');
  picture.style.aspectRatio = '';
  picture.src = images.small;
}

// Masonry: each card spans as many 8px grid rows as it is tall (+ the gap under it).
// The gallery is one wall, a collection's page is another.
const CARD_GAP = 48;           // px under each work
const COLUMN_MIN = 250;        // px
const MAX_COLUMNS = 6;         // a very wide screen shows bigger works, not more of them
const LABEL_HEIGHT = 100;      // px, about: only to guess a card's height before it's drawn

function makeWall(grid) {
  let columns = [];            // how many rows each column is long

  // runs when a card is first drawn, when its picture loads, and when the window resizes
  const sizer = new ResizeObserver(entries => {
    for (const entry of entries) setHeight(entry.target, entry.borderBoxSize[0].blockSize);
    pack();
  });

  function setHeight(card, height) {
    card.rows = Math.ceil((height + (card.isTitle ? 12 : CARD_GAP)) / 8);  // round UP: else the next card overlaps it
  }

  // Each card gets its column once, the shortest one then. Left to the browser, one picture
  // loading sent the cards after it to other columns: the wall kept reshuffling under your eyes.
  function place(cards) {
    for (const card of cards) {
      if (card.isTitle) {  // the title of a room: all the width, and the next ones start under it
        columns.fill(Math.max(...columns) + card.rows);
        continue;
      }
      card.column = columns.indexOf(Math.min(...columns));
      columns[card.column] += card.rows;
    }
  }

  // Stack every column from the top. (The browser can do it too, "grid-auto-flow: dense",
  // but took 18 ms each time with 1,500 cards: a dropped frame per picture.)
  function pack() {
    columns.fill(0);
    for (const card of grid.children) {
      if (card.isTitle) {
        const top = Math.max(...columns);
        card.style.gridArea = card.spot = `${top + 1} / 1 / span ${card.rows} / -1`;
        columns.fill(top + card.rows);
        continue;
      }
      const spot = `${columns[card.column] + 1} / ${card.column + 1} / span ${card.rows}`;
      if (card.spot !== spot) card.style.gridArea = card.spot = spot;
      columns[card.column] += card.rows;
    }
  }

  // How many columns fit now. Gives their width.
  function countColumns() {
    const style = getComputedStyle(grid);
    const gap = parseFloat(style.columnGap) || 0;  // "normal" while style.css is on its way: Safari can start us before it
    const room = grid.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) + gap;
    // a collection on a phone: two in a row (8.5rem: with very big letters, one)
    const least = grid !== $('grid') && room < 2 * COLUMN_MIN ? 8.5 * parseFloat(getComputedStyle(document.documentElement).fontSize) : COLUMN_MIN;
    const count = Math.min(MAX_COLUMNS, Math.max(1, Math.floor(room / (least + gap))));
    if (count !== columns.length) {  // everyone gets a new place
      grid.style.gridTemplateColumns = `repeat(${count}, minmax(0, 1fr))`;
      columns = Array(count);
      placeAgain();
    }
    return room / count - gap;
  }
  new ResizeObserver(() => grid.clientWidth && countColumns()).observe(grid);

  function placeAgain() {
    columns.fill(0);
    place(grid.children);
    pack();
  }

  return {
    // put new cards at the end
    add(cards) {
      const width = countColumns();
      for (const card of cards) {
        if (card.isTitle) {
          setHeight(card, 60);
          continue;
        }
        const lines = card.work.poem ? 5 + Math.min(14, card.work.poem.body.split('\n').length) : 0;  // its margins, title, author and lines, 26px each
        const art = card.querySelector('.frame') ? width * (shapeOf(card.work) || 1.25) + LABEL_HEIGHT : card.work.poem ? 0 : 150;  // a poem alone has none
        const height = art + lines * 26;
        card.style.containIntrinsicHeight = `auto ${height}px`;  // while the browser skips it (style.css)
        setHeight(card, height);
      }
      place(cards);
      grid.append(...cards);
      pack();
      cards.forEach(card => sizer.observe(card));
    },
    remove(card) {
      sizer.unobserve(card);
      card.remove();
      pack();
    },
    clear() {
      sizer.disconnect();
      grid.replaceChildren();
      columns.fill(0);
    },
    // the cards are in another order now: they glide to their new places.
    // held = the one you're moving: the page scrolls with it, so its button stays under your finger
    // (or the next tap would move the work that took its place)
    reorder(held) {
      const cards = [...grid.children];
      cards.forEach(card => { card.style.animation = 'none'; });  // moving a card would replay its entrance
      const before = cards.map(card => [card.offsetLeft, card.offsetTop]);
      placeAgain();
      const page = $('account');
      const scrolled = page.scrollTop;
      if (held) page.scrollTop += held.offsetTop - before[cards.indexOf(held)][1];
      const shift = page.scrollTop - scrolled;
      if (calm.matches) return;
      const near = top => Math.abs(top - page.scrollTop) < 2 * innerHeight;  // the others: nobody sees them move
      cards.forEach((card, i) => {
        if (!near(card.offsetTop) && !near(before[i][1] + shift)) return;
        const x = before[i][0] - card.offsetLeft;
        const y = before[i][1] - card.offsetTop + shift;
        if (x || y) card.animate([{ transform: `translate(${x}px, ${y}px)` }, { transform: 'none' }], { ...FLIGHT, duration: 350 });
      });
    },
    isOneColumn: () => columns.length === 1,
  };
}

// What this browser remembers. Storage blocked or full: only this visit remembers.
function kept(key, store = 'localStorage') {
  try {
    return JSON.parse(window[store].getItem(key));
  } catch {
    return null;
  }
}
function keep(key, value, store = 'localStorage') {
  try {
    window[store].setItem(key, JSON.stringify(value));
  } catch { /* blocked or full */ }
}

const calm = matchMedia('(prefers-reduced-motion: reduce)');
const FLIGHT = { duration: 480, easing: 'cubic-bezier(.32, .72, 0, 1)' };  // --ease in style.css
const gallery = makeWall($('grid'));

// The shape (height / width) of every picture seen, kept in this browser: next time
// its card has the right height from the start, and nothing moves when it loads.
const MAX_SHAPES = 5000;
const shapes = new Map(kept('shapes') || []);
let shapesTimer = null;

function rememberShape(work, image) {
  const shape = Math.round(image.naturalHeight / image.naturalWidth * 1000) / 1000;
  if (!shape || shapes.get(work.id) === shape) return;
  shapes.set(work.id, shape);
  clearTimeout(shapesTimer);
  shapesTimer = setTimeout(() => keep('shapes', [...shapes].slice(-MAX_SHAPES)), 1000);
}

// A picture not seen yet: a flat work's size, "(73.2 × 93.4 cm)", height first, is its shape too. Not a thing with
// three measures: its photo has air around it, and the usual 4:5 is closer (measured on 966 works).
// -> height / width, or undefined
function shapeOf(work) {
  if (shapes.has(work.id)) return shapes.get(work.id);
  const flat = work.dimensions?.match(/\(([\d.]+)(?: cm)? ?[x×] ?([\d.]+) ?(?:cm)?(?! ?(?:cm)? ?[x×\d.])/);
  const shape = flat && flat[1] / flat[2];
  return shape > 0 && shape < Infinity ? Math.min(Math.max(shape, .4), 2.2) : undefined;  // a long scroll is often shown in part
}

function makeCard(work) {
  const card = make('button', 'work');
  const frame = make('span', 'frame');
  const label = make('span', 'label');

  label.append(
    make('b', '', work.title),
    make('span', '', work.artist || work.culture ? makerOf(work) : t(work.department || '')),
    make('span', '', dateText(work.date)),
  );
  if (work.reason) label.append(make('span', 'reason', fromServer(work.reason)));  // feed: why it's here
  card.append(frame, label);
  if (work.poem) card.append(cardPoem(work.poem));
  const shape = shapeOf(work);
  if (shape) frame.style.aspectRatio = 1 / shape;

  card.work = work;
  card.onclick = () => openWork(works.indexOf(work), card.querySelector('img'));

  return card;
}

// In the feed: a poem, a picture, a collection, a song or a book someone shares. Not a work: the viewer and the slideshow don't walk
// through these, a click opens its own page. In "works" they would need an exception everywhere
function madeCard({ what, id, title, text, cut, kind, file, collection, maker, about, username, display_name }) {
  const card = make('button', 'work made');
  card.by = username;
  card.what = what;
  card.work = { id: `${what}-${id}`, title: title || t('Picture') };
  if (SHELF[what]) {  // a song or a book: on the profile of whoever likes it
    const box = make('span', 'card-poem');
    const name = make('b', '', title);
    name.dir = 'auto';
    box.append(make('span', 'kind', SHELF[what].name + (maker ? t` by ${maker}` : '')), name);
    if (text) box.append(make('span', 'note', short(text, 200)));
    box.append(make('span', 'by', what === 'recording' ? t`Shared by ${display_name}` : t`Liked by ${display_name}`));
    if (about) {  // the work it goes with
      card.append(make('span', 'frame'));
      card.work.images = getImages({ id: about });
    }
    card.append(box);
    card.onclick = () => showThing(username, id);
    if (what === 'recording') {
      box.firstChild.prepend(iconOf('play'), $('play').querySelector('.when-on').cloneNode(true));
      Object.assign(card, { file, title_: title, by_: display_name });
      sayPlaying([card]);
      card.onclick = () => playHere({ title, file }, username, id);
    }
    return card;
  }
  if (what === 'poem') {
    card.work.poem = { title, body: text, cut, kind, display_name };
    card.append(cardPoem(card.work.poem));
    card.onclick = () => showPoem(id);
    return card;
  }
  const [, type, key] = what === 'pic' ? ['', 'pic', file] : file.match(/^(\w+):(.*)$/);
  if (type === 'pic') card.work.images = Promise.resolve(uploaded(key));
  else card.work.images = getImages({ id: Number(key) });
  const label = make('span', 'label');
  const name = make('b', '', card.work.title);
  name.dir = 'auto';
  label.append(name, make('span', '', t`by ${display_name}`),
    make('span', 'reason', what === 'pic' ? t`A picture in “${short(text)}”` : t('A collection')));
  card.append(make('span', 'frame'), label);
  card.onclick = () => showCollection(collection);
  return card;
}

// The work of the day: nobody here had said anything about it
function dayCard(work) {
  const { id, title, artist, culture } = work;
  const card = make('button', 'work day');
  card.day = work;
  card.work = { id: `day-${id}`, title, images: getImages({ id }) };
  const label = make('span', 'label');
  const name = make('b', '', title);
  label.append(make('span', 'kind', t('The work of the day')), name);
  if (artist || culture) label.append(make('span', '', makerOf(work)));
  label.append(make('span', 'reason'));
  card.append(make('span', 'frame'), label);
  sayDay(card);
  card.onclick = () => {
    viewing = [work];
    openWork(0, card.querySelector('img'));
  };
  return card;
}

// Who answered it, and with what poem: not someone you blocked
function sayDay(card) {
  const { first, poem } = card.day;
  card.querySelector('.reason').textContent = first && !me?.blocked.includes(first.username) ? t`${first.display_name} was the first here to answer it`
    : first ? t('Answered today, for the first time') : t('Nobody here has answered it yet. Be the first: a poem, a song, a few words.');
  card.querySelector('.card-poem')?.remove();
  if (poem && !me?.blocked.includes(poem.username)) card.append(cardPoem(poem));
}

// You come back to the wall: you may have been the first
async function refreshDay() {
  const card = $('grid').querySelector('.day');
  const day = card && await getJSON('/api/day').catch(() => null);
  if (day?.id !== card?.day.id) return;  // past midnight: at the next opening
  if (day) sayDay(Object.assign(card, { day }));
}

// made = what people made, each before the work at its place "at"
function addCards(works, made = [], day) {
  const here = new Set([...$('grid').children].map(card => card.work.id));  // someone added a poem while you scroll: the pages shift
  const cards = works.map(makeCard);
  for (const thing of [...made].reverse()) {  // the last first: the places of the others stay right
    const card = madeCard(thing);
    if (!here.has(card.work.id)) cards.splice(thing.at, 0, card);
  }
  if (day) cards.unshift(dayCard(day));
  gallery.add(cards);
  cards.forEach(card => card.querySelector('.frame') && cardWatcher.observe(card));
  hideBlocked();
}

// The wall is the same for everyone, so the page takes away what the people you blocked made
function hideBlocked() {
  const today = $('grid').querySelector('.day');
  if (today) sayDay(today);
  if (!me?.blocked.length) return;
  for (const card of [...$('grid').children]) {
    if (me.blocked.includes(card.by)) gallery.remove(card);
    else if (me.blocked.includes(card.work.poem?.username)) {
      card.work.poem = undefined;
      card.querySelector('.card-poem').remove();
      repaintPoem(card.work.id).then(() => {  // someone else's about the same work, if there is one
        if (card.work.poem || !card.isConnected || !$('sort').value.startsWith('poems')) return;
        card.work.gone = true;
        gallery.remove(card);
        const left = total - works.filter(work => work.gone).length;
        $('count').textContent = plural(left, 'work');
        if (!left) showEnd();
      });
    }
  }
}

let missed = 0;  // pictures that failed since the last one that came
function sayPictures(came, count = 1) {
  missed = came ? 0 : missed + count;
  const text = missed < 3 ? '' : t('The pictures come from the Met, and its site is slow or not answering.');
  if ($('no-pictures').textContent !== text) $('no-pictures').textContent = text;
}

async function showCardImage(card) {
  const frame = card.querySelector('.frame');
  try {
    const images = await getImages(card.work);
    if (!images.small) {
      if (SHELF[card.what]) frame.remove();  // a song says enough without a picture
      else removeCard(card);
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
    let limit;
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => {
        image.remove();
        reject(new Error('picture did not load'));
      };
      limit = setTimeout(sayPictures, 30000, false, 3);  // slow, or a server that takes the call and never answers: one is enough to say so
    }).finally(() => clearTimeout(limit));
    sayPictures(true);
    rememberShape(card.work, image);
    frame.style.aspectRatio = '';  // the picture itself gives the height now
    image.classList.add('loaded');
  } catch {
    // Met busy or no network: keep the breathing plate and try again later (twice), then say so
    card.tries = (card.tries || 0) + 1;
    sayPictures(false);
    if (card.tries <= 2) {
      setTimeout(() => card.isConnected && showCardImage(card), card.tries * RETRY_AFTER);
      return;
    }
    frame.append(make('span', '', t('Image did not load')));
  }
}

// No picture: hide the work.
function removeCard(card) {
  card.work.gone = true;
  gallery.remove(card);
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

// The server is away: say so once, and leave it there through the retries
const saysDown = () => $('message').textContent.includes(SERVER_DOWN);
function showDown() {
  if (saysDown()) return;
  $('message').replaceChildren(
    ...(works.length ? [] : [make('h2', '', t('The gallery did not load'))]),
    make('p', '', SERVER_DOWN),
    make('p', '', t('It carries on by itself when the server is back.')));
}

async function loadMore() {
  const reachedEnd = offset > 0 && offset >= total;
  if (loading || reachedEnd) return;

  loading = true;
  const mySearch = searchNumber;
  const isOld = () => mySearch !== searchNumber;
  if (!saysDown()) $('message').textContent = t('Loading…');
  if (offset === 0) showPeople(isOld);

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
    addCards(fresh, page.made, page.day);
    if (offset === page.page && $('sort').value === 'following') sayWallSeen();

    const learning = $('sort').value === 'foryou' && !page.taste && !$('search').value.trim();  // nothing to learn from yet
    $('count').textContent = page.taste ? t`For you · because you like ${page.taste.slice(0, 5).join(', ')}`
      : $('sort').value === 'following' ? total ? t('From the people you follow') : ''
      : learning ? ''  // explainFeed() says it, where everyone sees it
        : plural(total, 'work') + (widening === 'did' && $('sort').value === 'best' && works[0]?.highlight ? t(' · highlights first') : '');
    if (offset === page.page) {  // the first page knows it, for all the others
      showTheme(page.theme);
      showDetail(page.detail);
      $('today').hidden = !page.theme || $('sort').value !== 'best' || Boolean($('search').value.trim());
    }
    if (learning && offset === page.page) explainFeed();
    if ($('sort').value === 'following') endOfFollowing(isOld);
    else showEnd(page.meant, page.wider, page.withheld);
  } catch {
    if (!isOld()) {
      if (offset === 0) clearGrid();
      showDown();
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

// You searched for someone's name: who they are, their public pictures and poems, above the art
async function showPeople(isOld) {
  const q = $('search').value.trim();
  const found = q ? await getJSON('/api/people?' + new URLSearchParams({ q }), searchAbort.signal).catch(() => []) : [];
  if (isOld()) return;
  $('people').hidden = !found.length;
  $('people').replaceChildren(...found.map(({ username, display_name, avatar, pics, poems }) => {
    const box = make('article');
    const who = make('button', 'quiet person');
    const name = make('span', '', display_name);
    name.append(make('span', 'soft', '@' + username));
    who.append(makeAvatar('avatar', avatar), name);
    who.onclick = () => showProfile(username);
    const things = make('div', 'things');
    for (const pic of pics) {
      const open = make('button', 'pic');
      const image = makeAvatar('', pic.filename);
      image.alt = t`${pic.title || t('Picture')}, in ${pic.name}`;
      open.append(image);
      open.onclick = () => showCollection(pic.collection);
      things.append(open);
    }
    for (const poem of poems) {
      const open = make('button', 'poem-link');
      open.append(make('b', '', poem.title), make('span', 'first-line', poem.start.trim().split('\n')[0]), make('span', 'soft', kindName(poem)));
      open.onclick = () => showPoem(poem.id);
      things.append(open);
    }
    box.append(who, things);
    return box;
  }));
}

// "For you" with nothing to learn from yet is a shuffle: say how to change that
async function explainFeed() {
  if (!me) await refreshMe().catch(() => {});  // the page just opened: it may not know you yet
  if (me) return toast(t('For you learns from what you open and save. For now, a shuffle.'));
  toast(t('Log in, and For you learns what you like. For now, a shuffle.'), {
    label: t('Log in'),
    run: async () => showLogin(() => {  // then back to the feed, now yours
      $('account').close();
      newSearch();
    }),
  });
}

// Under the last work: that's all, and a button to see more (instead of telling you which filter to go and change).
// meant = your search with its spelling put right, when it found (nearly) nothing
// wider = when it found nothing: how many works there are outside the highlights (hl), or without any filter (all)
// withheld = you searched for an artist, and the Met keeps most of their works to itself: { artist, works }
function showEnd(meant, wider = {}, withheld = null) {
  const box = $('message');
  if (offset < total) return box.replaceChildren();
  const highlights = isOn($('highlights'));
  if ($('sort').value.startsWith('poems') && works.every(work => work.gone)) {
    const asked = $('search').value.trim();
    if (asked) {
      return box.replaceChildren(make('h2', '', t`No poem with “${short(asked)}”`),
        make('p', '', t('Neither in the poems, nor in the works they are about.')),
        widenButton(t('Clear the search'), () => { $('search').value = ''; }));
    }
    return box.replaceChildren(make('h2', '', t('No poem like this yet')), make('p', '', t('Yours can be the first: open a work, then “Add…”.')),
      widenButton(t('See all the art'), () => { $('sort').value = 'best'; }));
  }
  if (total > 0) {
    // 1,559 highlights out of 260,000 works: "everything" would mislead
    box.replaceChildren(make('p', '', highlights ? t('That’s every highlight.') : t('That’s everything.')));
  } else {
    box.replaceChildren(make('h2', '', t('No art found')));
    if (!meant && !withheld) box.append(make('p', '', wider.hl ? t('Not among the highlights.') : wider.all ? t('Not with these filters.')
      : t('The Met’s free collection doesn’t have it. Try another word: a thing, an artist, a place.')));
  }
  if (withheld) box.append(make('p', '', t`${withheld.artist}: the Met has ${withheld.works.toLocaleString(LOCALE)} works it doesn’t share freely, so they aren’t here.`));
  if (meant) {
    box.append(widenButton(t`Did you mean “${meant}”?`, () => { $('search').value = meant; }));
    if (total === 0) return;  // the right spelling first; other filters are the next step, if it needs one
  }
  if (total > 0) {
    if (highlights) box.append(widenButton(t('Search the whole collection'), () => { $('highlights').ariaPressed = 'false'; }));
  } else if (wider.hl) {
    box.append(widenButton(t`See ${plural(wider.hl, 'work')} outside the highlights`, () => { $('highlights').ariaPressed = 'false'; }));
  } else if (wider.all) {
    box.append(widenButton(t`See ${plural(wider.all, 'work')} without the filters`, () => {
      $('highlights').ariaPressed = 'false';
      $('department').value = $('era').value = '';
    }));
  } else {
    box.append(widenButton(t('Clear the search'), () => { $('search').value = ''; }));
  }
}

// The same under "Following": nothing there yet? Then who you could follow
async function endOfFollowing(isOld) {
  const box = $('message');
  if (offset < total) return box.replaceChildren();
  if (total) return box.replaceChildren(make('p', '', t('You’re up to date.')));
  if (!me) await refreshMe().catch(() => {});  // the page just opened: it may not know you yet
  if (isOld()) return;
  if (!me) {
    const button = make('button', 'main', t('Log in'));
    button.onclick = () => showLogin(() => $('account').close());  // refreshMe() asks for the wall
    return box.replaceChildren(make('h2', '', t('See what your friends make')), make('p', '', t('Follow people, and their new poems, pictures and music are here.')), button);
  }
  if ($('search').value.trim() || $('department').value || $('era').value) {
    return box.replaceChildren(make('h2', '', t('Nothing like this from the people you follow')),
      widenButton(t('Clear the search'), () => { $('search').value = $('department').value = $('era').value = ''; }));
  }
  const people = await getJSON('/api/people/for-me').catch(() => []);
  if (isOld()) return;
  box.replaceChildren(make('h2', '', t('Nothing here yet')), make('p', '', t('Follow people, and their new poems, pictures and music are here.')),
    people.length ? peopleToMeet(people, () => {  // not by itself: you may want to follow a second one
      if (!box.querySelector('.main')) box.append(widenButton(t('See what they make'), () => {}));
    }) : widenButton(t('See all the art'), () => { $('sort').value = 'best'; }));
}

function widenButton(text, change) {
  const button = make('button', 'main', text);
  button.onclick = () => {
    change();
    newSearch();
  };
  return button;
}

function loadIfNearBottom() {
  if (retryTimer) return;  // the server is away: wait for the retry, not a request per frame or scroll
  const bottom = $('message').getBoundingClientRect().top;
  if (bottom < window.innerHeight + LOAD_AHEAD) loadMore();
}

// Search again. The old results stay (dimmed) until the new ones arrive: no blank flash.
// A search looks everywhere, the highlights first (search() in server.py). Without one, the wall is the highlights
let widening = 'may';  // 'did' = we turned "Highlights only" off ourselves, 'no' = you chose. Until the search is cleared
function newSearch() {
  if (!$('search').value.trim()) {
    if (widening === 'did' && !/^(foryou|following|poems)/.test($('sort').value)) $('highlights').ariaPressed = 'true';
    widening = 'may';
  } else if (widening !== 'no' && isOn($('highlights'))) {
    widening = 'did';
    $('highlights').ariaPressed = 'false';
  }
  rememberSearch();
  searchNumber++;
  searchAbort.abort();         // the old search's request is no longer needed
  searchAbort = new AbortController();
  loading = false;
  clearTimeout(retryTimer);    // the old search's retry isn't needed either
  retryTimer = null;
  if ($('viewer').open) viewing ||= works;  // a work opened just before its search began: it keeps its neighbours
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
  if (isOn($('highlights')) === params.has('q')) params.set('hl', params.has('q') ? '1' : '0');  // off is the usual with a search, on without
  const query = params.toString();
  history.replaceState(history.state, '', (query ? '?' + query : location.pathname) + location.hash);
  searchShown = location.search;
  showChosen();
}

// Phones: the filters are behind a button, so the chosen ones show next to it. Press one: it's gone
function showChosen() {
  const chip = (text, drop) => {
    const button = make('button', 'chosen', text);
    button.setAttribute('aria-label', t`Remove the filter ${text}`);
    button.append(iconOf('close'));
    button.onclick = () => {
      drop();
      $('more-filters').focus();
    };
    return button;
  };
  // these three say so themselves: no chip for "For you", "Following" and "All poems"
  $('for-you').ariaPressed = String($('sort').value === 'foryou');
  $('following').ariaPressed = String($('sort').value === 'following');
  $('highlights').disabled = $('sort').value === 'following';  // people's own things aren't highlights or not
  $('poems-only').ariaPressed = String($('sort').value.startsWith('poems'));
  const menus = [['department', ''], ['era', ''], ['sort', 'best']].filter(([id, none]) => ![none, 'poems', 'foryou', 'following'].includes($(id).value));
  const count = menus.length + Number(isOn($('highlights')));
  $('more-filters').querySelector('span').textContent = t('Filters') + (count ? ' · ' + count : '');
  $('chosen').replaceChildren(
    ...(isOn($('highlights')) ? [chip($('highlights').textContent, () => $('highlights').click())] : []),
    ...menus.map(([id, none]) => chip($(id).selectedOptions[0].text, () => {
      $(id).value = none;
      $(id).onchange();
    })));
  // a phone: the line slides, and the button you pressed may be cut at its end
  const bar = $('filter-bar'), on = bar.querySelector(':scope > [aria-pressed=true]');
  if (on) bar.scrollLeft += Math.max(0, on.getBoundingClientRect().right - bar.getBoundingClientRect().right + 16);
}

// ...and back: the bar shows the search that's in the address
function readSearch() {
  const params = new URLSearchParams(location.search);
  $('search').value = params.get('q') || '';
  choose($('department'), params.get('dept') || '');
  choose($('era'), params.get('era') || '');
  choose($('sort'), params.get('sort') || 'best');
  const asked = $('search').value.trim();
  $('highlights').ariaPressed = String(params.has('hl') ? params.get('hl') !== '0' : !asked);
  widening = !asked ? 'may' : isOn($('highlights')) ? 'no' : 'did';
  showChosen();
  searchShown = location.search;
}
let searchShown = location.search;  // the search the wall shows, as in the address

// pick an option only if the menu has it (a select given an unknown value shows nothing)
function choose(select, value) {
  if ([...select.options].some(option => option.value === value)) select.value = value;
}

function clearGrid() {
  cardWatcher.disconnect();
  gallery.clear();
  $('grid').classList.remove('stale');
  const gridTop = $('grid').getBoundingClientRect().top + window.scrollY;
  if (window.scrollY > gridTop) window.scrollTo({ top: 0 });  // scrolled down: back to the top
}


// ========== 5. VIEWER ==========

// thumbnail = the picture you clicked: it grows into the big one
async function openWork(position, thumbnail) {
  const work = shown()[position];
  if (!work) return;

  if (minuteTimer) stopSlideshow();
  current = position;
  // every work has an address: the link opens it, and Back (a phone's too) closes the viewer
  const hash = '#work/' + work.id;
  const flipping = $('viewer').open;  // next / previous / slideshow, not a fresh open
  if (!flipping) {
    leavePage();  // a profile still loading must not open over the work
    savesBefore = saveCount;
    titleBefore = document.title;
    $('big-image').removeAttribute('src');  // fresh open: don't flash the last work you saw
    $('viewer').className = canFly(thumbnail) ? 'flying' : 'appearing';
    $('viewer').showModal();
    // inside: closing the viewer can go Back, to the page under it
    if (location.hash !== hash) history.pushState({ inside: true }, '', hash);
  } else {
    history.replaceState({ ...history.state, poem: undefined }, '', hash);  // next / previous: one history entry for the whole visit
  }

  // the feed learns from what you open (not from the slideshow flipping by itself)
  if (me && !slideTimer && !work.isPicture) post('/api/view', { art_id: work.id, zone: ZONE }).catch(() => {});
  $('hide').hidden = !me || viewing !== null || $('sort').value !== 'foryou';
  $('hide').textContent = t('Not interested');
  // an uploaded picture: no Met page, nothing to save
  $('viewer-layout').classList.toggle('picture', Boolean(work.isPicture));
  if (!$('new-collection').hidden) closeName();  // a name you didn't finish, for the work before
  paintSave();

  if (slideTimer) nextSlideIn(SLOW_SLIDE);
  enterRoom(slideTimer ? work : {});
  const room = viewing?.slice(0, position + 1).reverse().find(other => other.room)?.room;  // the last one that started
  $('in-room').hidden = !room;
  $('in-room').textContent = room ? t`In the room “${room}”` : '';
  stopTelling();
  told = null;
  $('told-by').classList.toggle('line', Boolean(work.line));
  $('told-by').textContent = work.line || '';  // a poem on the walls: its line, under its work
  $('told-by').hidden = !work.line;
  // at either end the arrow goes grey (not disabled: the keyboard would lose its place)
  $('previous').ariaDisabled = !shown().slice(0, position).some(work => !work.gone);
  $('next').ariaDisabled = !shown().slice(position + 1).some(work => !work.gone) && (viewing !== null || offset >= total);
  showText(work);
  $('other-views').replaceChildren();
  mySpot = () => {};
  endHunt();
  showSpot(null);
  $('big-image').classList.add('changing');  // the old picture fades back until the new one is ready
  $('detail-status').textContent = '';
  $('big-image').alt = work.title;
  // a screen reader says the new title (a fresh open already reads it: the dialog is named after it)
  $('now-showing').textContent = flipping ? [viewing && work.room, work.title, makerOf(work)].filter(Boolean).join(', ') : '';

  // The user moved on while we were waiting.
  const movedOn = () => current !== position || shown()[position] !== work || !$('viewer').open;

  // a slow answer: say so, or an empty (or faded) stage looks broken. Fast ones never show it
  const slow = setTimeout(() => {
    if (!movedOn() && $('big-image').classList.contains('changing')) $('detail-status').textContent ||= t('Loading the picture…');
  }, 800);

  let images, ready;
  while (!ready) {
    try {
      images = await getImages(work);
      if (!images.small) break;
      // decode the picture first, then swap: no blank frame between two works
      ready = await loadPicture(images.small) || await loadPicture(images.large);
      if (!ready) throw new Error('picture did not load');
    } catch {
      // server or Met away: that's not "no picture". Skipping would run through every work and lose them all
      if (movedOn()) return;
      $('big-image').removeAttribute('src');  // not the last work's picture next to this title
      $('full-image').removeAttribute('href');
      $('detail-status').textContent = t('This picture did not load. Trying again…');
      await new Promise(resolve => setTimeout(resolve, RETRY_AFTER));
    }
    if (movedOn()) return;
  }
  if (movedOn()) return;  // closed while we asked, and it has no picture: the next one must not open by itself
  clearTimeout(slow);
  $('detail-status').textContent = '';

  if (!images.small) {
    work.gone = true;
    goTo(direction);           // nothing to show: skip it
    return;
  }

  const old = flipping && $('big-image').hasAttribute('src') ? $('big-image').cloneNode() : null;
  resetZoom();                 // in zoom.js
  showBigImage(work, images);
  $('big-image').classList.remove('changing');
  if (slideTimer) {
    nextSlideIn(SLIDE_TIME);
    tell(work);
  }
  showCaption();
  if (old) passBy(old);
  else if (!flipping) grow(thumbnail, ready);
  showOtherViews(images);
  // its card on the wall may be too far down to have its picture: fill it, so the picture can fly back there
  const card = viewing ? null : cardOf(work);
  if (card?.querySelector('.frame:empty')) {
    cardWatcher.unobserve(card);
    showCardImage(card);
  }
  // the next two in the direction you're going are probably next: get them ready now
  prefetch(shown()[position + direction]);
  prefetch(shown()[position + 2 * direction]);
}

function showText(work) {
  setTitle(short(work.title));
  $('work-title').textContent = work.title;
  $('work-title').classList.toggle('long', work.title.length > 60);  // smaller: Save stays in reach
  $('work-original').textContent = work.original || '';  // its title in its own language
  // several makers, or "French, Paris": a link each
  const names = work.makers?.length ? work.makers : makerOf(work).split(NEXT_PLACE).filter(Boolean);
  const makers = work.isPicture ? [makerOf(work)] : names.map(name => work.makers?.length && !NOBODY.test(name) ? artistLink(name) : searchLink(name));
  const starred = me && !work.isPicture ? (work.makers || []).map(name => !NOBODY.test(name) && starOf(name)) : [];
  $('work-maker').replaceChildren();
  const date = dateText(work.date);
  for (const [i, part] of [...makers, date].filter(Boolean).entries()) {
    // in the link itself: a line never starts with a comma, and after a name on two lines it stays at its last word
    if (i && !starred[i - 1]) ($('work-maker').querySelector('span:last-child > .quiet') || $('work-maker').lastChild).append(make('span', 'comma', ','));
    const box = make('span');
    // "1540–45" never breaks at its dash, nor "ca. 1680" after "ca."
    box.append(part === date ? part.replace(/–/g, '–\u2060').replace(/(ca\.|vers) /g, '$1\u00a0') : part);
    if (starred[i]) box.append('\u2060', starred[i]);  // on one line with the end of its name; no comma after it
    $('work-maker').append(...(i ? [' ', box] : [box]));
  }
  $('work-reason').textContent = fromServer(work.reason || '');  // feed: why it's here
  $('work-about').textContent = (work.about || '').replace(/–/g, '–\u2060');  // a paragraph that explains it (explain.py)
  hush();
  const atListen = document.activeElement === $('listen');
  $('listen').hidden = !work.about || !window.speechSynthesis;
  if (atListen && $('listen').hidden) $('play').focus({ preventScroll: true });  // a hidden button loses the keyboard
  if (guide && !$('listen').hidden && !work.voice) readWork();
  $('write').hidden = Boolean(work.isPicture);
  openAddMenu(false);
  showWorkPoems(work);
  showWorkShelf(work);
  showHungIn(work);
  showElsewhere(work);
  showWorkComments(work);
  showNote(work);
  $('met-link').href = 'https://www.metmuseum.org/art/collection/search/' + work.id;

  const facts = {
    'Medium': work.medium,
    'Culture': work.culture,
    'Size': work.dimensions === 'Dimensions unavailable' ? '' : tidySize(work.dimensions),
    'Department': work.department,
    'On view in gallery': work.gallery,
    'Subjects': work.tags,
    'Credit': work.credit,
  };
  $('work-facts').replaceChildren();
  for (const [name, value] of Object.entries(facts)) {
    if (!value) continue;
    const fact = make('dd', '', name === 'Subjects' ? '' : name === 'Department' ? t(value) : value);
    if (name === 'Subjects') {
      fact.className = 'chips';
      fact.append(...value.split(', ').map(subject => searchLink(subject, 'chip')));
    }
    $('work-facts').append(make('dt', '', t(name)), fact);
  }
  document.querySelector('aside').scrollTop = 0;  // the next work starts at its title
}

// Out loud, in the browser's own voice: easier than reading, for some of us
let guide = false;  // an audio guide: Listen in the slideshow reads every work, until you press Stop
let speaking = null;  // { button, parts, lang, secret, at: the part being read, round: null when paused }
const listening = { speed: kept('speed') || 1, voices: kept('voices') || {} };  // your choices: also for a browser that keeps nothing
const player = make('div', 'player');
player.role = 'group';
player.ariaLabel = t('Reading aloud');

function hush() {
  if (!speaking) return;
  const { button } = speaking;
  speaking = null;
  speechSynthesis.cancel();
  window.CSS?.highlights?.delete('spoken');
  button.lastChild.textContent = guide && button === $('listen') ? t('Stop') : button.calm || t('Listen');
  if (player.contains(document.activeElement)) button.focus({ preventScroll: true });
  player.remove();
}

const near = secret => secret || !farVoices;
function voicesFor(lang, secret) {
  const code = voice => voice.lang.replace('_', '-');
  return speechSynthesis.getVoices().filter(voice => code(voice).slice(0, 2) === lang.slice(0, 2) && (voice.localService || !near(secret)))
    .sort((a, b) => (code(b) === lang) - (code(a) === lang));  // French from France before French from Canada
}

// The voice you chose, or else the most natural one this browser has for a language. null: the browser's own choice (a Mac's
// list also has joke voices). Some send the words to Google or Microsoft to be read: never for a private poem, nor after one
// failed. The browser could choose one of those too, so then it's always a voice of this device, or undefined if it has none.
const NATURAL = [/natural|neural/i, /premium/i, /enhanced|siri/i, /^google/i];
let farVoices = true;
function naturalVoice(lang, secret) {
  const voices = voicesFor(lang, secret);
  const chosen = listening.voices[lang.slice(0, 2)];
  for (const fits of [voice => chosen && voice.voiceURI === chosen, ...NATURAL.map(kind => voice => kind.test(voice.name))]) {
    const voice = voices.find(fits);
    if (voice) return voice;
  }
  const all = speechSynthesis.getVoices();
  if (!near(secret) || (all.length && all.every(voice => voice.localService))) return null;  // an empty list (still loading?) promises nothing
  return voices.find(voice => voice.default) || voices.find(voice => /^(samantha|daniel|thomas)/i.test(voice.name)) || voices[0];
}
window.speechSynthesis?.getVoices();  // Chrome only starts to load its list when it's asked

// what a voice says for "1853–1890", "1200–50" (1200 to 1250), "15th–early 16th century", "690 AH/1291 CE" and "ca. 1830"
function sayable(words, lang) {
  const to = { en: ' to ', fr: ' à ' }[lang.slice(0, 2)];
  const plain = words.replaceAll('\u2060', '');
  if (!to) return plain;
  return plain
    .replace(/\b(\d{4})–(\d\d?)\b(?! BCE)/g, (all, from, end) => {
      const until = from.slice(0, -end.length) + end;
      return until > from ? `${from}–${until}` : all;  // not "1050–30", nor "1200–30 BCE": those go down
    })
    .replace(/(\d)\s?–\s?(?=\d|ca\.)|(\d(?:st|nd|rd|th)|\d0s|CE)–(?=\d|early|mid|late|first|second)/g, (all, digit, word) => (digit || word) + to)
    .replace(/\bAH\/(?=\d)/g, 'AH, ')
    .replace(/(\d(?:st|nd|rd|th)|century|BCE)\/(?=\d|early|mid|late)/g, '$1 or ')  // "late 6th/early 5th century"
    .replace(/\bca\. ?(?=\d)/g, 'circa ');
}

// parts: [{ text (a text node), index, words }]
function readAloud(button, parts, lang = 'en-US', secret = false, next = null, pitch = 1) {  // next(): after the end, or without a voice for it
  if (speaking?.button === button) return hush();
  hush();
  const mine = speaking = { button, parts, lang, secret, next, pitch, at: 0, round: null };
  button.lastChild.textContent = t('Stop');
  player.replaceChildren();
  button.parentElement.after(player);
  if (speechSynthesis.getVoices().length) return readOn();
  const begin = () => {  // Chrome's list of voices may still be on its way: a second for it, or else without
    speechSynthesis.onvoiceschanged = null;
    clearTimeout(late);
    if (speaking === mine) readOn();
  };
  const late = setTimeout(begin, 1000);
  speechSynthesis.onvoiceschanged = begin;
}

// From the part where it was, one at a time: Chrome goes quiet in the middle of a long text
function readOn() {
  stopSounds();
  const { button, parts, lang, secret, at, pitch } = speaking;
  const voice = naturalVoice(lang, secret);
  if (voice === undefined) {
    guide = false;  // or it would say so at every work
    const { next } = speaking;
    hush();
    toast(t('This device has no voice of its own for this language'));
    return next?.();
  }
  const round = speaking.round = {};
  // some voices never start, or never say they're done: well after its time, on to the next sentence
  const watch = words => {
    clearTimeout(round.timer);
    round.timer = setTimeout(() => {
      if (isOver()) return;
      if (!round.began || ++speaking.at === parts.length) hush();
      else readOn();
    }, 10000 + 200 * words.length / listening.speed);
  };
  const isOver = () => speaking?.round !== round;  // stopped, paused, or begun again with another voice: its events come late
  if (speechSynthesis.speaking || speechSynthesis.pending) speechSynthesis.cancel();
  round.sentences = parts.slice(at).map(({ text, index, words }, i) => {  // also keeps them from being thrown away before they're read
    const sentence = new SpeechSynthesisUtterance(sayable(words, lang));
    sentence.lang = voice?.lang || lang;
    sentence.voice = voice;
    sentence.rate = (button === $('listen') ? .95 : .85) * listening.speed;  // a poem takes its time
    sentence.pitch = pitch;
    sentence.onerror = () => {
      if (isOver()) return;
      if (!voice || voice.localService) return hush();
      farVoices = false;  // no way to that voice from here: go on with one of this device
      speaking.at = at + i;
      readOn();
    };
    sentence.onstart = () => {  // follow along with your eyes
      if (isOver()) return;
      speaking.at = at + i;
      round.began = true;
      watch(words);
      if (!window.CSS?.highlights) return;
      const range = new Range();
      range.setStart(text, index);
      range.setEnd(text, index + words.length);
      CSS.highlights.set('spoken', new Highlight(range));
    };
    return sentence;
  });
  round.sentences.at(-1).onend = () => {
    if (isOver()) return;
    const { next } = speaking;
    hush();
    next?.();
  };
  for (const sentence of round.sentences) speechSynthesis.speak(sentence);
  watch('');
  showPlayer();
}

// under the button while it reads: pause, how fast, which voice. This browser remembers the last two
function showPlayer() {
  if (player.isConnected && player.reading === speaking && player.far === farVoices) return;  // it's there: don't take the menu from under your fingers
  Object.assign(player, { reading: speaking, far: farVoices });
  const { lang, secret } = speaking;
  const again = () => speaking.round && readOn();  // paused: it stays paused
  const pause = make('button', '', t('Pause'));
  pause.onclick = () => {
    if (speaking.round) {
      speaking.round = null;
      speechSynthesis.cancel();  // not pause(): Android stops for good, and an online voice forgets where it was
    } else readOn();
    pause.textContent = speaking?.round ? t('Pause') : t('Go on');
  };
  const speed = make('select');
  speed.ariaLabel = speed.title = t('Speed');
  speed.append(...[.75, 1, 1.25, 1.5].map(times => new Option(`${times.toLocaleString(LOCALE)}×`, times)));
  choose(speed, String(listening.speed));
  speed.onchange = () => {
    keep('speed', listening.speed = Number(speed.value));
    again();
  };
  const inside = player.contains(document.activeElement);
  player.replaceChildren(pause, speed);
  if (inside) pause.focus({ preventScroll: true });
  const voices = voicesFor(lang, secret);
  if (voices.length < 2) return;
  const menu = make('select');
  menu.ariaLabel = menu.title = t('Voice');
  menu.append(new Option(t('Automatic voice'), ''), ...voices.map(voice => new Option(voice.localService ? voice.name : t`${voice.name} (online)`, voice.voiceURI)));
  choose(menu, listening.voices[lang.slice(0, 2)] || '');
  menu.onchange = () => {
    listening.voices[lang.slice(0, 2)] = menu.value;
    keep('voices', listening.voices);
    again();
  };
  player.append(menu);
}

// what you can do with a work: one button, six choices
function openAddMenu(on) {
  $('add-menu').hidden = !on;
  $('write').ariaExpanded = String(on);
}
$('write').onclick = () => {
  if (!$('add-menu').firstChild) {
    const choices = [[t('Write a poem'), id => '#write/' + id], [t('Write a story'), id => `#write/${id}/story`],
      ...Object.keys(SHELF).map(kind => [SHELF[kind].title, id => `#add/${kind}/${id}`]), [t('Send as a postcard'), id => '#send/' + id]];
    $('add-menu').append(...choices.map(([text, address]) => {
      const choice = make('button', 'quiet', text);
      choice.onclick = () => leaveViewer(address(shown()[current].id));
      return choice;
    }));
  }
  openAddMenu($('add-menu').hidden);
  if (!$('add-menu').hidden) $('add-menu').firstChild.focus();
};
$('add-menu').onkeydown = event => {
  if (event.key !== 'Escape') return;
  event.preventDefault();  // or the whole viewer closes
  openAddMenu(false);
  $('write').focus();
};

// from the viewer on to another page: Back comes back to the work
function leaveViewer(hash, poem) {
  history.replaceState({ ...history.state, poem }, '', location.hash);  // the one you were at among its poems
  stayHere = true;  // on to another page, not a step Back
  $('viewer').close();
  history.pushState({ inside: true }, '', hash);
  route();
}

$('listen').onclick = () => {
  if (!voice.paused) stopTelling();
  if (guide || speaking) {
    guide = false;
    hush();
    return endGuide();
  }
  guide = Boolean(slideTimer);
  readWork();
};
function endGuide() {
  guide = false;
  if (!speaking) $('listen').lastChild.textContent = t('Listen');
}
function readWork() {
  const text = $('work-about').firstChild;
  // a sentence doesn't end at the "E." of "Carleton E. Watkins", nor at "St.", "Dr." and "ca."
  readAloud($('listen'), [...text.data.matchAll(/\S.*?(?:(?!St|\b(?:ca|Dr)\.)[^\s.]{2}[.?!](?= )|$)/g)].map(({ 0: words, index }) => ({ text, index, words })));
}
$('viewer').addEventListener('close', () => {
  endHunt();
  hush();
  stopTelling();
});
addEventListener('pagehide', hush);

// "H. 14 1/4 in. (36 cm); W. 8 in. (20 cm)": one measure per line, and a number never breaks from its fraction
// or unit, nor "(47 x 109.2 x 54.6 cm)" in the middle
const tidySize = (size = '') => size.replace(/\);\s*/g, ')\n')
  .replace(/(\d) +(?=\d+\/\d|(?:in|ft|cm|mm|m|lb|oz|dwt|g|kg)\b)/g, '$1\u00a0')
  .replace(/\([\d.x× \u00a0]{1,30}(?:cm|mm|m|kg|g)\)/g, metric => metric.replaceAll(' ', '\u00a0'));

// an artist or a subject: click it to see more of the same
const NOBODY = /^(anonym|unknown|unidentified|various|artist unknown|unrecorded)/i;  // like in explain.py

function artistLink(maker) {
  const name = plainName(maker);
  const link = make('button', 'quiet', maker);
  link.title = t('See more: ') + maker;
  link.onclick = () => $('viewer').open ? leaveViewer('#artist/' + encodeURIComponent(name)) : showArtist(name);
  return link;
}

// An artist's room: what they made, and what people here made of it
const writtenAbout = (poems, title = t('Written about their works')) => sectionOf(title, cardWith(...poems.map(poem => {
  const row = make('button', 'quiet row news-row');
  const words = make('span', '', poem.title);
  words.dir = 'auto';
  words.append(make('span', 'soft', t`${kindName(poem)} by ${poem.display_name}`));
  row.append(words);
  row.onclick = () => showPoem(poem.id);
  return row;
})));

async function showArtist(name) {
  const hash = '#artist/' + encodeURIComponent(name);
  const room = await fetchPage('/api/artist?name=' + encodeURIComponent(name), hash, () => showArtist(name), [t('No such artist here'), t('The museum has no work of theirs it can show.')]);
  if (!room) return;
  const page = make('article', 'artist-room');
  const title = make('h2', '', room.name);
  title.dir = 'auto';
  const tools = make('div', 'poem-tools');
  const all = make('button', '', t('See all their works'));
  all.onclick = () => searchFor(room.name);
  tools.append(all, shareButton(location.origin + '/' + hash));
  const wall = make('div', 'artist-wall');
  wall.append(...room.works.map((work, i) => {
    const card = make('button', 'quiet');
    const image = make('img');
    image.alt = '';
    const shape = shapeOf(work);
    if (shape) image.style.aspectRatio = 1 / shape;
    getImages(work).then(({ small }) => small ? image.src = small : card.remove()).catch(() => {});
    const words = make('b', '', work.title);
    words.dir = 'auto';
    card.append(image, words, make('span', 'soft', dateText(work.date)));
    card.onclick = () => {
      viewing = room.works;
      openWork(i, image);
    };
    return card;
  }));
  const head = make('div', 'artist-head');
  const loved = make('p', 'soft');
  const say = () => { loved.textContent = room.loved ? t`${plural(room.loved, 'person')} here ${room.loved > 1 ? t('love') : t('loves')} them` : t('Nobody here has them in their favorites yet'); };
  say();
  head.append(title, ...(me && room.name.length <= 100 ? [starOf(room.name, on => {  // the server's limit
    room.loved += on ? 1 : -1;
    say();
  })] : []));
  page.append(head, loved, tools, wall);
  if (room.poems.length) page.append(writtenAbout(room.poems));
  if (room.things.length) {
    const list = make('ul', 'shelf');
    list.append(...room.things.map(thing => thingRow(thing)));
    page.append(sectionOf(t('Music and books'), list));
  }
  showPage(hash, room.name, page);
}

function searchLink(text, className = 'quiet') {
  const link = make('button', className, text);
  link.title = t('See more: ') + text;
  link.onclick = () => searchFor(text);
  return link;
}

// leave what's open and search the whole collection, not only highlights
function searchFor(text, room = '') {  // room = the best known works of a department instead
  stayHere = $('viewer').open;  // a new search, not a step Back
  if (location.hash && !stayHere) history.pushState(null, '', location.pathname + location.search);  // Back = your profile
  $('viewer').close();
  $('account').close();
  $('search').value = text;
  $('sort').value = 'best';
  $('department').value = room;
  $('era').value = '';
  $('highlights').ariaPressed = String(Boolean(room));
  widening = room ? 'no' : 'did';
  setTitle();
  scrollTo({ top: 0 });
  newSearch();
}

// Load a picture and unpack it before it's shown: a 20-megapixel photo would freeze the page (and
// your zoom) while it unpacks. Gives the picture, or nothing when it can't be shown.
async function loadPicture(link) {
  if (!link) return null;
  const picture = new Image();
  picture.src = link;
  await picture.decode().catch(() => {});  // Safari may refuse for a very big one that did load
  return picture.naturalWidth > 0 ? picture : null;
}

// the links of a picture someone uploaded, like the ones getImages() gives for a work
function uploaded(file) {
  return { small: `/uploads/${file}?small`, large: '/uploads/' + file, extra: [] };
}

let fullDetail = () => {};  // zoom.js: you zoom in, so the full-size picture is needed
// Show the small image right away, then swap in the full-size one.
function showBigImage(work, images) {
  fullDetail = () => {};
  const bigImage = $('big-image');
  bigImage.src = images.small;
  $('full-image').href = images.large || images.small;  // the Met's works here are public domain: yours to keep
  if (!images.large) return;

  const stillHere = () => shown()[current] === work && bigImage.getAttribute('src') === images.small;
  fullDetail = () => {
    fullDetail = () => {};
    showFullDetail(work, images, stillHere);
  };
  // up to 8 MB: a phone doesn't show more with it, until you zoom. A picture from here is lighter, and its small copy smaller
  if (images.large.startsWith('/uploads/') || !phone.matches && !navigator.connection?.saveData) fullDetail();
}
const phone = matchMedia('(max-width: 48em)');

function showFullDetail(work, images, stillHere) {
  const bigImage = $('big-image');
  $('detail-status').textContent = t('Loading full detail…');
  loadPicture(images.large).then(async loaded => {
    // the swap holds the page up for a moment: not while a hand is moving the picture
    while (handOnPicture() && stillHere()) await new Promise(requestAnimationFrame);
    if (loaded && stillHere()) bigImage.src = images.large;
    if (shown()[current] === work) $('detail-status').textContent = '';
  });
}

function showOtherViews(images) {
  if (images.extra.length === 0) return;

  const links = [images.large, ...images.extra.slice(0, MAX_OTHER_VIEWS)].filter(Boolean);
  for (const [i, link] of links.entries()) {
    const thumbnail = make('img');
    thumbnail.loading = 'lazy';
    thumbnail.alt = t`View ${i + 1} of ${links.length}`;  // the button's name: each one different
    thumbnail.src = link.replace('/original/', '/web-large/');

    const button = make('button');
    button.append(thumbnail);
    button.setAttribute('aria-current', String(i === 0));  // the one that's showing
    button.onclick = () => showView(button, link);
    $('other-views').append(button);
  }
}

// --- motion: the picture you click grows into the viewer, and goes back to its place when you close ---

// when an animation is over, or should be: in a tab you can't see it may never say so
function ended(animation) {
  const time = animation.effect.getTiming().duration + 200;
  return Promise.race([animation.finished.catch(() => {}), new Promise(resolve => setTimeout(resolve, time))]);
}

let leaving = false;           // the viewer is on its way out
let savesBefore = 0;           // saveCount when the viewer opened
let titleBefore = '';          // the tab's name then

function canFly(thumbnail) {
  return Boolean(thumbnail?.naturalWidth && thumbnail.isConnected && !calm.matches && !document.fullscreenElement);
}

// where to put the big picture so that it covers the thumbnail exactly
function placeOver(thumbnail, image) {
  const small = thumbnail.getBoundingClientRect();
  const box = $('stage').getBoundingClientRect();
  const big = $('big-image');
  const shape = Math.min(big.clientWidth / image.naturalWidth, big.clientHeight / image.naturalHeight);
  const x = small.left + small.width / 2 - box.left - box.width / 2;
  const y = small.top + small.height / 2 - box.top - box.height / 2;
  return `translate(${x}px, ${y}px) scale(${small.width / (image.naturalWidth * shape)})`;
}

function grow(thumbnail, image) {
  const viewer = $('viewer');
  if (!viewer.classList.contains('flying')) return;
  if (!canFly(thumbnail)) return viewer.classList.remove('flying');
  thumbnail.style.visibility = 'hidden';  // one picture, not two
  const flight = $('big-image').animate([{ transform: placeOver(thumbnail, image) }, { transform: 'none' }], FLIGHT);
  ended(flight).then(() => {
    thumbnail.style.visibility = '';
    if (!leaving) viewer.classList.remove('flying');
  });
}

// next / previous: the old picture slides out one way, the new one comes in from the other.
// melt: only fade one into the other (a slideshow, another view of the same work).
function passBy(old, melt = Boolean(slideTimer)) {
  if (calm.matches) return;
  const shift = melt ? 0 : direction * 60;
  const options = slideTimer ? { duration: 1200, easing: 'ease-in-out' } : { ...FLIGHT, duration: 380 };
  old.removeAttribute('id');
  old.className = 'passing';
  old.alt = '';
  const from = old.style.transform || 'none';  // where a swipe or a zoom left it
  $('big-image').before(old);
  const leavingPicture = old.animate([{ transform: from, opacity: 1 }, { transform: `translateX(${-shift}px) ${from === 'none' ? '' : from}`, opacity: 0 }], options);
  ended(leavingPicture).then(() => old.remove());
  $('big-image').animate([{ transform: `translateX(${shift}px)`, opacity: 0 }, { transform: 'none', opacity: 1 }], options);
}

// the card of the open work on the page under the viewer
function cardOf(work) {
  const cards = $('account').open ? $('account-body').querySelectorAll('.mini') : $('grid').children;
  return [...cards].find(card => card.work === work);
}

async function closeViewer() {
  if (leaving || !$('viewer').open) return;
  const viewer = $('viewer');
  const big = $('big-image');
  const card = cardOf(shown()[current]);
  card?.scrollIntoView({ block: 'nearest' });  // still covered: you don't see the page move
  const thumbnail = card?.querySelector('img');  // none yet, far down the wall
  stopSlideshow();
  // another view of the work, or no picture yet: it wouldn't land in place, so only fade
  const sameShape = thumbnail && big.naturalWidth &&
    Math.abs(thumbnail.naturalWidth / thumbnail.naturalHeight / (big.naturalWidth / big.naturalHeight) - 1) < 0.03;
  if (!calm.matches && !document.fullscreenElement) {
    leaving = true;
    viewer.classList.add('leaving');
    if (sameShape && canFly(thumbnail)) {
      viewer.classList.add('flying');
      thumbnail.style.visibility = 'hidden';
      await ended(big.animate([{ transform: big.style.transform || 'none' }, { transform: placeOver(thumbnail, big) }],
                        { ...FLIGHT, duration: 380, fill: 'forwards' }));
      thumbnail.style.visibility = '';
    } else {
      await ended(big.animate([{}, { opacity: 0 }], { duration: 200, fill: 'forwards' }));
    }
  }
  viewer.close();
  viewer.className = '';
  big.getAnimations().forEach(animation => animation.cancel());
  leaving = false;
}

async function showView(button, link) {
  endHunt();
  showSpot(null);  // it's on the first picture
  if (!button.previousSibling) mySpot();
  for (const other of $('other-views').children) other.setAttribute('aria-current', String(other === button));
  button.scrollIntoView({ block: 'nearest', inline: 'nearest' });  // it was half under the edge
  $('detail-status').textContent = t('Loading this view…');
  const loaded = await loadPicture(link);
  if (!button.isConnected || button.getAttribute('aria-current') !== 'true') return;  // you picked another one meanwhile
  $('detail-status').textContent = loaded ? '' : t('This view did not load. Click it to try again.');
  if (!loaded) return;
  const old = $('big-image').cloneNode();
  resetZoom();
  $('big-image').src = $('full-image').href = link;
  passBy(old, true);
}

// Go to the next (1) or previous (-1) work that has an image.
async function goTo(step) {
  if (leaving) return;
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

// The visit: Play on a collection plays what its people recorded about each work. The slideshow waits for the end of it.
// One <audio> for them all: iPhones only let one speak that you started with your finger
const voice = $('voice');
let canTell = false;
function tell(work) {
  if (!work.voice) return;
  const { file, display_name } = work.voice;
  $('told-by').textContent = display_name ? t`${display_name} tells you about it` : t('Someone who fills this collection tells you about it');
  $('told-by').hidden = false;
  hush();
  stopSounds(voice);
  voice.muted = false;
  if (told !== file) voice.src = '/uploads/' + file;  // else you had paused: it goes on
  told = file;
  voice.play().catch(problem => problem.name !== 'AbortError' && stopTelling());  // gone, or not allowed: the slideshow goes on without it
  clearInterval(toldWatch);
  let last = -1, still = 0;
  toldWatch = setInterval(() => {  // a line that hangs says nothing, for ever
    if (voice.paused) return clearInterval(toldWatch);
    still = voice.currentTime === last ? still + 1 : 0;
    last = voice.currentTime;
    if (still >= VOICE_PATIENCE) toldAll();
  }, 1000);
}
let VOICE_PATIENCE = 10;  // seconds without a sound
let told = null;          // the recording in <audio>, to go on from where you paused
let toldWatch;
function stopTelling() {
  voice.pause();
  if (!$('told-by').classList.contains('line')) $('told-by').hidden = true;  // a poem's line stays under its work
}
function toldAll() {
  stopTelling();
  told = null;
  if (slideTimer) nextSlideIn(1500);
}
voice.onended = toldAll;
voice.onerror = toldAll;

// Into a room of a collection: its name on the picture, for a moment
let signTimer;
function enterRoom({ room }) {
  const sign = $('room-sign');
  sign.hidden = true;
  if (!room) return;
  sign.textContent = room;
  void sign.offsetWidth;  // hidden, then shown: its animation starts again
  sign.hidden = false;
  clearTimeout(signTimer);
  signTimer = setTimeout(() => { sign.hidden = true; }, 3600);  // the length of its animation
}

function startSlideshow() {
  stopSlideshow();
  guide = Boolean(speaking);  // you were listening: it goes on
  if (speaking && !speaking.round) readOn();  // it was paused, and that button isn't in the slideshow
  if (isZoomed()) resetZoom();  // zoomed in, it would wait and never start
  showLights([]);
  endHunt();
  nextSlideIn($('big-image').classList.contains('changing') ? SLOW_SLIDE : SLIDE_TIME);  // changing = still on its way
  $('play').ariaPressed = 'true';
  const here = shown()[current];
  const ready = here && !$('big-image').classList.contains('changing');
  const later = shown().find(work => work.voice);
  if (later) stopSounds(voice);  // they are going to speak
  if (ready) tell(here);
  if (here) enterRoom(here);
  if (later && !canTell && !(ready && here.voice)) {  // the first voice comes later, and your finger won't count any more then
    told = null;
    voice.muted = true;
    voice.src = '/uploads/' + later.voice.file;
    voice.play().then(() => voice.muted && voice.pause()).catch(() => {});
  }
  canTell ||= Boolean(later);
  $('viewer-layout').classList.add('slideshow');
  moveClose(() => $('viewer-layout').append($('close')));  // out of the caption, to the corner of the screen
  showCaption();
  keepScreenOn();
}

// openWork() starts the count again: long while the picture is on its way, then the normal time once you see it.
// Each work gets its full turn, also on a slow connection or after pressing Next.
function nextSlideIn(time) {
  clearTimeout(slideTimer);
  slideTimer = setTimeout(() => {
    const listening = speaking || [...document.querySelectorAll('#viewer audio')].some(sound => !sound.paused && !sound.closest('#now-playing'));
    const busy = isZoomed() || document.hidden || listening;  // looking closely, in another tab or listening: it waits for you
    nextSlideIn(listening ? 3000 : busy ? SLIDE_TIME : SLOW_SLIDE);
    if (!busy) goTo(1);
  }, time);
}

// A minute with a work: nothing else on the screen, then your words
let minuteTimer = null;
$('look-minute').onclick = () => {
  stopSlideshow();
  hush();
  stopSounds();
  const lit = !isOn($('lights'));
  const work = shown()[current];
  setLights(true);
  if (isZoomed()) resetZoom();
  showLights([]);
  endHunt();
  $('viewer-layout').classList.add('slideshow', 'minute');
  moveClose(() => $('viewer-layout').append($('close')));
  $('minute').hidden = false;
  $('minute-stop').focus({ preventScroll: true });
  minuteTimer = setTimeout(() => {
    stopSlideshow();
    toast(t('A minute went by. What did you see?'), work.isPicture ? null : { label: t('Say it'), run: () => {
      if (shown()[current] !== work || !$('viewer').open) return;
      const box = $('work-comments').querySelector('.comment-form:not(.small) textarea') || $('work-title');
      box.scrollIntoView({ block: 'center' });
      box.focus({ preventScroll: true });
    } });
  }, 60000);
  endMinute = () => {
    clearTimeout(minuteTimer);
    minuteTimer = null;
    endMinute = () => {};
    const focused = $('minute').contains(document.activeElement);
    $('minute').hidden = true;
    $('viewer-layout').classList.remove('minute');
    setLights(!lit);
    if (focused) setTimeout(() => $('look-minute').focus({ preventScroll: true }));  // once it's back on the screen
  };
  keepScreenOn();
};
let endMinute = () => {};
$('minute-stop').onclick = () => stopSlideshow();

function stopSlideshow() {
  endMinute();
  clearTimeout(slideTimer);
  slideTimer = null;
  stopTelling();
  endGuide();
  $('play').ariaPressed = 'false';
  $('viewer-layout').classList.remove('slideshow', 'idle');
  moveClose(() => $('play').after($('close')));
  wakeLock?.release().catch(() => {});
  wakeLock = null;
}

function moveClose(move) {
  const focused = document.activeElement === $('close');  // moving a button takes its focus away
  move();
  if (focused) $('close').focus({ preventScroll: true });
}

// slideshow: the caption and buttons leave the art alone after a while; each new work, or a move, brings them back
const CAPTION_TIME = 3500;
let captionTimer = null;
function showCaption() {
  if (!slideTimer) return;
  clearTimeout(captionTimer);
  $('viewer-layout').classList.remove('idle');
  captionTimer = setTimeout(() => {
    if (slideTimer) $('viewer-layout').classList.add('idle');
  }, CAPTION_TIME);
}
// a tap that brings them back doesn't press the one that was under it, unseen. (detail 0: the keyboard's click)
let unseen = false;
$('viewer').addEventListener('pointerdown', () => { unseen = $('viewer-layout').classList.contains('idle'); }, true);
$('viewer').addEventListener('click', event => {
  if (unseen && event.detail) {
    event.stopPropagation();
    event.preventDefault();
  }
  unseen = false;
}, true);
for (const event of ['pointermove', 'pointerdown', 'keydown']) $('viewer').addEventListener(event, showCaption);

// during a slideshow the screen stays on (where the browser allows it; nothing happens elsewhere)
let wakeLock = null;
async function keepScreenOn() {
  wakeLock = await navigator.wakeLock?.request('screen').catch(() => null) ?? null;
  if (!slideTimer && !minuteTimer) wakeLock?.release().catch(() => {});  // stopped while we were asking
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
  if (/^[a-z]$/i.test($('search').value.trim())) return;  // a word just begun: on nearly every work, and the slowest search. Enter still does it
  typingTimer = setTimeout(newSearch, TYPING_PAUSE);
  suggestArtists();
};
// Enter: search now. On a phone it also puts the keyboard away, so the results can be seen.
$('stop-search').onclick = () => {
  clearTimeout(typingTimer);
  $('search').value = '';
  newSearch();
  if (!matchMedia('(hover: none)').matches) $('search').focus();  // on a phone the keyboard would cover the art
};
$('search').onkeydown = event => {
  if (event.key !== 'Enter' || event.isComposing) return;  // composing = picking a Japanese/Chinese character
  clearTimeout(typingTimer);
  newSearch();
  if (matchMedia('(hover: none)').matches) $('search').blur();
};

// artists whose name matches what you type, in the box's own drop-down (a <datalist>)
let suggestAbort = new AbortController();
async function suggestArtists(input = $('search'), list = $('suggestions')) {
  suggestAbort.abort();  // an older, slower answer must not replace this one
  suggestAbort = new AbortController();
  const text = input.value.trim();
  const names = text.length < 2 ? [] : await getJSON('/api/suggest?q=' + encodeURIComponent(text), suggestAbort.signal)
    .catch(() => null);
  if (!names) return;  // stopped by a newer one, or the server is away: keep what's shown
  list.replaceChildren(...names.filter(name => name !== text).map(name => new Option('', name)));
}

// little room: For you, Following, Poems and Shuffle stay in sight beside the Filters button, they aren't filters
const narrow = matchMedia('(max-width: 74em)');
function placeButtons() {
  const focused = document.activeElement;  // moving a button takes its focus away
  if (narrow.matches) $('chosen').before($('for-you'), $('following'), $('poems-only'), $('shuffle'));
  else $('start-slideshow').before($('for-you'), $('following'), $('poems-only'), $('shuffle'));
  if (focused !== document.activeElement) focused.focus({ preventScroll: true });
}
narrow.addEventListener('change', placeButtons);
placeButtons();

// how the wall was before you pressed For you or Poems (a variable too: some browsers block storage)
let wallBefore = kept('wallBefore', 'sessionStorage') || { sort: 'best', highlights: true };
for (const [id, sort] of [['for-you', 'foryou'], ['following', 'following'], ['poems-only', 'poems']]) {
  $(id).onclick = () => {
    if (!isOn($(id))) {
      if (!/^(foryou|following|poems)/.test($('sort').value)) {  // from one to the other: off is still the wall
        wallBefore = { sort: $('sort').value, highlights: isOn($('highlights')) || widening === 'did' };
        keep('wallBefore', wallBefore, 'sessionStorage');
      }
      $('sort').value = sort;
      return $('sort').onchange();
    }
    if (id === 'following' && me?.on_wall) return newSearch();  // you're on it: what's new
    $('sort').value = wallBefore.sort;
    $('highlights').ariaPressed = String(wallBefore.highlights);
    newSearch();
  };
}

document.querySelector('header').addEventListener('keydown', event => {
  if (event.key !== 'Escape' || $('more-filters').ariaExpanded !== 'true') return;
  if (event.target.localName === 'option') return;  // it closes the menu's own list first
  $('more-filters').click();
  $('more-filters').focus();
});
$('more-filters').onclick = () => {
  const open = document.querySelector('header').classList.toggle('filtering');
  $('more-filters').ariaExpanded = String(open);
};
$('department').onchange = newSearch;
$('era').onchange = newSearch;
$('sort').onchange = () => {
  // 1,559 works are too few to know your taste, and people write about the others too
  if (/^(foryou|following|poems)/.test($('sort').value)) $('highlights').ariaPressed = 'false';
  newSearch();
};

$('highlights').onclick = () => {
  widening = 'no';
  $('highlights').ariaPressed = isOn($('highlights')) ? 'false' : 'true';
  newSearch();
};

$('shuffle').onclick = () => {
  seed = newSeed();
  $('sort').value = 'mix';
  newSearch();
};

$('start-slideshow').onclick = () => {
  const first = works.findIndex(work => !work.gone);
  if (first === -1) return;
  openWork(first);
  startSlideshow();  // now, not once the picture is here: closed before that, it must stay closed
};

// Viewer
$('previous').onclick = () => goTo(-1);
$('next').onclick = () => goTo(1);
$('close').onclick = closeViewer;
$('viewer').oncancel = event => {  // Esc
  event.preventDefault();
  if (minuteTimer) return stopSlideshow();
  if (hunting) return showSpot(null);  // gives up the hunt, without an answer
  if (spotMoved) return spotMoved();  // you were placing a spot: only that ends
  closeViewer();
};

$('play').onclick = () => {
  if (slideTimer) stopSlideshow();
  else startSlideshow();
};

$('viewer').onclose = () => {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});  // closed with X while full screen
  if (!stayHere) document.title = $('account').open ? titleBefore : 'Bleu Museum';  // the page under it
  // a save changed what the page under the viewer shows: route() asks for it again (not over a poem you're writing)
  if (saveCount !== savesBefore && !unsavedBox()) pageHash = '';
  if (location.hash.startsWith('#work/')) {
    // Back, not one more entry: else every work you opened leaves a Back press that does nothing
    if (history.state?.inside && !stayHere) history.go(-(history.state.steps || 1));
    else history.replaceState(null, '', location.pathname + location.search);
    if (!location.hash && !stayHere && $('account').open) $('account').close();  // opened from a link: no page left under it
  }
  stayHere = false;
  stopSlideshow();
  // back on the gallery at the work you ended on, not the one you opened (keyboard users keep their place)
  const last = viewing ? null : works[current];
  if (last) [...$('grid').children].find(card => card.work === last)?.focus({ preventScroll: true });
  current = -1;
  viewing = null;
};

$('viewer').onkeydown = event => {
  // with Cmd/Ctrl/Alt it's the browser's shortcut (Cmd+← = Back, Cmd+S = save the page), not ours
  if (event.target.matches('input, select, textarea, audio') || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === 'ArrowRight' && !isZoomed()) goTo(1);  // zoomed: the arrows move the picture (zoom.js)
  if (event.key === 'ArrowLeft' && !isZoomed()) goTo(-1);
  if (event.repeat) return;  // a key held down: S and F would flip on and off
  // F = full screen (a slideshow on the big screen); Esc or F again to leave
  if (event.key.toLowerCase() === 'f') {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else $('viewer-layout').requestFullscreen?.().catch(() => {});  // not the <dialog>: Chrome refuses dialogs
  }
  if (event.key.toLowerCase() === 'l') $('lights').click();
  // S = save (not on your own pictures: nothing to save)
  if (event.key.toLowerCase() === 's' && !$('save-box').hidden &&
      !$('viewer-layout').classList.contains('picture')) {
    event.preventDefault();  // the first save asks for a name: the "s" would be typed into it
    $('save').click();
  }
};

// lights off: a dark room around the art. Your choice stays for the next visit.
function setLights(off) {
  $('lights').ariaPressed = String(off);
  $('viewer-layout').classList.toggle('lights-off', off);
}
$('lights').onclick = () => {
  setLights(!isOn($('lights')));
  keep('lights', isOn($('lights')) ? 'off' : 'on');
};
setLights(kept('lights') === 'off');

// phones: swipe the picture left for the next work, right for the one before, down to close
// (not while zoomed: then a drag moves the picture; not with a second finger: that's a pinch)
const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone || '';  // "Europe/Paris": the server's clock is London's
let swipe = null;
$('stage').addEventListener('pointerdown', event => {
  $('viewer').classList.remove('pulled');  // a second finger, mid-pull
  swipe = event.pointerType !== 'mouse' && event.isPrimary && !isZoomed() ? { x: event.clientX, y: event.clientY } : null;
});
// the picture follows the finger
$('stage').addEventListener('pointermove', event => {
  if (!swipe || !event.isPrimary || isZoomed()) return;
  const dx = event.clientX - swipe.x;
  const dy = event.clientY - swipe.y;
  if (Math.hypot(dx, dy) > 8) swipe.way ??= Math.abs(dx) > Math.abs(dy) ? 'sideways' : 'down';  // its first pixels decide
  $('stage').classList.toggle('swiped', Boolean(swipe.way));  // the ring of a spot fades meanwhile
  if (swipe.way === 'sideways') $('big-image').style.transform = `translateX(${dx}px)`;
  if (swipe.way === 'down') {
    $('viewer').classList.add('pulled');
    $('big-image').style.transform = `translateY(${Math.max(0, dy)}px) scale(${1 - Math.max(0, dy) / 1500})`;
  }
});
// and glides back when it isn't going anywhere
async function springBack() {
  const from = $('big-image').style.transform;
  resetZoom();
  if (from && !calm.matches) await ended($('big-image').animate([{ transform: from }, { transform: 'none' }], { ...FLIGHT, duration: 300 }));
  if (swipe?.way !== 'down') $('viewer').classList.remove('pulled');
}
for (const end of ['pointerup', 'pointercancel']) $('stage').addEventListener(end, () => $('stage').classList.remove('swiped'));
$('stage').addEventListener('pointerup', event => {
  if (!swipe || !event.isPrimary) return;
  const dx = event.clientX - swipe.x;
  const dy = event.clientY - swipe.y;
  const { way } = swipe;
  swipe = null;
  if (way === 'down' && dy > 90) return closeViewer();  // flies to its card from under the finger
  if (way === 'sideways' && Math.abs(dx) > 50 && Math.abs(dx) > 2 * Math.abs(dy)) goTo(dx < 0 ? 1 : -1);  // clearly sideways
  if (way === 'down' || !$('big-image').classList.contains('changing')) springBack();  // too short, or no work that way
});
$('stage').addEventListener('pointercancel', () => {
  if (swipe) springBack();
  swipe = null;
});

// Safari doesn't focus a button you click, so it takes the focus we move next for a keyboard's, and draws its ring
// (on the X of a page that opens, on the work you come back to). While you point, style.css hides it.
document.addEventListener('pointerdown', () => document.documentElement.classList.add('pointing'), true);
document.addEventListener('keydown', () => document.documentElement.classList.remove('pointing'), true);

// iPhones only show :active (a pressed button) on a page that listens to touches
document.addEventListener('touchstart', () => {}, { passive: true });

// "Skip to the art": focus the first work (not the address: "#grid" would go through route())
$('skip').onclick = event => {
  event.preventDefault();
  (document.querySelector('#grid .work') || $('grid')).focus();
};

// arrow keys move around the wall: left and right in order, up and down in the same column
$('grid').addEventListener('keydown', event => {
  const card = event.target.closest('.work');
  if (!card || event.metaKey || event.ctrlKey || event.altKey) return;
  const side = { ArrowLeft: 'previousElementSibling', ArrowRight: 'nextElementSibling', ArrowUp: 'previousElementSibling', ArrowDown: 'nextElementSibling' }[event.key];
  if (!side) return;
  event.preventDefault();  // not a page scroll
  let next = card[side];
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    while (next && next.column !== card.column) next = next[side];
  }
  next?.focus();
});

// Firefox leaves a work half under the sticky bar when the keyboard moves up to it
$('grid').addEventListener('focusin', event => {
  if (!document.documentElement.classList.contains('pointing')) event.target.scrollIntoView({ block: 'nearest' });
});

// "/" anywhere on the gallery: jump to the search box
document.addEventListener('keydown', event => {
  if (event.key !== '/' || event.target.matches?.('input, select, textarea') || document.querySelector('dialog[open]')) return;
  event.preventDefault();
  $('search').focus();
  $('search').select();
});

// Page
window.addEventListener('scroll', loadIfNearBottom, { passive: true });

// small screens: the bar makes room for the art as you scroll down, and comes back as you scroll up
let lastScroll = 0;
window.addEventListener('scroll', () => {
  const moved = scrollY - lastScroll;
  if (Math.abs(moved) < 8 && scrollY > 0) return;  // a finger resting on the screen trembles
  document.querySelector('header').classList.toggle('away', moved > 0 && scrollY > 200);
  lastScroll = scrollY;
}, { passive: true });
window.addEventListener('resize', loadIfNearBottom);


// ========== 8. START ==========

async function fillDepartments() {
  const departments = await getJSON('/api/departments');
  $('department').append(...departments.map(([name]) => new Option(t(name), name)));
}

// viewer: copy this work's link (its address is #work/id)
const shareWork = shareButton(() => location.href, t('Copy the address bar'));
shareWork.id = 'share-work';
shareWork.prepend(iconOf('share-icon'));
shareWork.className = 'quiet';
$('work-details').open = kept('details') === true;
$('work-details').firstElementChild.onclick = () => keep('details', !$('work-details').open);
window.addEventListener('beforeprint', () => {
  $('work-details').open = true;
  // paper has no buttons: every poem and collection is there, whole
  for (const more of document.querySelectorAll('button.more')) more.click();
  for (const poem of document.querySelectorAll('details.poem:not([open])')) {
    poem.open = true;
    poem.classList.add('for-paper');
  }
});
window.addEventListener('afterprint', () => {
  $('work-details').open = kept('details') === true;
  for (const poem of document.querySelectorAll('details.for-paper')) {
    poem.open = false;
    poem.classList.remove('for-paper');
  }
});
$('work-actions').append(shareWork);

readSearch();  // a shared search, or this one before a reload
// the page opened while the server was restarting: ask again until it answers, like the gallery does
async function untilItWorks(ask) {
  for (;;) {
    try {
      return await ask();
    } catch {
      if (!works.length) showDown();
      await new Promise(resolve => setTimeout(resolve, RETRY_TIME));
    }
  }
}
const departmentsReady = untilItWorks(fillDepartments);

// Phones drop a tab in the background and load it again when you come back: same shuffle, same place on the wall.
// (At the top there's no place to keep: a reload gives a new shuffle.)
let returning = false;         // still on the way back: nothing worth remembering yet
const reloaded = performance.getEntriesByType('navigation')[0]?.type !== 'navigate';
let pagePlace = reloaded ? kept('page', 'sessionStorage') : null;  // how far down the open profile, collection or Settings was

const placesLeft = new Map();  // hash -> where you were when you left that page

// how far down, and in a collection also the work at the top of the screen: the heights of the pictures aren't known when you come back
function placeNow() {
  let [card, at] = [null, Infinity];
  for (const other of $('account-body').querySelectorAll('.mini')) {
    const { top } = other.getBoundingClientRect();
    if (top >= 0 && top < at) [card, at] = [other, top];
  }
  return { hash: pageShown, top: $('account').scrollTop, key: card && keyOf(card.work), at };
}

// where a page starts: at its top, unless you come Back to it, or were on it before the reload
function startOf(hash) {
  const place = pagePlace?.hash === hash ? pagePlace : { top: 0 };
  pagePlace = null;
  return place;
}

let goingDown = 0;
async function goDown({ top, key, at }) {
  const mine = ++goingDown;
  $('account').scrollTop = top;
  if (!top) return;
  // Safari scrolls a page that just opened to its X, a frame later: say it again after that
  for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);
  if (mine === goingDown && $('account').scrollTop === 0) $('account').scrollTop = top;
  // the cards get their real heights now: keep that work where it was, until they're still or you scroll yourself
  const card = key && [...$('account-body').querySelectorAll('.mini')].find(card => keyOf(card.work) === key);
  if (!card) return;
  const yours = new AbortController();
  for (const event of ['wheel', 'touchstart', 'pointerdown', 'keydown']) $('account').addEventListener(event, () => yours.abort(), { signal: yours.signal, passive: true });
  for (let i = 0; i < 40 && mine === goingDown && card.isConnected && !yours.signal.aborted; i++) {
    const off = card.getBoundingClientRect().top - at;
    if (Math.abs(off) >= 1) $('account').scrollTop += off;
    await new Promise(requestAnimationFrame);
  }
  yours.abort();
}

function rememberPlace() {
  if (document.visibilityState === 'visible' || returning) return;
  const card = scrollY > innerHeight && [...$('grid').children].find(c => c.getBoundingClientRect().bottom > innerHeight / 3);
  if (!pagePlace) keep('page', $('account').open ? placeNow() : null, 'sessionStorage');
  keep('place', card ? { search: location.search, seed, id: card.work.id, top: card.getBoundingClientRect().top, count: works.length }
    : null, 'sessionStorage');
}
document.addEventListener('visibilitychange', rememberPlace);

async function firstLoad() {
  const place = kept('place', 'sessionStorage');
  if (!place || !reloaded || place.search !== location.search) return loadMore();

  returning = true;
  seed = place.seed;
  const mySearch = searchNumber;
  const card = () => [...$('grid').children].find(c => c.work.id === place.id);
  while (!card() && works.length < place.count && !retryTimer && mySearch === searchNumber) {
    const before = offset;
    await loadMore();
    if (offset === before) break;
  }
  if (card() && mySearch === searchNumber && scrollY === 0) {
    for (let i = 0; i < 4; i++) {  // the cards there get their real height once they're on screen
      scrollBy(0, card().getBoundingClientRect().top - place.top);
      await new Promise(requestAnimationFrame);
    }
  }
  returning = false;
}

if (new URLSearchParams(location.search).has('dept')) departmentsReady.then(() => { readSearch(); firstLoad(); });
else firstLoad();
const allScripts = new Promise(done => document.addEventListener('DOMContentLoaded', done));  // a work needs zoom.js, which comes after this file
Promise.all([untilItWorks(refreshMe), allScripts]).then(() => $('account').open || route());  // open already: you're logging in, stay there


// ========== 9. ACCOUNTS ==========

const MAX_PICTURE = 5 * 1024 * 1024;   // same limit as the server
const MAX_SOUND = 20 * 1024 * 1024;
const MAX_SIDE = 2400;                 // px, the long side of an uploaded picture: plenty for the viewer
const FACE_SIDE = 384;                 // the short side of your profile picture: it fills a circle of 128, and a phone has 3 dots per px

let me = null;                 // your profile when logged in, else null

const LOGGED_OUT = t('You were logged out');
const OTHER_ACCOUNT = t('Another account logged in from another tab: reload this page');

let knowsYou = false;          // refreshMe() had its first answer
let wallIsOld = false;         // you made or changed something: the wall behind doesn't show it yet

// fetch() can't say how much of a big file is sent: this does, onSent(0 to 1)
function upload(url, { method, headers, body, signal }, onSent) {
  return new Promise((done, fail) => {
    const request = new XMLHttpRequest();
    request.open(method, url);
    for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value);
    request.upload.onprogress = ({ loaded, total }) => onSent(total ? loaded / total : 0);
    request.onload = () => done(new Response(request.responseText, { status: request.status }));
    request.onerror = request.onabort = fail;
    signal?.addEventListener('abort', () => request.abort());
    request.send(body);
  });
}

// POST to the server. body = an object (sent as JSON) or a picture file (sent as it is).
async function post(url, body = {}, headers = {}, onSent, signal) {
  const isFile = body instanceof Blob;
  const response = await (onSent ? upload : fetch)(url, {
    method: 'POST',
    // who this page thinks you are: the server refuses if another tab changed the account
    headers: { 'Content-Type': isFile ? body.type : 'application/json', ...me && { 'X-Account': me.username }, ...headers },
    body: isFile ? body : JSON.stringify(body),
    signal,
  }, onSent).catch(() => { throw new Error(SERVER_DOWN); });  // not the browser's "Failed to fetch"
  const answer = await response.json().catch(() => ({}));
  if (response.status === 401 && me) {  // the session ended elsewhere ("Log out everywhere", expired)
    refreshMe().catch(() => {});        // the header shows "Log in" again
    answer.error = LOGGED_OUT;
    toast(LOGGED_OUT);
  }
  // the whole answer rides along: a login can say "now the app's code" (answer.mfa)
  if (response.ok && /^\/api\/(poems|shelf|recordings|collections|pics)\b(?!.*(like|pin)$)/.test(url)) wallIsOld = true;
  if (!response.ok) throw Object.assign(new Error(answer.error ? fromServer(answer.error) : t('Error ') + response.status), { answer });
  if (answer.woke) setTimeout(wokeUp, 1500, answer.woke);  // after "Posted" or "Added"
  return answer;
}

// post() for a button on its own: if it fails, a toast says why (a form has a red line for that). -> did it work?
async function postOrToast(url, body) {
  try {
    await post(url, body);
    return true;
  } catch (problem) {
    toast(problem.message);
    return false;
  }
}

async function postPicture(url, file) {
  const isFace = url === '/api/avatar';
  const clean = await cleanPicture(file, isFace);
  // a small one for the wall and the lists, in the same upload. A face is small already
  const small = isFace || clean === file ? new Blob([]) : await smallCopy(clean);
  if (clean.size + small.size > MAX_PICTURE) throw new Error(t('Pictures must be under 5 MB'));
  return post(url, new Blob([clean, small], { type: clean.type }), small.size ? { 'X-Small': small.size } : {});
}

// your pictures from before the small copies: this page makes theirs, one after the other, while you look at the collection
let makingSmall = false;
async function makeSmallOnes(pictures) {
  if (makingSmall) return;
  makingSmall = true;
  try {
    for (const { id, filename } of pictures) {
      const small = await smallCopy(await (await fetch('/uploads/' + filename)).blob());
      if (small.size) await post(`/api/pics/${id}/small`, small);
    }
  } catch {}  // the next visit goes on
  makingSmall = false;
}

async function smallCopy(picture) {
  const bitmap = await createImageBitmap(picture).catch(() => null);
  if (!bitmap) return new Blob([]);
  const scale = Math.min(1, 800 / Math.max(bitmap.width, bitmap.height));  // px: a card on a screen with 2 dots per px
  const canvas = make('canvas');
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext('2d');
  context.fillStyle = '#fff';  // JPEG has no see-through
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return await new Promise(done => canvas.toBlob(done, 'image/jpeg', .8)) || new Blob([]);
}

// Redraw a picture before it leaves the computer. That drops its hidden data (EXIF: the GPS
// place, the camera, the time), keeps phone photos upright, and shrinks big ones under 5 MB.
async function cleanPicture(file, isFace) {
  const bitmap = await createImageBitmap(file).catch(() => null);  // upright, like the photo app shows it
  if (!bitmap) return file;  // not a picture this browser can read: the server explains why not
  const scale = Math.min(1, isFace ? FACE_SIDE / Math.min(bitmap.width, bitmap.height) : MAX_SIDE / Math.max(bitmap.width, bitmap.height));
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
  // a photo kept as PNG (a big screenshot) can stay over the limit: as JPEG it's a tenth of that
  if (blob?.size > MAX_PICTURE && type === 'image/png') return cleanPicture(new File([blob], file.name), isFace);
  return blob || file;
}

// How much is new: on your name (news), and on Following (what they made)
function showBadges() {
  for (const [button, count] of [[$('account-button'), me?.news], [$('following'), me?.on_wall]]) {
    button.querySelector('.badge')?.remove();
    button.removeAttribute('aria-label');
    if (!count) continue;
    const many = count > 20 ? '20+' : count;
    button.setAttribute('aria-label', t`${button.textContent.trim()}: ${many} new`);
    button.prepend(make('span', 'badge', many));  // first: the end of a long name is cut, and Following ends off a small screen
  }
}

function sayWallSeen() {
  if (!me) return;
  me.on_wall = 0;
  showBadges();
  post('/api/seen', { what: 'wall' }).catch(() => {});  // the number comes back: no harm
}

async function refreshMe() {
  let fresh, asked;
  do {
    asked = saveCount;
    fresh = await getJSON('/api/me');
  } while (asked !== saveCount);  // you pressed Save meanwhile: this one doesn't know it, and would undo the button
  const other = knowsYou && fresh?.username !== me?.username;
  knowsYou = true;
  me = fresh;
  const game = kept('guess');
  if (me && game?.by === '') keep('guess', { ...game, by: me.username });  // played before you logged in: yours, not the next person's
  for (const [key, { by }] of halfSaid) if (me && by && by !== me.username) halfSaid.delete(key);  // not for the next account
  if (me && [kept('notes'), notesHere].some(all => all && all.owner !== me.username)) forgetNotes();
  if (other && $('viewer').open && shown()[current]) showNote(shown()[current]);
  else sendNotes();
  if (other && /^(foryou|following)$/.test($('sort').value)) newSearch();  // these walls are someone's: not the next person's
  const button = $('account-button');
  button.replaceChildren();
  if (me?.avatar) button.append(makeAvatar('mini-avatar', me.avatar));
  button.append(make('span', 'name', me ? me.display_name : t('Log in')));
  button.classList.remove('asking');
  showBadges();
  fillSaveBox();
  hideBlocked();
}

// --- links and the Back button ---
// Every account page has its own address (#user/alice, #collection/3, #settings),
// so you can share it, and the browser's Back button goes to the page before.

function go(hash, title) {
  pageHash = hash;
  // #user/ALICE is #user/alice: a new entry would send Back to a link that goes forward again
  if (location.hash.toLowerCase() === hash.toLowerCase()) history.replaceState(history.state, '', hash);
  else history.pushState(null, '', hash);
  setTitle(title);  // the tab and the Back button's history menu name the page
}

function setTitle(name) {
  document.title = name ? name + ' · Bleu Museum' : 'Bleu Museum';
}

function route(back = false) {
  const work = location.hash.match(/^#work\/(\d+)$/);
  if (work) return openLinkedWork(Number(work[1]));
  if ($('viewer').open) closeViewer();  // Back from a work
  if ($('account').open && pageHash && pageHash === location.hash) return;  // the page under it, as you left it
  if (back === true && placesLeft.has(location.hash)) pagePlace = placesLeft.get(location.hash);
  const write = location.hash.match(/^#write\/(\d+)(?:\/([^/]*))?\/?$/);  // #write/39799/haiku: a link for a theme
  if (write) {  // typed by hand: "Haïku" and "acrostiche" too. URLSearchParams decodes, and never throws
    const typed = new URLSearchParams('kind=' + (write[2] || '')).get('kind').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const [id, kind] = [Number(write[1]), Object.keys(KINDS).find(kind => typed.startsWith(kind))];
    history.replaceState(history.state, '', `#write/${id}${kind ? '/' + kind : ''}`);  // else the page adds a step: Back would come here again
    return showWriting(id, kind);
  }
  const add = location.hash.match(/^#add\/(song|book|recording)\/(\d+)$/);
  if (add) return showAdding(add[1], Number(add[2]));
  const reply = location.hash.match(/^#reply\/(\d+)$/);
  if (reply) return showReplying(Number(reply[1]));
  const send = location.hash.match(/^#send\/(\d+)(?:\/(\w+))?$/);
  if (send) return showSending(Number(send[1]), send[2]);
  const artist = location.hash.match(/^#artist\/(.+)$/);
  if (artist) return showArtist(new URLSearchParams('name=' + artist[1].replaceAll('+', '%2B').replaceAll('&', '%26')).get('name'));  // decodes, and never throws
  const match = location.hash.match(/^#(user|collection|poem|hang|postcard|booklet)\/(\w+)$/);
  if (match?.[1] === 'user') showProfile(match[2]);
  else if (match?.[1] === 'collection') showCollection(Number(match[2]));
  else if (match?.[1] === 'poem') showPoem(Number(match[2]));
  else if (match?.[1] === 'booklet') showBooklet(Number(match[2]));
  else if (match?.[1] === 'postcard') showPostcard(Number(match[2]));
  else if (match?.[1] === 'hang') showHung(Number(match[2]));
  else if (location.hash === '#sent') showSent();
  else if (location.hash === '#awake') showAwake();
  else if (location.hash === '#guess') showGuess();
  else if (/^#pair\/\d{1,9}$/.test(location.hash)) showChoosing(Number(location.hash.slice(6)));
  else if (/^#pair\/\d{1,9}\/\d{1,9}$/.test(location.hash)) showPair(...location.hash.slice(6).split('/').map(Number));
  else if (/^#time(\/-?[1-9]\d{0,3})?$/.test(location.hash)) showTime(Number(location.hash.slice(6)) || 0);
  else if (location.hash === '#notebook') showNotebook();
  else if (/^#word(\/\d{4}-\d\d-\d\d)?$/.test(location.hash)) showWord(location.hash.slice(6));
  else if (/^#word-poem\/\d{4}-\d\d-\d\d(\/\d{1,9})?$/.test(location.hash)) showWordWriting(location.hash.slice(11));
  else if (location.hash === '#card') showCard();
  else if (/^#year\/20\d\d$/.test(location.hash)) showYear(Number(location.hash.slice(6)));
  else if (location.hash === '#settings') me ? showSettings() : showLogin(showSettings);  // log in, then on to Settings
  else {
    leavePage();  // Back while a page was loading
    if ($('account').open) $('account').close();
  }
}

window.addEventListener('popstate', () => {
  if (location.search !== searchShown) {  // Back to the search before
    readSearch();
    newSearch();
  }
  route(true);
});
// closing the viewer goes Back, and you're at the work you ended on: the browser must not scroll to where you left
history.scrollRestoration = 'manual';

// Back on this tab or window: another one may have logged out, changed account or saved works meanwhile.
// An open page of the account before goes away, or its Settings would be saved onto the new account.
window.addEventListener('focus', async () => {
  const before = me?.username;
  await refreshMe().catch(() => {});
  if (me?.username !== before && $('account').open) {
    pageHash = '';  // it was the account before's
    route();
  }
});

async function openLinkedWork(id) {
  if ($('viewer').open && shown()[current]?.id === id) return;
  leavePage();  // Back while a page was loading: it must not open over the work
  try {
    viewing = [await getJSON('/api/work/' + id)];
    openWork(0);
  } catch (problem) {
    if (problem.message !== '404') return toast(SERVER_DOWN, { label: t('Try again'), run: () => location.hash === '#work/' + id && openLinkedWork(id) });  // the address stays
    history.replaceState(null, '', location.pathname + location.search);  // no such work: just the gallery
    $('account').close();  // the address is the gallery now: no account page left over it
    toast(t('That work isn’t here'));
  }
}

// --- small builders ---

// someone's picture (no file: the grey silhouette of style.css)
function makeAvatar(className, file) {
  const face = make('img', className);
  face.alt = '';
  if (file) face.src = '/uploads/' + file;
  return face;
}

async function copyText(text) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  // your phone, over plain http://<this computer's IP>: browsers keep the clipboard for https. The old way still works
  const box = make('textarea');
  box.value = text;
  box.readOnly = true;  // or the phone's keyboard pops up
  box.style.cssText = 'position: fixed; top: 0; opacity: 0;';
  const before = document.activeElement;
  // in the page on top: nothing outside it can be selected (and Safari doesn't focus a button you tap)
  ($('viewer').open ? $('viewer') : $('account').open ? $('account') : document.body).append(box);
  box.select();
  const copied = document.execCommand('copy');
  box.remove();
  before.focus({ preventScroll: true });
  if (!copied) throw new Error('not copied');
}

// Copies the link (a function = read it at click time); shows `fallback` (or the link) when there's no clipboard
function shareButton(link, fallback = link) {
  const share = make('button');
  const words = make('span', '', t('Share'));
  share.append(words);
  share.onclick = async () => {
    try {
      await copyText(typeof link === 'function' ? link() : link);
      words.textContent = t('Link copied ✓');
    } catch {
      words.textContent = fallback;
    }
    setTimeout(() => { words.textContent = t('Share'); }, 2000);
  };
  return share;
}

let pageNumber = 0;  // grows when you open or close a page: an answer still on its way is then too late

function leavePage() {
  if ($('account').open && pageShown) placesLeft.set(pageShown, placeNow());
  hush();
  pageNumber++;
  clearTimeout(loadingTimer);
}

function openAccount(...parts) {
  leavePage();
  if ($('account').open && !$('account-body').classList.contains('again')) offerUnsaved();  // on to another page
  pageHash = pageShown = '';  // showPage() writes the new one
  $('account-body').replaceChildren(...parts);
  if (!$('account').open) $('account').showModal();
  else if (document.activeElement === document.body && !$('account-body').classList.contains('again')) {
    // the button you pressed went with its page: go on from the new page's title (a screen reader says it)
    const title = $('account-body').querySelector('h2');
    title?.setAttribute('tabindex', '-1');
    title?.focus({ preventScroll: true });
  }
}

// A page with its own address. The same one again (after a change): no entrance animation.
let pageShown = '';            // like pageHash, but stays when the page is out of date
function showPage(hash, title, ...parts) {
  const again = pageShown === hash && $('account').open;
  $('account-body').classList.toggle('again', again);
  openAccount(...parts);
  if (!again) goDown(startOf(hash));
  pageShown = hash;
  go(hash, title);
}

// A page is on its way: if it takes more than a blink, open with "Loading…" so the click
// is answered at once. Fast answers never show it.
// Gives null when it didn't come (a page says so: `gone` for a 404, else `retry` is its button),
// or when you went elsewhere meanwhile: a late page must not cover the one you're on.
let loadingTimer = null;
async function fetchPage(url, hash, retry, gone) {
  leavePage();
  let mine = pageNumber;
  const again = pageShown === hash && $('account').open;  // it's on screen already: it stays until the new one is here
  if (!again) loadingTimer = setTimeout(() => {
    openAccount(make('p', 'loading', t('Loading…')));
    mine = pageNumber;  // that was us, not you
  }, 150);
  try {
    const page = await getJSON(url);
    return mine === pageNumber ? page : null;
  } catch (problem) {
    if (mine !== pageNumber) return null;
    // only a 404 means it's gone; anything else (server stopped, a crash) is worth another try
    if (problem.message === '404') notHere(...gone);
    else notLoaded(retry);
    return null;
  } finally {
    if (mine === pageNumber) clearTimeout(loadingTimer);  // else it's the next page's timer
  }
}

// the page didn't come: say why, with a way to go on
function notLoaded(retry) {
  const again = make('button', 'main', t('Try again'));
  again.onclick = retry;
  openAccount(make('h2', '', t('This page did not load')), make('p', 'soft', SERVER_DOWN), again);
  setTitle(t('Not loaded'));  // after it: "Go back" needs the name of the page you leave
}

// a link to something that isn't there (any more)
function notHere(title, why) {
  const back = make('button', 'main', t('Back to the gallery'));
  back.onclick = () => $('account').close();
  openAccount(make('h2', '', title), make('p', 'soft', why), back);
  setTitle(t('Not found'));
}

// a name, a password or a code: a phone must not capitalize or "correct" it, nor a spell checker send it away
function asTyped(input) {
  input.autocapitalize = 'none';
  input.setAttribute('autocorrect', 'off');
  input.spellcheck = false;
}

// A label with an input inside:  field('Name')  ->  { label, input }
function field(text, type = 'text', value = '') {
  const label = make('label', 'field', text);
  const input = make(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') input.type = type;
  if (type !== 'file') input.value = value;
  label.append(input);
  if (type === 'password') {
    asTyped(input);         // "Show" makes it a normal text field
    input.required = true;  // an empty try would only count as a wrong password
    input.autocomplete = 'current-password';  // the password manager can fill it in
    // see what you typed (a typo in a password is invisible otherwise)
    const eye = make('button', 'show-password', t('Show'));
    eye.setAttribute('aria-pressed', 'false');
    eye.setAttribute('aria-label', t('Show password'));
    eye.onclick = event => {
      event.preventDefault();  // a click inside a label would also move focus around
      const shown = input.type === 'password';
      input.type = shown ? 'text' : 'password';
      eye.textContent = shown ? t('Hide') : t('Show');
      eye.setAttribute('aria-pressed', String(shown));
      input.focus();
    };
    const box = make('span', 'eye-box');  // the button sits on the input, whatever comes below it
    input.replaceWith(box);
    box.append(input, eye);
    // Caps Lock: the usual reason a right password "doesn't work"
    const caps = make('span', 'caps-warning', t('Caps Lock is on'));
    caps.hidden = true;
    caps.setAttribute('role', 'status');
    input.addEventListener('keyup', event => { caps.hidden = !event.getModifierState?.('CapsLock'); });
    input.addEventListener('blur', () => { caps.hidden = true; });
    label.append(caps);
  }
  return { label, input };
}

// what the server accepts, said before you try and not after
function addRule(field, text) {
  const rule = make('span', '', text);
  field.label.append(rule);
  return rule;
}

// A form that runs action() on submit and shows its error, if any.
function makeForm(title, fields, buttonText, action) {
  const form = make('form', 'stack');
  const owner = me?.username;
  const error = make('p', 'error');
  error.setAttribute('role', 'alert');
  const button = make('button', '', buttonText);
  button.type = 'submit';
  form.append(...(title ? [make('h3', '', title)] : []), ...fields.map(f => f.label), error, button);
  form.onsubmit = async event => {
    event.preventDefault();
    error.textContent = '';
    const before = document.activeElement;
    // getAttribute: Firefox says "" for .autocomplete
    const again = fields.find(f => f.input.getAttribute('autocomplete') === 'current-password')?.input;
    const tried = again?.value;
    button.disabled = true;
    try {
      if (owner && me && me.username !== owner) throw Error(OTHER_ACCOUNT);  // what you typed is not for that account
      await action();
    } catch (problem) {
      error.textContent = problem.message;
      if (!form.isConnected && !again) toast(t('It wasn’t sent.') + ' ' + problem.message);  // you left: nobody reads the red line
      // most likely a wrong password: ready to type it again. Not if you did already, or went to another box or button
      // meanwhile (the login may have moved you on to the code)
      const now = document.activeElement;
      const stayed = [before, button, document.body].includes(now) && !now.matches('input, textarea, select');
      if (again && again.value === tried && (now === again || stayed)) {
        again.focus({ preventScroll: true });  // you may have scrolled while it was sent
        again.select();
      }
    } finally {
      button.disabled = false;
      // Chrome and Firefox take the keyboard off a disabled button: back to it, unless you went elsewhere
      if (before === button && document.activeElement === document.body) button.focus({ preventScroll: true });
    }
  };
  return form;
}

// You can go on typing while a form is sent. was = stateOf(fields) when you pressed: saved() says if something changed since.
// Then the form stays, for what isn't saved yet; its next press changes what the first one made
const stateOf = fields => JSON.stringify(fields.map(({ input }) => input.type === 'checkbox' ? input.checked : input.value));
function saved(form, fields, was) {
  JSON.parse(was).forEach((value, i) => { if ('saved' in fields[i].input) fields[i].input.saved = value; });  // see offerUnsaved()
  if (stateOf(fields) === was) return false;
  form.querySelector('[type=submit]').textContent = t('Save changes');
  toast(t('Saved'));
  return true;
}

// --- log in / sign up ---

// then = what to do once you're in (default: your profile)
let onceLoggedIn;  // what you pressed that needs an account: done as soon as you're in
// why: what the account is for, under the title
function showLogin(then = () => showProfile(me.username), why = '') {
  const wish = onceLoggedIn;
  onceLoggedIn = null;  // for this login only, not for one tomorrow
  const name = field(t('Username'));
  const password = field(t('Password'), 'password');
  name.input.autocomplete = 'username';
  asTyped(name.input);
  name.input.maxLength = 20;           // the server's limits
  name.input.required = true;
  password.input.maxLength = 200;
  const code = codeField();
  const enter = async url => {
    let last;
    try {
      ({ last } = await post(url, { username: name.input.value, password: password.input.value,
                                    ...(code.label.hidden ? {} : { code: code.input.value }) }));
    } catch (problem) {
      if (problem.answer?.mfa) {
        const firstAsk = code.label.hidden;
        code.label.hidden = false;
        lostPhone.hidden = false;
        code.input.value = '';
        code.input.focus();
        if (firstAsk) return;  // the next step, not a mistake: the box says what to type
      }
      throw problem;  // its message says what to do: "Enter the 6-digit code…" or "Wrong code…"
    }
    await refreshMe();
    await wish?.();
    then();
    // the login before this one: if it wasn't you, someone has your password
    const before = last ? t`Last login: ${deviceName(last.ua)} · ${last.ip || t('address not recorded')} · ${shortDate(last.time)}` : '';
    // a recovery code (longer than the app's 6 digits) works once: say how many are left, before there are none
    if (code.input.value.replace(/\W/g, '').length > 6) {
      toast(t`Recovery code used, ${me.recovery_left} left. ${before}`, {
        label: t('Settings'),
        run: async () => {
          showSettings();
          $('account-body').querySelector('.mfa').scrollIntoView({ block: 'center' });
        },
      });
    } else if (before) toast(before);
  };

  let joining = false;
  const form = makeForm(t('Log in'), [name, password, code], t('Log in'), () => enter(joining ? '/api/signup' : '/api/login'));
  if (why ||= wish?.why) form.querySelector('h3').after(make('p', 'soft', why));
  const rules = [addRule(name, t('3 to 20 letters, numbers or _')), addRule(password, t('8 characters or more'))];

  // the same form makes accounts too: what you typed stays
  const other = make('button', 'quiet');
  const show = () => {
    const title = joining ? t('Create an account') : t('Log in');
    setTitle(title);
    form.querySelector('h3').textContent = title;
    form.querySelector('.error').textContent = '';
    form.querySelector('.error + button').textContent = joining ? t('Sign up') : t('Log in');
    other.textContent = joining ? t('Have an account? Log in') : t('New here? Create an account');
    password.input.autocomplete = joining ? 'new-password' : 'current-password';
    for (const rule of rules) rule.hidden = !joining;
    forgot.hidden = joining;
    code.label.hidden = lostPhone.hidden = true;  // shown when the server asks for a code (two-step login is on)
  };
  other.onclick = () => {
    joining = !joining;
    show();
    (name.input.value ? password : name).input.focus();
  };
  const lostPhone = lostPhoneButton(code);
  // no email here, so no reset link: say who can help instead of leaving people stuck
  const forgot = make('p', 'soft', t('Forgot your password? Ask whoever runs this server: they can set a new one.'));
  form.append(lostPhone, other, forgot);
  show();
  openAccount(form);
  if (!matchMedia('(hover: none)').matches) name.input.focus();  // not on a phone: its keyboard would cover the page
}

// --- profile page ---

async function showProfile(username) {
  const profile = await fetchPage(`/api/profile/${encodeURIComponent(username)}?zone=${encodeURIComponent(ZONE)}`, '#user/' + username,
    () => showProfile(username), [t('Nobody here'), t`There is no “${username}” in this museum.`]);
  if (!profile) return;
  if ((me?.username === profile.username) !== profile.mine) {  // logged out from another device, or another account in another tab
    const was = me;
    await refreshMe();
    if (was && !me) toast(LOGGED_OUT);
  }

  if (!profile.mine) profile.collections = profile.collections.filter(c => c.art_count + c.pic_count);  // an empty one is only for who fills it

  const head = make('div', 'profile-head');
  const names = make('div');
  names.append(make('h2', '', profile.display_name), joinedLine(profile));
  if (profile.bio) {
    const bio = make('p', 'bio', profile.bio);
    names.append(bio);
    if (profile.bio.length > 330 || profile.bio.split('\n').length > 6) names.append(fold(bio, t('Read the whole bio')));  // the page is about what they made
  }
  if (profile.stamps.length) {
    const shown = make('ul', 'stamps');
    shown.append(...profile.stamps.filter(name => name in STAMPS).map(name => stampOf(name)));
    names.append(shown);
  }
  head.append(makeAvatar('avatar', profile.avatar), names, statsLine(profile));
  head.append(profileActions(profile));

  const parts = [head];
  if (profile.mine && profile.news.length) parts.push(newsSection(profile.news));
  if (profile.postcards?.length || profile.sent_some) parts.push(postcardSection(profile.postcards, profile.sent_some));
  if (profile.common.artists.length || profile.common.works.length) parts.push(commonSection(profile));
  const winter = [0, 11].includes(new Date().getMonth());  // when people look back
  if (profile.memories?.length || profile.mine && winter) parts.push(memorySection(profile, winter));
  const named = (id, part) => Object.assign(part, { id });  // where the counts at the top take you
  // the short lists first (collections, artists, songs), then the poems. What only you see comes last
  if (profile.mine || profile.collections.length || !(profile.artists.length || profile.poems.length || profile.shelf.length)) {  // a visitor: no empty box under the rest
    const card = cardWith(collectionList(profile));
    if (profile.mine) card.append(newCollectionButton());
    parts.push(named('part-collections', sectionOf(profile.mine ? t('Your collections') : t('Collections'), card)));
  }
  if (profile.shares?.length) {
    parts.push(sectionOf(t('Shared with you'), cardWith(...profile.shares.map(({ id, name, display_name, joined }) => {
      const open = make('button', 'quiet row', name);
      open.append(make('span', 'soft whose', t`by ${display_name}` + (joined ? '' : t(' · you’re invited'))));
      open.onclick = () => showCollection(id);
      return open;
    }))));
  }
  if (profile.mine || profile.artists.length) parts.push(named('part-artists', artistSection(profile)));
  if (profile.mine || profile.shelf.length) parts.push(named('part-shelf', shelfSection(profile)));
  if (profile.mine || profile.poems.length) parts.push(named('part-poems', poemSection(profile)));
  if (profile.booklets.length || profile.mine && profile.poems.length > 1) parts.push(bookletSection(profile));
  if (profile.liked?.length) parts.push(likedPoems(profile.liked));
  if (profile.mine) {
    let list = followingSection(profile.following);
    parts.push(list);
    const again = person => {  // followed just under your list: they are in it at once
      profile.following = profile.following.filter(({ username }) => username !== person.username);
      if (person.followed) profile.following.unshift(person);
      const fresh = followingSection(profile.following);
      list.replaceWith(fresh);
      list = fresh;
    };
    if (profile.meet?.length) parts.push(sectionOf(t('People to discover'), peopleToMeet(profile.meet, again)));
  }
  if (profile.mine && profile.recent?.length) parts.push(sectionOf(t('Recently opened'), recentCard(profile.recent)));
  if (profile.mine && !winter) parts.push(cardWith(cardRow(), notebookRow(), yearRow(profile)));
  if (profile.mine && profile.taste?.length) parts.push(sectionOf(t('Your taste'), tasteCard(profile.taste)));
  if (me && !profile.mine) {
    const foot = make('div', 'profile-foot');
    foot.append(...(profile.blocked ? [] : [blockButton(profile)]), reportButton('account', profile.username, profile.display_name));
    parts.push(foot);
  }
  showPage('#user/' + profile.username, profile.display_name, ...parts);
}

// "Report": pick why, and whoever runs this server hears of it
function reportButton(kind, thing, name) {
  const button = make('button', 'quiet', t('Report'));
  button.setAttribute('aria-label', t`Report ${name}`);
  button.onclick = () => {
    const why = make('select');
    why.append(...[['rude', t('It’s rude or hurtful')], ['not theirs', t('It isn’t theirs')], ['spam', t('It’s an ad')], ['other', t('Something else')]]
      .map(([value, words]) => new Option(words, value)));
    const label = make('label', 'field', t('What’s wrong with it?'));
    label.append(why);
    const form = makeForm('', [{ label, input: why }], t('Send the report'), async () => {
      await post('/api/report', { kind, thing, reason: why.value });
      const done = make('span', 'soft', t('Reported'));
      done.tabIndex = -1;
      form.replaceWith(done);
      done.focus({ preventScroll: true });
      toast(t('Thank you. Whoever runs this museum will look at it.'));
    });
    form.classList.add('report-form');
    canClose(form, () => putBack(button)(form));
    button.replaceWith(form);
    why.focus();
  };
  return button;
}

// Block someone, or not any more
function blockButton({ username, display_name, blocked }) {
  const button = make('button', blocked ? '' : 'quiet danger', blocked ? t('Unblock') : t`Block ${display_name}`);
  button.onclick = async () => {
    if (!blocked && !confirm(t`Block ${display_name}? You won’t see each other’s comments, nor follow each other. They aren’t told.`)) return;
    if (!await postOrToast(`/api/people/${username}/${blocked ? 'unblock' : 'block'}`)) return;
    wallIsOld = true;
    await refreshMe().catch(() => {});
    await showProfile(username);
    $('account-body').querySelector('.profile-actions button')?.focus({ preventScroll: true });
    toast(blocked ? t`${display_name} isn’t blocked any more` : t`You blocked ${display_name}. Settings has the list.`);
  };
  return button;
}

function joinedLine({ username, joined, followers }) {
  return make('p', 'soft joined', t`@${username} · joined ${monthYear(joined)}` + (followers ? ' · ' + plural(followers, 'follower') : ''));
}

// Each part of a profile has the same shape: a title, then one white card with its rows
function sectionOf(title, ...parts) {
  const section = make('section');
  section.append(make('h3', '', title), ...parts);
  return section;
}
function cardWith(...rows) {
  const card = make('div', 'card');
  card.append(...rows);
  return card;
}

// Nothing in this part yet: what could be here, beside the same grey square as in a full list. what = its icon in style.css
function emptyRow(what, text, tag = 'div') {
  const row = make(tag, 'empty');
  row.append(make('span', 'tile ' + what), make('p', '', text));
  return row;
}

// A long text starts folded: the button that opens it. "more": opened on paper too
function fold(text, words) {
  text.classList.add('folded');
  const more = make('button', 'quiet more', words);
  more.onclick = () => {
    text.classList.remove('folded');
    more.remove();
    text.tabIndex = -1;
    text.focus({ preventScroll: true });
  };
  return more;
}

// SQLite writes UTC as "2026-12-18 17:35:18" (no zone): say so, or the browser reads it as local time
function fromSqlite(sqliteTime) {
  return new Date(sqliteTime.replace(' ', 'T') + 'Z');
}

// -> "December 2026" (in the page's language, whatever the browser speaks)
function monthYear(sqliteTime) {
  return fromSqlite(sqliteTime).toLocaleDateString(LOCALE, { month: 'long', year: 'numeric' });
}

// -> "22 Dec, 18:35" (your time zone), or "22 Dec 2025, 18:35" when it isn't this year
function shortDate(sqliteTime) {
  const date = fromSqlite(sqliteTime);
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
  return firstOfMonth(date.toLocaleString(LOCALE, { day: 'numeric', month: 'short', year, hour: '2-digit', minute: '2-digit' }))
    .replaceAll(' ', '\u00a0');  // never "23" on one line and "Dec" on the next
}

// "A very long title that goes on" -> "A very long title th…"
function short(text, max = 40) {
  return text.length > max ? text.slice(0, max - 1).trimEnd() + '…' : text;
}

function plural(n, word) {
  const many = language === 'fr' ? n >= 2 : n !== 1;  // French: 0 œuvre
  return `${n.toLocaleString(LOCALE)} ${language === 'fr' ? PLURALS[word][Number(many)] : !many ? word : word === 'person' ? 'people' : /(story|century)$/.test(word) ? word.slice(0, -1) + 'ies' : word + 's'}`;
}

// Only what there is: a new profile doesn't start with zeros
function statsLine({ collections, poems, artists, shelf }) {
  const ofKind = kind => shelf.filter(thing => thing.kind === kind).length;
  const sum = key => collections.reduce((total, c) => total + c[key], 0);
  const counts = [[collections.length, 'collection', 'part-collections'], [sum('art_count'), 'work', 'part-collections'],
    [sum('pic_count'), 'picture', 'part-collections'], [artists.length, 'artist', 'part-artists'],
    [ofKind('song'), 'song', 'part-shelf'], [ofKind('book'), 'book', 'part-shelf'], [ofKind('recording'), 'recording', 'part-shelf'], [poems.filter(poem => !isStory(poem)).length, 'poem', 'part-poems'],
    [poems.filter(isStory).length, 'story', 'part-poems']];
  const line = make('p', 'stats');
  for (const [count, what, part] of counts.filter(([count]) => count)) {
    const [, number, word] = plural(count, what).match(/^([^ ]+)( .+)$/);
    const jump = make('button', 'quiet');
    jump.append(make('b', '', number), make('span', '', word));
    jump.onclick = () => {
      const title = $(part).querySelector('h3');
      title.tabIndex = -1;
      title.focus({ preventScroll: true });
      title.scrollIntoView({ behavior: calm.matches ? 'auto' : 'smooth' });
    };
    line.append(jump);
  }
  line.hidden = !line.textContent;
  return line;
}
// a poem or an artist came or went: the line at the top counts again
function countAgain(profile) {
  $('account-body').querySelector('.stats')?.replaceWith(statsLine(profile));
}

// "Follow", on someone's profile and beside their name. done = how many follow them now
function followButton(person, done = () => {}) {
  const button = make('button', 'follow');
  button.person = person;
  const show = () => {
    button.textContent = person.followed ? t('Following ✓') : t('Follow');
    button.setAttribute('aria-label', person.followed ? t`Stop following ${person.display_name}` : t`Follow ${person.display_name}`);
    button.classList.toggle('on', Boolean(person.followed));
  };
  show();
  button.show = show;
  const logInFirst = () => {
    onceLoggedIn = () => post(`/api/people/${person.username}/follow`).catch(() => {});  // it's you, or they're gone: the page says so
    onceLoggedIn.why = t`To follow ${person.display_name}`;
    logInAgain();
  };
  button.onclick = async () => {
    if (!me) return logInFirst();
    button.disabled = true;
    try {
      const { followers } = await post(`/api/people/${person.username}/${person.followed ? 'unfollow' : 'follow'}`);
      person.followed = !person.followed;
      saveCount++;  // like a star: your profile under the viewer asks again
      if ($('sort').value === 'following') wallIsOld = true;
      for (const same of document.querySelectorAll('.follow')) {  // the same person can be in two lists
        if (same.person.username !== person.username) continue;
        same.person.followed = person.followed;
        same.show();
      }
      done(followers);
    } catch (problem) {
      if (problem.message === LOGGED_OUT) return logInFirst();
      toast(problem.message);
    }
    button.disabled = false;
    button.focus();
  };
  return button;
}

// Someone's face and name, a line under it, and the button that follows them
function personRow(person, note, done) {
  const row = make('div', 'person-row');
  const open = make('button', 'quiet person');
  const name = make('span', '', person.display_name);
  name.append(make('span', 'soft', note));
  open.append(makeAvatar('avatar', person.avatar), name);
  open.onclick = () => showProfile(person.username);
  row.append(open, followButton(person, done));
  return row;
}

const WHY_THEM = {
  poem: what => t`You liked their “${short(what)}”`,
  artist: what => t`You both like ${what}`,
  work: what => t`You both saved “${short(what)}”`,
};
// /api/people/for-me, with why each of them
function peopleToMeet(people, done) {
  const card = cardWith(...people.map(person => personRow(person, WHY_THEM[person.why]?.(person.what) || '@' + person.username, () => done?.(person))));
  card.classList.add('people-card');
  return card;
}

// "On this day": what you made here some months or years ago. Only you see it
function memorySection({ memories = [], joined }, withYear) {
  const said = {
    poem: ({ kind, words }) => t`You wrote “${words}”`, song: ({ words }) => t`You added the song “${words}”`, book: ({ words }) => t`You added the book “${words}”`,
    recording: ({ words }) => t`You recorded “${words}”`, comment: ({ words, art }) => art ? t`You said about “${short(art.title)}”: “${short(words)}”` : t`You said: “${short(words)}”`,
  };
  const card = cardWith(...memories.map(memory => {
    const row = make('button', 'quiet row news-row');
    const words = make('span', '', said[memory.what](memory));
    words.append(make('span', 'soft', memory.months < 12 ? t`${plural(memory.months, 'month')} ago` : t`${plural(memory.months / 12, 'year')} ago`));
    row.append(make('span', 'tile ' + (memory.what === 'comment' ? 'friend' : memory.what)), words);
    row.onclick = () => memory.poem_id ? showPoem(memory.poem_id) : memory.art ? openLinkedWork(memory.art_id) : document.getElementById('part-shelf')?.scrollIntoView();
    return row;
  }));
  if (withYear) card.append(cardRow(), notebookRow(), yearRow({ joined }));
  return sectionOf(memories.length ? t('On this day') : t('Looking back'), card);
}
function yearRow({ joined }) {
  const now = new Date();
  const year = Math.max(now.getFullYear() - (now.getMonth() ? 0 : 1), fromSqlite(joined).getFullYear());  // in January: the one that just ended
  const row = make('button', 'quiet row', t`Your year ${year} in the museum`);
  row.onclick = () => showYear(year);
  return row;
}

function cardRow() {
  const row = make('button', 'quiet row', t('Your museum card'));
  row.onclick = showCard;
  return row;
}

// The stamps of the museum card: what is drawn on it (an icon of .tile, or a few letters), its name, how to get it
const STAMPS = {
  work: ['1', t('First look'), t('Open a work')],
  hundred: ['100', t('A hundred works'), t('Open 100 works')],
  rooms: ['10', t('Ten rooms'), t('Open a work from 10 rooms')],
  'all rooms': ['19', t('The whole museum'), t('Open a work from every room')],
  old: ['−1', t('Before year 1'), t('Open a work made before year 1')],
  centuries: ['XX', t('Twenty centuries'), t('Open works from 20 centuries')],
  poem: ['poem', t('First poem'), t('Write your first poem')],
  turn: ['5·7·5', t('Two hands'), t('Go on from someone’s haiku')],
  voice: ['recording', t('First recording'), t('Record something for your profile')],
  collection: ['collection', t('First collection'), t('Save a work in a collection')],
  postcard: ['mail', t('First postcard'), t('Send a postcard')],
  guest: ['book', t('Signed'), t('Sign a guest book')],
  guess: ['?', t('First guess'), t('Play “Guess the year”')],
};
function stampOf(name, tag = 'li') {
  const [drawn, title] = STAMPS[name];
  const stamp = make(tag, 'stamp');
  const ink = make('span', /^[a-z]{4,}$/.test(drawn) ? 'ink tile ' + drawn : 'ink', /^[a-z]{4,}$/.test(drawn) ? '' : drawn);
  ink.ariaHidden = 'true';
  stamp.append(ink, make('span', '', title));
  return stamp;
}

// #card: your numbers, the rooms you never went to, and your stamps. Only you see it
async function showCard() {
  if (!me) return showLogin(showCard);
  const card = await fetchPage('/api/card', '#card', showCard, []);
  if (!card) return;
  const page = make('article', 'year museum-card');
  page.append(make('h2', '', t('Your museum card')), make('p', 'soft', t('Only you see this page.')));
  const been = card.rooms.filter(room => room.opened);
  const list = make('ul', 'numbers');
  for (const [count, word, rest] of [[card.works, 'work', t('opened')], [card.centuries, 'century', t('crossed')]]) {
    const [, number, name] = plural(count, word).match(/^([\d\s.,]+)\s(.+)$/u);
    const tile = make('li');
    tile.append(make('b', number.length > 6 ? 'long' : '', number), make('span', '', name + ' ' + (language === 'fr' && count < 2 ? rest.replace(/s$/, '') : rest)));
    list.append(tile);
  }
  const rooms = make('li');
  rooms.append(make('b', '', String(been.length)), make('span', '', been.length < 2 && language === 'fr' ? t`room of ${card.rooms.length}` : t`of ${card.rooms.length} rooms`));
  list.firstChild.after(rooms);
  page.append(list);

  const mine = new Map(card.stamps.map(stamp => [stamp.name, stamp]));
  const grid = make('ul', 'stamps all');
  const count = make('p', 'soft');
  const say = () => { count.textContent = mine.size ? t`${plural([...mine.values()].filter(stamp => stamp.shown).length, 'stamp')} on your profile, 3 at most. Press one of yours to show it.` : t('Your first one comes when you open a work.'); };
  let sending = Promise.resolve();
  for (const name of Object.keys(STAMPS).sort((a, b) => mine.has(b) - mine.has(a))) {
    const got = mine.get(name);
    const item = make('li');
    const stamp = stampOf(name, got ? 'button' : 'div');
    stamp.classList.toggle('to-get', !got);
    stamp.append(make('span', 'soft', !got ? STAMPS[name][2] : !got.created ? '' : longDate(fromSqlite(got.created))));
    if (got) {
      stamp.ariaPressed = String(Boolean(got.shown));
      stamp.onclick = async () => {
        const shown = () => [...mine.values()].filter(other => other.shown).map(other => other.name);
        if (!got.shown && shown().length > 2) return toast(t('3 stamps at most: press one to take it off first'));
        const turn = () => {
          got.shown = !got.shown;
          stamp.ariaPressed = String(got.shown);
          say();
        };
        turn();
        stamp.ariaBusy = 'true';
        // one after the other, each with what is pressed then: three quick presses are three stamps
        const sent = sending = sending.then(() => postOrToast('/api/card', { show: shown() }));
        if (!await sent) turn();
        stamp.ariaBusy = 'false';
      };
    }
    item.append(stamp);
    grid.append(item);
  }
  say();
  page.append(sectionOf(t('Stamps'), count, grid));

  const never = card.rooms.filter(room => !room.opened);
  const row = ({ name, opened }) => {
    const go = make('button', 'quiet row fact');
    go.append(make('b', '', t(name)), make('span', 'soft', opened ? plural(opened, 'work') : t('See its best known works')));
    go.onclick = () => searchFor('', name);
    return go;
  };
  if (never.length) page.append(sectionOf(t('Rooms you never visited'), cardWith(...never.map(row))));
  if (been.length) page.append(sectionOf(t('Your rooms'), cardWith(...been.sort((a, b) => b.opened - a.opened).map(row))));
  showPage('#card', t('Your museum card'), page);
}

// #year/2026: what you did here, for you alone
async function showYear(year) {
  if (!me) return showLogin(() => showYear(year));
  const past = await fetchPage(`/api/year/${year}?zone=${encodeURIComponent(ZONE)}`, '#year/' + year, () => showYear(year), []);
  if (!past) return;
  const page = make('article', 'year');
  page.append(make('h2', '', t`Your year ${year} in the museum`), make('p', 'soft', t('Only you see this page.')));
  if (past.walk.length > 1) {
    const walk = make('button', '', t('Walk through it'));
    walk.prepend(iconOf('play'));
    walk.onclick = () => {
      viewing = past.walk.map(({ month, text, work }) => {
        const name = new Date(2000, month - 1).toLocaleDateString(LOCALE, { month: 'long' });
        return { ...work, line: text ? t`In ${name}:` + ' ' + t`“${short(text, 120)}”` : t`In ${name}, you saved it` };
      });
      openWork(0);
      startSlideshow();
    };
    const tools = make('div', 'poem-tools');
    tools.append(walk);
    page.append(tools);
  }
  const numbers = [['opened', 'work', t('opened')], ['saved', 'work', t('saved')], ['poems', 'poem', t('written')], ['words', 'word', t('in your poems')], ['turns', 'haiku', t('continued')],
    ['comments', 'comment', ''], ['songs', 'song', ''], ['books', 'book', ''], ['recordings', 'recording', ''], ['hearts', 'heart', t('for your poems')]]
    .filter(([key]) => past[key]).map(([key, word, rest]) => {
      const [, count, name] = plural(past[key], word).match(/^([\d\s.,]+)\s(.+)$/u);
      const tile = make('li');
      tile.append(make('b', count.length > 6 ? 'long' : '', count), make('span', '', name + (rest && ' ' + (language === 'fr' && past[key] < 2 && !rest.includes(' ') ? rest.replace(/s$/, '') : rest))));  // 1 œuvre ouverte
      return tile;
    });
  if (numbers.length) {
    const list = make('ul', 'numbers');
    list.append(...numbers);
    page.append(list);
  } else page.append(cardWith(emptyRow('collection', t`Nothing yet in ${year}. Open a work, save it or write about it, and it counts here.`)));
  const facts = [
    past.month && [t('Your busiest month'), new Date(2000, past.month - 1).toLocaleDateString(LOCALE, { month: 'long' })],
    past.artist && [t('The artist you came back to'), past.artist],
    past.department && [t('Your favorite room'), t(past.department)],
    past.loved && [t('Your most loved poem'), past.loved.title, () => showPoem(past.loved.id)],
  ].filter(Boolean);
  if (facts.length) page.append(cardWith(...facts.map(([name, value, open]) => {
    const row = make(open ? 'button' : 'div', open ? 'quiet row fact' : 'row fact');
    row.append(make('span', 'soft', name), make('b', '', value));
    row.onclick = open || null;
    return row;
  })));
  if (past.top.length) page.append(sectionOf(t('The works you opened most'), recentCard(past.top)));
  const others = make('div', 'years');
  for (const other of [year - 1, year + 1]) {
    if (other < past.since || other > new Date().getFullYear()) continue;
    const go = make('button', 'quiet', String(other));
    go.onclick = () => showYear(other);
    others.append(go);
  }
  if (others.children.length) page.append(others);
  showPage('#year/' + year, t`Your year ${year} in the museum`, page);
}

// What happened to you: comments, hearts, followers. Opening your profile is reading it
function openTold({ comment, first, poem_id, art_id }) {
  newsOf = comment ? { url: `/api/${poem_id ? 'poems' : 'work'}/${poem_id || art_id}/comments`, comment, first } : null;
  return poem_id ? showPoem(poem_id) : openLinkedWork(art_id);
}

function newsSection(news) {
  const rowOf = item => {
    const { what, text, count, title, poem_id, art_id, display_name, avatar, created } = item;
    const about = title ? short(title) : t('a work');
    const row = make('button', 'quiet row news-row');
    const words = make('span', '', what === 'invite' ? t`${display_name} asks you to fill “${about}” together` : what === 'turn' ? item.yours ? t`${display_name} went on from your haiku “${about}”` : t`${display_name} also went on from “${about}”`
      : what === 'comment' && item.answered ? t`${display_name} answered you about “${about}”`
      : what === 'postcard' ? t`${display_name} sent you a postcard`
      : what === 'poem for you' ? t`${display_name} wrote “${about}” for you`
      : what === 'poem answer' ? t`${display_name} answered your poem with “${about}”`
      : what === 'guest' ? t`${display_name} signed the guest book of “${about}”`
      : what === 'reading' ? t`${display_name} read “${about}” aloud`
      : what === 'line hearts' ? t`${plural(count, 'heart')} on a line of “${about}”`
      : what === 'challenge' ? t`${display_name} challenged you: guess the year`
      : what === 'challenge answered' ? t`${display_name} got ${item.points}, and you ${item.yours}`
      : what === 'comment hearts' ? t`${plural(count, 'heart')} on your comment about “${about}”`
      : what === 'comment' && item.named ? t`${display_name} spoke of you about “${about}”`
      : what === 'comment' ? item.yours ? t`${display_name} about your poem “${about}”` : t`${display_name} also spoke about “${about}”`
      : what.endsWith('hearts') ? t`${plural(count, 'heart')} on “${about}”`
        : count === 1 ? t('1 person follows you') : t`${count} people follow you`);
    if (text) words.append(make('span', 'said', text));
    words.append(make('span', 'soft', shortDate(created)));
    if (item.new) {
      const dot = make('span', 'dot');
      dot.setAttribute('role', 'img');
      dot.setAttribute('aria-label', t('New'));
      row.append(dot);
    }
    row.prepend(avatar !== undefined ? makeAvatar('avatar', avatar) : make('span', 'tile ' + (what.endsWith('hearts') ? 'heart' : 'friend')), words);
    if (what === 'followers') row.disabled = true;  // nobody sees who: nothing to open
    else row.onclick = () => what === 'postcard' ? showPostcard(item.postcard) : what.startsWith('challenge') ? item.day === new Date().toISOString().slice(0, 10) ? showGuess() : showProfile(item.username) : what === 'collection hearts' || what === 'guest' ? showCollection(item.collection) : /^(song|book|recording) /.test(what) ? document.getElementById('part-shelf')?.scrollIntoView() : what === 'invite' ? showCollection(item.collection) : openTold(item);
    return row;
  };
  const fresh = news.filter(item => item.new).length;
  const first = Math.max(3, Math.min(fresh, 8));
  const card = cardWith(...news.slice(0, first).map(rowOf));
  if (news.length > first) {
    const more = make('button', 'quiet row more', t`Show ${news.length - first} more`);
    more.onclick = () => {
      const rows = news.slice(first).map(rowOf);
      more.replaceWith(...rows);
      (rows.find(row => !row.disabled) || card).focus({ preventScroll: true });
    };
    card.append(more);
  }
  if (me.news || fresh) {  // fresh: it came after the number was asked
    me.news = 0;
    showBadges();
    post('/api/seen', { what: 'news' }).catch(() => {});
  }
  return sectionOf(t('News'), card);
}

// On your profile, only for you
function followingSection(following) {
  const rowsOf = people => people.map(person => personRow({ ...person, followed: true }, '@' + person.username));
  const card = cardWith(...(following.length ? rowsOf(following.slice(0, 5))
    : [emptyRow('friend', t('Nobody yet. What they make will be under “Following”, above the art.'))]));
  card.classList.add('people-card');
  const addMore = shown => {
    const next = Math.min(following.length - shown, 50);
    if (next <= 0) return;
    const more = make('button', 'quiet row more', t`Show ${next} more`);
    more.onclick = () => {
      const rows = rowsOf(following.slice(shown, shown + next));
      more.replaceWith(...rows);
      addMore(shown + next);
      rows[0].querySelector('button').focus({ preventScroll: true });
    };
    card.append(more);
  };
  addMore(5);
  return sectionOf(t('People you follow'), card);
}

function profileActions(profile) {
  const row = make('div', 'profile-actions');
  if (profile.mine) {
    const edit = make('button', '', t('Edit profile'));
    edit.onclick = () => showSettings();
    row.append(edit);
  }
  if (profile.blocked) row.append(blockButton(profile));
  else if (!profile.mine) row.append(followButton(profile, followers => {
    profile.followers = followers;
    $('account-body').querySelector('.joined')?.replaceWith(joinedLine(profile));
  }));
  row.append(shareButton(location.origin + '/#user/' + profile.username));  // anyone can pass a profile on
  return row;
}

// Only you: the works you opened last. Click one: the viewer, with Back to your profile.
function recentCard(works) {
  const card = make('div', 'taste');
  const row = make('div', 'recent-row');
  for (const work of works) {
    const button = make('button', 'recent-work');
    button.title = work.title;
    button.setAttribute('aria-label', t('Open ') + work.title);
    const image = make('img');
    image.alt = '';
    getImages(work).then(images => {
      if (images.small) image.src = images.small;
      else button.remove();  // no picture any more
    }).catch(() => {});
    button.append(image);
    button.onclick = () => {
      viewing = works;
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
  card.append(make('p', 'soft', t('The For you feed thinks you like')));
  const chips = make('div', 'chips');
  for (const term of terms) {
    const chip = make('button', 'chip', term);
    chip.onclick = () => searchFor(term);
    chips.append(chip);
  }
  card.append(chips);
  return card;
}

function collectionList(profile) {
  const list = make('ul', 'collections');
  const rowOf = collection => {
    const button = make('button', 'quiet open-row');
    const cover = make('img', 'cover');
    cover.alt = '';
    const plain = make('span', 'tile collection');
    cover.onerror = () => cover.replaceWith(plain);  // dead picture link
    if (collection.cover_art) getImages({ id: collection.cover_art }).then(images => { cover.src = images.small; }).catch(() => {});
    else if (collection.cover_pic) cover.src = uploaded(collection.cover_pic).small;
    button.append(collection.cover_art || collection.cover_pic ? cover : plain);
    const meta = [plural(collection.art_count, 'work')];
    if (collection.pic_count) meta.push(plural(collection.pic_count, 'picture'));
    if (!collection.public) meta.push(t('Private'));
    const text = make('span', 'row-text');
    text.append(make('b', '', collection.name), make('span', 'soft', meta.join(' · ')));
    button.append(text);
    button.onclick = () => showCollection(collection.id);
    const item = make('li');
    item.append(button);
    return item;
  };
  const all = [...profile.collections].sort((a, b) => b.id - a.id);  // the newest first, like the poems
  const key = 'collections:' + profile.username;  // no username has a colon
  const first = all.length > 10 && !unfolded.has(key) ? 8 : all.length;  // like the poems
  list.append(...all.slice(0, first).map(rowOf));
  if (first < all.length) {
    const more = make('button', 'quiet row more', t`Show ${all.length - first} more collections`);
    more.onclick = () => {
      unfolded.add(key);
      const rest = all.slice(first).map(rowOf);
      more.parentNode.replaceWith(...rest);
      rest[0].querySelector('button').focus({ preventScroll: true });
    };
    const item = make('li');
    item.append(more);
    list.append(item);
  }
  if (all.length === 0) {
    list.append(emptyRow('collection', profile.mine
      ? t('No collections yet. Make one, then press Save on any work you like.')
      : t('No public collections yet.'), 'li'));
  }
  return list;
}

// Cancel, and Escape, for a small form. close() puts back what was there
function canClose(form, close) {
  const stop = make('button', 'quiet', t('Cancel'));
  stop.type = 'button';
  stop.onclick = () => {
    const typed = [...form.querySelectorAll('input:not([type=checkbox]), textarea')].some(input => input.value !== (input.saved ?? ''));
    if (typed && !confirm(t('Discard what you typed?'))) return;
    if (!form.finish) return close();
    for (const input of form.querySelectorAll('input, textarea')) if ('saved' in input) input.saved = input.value;  // you said yes: nothing for offerUnsaved()
    form.finish();  // the start of it is saved: see saved()
  };
  form.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.preventDefault();  // or the whole profile closes
    stop.click();
  });
  form.classList.add('can-close');
  form.append(stop);
}

// "+ New collection": the form only opens when you want it
function addButton(text, makeIt) {
  const button = make('button', 'quiet row add', text);
  button.onclick = () => {
    const form = makeIt(button);
    if (!form.matches('.poem-form')) {  // that one has its own
      canClose(form, () => {
        form.replaceWith(button);
        button.focus();
      });
    }
    button.replaceWith(form);
    form.querySelector('input').focus();
  };
  return button;
}
const newCollectionButton = () => addButton(t('+ New collection'), newCollectionForm);

// "Edit" beside a title, "Done" while you edit: what you see and what a screen reader says
function sayEditing(edit, list, [off, on]) {
  const editing = edit.ariaPressed === 'true';
  edit.textContent = editing ? t('Done') : t('Edit');
  edit.setAttribute('aria-label', editing ? on : off);
  list.classList.toggle('editing', editing);
}

// Favorite artists: click one to see their works. This section and the poems redraw only themselves:
// what you are typing in another form of the page stays.
function artistSection(profile) {
  const { mine, artists } = profile;
  const section = make('section');
  const card = make('div', 'artist-card');
  const list = make('ul', 'artists');
  const edit = make('button', 'quiet', t('Edit'));
  const key = 'artists:' + profile.username;  // no username has a colon
  const tiles = new Map();  // kept, so that a picture that is here stays here
  const tileOf = artist => {
    if (!tiles.has(artist)) {
      const tile = make('li');
      tile.work = { title: artist.name };  // see enableDragging()
      tile.artist = artist;
      tile.append(artistTile(artist));
      for (const image of tile.querySelectorAll('img')) image.draggable = false;  // drag the whole tile
      if (mine) tile.append(removeArtist(artist), moveArtist(artist));
      else if (me) tile.append(starOf(artist.name));  // yours too?
      tiles.set(artist, tile);
    }
    return tiles.get(artist);
  };
  // the tiles glide to their new places
  const glide = change => {
    const before = new Map([...list.children].map(tile => [tile, tile.getBoundingClientRect()]));
    change();
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    for (const tile of list.children) {
      const [from, to] = [before.get(tile), tile.getBoundingClientRect()];
      if (!from || (from.x === to.x && from.y === to.y)) continue;
      tile.animate([{ transform: `translate(${from.x - to.x}px, ${from.y - to.y}px)` }, { transform: 'none' }],
        { duration: 300, easing: 'cubic-bezier(.32, .72, 0, 1)' });
    }
  };
  const draw = () => {
    // a long list is folded, like the poems: 15 fills the last row, on a phone (3) and on a computer (5).
    // Only hidden: the order that is saved is the one of the tiles in the list
    const folded = artists.length > 18 && !unfolded.has(key) && edit.ariaPressed !== 'true';
    list.classList.toggle('folded', folded);
    glide(() => list.replaceChildren(...artists.map(tileOf)));
    card.replaceChildren(artists.length ? list
      : emptyRow('person', t('No favorite artists yet. Add one here, or press the star next to a name when you look at a work.')));
    edit.hidden = !artists.length;
    if (!artists.length) edit.ariaPressed = 'false';
    sayEditing(edit, list, [t('Edit your favorite artists'), t('Done with your favorite artists')]);
    if (folded) {
      const more = make('button', 'quiet more', t`Show ${artists.length - 15} more artists`);
      more.onclick = () => {
        unfolded.add(key);
        draw();
        list.children[15].querySelector('button').focus({ preventScroll: true });
      };
      card.append(more);
    }
    if (mine && artists.length > 1) {
      enableDragging(list.children, { isOneColumn: () => false, reorder() {} }, () => {
        artists.splice(0, artists.length, ...[...list.children].map(tile => tile.artist));
        saveOrder();
      });
    }
  };
  let saving = Promise.resolve();  // one after the other: the last order wins
  const saveOrder = () => {
    const names = artists.map(artist => artist.name);
    saving = saving.then(() => postOrToast('/api/artists/order', { names }));
  };
  const add = async (name, place = artists.length) => {
    const artist = await setFavorite(name, true);
    artists.splice(place, 0, artist);
    unfolded.add(key);  // the new one is the last
    draw();
    countAgain(profile);
    if (place < artists.length - 1) saveOrder();
  };
  // keyboard and touch can't drag: these move a tile one step
  const moveArtist = artist => {
    const arrows = make('div', 'move-artist');
    for (const [label, icon, step] of [[t('Move earlier'), 'previous', -1], [t('Move later'), 'next', 1]]) {
      const button = make('button', 'quiet');
      button.append(iconOf(icon));
      button.title = label;
      button.setAttribute('aria-label', t`${label}: ${artist.name}`);
      button.onclick = () => {
        const place = artists.indexOf(artist);
        if (!artists[place + step]) return;
        artists.splice(place + step, 0, ...artists.splice(place, 1));
        draw();
        button.focus();  // it moved with its tile
        saveOrder();
      };
      arrows.append(button);
    }
    return arrows;
  };
  const removeArtist = artist => {
    const button = make('button', 'remove-artist');
    button.append(iconOf('close'));
    button.setAttribute('aria-label', t`Remove ${artist.name} from your favorite artists`);
    button.onclick = async () => {
      try {
        await saving;  // an order still on its way names this one
        await setFavorite(artist.name, false);
      } catch (problem) {
        return toast(problem.message);
      }
      const place = artists.indexOf(artist);
      artists.splice(place, 1);
      draw();
      countAgain(profile);
      // the button went away: on to the next one
      (card.querySelectorAll('.remove-artist')[Math.min(place, artists.length - 1)] || section.querySelector('.add, input')).focus();
      toast(t`Removed “${short(artist.name)}”`, {
        label: t('Undo'),
        run: () => add(artist.name, Math.min(place, artists.length)).catch(problem => toast(problem.message)),  // back in its place
      });
    };
    return button;
  };
  const form = () => {
    const artist = field(t('Artist'));
    const list = make('datalist');
    list.id = 'artist-names';
    artist.input.setAttribute('list', list.id);
    artist.input.maxLength = 100;
    artist.input.required = true;
    artist.input.autocomplete = 'off';
    artist.input.oninput = () => suggestArtists(artist.input, list);
    artist.label.append(list);
    const guess = make('div', 'guess');  // half a name ("picas"): is it one the museum knows?
    guess.setAttribute('role', 'status');
    const bare = name => name.trim().toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
    let asked;
    const adding = makeForm('', [artist], t('Add'), async () => {
      const typed = artist.input.value.trim();
      const known = typed === asked ? [] : await getJSON('/api/suggest?' + new URLSearchParams({ q: typed })).catch(() => []);
      if (known.length && !known.some(name => bare(name) === bare(typed))) {
        asked = typed;
        const names = known.slice(0, 3).map(name => {
          const yes = make('button', 'quiet', name);
          yes.type = 'button';
          yes.onclick = () => {
            artist.input.value = name;
            artist.input.focus();
            adding.requestSubmit();
          };
          return yes;
        });
        return guess.replaceChildren(make('p', 'soft', t('Did you mean:')), ...names, make('p', 'soft', t`Or press Add again to keep “${short(typed)}”.`));
      }
      await add(typed);
      guess.replaceChildren();
      if (artist.input.value.trim() !== typed) return;  // you are typing the next one already
      artist.input.value = '';
      artist.input.focus();
    });
    artist.label.after(guess);
    // Safari's engine: Enter does nothing while there are suggestions. Then we send it, unless it picked one of them
    let sent;
    adding.addEventListener('submit', () => { sent = true; });
    artist.input.addEventListener('keydown', event => {
      if (event.key !== 'Enter' || event.isComposing) return;
      const typed = artist.input.value;
      sent = false;
      setTimeout(() => {
        if (!sent && typed && artist.input.value === typed) adding.requestSubmit();
      }, 50);
    });
    return adding;
  };
  edit.ariaPressed = 'false';
  edit.onclick = () => {
    edit.ariaPressed = String(edit.ariaPressed !== 'true');
    draw();
  };
  draw();
  const title = make('div', 'section-title');
  title.append(make('h3', '', t('Favorite artists')));
  if (mine) title.append(edit);
  const box = cardWith(card);
  if (mine) box.append(addButton(t('+ Add an artist'), form));
  section.append(title, box);
  return section;
}

// a round picture (one of their works, or their initial), the name, and how many works are here
function artistTile({ name, works, cover }) {
  const tile = make(works ? 'button' : 'div', 'artist');  // an artist the museum doesn't have: nothing to open
  const face = make('span', 'artist-face', [...name][0].toUpperCase());
  face.setAttribute('aria-hidden', 'true');
  if (cover) {
    getImages({ id: cover }).then(async images => {
      const image = images.small && await loadPicture(images.small);
      if (!image) return;
      image.alt = '';
      face.replaceChildren(image);
    }).catch(() => {});  // the initial stays
  }
  tile.append(face, make('b', /[^\s-]{13}/.test(name) ? 'long-word' : '', name), make('span', 'soft', works ? plural(works, 'work') : t('Not in the museum')));
  if (works) tile.onclick = () => showArtist(name);
  return tile;
}

// "Katsushika Hokusai 葛飾北斎" is "Katsushika Hokusai", like in suggest() of server.py
const plainName = name => name.replace(/\s+[^\u0000-\u024f\s]+$/, '') || name;
const isFavorite = name => me.artists.some(artist => artist.toLowerCase() === name.toLowerCase());

async function setFavorite(name, on) {
  const answer = await post(on ? '/api/artists' : '/api/artists/remove', { name });
  me.artists = me.artists.filter(artist => artist.toLowerCase() !== name.toLowerCase());
  if (on) me.artists.push(answer.name);
  saveCount++;  // a profile under the viewer asks again, and so does a refreshMe() on its way
  return answer;
}

// The star next to a maker's name in the viewer
function starOf(maker, done = () => {}) {
  const name = plainName(maker);
  const star = make('button', 'star');
  star.append(iconOf('star'));
  star.title = t('Favorite artist');
  star.setAttribute('aria-label', t`${name}: favorite artist`);
  star.ariaPressed = String(isFavorite(name));
  star.onclick = async () => {
    const on = star.ariaPressed !== 'true';
    star.disabled = true;
    try {
      await setFavorite(name, on);
      star.ariaPressed = String(on);
      done(on);
      toast(on ? t`“${short(name)}” is on your profile` : t`Removed “${short(name)}”`);
    } catch (problem) {
      toast(problem.message);
    }
    star.disabled = false;
    star.focus();
  };
  return star;
}

// --- Poems ---

// Cancel: what was there comes back in the form's place
const putBack = element => form => {
  form.replaceWith(element);
  (element.querySelector('summary, .poem-tools button') || element).focus();
};

// The types of poem. lines = how many it has, syllables = in each of them. Like POEM_KINDS in users_db.py
const KINDS = {
  free: { name: t('Free verse'), hint: t('No rules: any length, any rhythm.') },
  haiku: { name: t('Haiku'), lines: 3, syllables: [5, 7, 5], hint: t('One moment, often in nature, in 5, 7 and 5 syllables.') },
  tanka: { name: t('Tanka'), lines: 5, syllables: [5, 7, 5, 7, 7], hint: t('A haiku, then two lines of 7 syllables for what you feel.') },
  quatrain: { name: t('Quatrain'), lines: 4, hint: t('Four lines that rhyme: ABAB, AABB or ABBA.') },
  cinquain: { name: t('Cinquain'), lines: 5, syllables: [2, 4, 6, 8, 2], hint: t('It grows, then stops short: 2, 4, 6, 8 and 2 syllables.') },
  limerick: { name: t('Limerick'), lines: 5, hint: t('A joke that rhymes AABBA. Lines 3 and 4 are shorter.') },
  sonnet: { name: t('Sonnet'), lines: 14, hint: t('Fourteen lines, with a turn near the end.') },
  acrostic: { name: t('Acrostic'), hint: t('The first letters of the lines spell a word.') },
  story: { name: t('Story'), hint: t('A story, a memory, an essay: up to about ten pages.') },
};

// French: you don't hear "-ent" in a verb ("elles tombent"), but you do in these, and after an "m" ("doucement") except in a few verbs
const HEARD = new Set(('absent accent accident adolescent agent antecedent apparent ardent argent arpent auvent avent cent chiendent client coherent competent concurrent '
  + 'confident conscient consent consequent content continent contingent convalescent convent convergent corpulent couvent decent dent different diligent '
  + 'dissident divergent dolent effervescent eloquent eminent engoulevent equivalent escient evanescent evident excellent fervent fluorescent frequent gent '
  + 'imminent impatient impertinent imprudent impudent incandescent incident inconscient inconvenient indifferent indolent ingredient inherent innocent '
  + 'insolent intelligent latent lent luminescent negligent occident omnipotent onguent opulent orient parent patient penitent permanent pertinent '
  + 'phosphorescent precedent present president prudent quotient recent recipient redolent regent resident serpent somnolent souvent strident succulent '
  + 'talent torrent transparent trident truculent turbulent urgent vent violent virulent').split(' '));
const MENT_VERBS = /^s?(?:ai|ani|allu|ar|cal|char|consu|dor|endor|enfer|enflam|esti|expri|fer|for|fu|parfu|ra|ri|se|transfor)ment$/;
const isVerb = word => word.endsWith('ent') && (word.endsWith('ment') ? MENT_VERBS.test(word) : !HEARD.has(word.normalize('NFD').replace(/\p{M}/gu, '')));

// How many syllables, as you say them. shortcut: spelling patterns, right for about 9 words in 10. A dictionary would be exact
function syllablesIn(line, lang) {
  const words = line.toLowerCase().normalize('NFC').replace(/[’']/g, '').replace(/[œæ]/g, 'e').match(/[a-zà-ÿ]+/g) || [];  // l’eau is one
  // an ending you don't hear goes away, unless it's the "le" of "little"
  const drop = (word, ending) => word.replace(ending, (all, before) => (/[^aeiouyl]l/.test(all) ? all : before));
  return words.reduce((sum, word) => {
    let sounds = word.replace(/qu/g, 'k').replace(/gu(?=[eiéè])/g, 'g').replace(/^y(?=[aeiou])/, '').replace(/^eve(?=ning|ry)/, 'ev');
    // a "-" goes between two vowels that you hear one after the other
    if (lang === 'fr-FR') {
      sounds = sounds.replace(/^pay(?=s)/, 'pa-y')
        .replace(/([aeou])ill?(?=[aeéèi]|s?$)|([aeou])y(?=[aeéèiou])/g, '$1$2j')  // feuille, soleil, voyage
        .replace(isVerb(word) ? /ent$/ : /es?$/, '')  // tombent; lune, étoiles, année
        .replace(/é(?=[aeiouâêîôû])|[aou](?=[éè])|[aeiou](?=[ïëü])|u(?=a)/g, '$&-');  // océan, poème, Noël, nuage
    } else {
      sounds = drop(sounds, /(.[^aeiouytd])ed$/);  // loved; not "wanted"
      sounds = drop(sounds, /(.[^aeiouyszxcgh]|.th)es$/);  // leaves; not "roses"
      sounds = drop(sounds, /(.[^aeiouy])e(?=$|ly$|less$|ful$|ness$)/)  // silence, lonely
        .replace(/([^tscgx]|^)i(?=[ao])|i(?=et|er$|est$|um)|e(?=o(?!p)|um)|cre(?=at[ei])|(?:id|ar)e(?=as?$)|o(?=e[mt])|u(?=[ae]l)|[aeiouy](?=ing)/g, '$&-');  // lion, quiet, idea, poem, being; not "station"
    }
    return sum + Math.max(1, (sounds.match(/[aeiouyà-ÿ]+/g) || []).length);
  }, 0);
}

// In French verse a final "e" counts before a consonant, and "es" and the "ent" of a verb always: "la neige tombe sans bruit" is 5 as you say it,
// 7 as you're taught it. Both are right: "5–7"
function versesCount(line, lang) {
  const spoken = syllablesIn(line, lang);
  const silent = lang === 'fr-FR' ? line.normalize('NFC').match(/[aeiouyà-ÿœ][a-zà-ÿœ]*[b-df-hj-np-tv-xzç](?:e(?=[ ,]+[b-df-gj-np-tv-xzç])|es(?=[ ,]+[a-zà-ÿœ]))/gi)?.length || 0 : 0;
  const verbs = lang === 'fr-FR' ? (line.toLowerCase().normalize('NFC').match(/[a-zà-ÿ]+(?=[ ,]+[a-zà-ÿœ])/g) || []).filter(word => /[^aiou]ent$/.test(word) && isVerb(word)).length : 0;
  return silent + verbs ? `${spoken}–${spoken + silent + verbs}` : spoken;
}

// How far a poem is along its type's rules: "2 of 3 lines · about 5, 6 syllables"
function progressOf(kind, body) {
  const { lines, syllables } = KINDS[kind];
  const written = body.split('\n').map(line => line.trim()).filter(Boolean);
  if (!written.length) return '';
  if (kind === 'story') return plural(body.trim().split(/\s+/).length, 'word');
  if (kind === 'acrostic') return t('It spells ') + written.map(line => (line.match(/[\p{L}\p{N}]/u) || [''])[0].toUpperCase()).join('');
  const count = lines ? t`${written.length} of ${lines} lines` : plural(written.length, 'line');
  if (!syllables || /(?=\p{L})\P{Script=Latin}/u.test(body)) return count;  // only our letters: "about 0 syllables" would be wrong for Arabic
  const counts = written.map(line => versesCount(line, voiceOf(body))).join(', ');
  return t`${count} · about ${counts} syllables` + (counts.includes('–') ? ' ' + t('(spoken / in verse)').replaceAll(' ', '\u00a0') : '');
}

function kindField(kind = 'free') {
  const label = make('label', 'field', t('Type'));
  const input = make('select');
  for (const [value, { name }] of Object.entries(KINDS)) input.append(new Option(name, value));
  input.value = kind;
  label.append(input);
  return { label, input };
}

const isStory = ({ kind }) => kind === 'story';
const kindName = poem => (KINDS[poem.kind] || KINDS.free).name;

// A poem's lines, a box each: a long one goes on a little to the right, like in a book. style.css knows the types
function versesOf({ kind, body, cut }, tag = 'p') {
  if (cut) body += '…';  // only its start came
  const verses = make(tag, 'verses ' + kind);
  verses.lang = voiceOf(body);  // the right letters for Japanese or Chinese, and the right voice for a screen reader
  verses.dir = 'auto';  // Arabic and Hebrew start on the right
  // French: « and » and ; : ! ? stay with their word. Only on the screen, and as many letters as before: Listen counts them
  const lines = body.replace(/« /g, '«\u00a0').replace(/ (?=[»;:!?])/g, '\u00a0').split('\n');
  verses.append(...lines.map((line, i, all) => make('span', line.trim() ? 'verse' : 'gap', i < all.length - 1 ? line + '\n' : line)));
  return verses;
}

// A poem beside its work on the wall. Inside the card's button: a click opens the work, with all its poems
function cardPoem(poem) {
  const box = make('span', 'card-poem');
  const title = make('b', '', poem.title);
  title.dir = 'auto';
  box.append(make('span', 'kind', kindName(poem)), title, versesOf(poem, 'span'),
    make('span', 'by', t`by ${poem.display_name}` + (poem.likes ? ` · ${plural(poem.likes, 'like')}` : '') + (poem.count > 1 ? t` · ${poem.count - 1} more` : '')));
  return box;
}

// You wrote, changed or deleted a poem about this work: its card on the wall shows it now, without a reload
async function repaintPoem(artId) {
  const card = [...$('grid').children].find(card => card.work.id === artId);
  if (!card) return;
  const kind = $('sort').value.split('poems:')[1] || '';  // on the wall of haiku: a haiku
  const found = await getJSON(`/api/work/${artId}/poems?kind=${kind}`).catch(() => null);
  if (!found) return;
  card.work.poem = found.count ? { ...found.poems[0], count: found.count } : undefined;
  card.querySelector('.card-poem')?.remove();
  if (card.work.poem) card.append(cardPoem(card.work.poem));
}

// The poems about the work in the viewer
async function showWorkPoems(work) {
  const box = $('work-poems');
  box.hidden = true;
  box.replaceChildren();
  if (work.isPicture) return;
  const { poems, count } = await getJSON(`/api/work/${work.id}/poems`).catch(() => ({ poems: [] }));
  if (!poems.length || shown()[current] !== work) return;  // none, or you moved on
  const cardOf = poem => {
    const card = make('article');
    card.poem = poem.id;
    const read = make('button', 'quiet', poem.title);
    read.dir = 'auto';
    read.onclick = () => leaveViewer('#poem/' + poem.id, poem.id);
    const writer = make('button', 'quiet', poem.display_name);
    writer.onclick = () => leaveViewer('#user/' + poem.username, poem.id);
    const by = make('p', 'by', kindName(poem) + t(' by '));
    by.append(writer);
    const heart = likeOf(poem, poem.username === me?.username);
    if (heart) by.append(heart);
    const verses = versesOf(poem);
    card.append(read, verses, by);
    requestAnimationFrame(() => {  // cut after 14 lines (style.css): the rest is on its page
      if (!poem.cut && verses.scrollHeight <= verses.clientHeight + 4) return;
      const whole = make('button', 'quiet', t('Read it all'));
      whole.setAttribute('aria-label', t`Read it all: ${poem.title}`);
      whole.onclick = read.onclick;
      verses.after(whole);
    });
    return card;
  };
  // the button for the next ones: those already here, then 20 at a time from the server
  const addMore = (ready, left, last) => {
    const next = ready.length || Math.min(left, 20);
    const more = make('button', 'quiet more', t`Show ${next} more`);
    more.onclick = async () => {
      if (!ready.length) {
        if (more.ariaBusy === 'true') return;  // pressed twice (disabled would lose the keyboard's place)
        more.ariaBusy = 'true';
        const found = await getJSON(`/api/work/${work.id}/poems?before=${last}`).catch(() => null);
        more.ariaBusy = 'false';
        if (!more.isConnected) return;  // you moved on
        if (!found) return toast(SERVER_DOWN);
        ready = found.poems;
        left = found.count;
      }
      const cards = ready.map(cardOf);
      more.replaceWith(...cards);
      if (left > ready.length) addMore([], left - ready.length, ready.at(-1).id);
      cards[0]?.querySelector('button').focus({ preventScroll: true });
    };
    box.append(more);
  };
  box.replaceChildren(make('h3', '', poems.some(isStory) ? t`Poems and stories · ${count}` : plural(count, 'poem')), cardOf(poems[0]));
  if (count > 1) addMore(poems.slice(1), count - 1, poems.at(-1).id);  // one at first: a wall of poems would hide the rest of the page
  box.hidden = false;

  // Back from one of them: the list is open again, and you're where you were
  const place = history.state?.poem;
  if (!place) return;
  const here = () => shown()[current] === work && history.state?.poem === place;
  while (here() && box.lastChild.matches('button') && box.lastChild.previousSibling.poem > place) {  // the newest first
    const more = box.lastChild;
    await more.onclick();
    if (more.isConnected) return;  // no answer: it said so
  }
  const card = here() && [...box.children].find(card => card.poem === place);
  if (!card) return;  // deleted, or you moved on
  card.querySelector('button').focus({ preventScroll: true });
  card.scrollIntoView({ block: 'center' });
}

// Poems you're writing or changing, kept in this browser until you save or cancel them:
// { owner, poems: { a work's id, "profile" or "poem7": fields } }
function draftsOf(owner) {
  const drafts = kept('drafts');
  return drafts && drafts.owner === owner ? drafts.poems : {};  // no drafts and nobody logged in: not the same thing
}
function keepDraft(owner, about, fields) {
  const poems = draftsOf(owner);
  if (fields) poems[about] = fields;
  else delete poems[about];
  keep('drafts', { owner, poems });
}

// What is being sent. You may leave its form and come back to a new one: form = the last one, arrived = what it does then
const poemsSent = new Map();     // what its draft is about -> { form, arrived, over, end }
const commentsSent = new Map();  // url -> the same
function onItsWay(all, key, form) {
  const mine = { form };
  mine.over = new Promise(done => {
    mine.end = () => {
      if (all.get(key) === mine) all.delete(key);
      setTimeout(done);  // once the page knows it's there
    };
  });
  all.set(key, mine);
  return mine;
}

// What you typed in this box is in a draft (not when the browser blocks storage)
const isDraft = box => Boolean(box.closest('.poem-form')) && Object.values(draftsOf(me?.username)).some(fields => [fields.title, fields.body].includes(box.value));

// The form for a new poem or an old one
const FIVE_SYLLABLES = {  // for a haiku or a tanka
  en: ['The river says no', 'Rain on the tin roof', 'One boat on the lake', 'The old door stays shut', 'Snow without a sound', 'A coat on the chair'],
  fr: ['La pluie sur le toit', 'Le vent dans la cour', 'Un bateau s’en va', 'Le chat ne dort pas', 'Minuit sans un bruit', 'Un manteau trop grand'],
};
const FIRST_LINES = {
  en: ['Nobody told the river', 'The light came in without knocking', 'I kept the window open for you', 'This morning the sea was quiet', 'There is a door I never tried', 'The colors were awake before me',
    'My grandmother had a word for this', 'Somebody left their coat', 'If the walls could hum', 'It rained on the day we didn’t speak', 'The smallest boat goes first', 'I was the last one in the room'],
  fr: ['Personne n’a prévenu la rivière', 'La lumière est entrée sans frapper', 'J’ai gardé la fenêtre ouverte pour toi', 'Ce matin la mer se taisait', 'Il y a une porte que je n’ai jamais poussée', 'Les couleurs étaient réveillées avant moi',
    'Ma grand-mère avait un mot pour ça', 'Quelqu’un a oublié son manteau', 'Si les murs pouvaient fredonner', 'Il a plu le jour où l’on ne s’est rien dit', 'Le plus petit bateau part devant', 'Dans la salle il ne restait que moi'],
};

function poemForm(poem, buttonText, done, cancel) {
  let about = poem?.id ? 'poem' + poem.id : poem?.draft || poem?.art?.id || (poem?.kind === 'story' ? 'story' : 'profile');
  const owner = me.username;  // your session may end while you write
  const draft = draftsOf(owner)[about];
  const title = field(t('Title'), 'text', poem?.title);
  const body = field(t('Poem'), 'textarea', poem?.body);
  const kind = kindField(poem?.kind);
  const hint = addRule(kind, '');
  const progress = addRule(body, '');
  const guide = () => {
    hint.textContent = KINDS[kind.input.value].hint;
    progress.textContent = progressOf(kind.input.value, body.input.value);
    const isStory = kind.input.value === 'story';
    body.label.firstChild.textContent = isStory ? t('Story') : t('Poem');
    body.input.maxLength = isStory ? 30000 : 5000;  // the server's limits
  };
  if (poem?.locked) {  // the server says no too
    body.input.readOnly = kind.input.disabled = true;
    addRule(body, t('Others went on from this haiku: its lines and its type stay as they are'));
  }
  const isPublic = publicField(Boolean(poem?.public ?? true), t('Public: anyone can see it on your profile, and next to the work it’s about'));
  title.input.maxLength = 100;
  for (const { input } of [title, body]) {
    input.required = true;
    input.dir = 'auto';
    input.saved = input.value;  // see offerUnsaved()
  }
  if (draft) {
    for (const [name, box] of Object.entries(poem?.locked ? { title } : { title, body, kind })) box.input.value = draft[name];
    isPublic.input.checked = draft.public;
  }
  const saveDraft = () => keepDraft(owner, about, [title, body].some(({ input }) => input.value !== input.saved)
    ? { title: title.input.value, body: body.input.value, kind: kind.input.value, public: isPublic.input.checked, art: art || null } : null);
  // an empty page is the hardest part: a line to go on from. Never over your own words
  let given = '';
  const firstLines = () => ({ undefined: FIRST_LINES, 5: FIVE_SYLLABLES }[KINDS[kind.input.value].syllables?.[0]]);  // none for a cinquain: 2 syllables
  const start = make('button', 'quiet first-line', t('Give me a first line'));
  start.onclick = () => {
    const lines = firstLines()[language === 'fr' ? 'fr' : 'en'].filter(line => line !== given);
    body.input.value = given = lines[Math.floor(Math.random() * lines.length)];
    start.textContent = t('Another line');
    body.input.focus();
    body.input.oninput();
  };
  const showStart = () => { start.hidden = poem?.locked || kind.input.value === 'acrostic' || !firstLines() || Boolean(body.input.value.trim()) && body.input.value !== given; };
  title.input.oninput = isPublic.input.onchange = saveDraft;
  kind.input.onchange = body.input.oninput = () => {
    guide();
    showStart();
    saveDraft();
  };
  guide();
  let art = draft?.art === undefined ? poem?.art : draft.art;
  let typedOn = false;  // it's saved, but you wrote more while it was sent: the form stays
  let moved = false;    // it's saved and you're on its page, or you were
  // it's saved. By this form, or by the one you left: you came back with its draft before it was sent
  const arrived = (sent, was) => {
    poem = sent;
    typedOn = saved(form, all, was);
    if (typedOn) {  // from now on it changes that poem
      about = 'poem' + poem.id;
      if (form.isConnected) saveDraft();
    } else {
      moved = true;
      done(poem);
    }
  };
  const all = [kind, title, body, isPublic];
  const form = makeForm('', all, buttonText, async () => {
    const earlier = poemsSent.get(about);
    if (earlier) {  // from the form you left: it's there once
      await earlier.over;
      if (moved) return;
    }
    const was = stateOf(all), works = new Set([poem?.id && poem.art?.id, art?.id]);
    const subject = art;
    const fields = { title: title.input.value.trim(), body: body.input.value, kind: kind.input.value, public: isPublic.input.checked, art_id: art?.id, word: poem?.word?.day ?? poem?.word, ...poem?.reply && !poem.id && { answers: poem.reply } };
    const key = about;
    const mine = onItsWay(poemsSent, key, form);
    const { id, refused } = await post(poem?.id ? `/api/poems/${poem.id}/edit` : '/api/poems', fields).finally(mine.end);
    const sent = { ...poem, ...refused && { refused }, ...fields, id: poem?.id || id, art: subject };  // ...poem: its likes
    const left = draftsOf(owner)[key];
    if (form.isConnected || left && JSON.stringify([left.kind, left.title, left.body, left.public]) === was) keepDraft(owner, key, null);
    else if (left && !mine.dropped) {  // you came back and wrote more: it's a change of that poem now
      keepDraft(owner, key, null);
      keepDraft(owner, 'poem' + sent.id, left);
    }
    if (form.isConnected || !mine.form.isConnected) arrived(sent, was);
    else mine.arrived(sent, was);
    for (const work of works) repaintPoem(work);
  });
  form.classList.add('poem-form');
  if (draft && poemsSent.has(about)) Object.assign(poemsSent.get(about), { form, arrived });
  body.label.after(start);
  showStart();
  if (draft) {
    const note = make('p', 'soft', t('Your draft is back, as you left it.'));
    note.setAttribute('role', 'status');
    form.prepend(note);
  }
  const row = aboutRow(art, t('A work it’s about (optional)'), work => {
    art = work;
    saveDraft();
    if (art) ([title, body].find(({ input }) => !input.value)?.input || form.querySelector('[type=submit]')).focus();  // on to what's missing
  });
  if (art) form.prepend(row);
  else isPublic.label.before(row);  // optional: the poem first
  const stop = make('button', 'quiet', t('Cancel'));
  stop.onclick = () => {
    if ([title, body].some(({ input }) => input.value !== input.saved) && !confirm(t('Discard what you typed?'))) return;
    keepDraft(owner, about, null);
    if (poemsSent.has(about)) poemsSent.get(about).dropped = true;
    if (typedOn) done(poem);
    else cancel(form);
  };
  form.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.preventDefault();  // or the whole page closes
    stop.click();
  });
  form.append(stop);
  return form;
}

// Find the work a poem is about, without leaving the poem
function workPicker(pick, text) {
  const { label, input } = field(text, 'search');
  input.placeholder = t('Search: wave, Van Gogh, cat…');
  input.maxLength = 200;
  const list = make('div', 'work-choices');
  list.setAttribute('role', 'status');
  let timer, asked = 0;
  input.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const mine = ++asked;
      const q = input.value.trim();
      const found = q ? await getJSON('/api/search?' + new URLSearchParams({ q, sort: 'best' })).catch(() => null) : { items: [] };
      if (mine !== asked) return;
      list.replaceChildren(...(found?.items || []).slice(0, 6).map(work => {
        const choice = aboutWork({ ...work, title: short(work.title) });
        choice.lastChild.append(make('span', 'soft', makerOf(work)));
        choice.setAttribute('aria-label', t`Choose ${work.title}, ${makerOf(work)}`);
        choice.onclick = () => pick({ id: work.id, title: work.title });
        return choice;
      }));
      if (q && !list.firstChild) list.append(make('p', 'soft', found ? t('Nothing found') : t('The search did not answer. Try again.')));
      // a phone's keyboard hides the lower half: up with the search, so that what it found shows
      if (list.getBoundingClientRect().bottom > (window.visualViewport?.height ?? innerHeight)) label.scrollIntoView({ block: 'start' });
    }, TYPING_PAUSE);
  };
  input.onkeydown = event => { if (event.key === 'Enter' && !event.isComposing) event.preventDefault(); };  // it would send the poem
  const box = make('div');
  box.append(label, list);
  return box;
}

// In a form: the work it goes with and "Remove", or a search for one. changed(work or null) = you chose, or removed it
function aboutRow(art, text, changed) {
  const row = make('div');
  const show = work => {
    row.className = work ? 'poem-about' : '';
    if (!work) return row.replaceChildren(workPicker(picked => {
      show(picked);
      changed(picked);
    }, text));
    const drop = make('button', 'quiet', t('Remove'));
    drop.setAttribute('aria-label', t`Remove the link to ${work.title}`);
    drop.onclick = () => {
      show(null);
      changed(null);
      row.querySelector('input').focus();
    };
    row.replaceChildren(aboutWork(work), drop);
  };
  show(art);
  return row;
}

// The work a poem is about: click it to see it
function aboutWork(art) {
  const button = make('button', 'quiet about-work');
  const image = make('img');
  image.alt = '';
  image.ask = () => getImages({ id: art.id }).then(images => { image.src = images.small || images.large; }).catch(() => {});
  nearby.observe(image);
  image.onerror = () => image.remove();
  button.append(image, make('span', '', art.title));
  button.setAttribute('aria-label', t('See the work: ') + art.title);
  button.onclick = () => openLinkedWork(art.id);
  return button;
}

// ---------- songs and books: on your profile, and next to the work or the artist they go with ----------
const SHELF = {
  song: { name: t('Song'), maker: t('Singer or composer (optional)'), add: t('+ Song'), title: t('Add a song'), login: work => t`To add a song to “${work}”`, open: t('Listen on ') },
  book: { name: t('Book'), maker: t('Author (optional)'), add: t('+ Book'), title: t('Add a book'), login: work => t`To add a book to “${work}”`, open: t('See it on ') },
  recording: { name: t('Recording'), maker: t('Who plays or sings (optional)'), add: t('+ Recording'), title: t('Add a recording'), login: work => t`To add a recording to “${work}”` },  // your own sound
};

function stopSounds(but) {
  for (const sound of document.querySelectorAll('audio')) if (sound !== but) {
    sound.wanted = false;  // see soundPlayer(): it doesn't come back by itself
    sound.pause();
  }
}
// Its bar comes along into the window on top: under it, nobody could pause it
function placeBar() {
  const bar = $('now-playing');
  const window = document.fullscreenElement || document.querySelector('#viewer[open], #account[open]');
  if (!bar || bar.parentNode === (window || $('grid').parentNode)) return;
  if (window) window.append(bar);
  else $('grid').after(bar);
}
document.addEventListener('fullscreenchange', placeBar);
new MutationObserver(placeBar).observe($('viewer'), { attributeFilter: ['open'] });
new MutationObserver(placeBar).observe($('account'), { attributeFilter: ['open'] });
// The card of the recording that plays now shows a pause sign, and says "Pause"
function sayPlaying(cards = $('grid').children) {
  const bar = $('now-playing');
  for (const card of cards) {
    if (!card.file) continue;
    const plays = card.file === bar?.file && !bar.querySelector('audio').paused;
    card.classList.toggle('playing', plays);
    card.setAttribute('aria-label', (plays ? t`Pause ${card.title_}` : t`Play ${card.title_}`) + ', ' + t`Shared by ${card.by_}`);
  }
}
// A recording of the wall plays at the bottom of the page, and goes on while you look at something else
function playHere(thing, username, id) {
  const old = $('now-playing');
  if (old?.file === thing.file) return old.querySelector('.sound button').click();  // the same card again: pause, or go on
  const box = make('section');
  box.file = thing.file;
  box.id = 'now-playing';
  box.setAttribute('aria-label', t('Now playing'));
  const name = make('button', 'quiet', thing.title);
  name.dir = 'auto';
  name.onclick = () => showThing(username, id);
  const close = make('button', 'close');
  close.append(...$('close').cloneNode(true).childNodes);
  close.setAttribute('aria-label', t('Stop and close'));
  const card = document.activeElement;
  close.onclick = () => {
    box.querySelector('audio').pause();
    box.remove();
    sayPlaying();
    ($('viewer').open ? $('close') : $('account').open ? $('account-close') : card?.isConnected ? card : $('grid')).focus({ preventScroll: true });
  };
  const sound = soundPlayer(thing);
  box.append(name, close, sound);
  old?.querySelector('audio').pause();
  old?.remove();
  $('grid').after(box);
  placeBar();
  for (const event of ['play', 'pause', 'ended']) sound.querySelector('audio').addEventListener(event, () => sayPlaying());
  sound.querySelector('button').click();
  sound.querySelector('button').focus({ preventScroll: true });
}

for (const id of ['account', 'viewer']) $(id).addEventListener('close', () => {
  stopSounds($('now-playing')?.querySelector('audio'));
  if (id === 'viewer' && pageShown === '#awake' && $('account').open) showAwake().then(() => {  // you may have woken one up
    const square = $('account-body').querySelector(`.squares [data-id="${lastSquare}"]`);
    if (!square) return;
    square.parentNode.querySelector('[tabindex="0"]').tabIndex = -1;
    square.tabIndex = 0;
    square.focus({ preventScroll: true });
  });
  refreshDay();
});

// 75 -> "1:15"
const clock = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

// Our own player, the same in every browser: play, a bar to move in, the time. The browser's <audio> is behind it.
// seconds = its length, counted by the server. None: the sound is asked for its first bytes ("metadata"), to know it
function soundPlayer({ title, file, seconds }) {
  const box = make('div', 'sound');
  const sound = make('audio');
  const button = make('button');
  const icons = ['.when-off', '.when-on'].map(name => $('play').querySelector(name).cloneNode(true));  // ▶ and ⏸
  const bar = make('input');
  const time = make('span', 'soft'), clocks = make('span'), waiting = make('span');
  waiting.setAttribute('role', 'status');
  time.append(clocks, waiting);
  const sayWaiting = yes => {
    clocks.hidden = yes;
    if (yes !== Boolean(waiting.textContent)) waiting.textContent = yes ? t('Loading…') : '';
  };
  Object.assign(bar, { type: 'range', min: 0, max: 0, step: 'any', value: 0, disabled: true });
  bar.setAttribute('aria-label', t`Position in ${title}`);
  let held = false;  // your finger is on the bar: it's yours, not the sound's
  let start = 0;     // where you put the bar before the sound is here
  const lengthNow = () => Number.isFinite(sound.duration) && sound.duration || seconds || 0;  // the server counted it: nothing is downloaded before you play
  const show = () => {
    const length = lengthNow();
    const at = held ? Number(bar.value) : start || sound.currentTime;
    bar.disabled = !length;
    bar.max = length;
    bar.value = at;
    bar.style.setProperty('--played', length ? at / length : 0);
    clocks.textContent = at ? clock(at) + (length ? ` / ${clock(length)}` : '') : length ? clock(length) : '';
    bar.setAttribute('aria-valuetext', length ? t`${clock(at)} of ${clock(length)}` : '');
    button.replaceChildren(icons[Number(!sound.paused)]);
    button.setAttribute('aria-label', sound.paused ? t`Play ${title}` : t`Pause ${title}`);
    if (sound.paused) sayWaiting(false);
  };
  for (const event of ['loadedmetadata', 'durationchange', 'timeupdate', 'seeked', 'pause', 'ended']) sound.addEventListener(event, show);
  const load = () => { sound.src ||= '/uploads/' + file; };
  let place = 0;  // where you are in it, also when the line is cut
  let watch, still = 0;  // while it plays: the seconds without a sound
  let patience = 4;      // how many before asking why. Twice as many after each new try: a slow line gets its time
  let turn = 0;          // a new try or press: what the server says about the one before doesn't count any more
  let asking = 0;        // the turn the server is asked about: once each
  let heard = false;     // in this try, some of it played
  let again = true;      // nothing played: one more try before we say so
  // sound.wanted: you pressed play, and didn't stop it since. A sound also stops by itself, when the line is cut
  const play = () => {
    turn++;  // what the server says about the last stop comes too late
    sound.wanted = true;
    if (sound.error) reset();
    load();
    sound.play().catch(problem => ['AbortError', 'NotAllowedError'].includes(problem.name) ? show() : broken());  // Abort: you pressed pause at once
  };
  // as before the first press, but at the same place
  const reset = () => {
    turn++;
    heard = false;
    seconds ||= lengthNow();
    start = place;
    sound.pause();
    sound.removeAttribute('src');
    sound.load();
    show();
  };
  // no sound comes any more: the sound itself doesn't say why, the server does
  const broken = async cut => {
    if (asking === turn) return;
    asking = turn;
    if (!cut) sound.pause();  // Safari's engine and Firefox think it still plays
    const [asked, at, onPage] = [turn, sound.currentTime, box.isConnected];
    const tooLong = new AbortController();  // a line can also stay open and give nothing
    const timer = setTimeout(() => tooLong.abort(), 9000);
    const status = await fetch('/uploads/' + file, { headers: { Range: 'bytes=0-0' }, signal: tooLong.signal }).then(answer => answer.status, () => 0);
    clearTimeout(timer);
    if (asking === asked) asking = 0;
    // meanwhile you pressed play again, or pause, or another one, or the sound came: it was only slow
    if (asked !== turn || !sound.wanted || onPage && !box.isConnected || cut && !sound.error && (sound.currentTime !== at || sound.paused && !sound.ended)) return;
    reset();
    if ((cut || again) && status && status < 400) {  // it's back already
      again &&= Boolean(cut);
      patience *= 2;
      return play();
    }
    sound.wanted = false;
    sound.dispatchEvent(new CustomEvent('gone', { detail: status }));
    toast(status === 404 ? t('This recording is no longer here') : status && status < 500 ? t('This browser can’t play it') : SERVER_DOWN);
  };
  sound.addEventListener('timeupdate', () => {  // cut, Firefox jumps to the end: that isn't where you were
    if (!sound.error || Math.abs(sound.currentTime - place) < 2) place = sound.currentTime;
    if (!sound.paused && !sound.seeking && sound.readyState > 2) {
      heard = again = true;
      sayWaiting(false);
    }
  });
  // Chrome stops it by itself when no more can come. The others play what they have first: see 'ended' and the watch
  sound.addEventListener('error', () => setTimeout(() => {
    if (sound.wanted && sound.error && sound.paused && !sound.ended) broken(heard);
  }));
  sound.addEventListener('ended', () => {
    if (sound.error && place < lengthNow() - 2) broken(true);
    else {
      place = 0;  // the next press starts it again
      sound.wanted = false;
    }
  });
  // the browser paused it: a call, a headset taken off
  sound.addEventListener('pause', () => setTimeout(() => {
    if (!sound.wanted || !sound.paused || sound.ended || sound.error || asking === turn) return;
    sound.wanted = false;
    sound.dispatchEvent(new Event('stopped'));
  }));
  sound.addEventListener('progress', () => { still = 0; });  // slow, but it comes
  sound.addEventListener('play', () => {  // Chrome and Safari's engine wait without a word, for ever
    clearInterval(watch);
    let last = sound.currentTime;
    still = 0;
    watch = setInterval(async () => {
      if (sound.paused) return clearInterval(watch);
      still = sound.currentTime === last ? still + 1 : 0;
      sayWaiting(sound.currentTime === last);
      if (!still && last) patience = 4;
      last = sound.currentTime;
      if (still < patience || asking === turn) return;
      await broken(true);
      still = 0;
    }, 1000);
  });
  const moveTo = seconds => {
    place = seconds;
    if (sound.readyState) sound.currentTime = seconds;
    else start = seconds;
    show();
  };
  sound.addEventListener('loadedmetadata', () => {
    if (start) sound.currentTime = start;
    start = 0;
  });
  sound.oncanplay = () => {  // Safari's engine: ready, it sometimes still says 0, and the length comes without a word
    if (!sound.duration) for (const later of [300, 1500, 4000]) setTimeout(show, later);
  };
  sound.onplay = () => {  // one at a time
    hush();
    stopSounds(sound);
    show();
  };
  const toggle = () => {
    if (sound.paused) {
      again = true;
      return play();
    }
    sound.wanted = false;
    sound.pause();
  };
  button.onclick = toggle;
  bar.oninput = () => {
    held = true;
    show();
  };
  bar.onchange = () => {
    held = false;
    moveTo(Number(bar.value));
  };
  bar.onkeydown = event => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    const step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -30, PageUp: 30 }[event.key];
    if (event.key !== ' ' && !step) return;
    event.preventDefault();
    if (!step) return event.repeat || toggle();
    moveTo(Math.min(Math.max(0, (start || sound.currentTime) + step), lengthNow()));
  };
  sound.preload = 'metadata';
  if (!seconds) load();  // else only when you press play: Safari's engine takes all of it, even with preload="none"
  show();
  box.append(button, bar, time, sound);
  return box;
}

// One song, book or recording: the work it goes with, its title, then where it takes you.
// In the viewer it says who likes it. tools = Edit and Delete, on yours
function thingRow(thing, tools = []) {
  const row = make('li', 'thing');
  row.id = 'thing-' + thing.id;
  const text = make('div', 'thing-text');
  const title = make('b', '', thing.title);
  title.dir = 'auto';
  text.append(title, make('span', 'soft', SHELF[thing.kind].name + (thing.maker ? t` by ${thing.maker}` : '') + (thing.public ? '' : t(' · Private'))));
  if (thing.note) {
    const note = make('p', 'note', thing.note);
    note.dir = 'auto';
    text.append(note);
    if (thing.note.length > 150 || thing.note.split('\n').length > 3) text.append(fold(note, t('Read the whole note')));
  }
  if (thing.file) text.append(soundPlayer(thing));
  const links = make('div', 'thing-links');
  const linkTo = (words, open, box = links) => {
    const link = make('button', 'quiet');
    link.append(make('span', '', words));
    link.onclick = open;
    box.append(link);
    return link;
  };
  const site = thing.link.split('/')[2]?.replace(/^www\./, '');  // where it goes, before you click
  if (site) {
    const link = make('a', 'quiet', SHELF[thing.kind].open + site);
    Object.assign(link, { href: thing.link, target: '_blank', rel: 'noopener noreferrer nofollow' });
    link.append(iconOf('met-link'));  // the same arrow: another site
    links.append(link);
  }
  let picture = make('span', 'tile ' + thing.kind);
  if (thing.display_name) {
    linkTo(thing.file ? t`Shared by ${thing.display_name}` : t`Liked by ${thing.display_name}`, () => leaveViewer('#user/' + thing.username));
  } else if (thing.art || thing.artist) {
    const goes = make('div', 'goes-with');  // one line: the work, which gives up some of its title, and the artist
    links.append(goes);
    if (thing.art) {
      const { id, title } = thing.art;
      const open = () => openLinkedWork(id);
      const work = linkTo(title, open, goes);
      work.title = title;
      work.setAttribute('aria-label', t('See the work: ') + title);
      const cover = make('img', 'cover');
      cover.alt = '';
      cover.onclick = open;  // for a finger or a mouse: the words beside it are the real button
      getImages({ id }).then(images => { cover.src = images.small || images.large; }).catch(() => {});
      cover.onerror = () => cover.replaceWith(make('span', 'tile ' + thing.kind));
      picture = cover;
    }
    if (thing.artist) {
      const words = t`Goes with ${thing.artist}`;
      linkTo(thing.art ? thing.artist : words, () => searchFor(thing.artist), goes).setAttribute('aria-label', words);
    }
  }
  if (thing.reads) linkTo(t`Reads “${short(thing.reads.title)}”`, () => leaveViewer('#poem/' + thing.reads.id));
  const mine = thing.username ? thing.username === me?.username : !thing.theirs;
  const heart = heartOf(thing, mine, '/api/shelf/' + thing.id, thing.title, t`To like “${short(thing.title)}”`);
  if (heart) links.prepend(heart);
  if (me && !mine) links.append(reportButton('thing', thing.id, thing.title));
  if (links.firstChild) text.append(links);
  if (tools.length) {
    const box = make('div', 'thing-tools');
    box.append(...tools);
    text.append(box);
  }
  row.append(picture, text);
  return row;
}

// A new one, or yours to change. Only the title is needed: what's rare is folded
function thingForm(kind, thing, buttonText, done) {
  const title = field(t('Title'), 'text', thing?.title);
  const maker = field(SHELF[kind].maker, 'text', thing?.maker);
  const link = field(t('Link (optional)'), 'text', thing?.link);
  const note = field(t('Why you like it (optional)'), 'textarea', thing?.note);
  const artist = field(t('An artist it goes with (optional)'), 'text', thing?.artist || '');
  const isPublic = publicField(Boolean(thing?.public ?? true), t('Public: on your profile, in the feed, and next to the art it goes with'));
  for (const [{ input }, most] of [[title, 150], [maker, 100], [link, 500], [note, 500], [artist, 100]]) {
    input.maxLength = most;
    input.saved = input.value;  // see offerUnsaved()
  }
  title.input.required = true;
  title.input.dir = maker.input.dir = note.input.dir = 'auto';
  asTyped(link.input);
  link.input.inputMode = 'url';
  link.input.placeholder = 'https://';
  const names = make('datalist');
  names.id = 'thing-artists-' + (thing?.id || kind);
  artist.input.setAttribute('list', names.id);
  artist.input.autocomplete = 'off';
  artist.input.oninput = () => suggestArtists(artist.input, names);
  artist.label.append(names);
  let art = thing?.art;
  const sound = field(t('Your recording'), 'file');
  sound.input.accept = '.mp3,.m4a,audio/mpeg,audio/mp4,audio/x-m4a';
  sound.label.classList.add('pick');  // like your profile picture: our button, not the browser's
  const choose = addRule(sound, t('Choose a recording'));
  const chosen = addRule(sound, '');
  chosen.className = 'chosen';
  addRule(sound, t('MP3 or M4A, 20 MB at most. A voice memo on an iPhone: Share, then Save to Files.')).className = 'rule';
  sound.input.required = true;
  sound.input.onchange = () => {
    const file = sound.input.files[0];
    choose.textContent = file ? t('Choose another one') : t('Choose a recording');
    chosen.textContent = file ? `${file.name} · ${t`${(file.size / 1048576).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} MB`}` : '';
    title.input.value ||= (file?.name || '').replace(/\.\w+$/, '').replace(/_/g, ' ').slice(0, 150);
  };
  const hasSound = kind === 'recording';
  const all = [title, maker, link, note, artist, isPublic];
  const form = makeForm('', [...(hasSound && !thing?.id ? [sound] : []), title, maker, ...(hasSound ? [] : [link]), isPublic], buttonText, async () => {
    const was = stateOf(all);
    const finish = id => {
      if (!saved(form, all, was)) return done(id);
      thing = { ...thing, id };
      buttonText = t('Save changes');
      form.finish = () => done(id);
    };
    const typed = link.input.value.trim();
    const fields = { kind, title: title.input.value, maker: maker.input.value, note: note.input.value, artist: artist.input.value,
      link: typed && !/^[a-z]+:/i.test(typed) ? 'https://' + typed : typed, art_id: art?.id, public: isPublic.input.checked };
    if (hasSound && !thing?.id) {
      const file = sound.input.files[0];
      if (file.size > MAX_SOUND) throw new Error(t('Recordings must be under 20 MB'));
      // all in one go: nothing is left on the server if it fails. Not in the address: those are written in the log
      const button = form.querySelector('[type=submit]');
      let sent = 0, left = false;
      const say = part => {
        sent = part;
        button.textContent = t`Sending… ${Math.floor(part * 100)}%`;
      };
      say(0);
      form.tabIndex = -1;
      form.focus({ preventScroll: true });  // the button is off now: without this the keyboard is nowhere, and Escape closes the profile
      // Cancel, or another page, whatever the way: the form is gone, so the recording must not arrive
      const sending = new AbortController();
      const watch = setInterval(() => {
        if (form.isConnected && $('account').open) return;
        left = true;
        if (sent < 1) sending.abort();
      }, 100);
      try {
        const { id } = await post('/api/recordings', file, { 'X-Fields': encodeURIComponent(JSON.stringify(fields)) }, say, sending.signal)
          .catch(problem => {
            if (left && sent === 1 && problem.message === SERVER_DOWN) toast(t('Cancelled too late: this recording may be on your profile'));
            throw left ? new Error(t('Not sent')) : problem;
          });
        if (!left && form.isConnected && $('account').open) return finish(id);
        // you left when all of it had gone already: it must not stay, even if the line is bad
        let gone = false;
        for (const pause of [0, 2000, 6000]) {
          await new Promise(resolve => setTimeout(resolve, pause));
          gone ||= await post(`/api/shelf/${id}/delete`).then(() => true, () => false);
          if (gone) break;
        }
        if (!gone) toast(t('Cancelled too late: this recording may be on your profile'));
        throw new Error(t('Not sent'));
      } finally {
        clearInterval(watch);
        button.textContent = buttonText;  // for another try
      }
    }
    const { id } = await post(thing?.id ? `/api/shelf/${thing.id}/edit` : '/api/shelf', fields);
    finish(thing?.id || id);
  });
  const row = aboutRow(art, t('A work it goes with (optional)'), work => {
    art = work;
    if (art) row.querySelector('button:last-child').focus();
  });
  const more = make('details', 'more-fields');
  more.open = Boolean(thing?.id && (thing.note || thing.artist || thing.art));
  more.append(make('summary', '', t('Note, the art it goes with')), note.label, row, artist.label);
  if (hasSound) note.label.firstChild.textContent = t('About it (optional)');
  if (art && !thing.id) form.prepend(row);  // you come from that work: it's first, like in a poem
  isPublic.label.before(more);
  return form;
}

function shelfSection(profile) {
  const { mine, username } = profile;
  const section = make('section');
  const list = make('ul', 'shelf');
  const key = 'shelf:' + username;
  const edit = make('button', 'quiet', t('Edit'));  // like the artists': Edit and Delete show on each one
  edit.ariaPressed = 'false';
  const words = [t('Edit your music and books'), t('Done with your music and books')];
  edit.onclick = () => {
    edit.ariaPressed = String(edit.ariaPressed !== 'true');
    sayEditing(edit, list, words);  // not draw(): a recording that plays would stop
  };
  const rows = new Map();  // what a thing says -> its row, kept as long as it says the same
  const rowOf = thing => {
    const key = JSON.stringify(thing);
    if (!rows.has(key)) rows.set(key, thingRow({ ...thing, theirs: !mine }, mine ? toolsOf(thing) : []));
    return rows.get(key);
  };
  const changing = new Map();  // id -> the place of its open form: it stays when another row changes
  // after a change: the server has the last word (an artist's name as the museum writes it)
  const again = async id => {
    const fresh = await getJSON('/api/profile/' + username).catch(() => null);
    if (!fresh) return toast(SERVER_DOWN);
    profile.shelf = fresh.shelf;
    draw();
    countAgain(profile);
    const row = list.querySelector('#thing-' + id);  // not $(): the work behind can have the same one beside it
    row?.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    if (row) row.tabIndex = -1;
    ((edit.ariaPressed === 'true' && row?.querySelector('.edit')) || row || section.querySelector('.add'))?.focus({ preventScroll: true });
  };
  const toolsOf = thing => {
    const edit = make('button', 'quiet edit', t('Edit'));
    edit.setAttribute('aria-label', t('Edit ') + thing.title);
    edit.onclick = () => {
      const form = thingForm(thing.kind, thing, t('Save changes'), id => {
        changing.delete(thing.id);
        form.remove();  // saved: nothing for offerUnsaved()
        again(id);
        toast(t('Saved'));
      });
      const row = list.querySelector('#thing-' + thing.id);
      const place = make('li');
      canClose(form, () => {
        changing.delete(thing.id);
        place.replaceWith(row);
        edit.focus();
      });
      place.append(form);
      row.replaceWith(place);
      changing.set(thing.id, place);
      form.querySelector('input').focus();
    };
    const remove = make('button', 'quiet danger', t('Delete'));
    remove.setAttribute('aria-label', t('Delete ') + thing.title);
    remove.onclick = async () => {
      if (thing.file && !confirm(t`Delete “${thing.title}”? This cannot be undone.`)) return;  // the sound is gone for good
      if (!await postOrToast(`/api/shelf/${thing.id}/delete`)) return;
      again();
      toast(t`Deleted “${short(thing.title)}”`, thing.file ? undefined : {
        label: t('Undo'),
        run: async () => again((await post('/api/shelf', { ...thing, public: Boolean(thing.public), back: thing.id }).catch(problem => toast(problem.message)))?.id),
      });
    };
    return [edit, remove];
  };
  const draw = () => {
    const { shelf } = profile;
    const first = shelf.length > 4 && !unfolded.has(key) ? 3 : shelf.length;  // the poems come after
    const wanted = shelf.slice(0, first).map(thing => changing.get(thing.id) || rowOf(thing));
    // only what changed moves: a sound stops when its row leaves the page, even for a moment
    for (const row of [...list.children]) if (!wanted.includes(row)) row.remove();
    wanted.forEach((row, i) => list.children[i] !== row && list.insertBefore(row, list.children[i] || null));
    if (!shelf.length) list.append(emptyRow('song', t('Nothing here yet. A song that goes with a painting, a book you love…'), 'li'));
    edit.hidden = !shelf.length;
    if (!shelf.length) edit.ariaPressed = 'false';
    sayEditing(edit, list, words);
    if (first < shelf.length) {
      const more = make('button', 'quiet row more', t`Show ${shelf.length - first} more`);
      more.onclick = () => {
        unfolded.add(key);
        draw();
        const next = list.children[first];
        next.tabIndex = -1;
        next.focus({ preventScroll: true });
      };
      const item = make('li');
      item.append(more);
      list.append(item);
    }
  };
  draw();
  const title = make('div', 'section-title');
  title.append(make('h3', '', t('Music and books')));
  const card = cardWith(list);
  section.append(title, card);
  if (mine) {
    title.append(edit);
    const adds = make('div', 'adds');
    adds.append(...Object.entries(SHELF).map(([kind, { add: words, title }]) => {
      const add = addButton(words, () => {
        const form = thingForm(kind, null, t('Add'), id => {
          form.replaceWith(add);
          again(id);
          toast(t('Added to your profile'));
        });
        return form;
      });
      add.setAttribute('aria-label', title);
      return add;
    }));
    card.append(adds);
  }
  return section;
}

// From the feed: the profile, at that song or book
async function showThing(username, id) {
  unfolded.add('shelf:' + username);
  await showProfile(username);
  const row = $('account-body').querySelector('#thing-' + id);
  if (!row) return;  // deleted meanwhile
  for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);  // after Safari's scroll, see goDown()
  row.tabIndex = -1;
  row.focus({ preventScroll: true });
  row.scrollIntoView({ block: 'center' });
}

// The songs and books that go with the work in the viewer, or with its artist
async function showWorkShelf(work) {
  const box = $('work-shelf');
  box.hidden = true;
  box.replaceChildren();
  if (work.isPicture) return;
  const things = await getJSON(`/api/work/${work.id}/shelf`).catch(() => []);
  if (shown()[current] !== work) return;  // you moved on
  if (!things.length) return;
  const list = make('ul', 'shelf');
  const rest = things.splice(things.length > 4 ? 3 : 4);  // a long list would hide the rest of the page
  list.append(...things.map(thing => thingRow(thing)));
  box.append(make('h3', '', t('Music and books')), list);
  if (rest.length) {
    const more = make('button', 'quiet more', t`Show ${rest.length} more`);
    more.onclick = () => {
      const rows = rest.map(thing => thingRow(thing));
      list.append(...rows);
      more.remove();
      rows[0].querySelector('a, button').focus({ preventScroll: true });
    };
    box.append(more);
  }
  box.hidden = false;
}

// From a work to another one: Back returns to the first, and closing goes back to the page under them both
async function onToWork(id) {
  const { inside, steps = 1 } = history.state || {};
  stopSlideshow();
  hush();
  history.pushState(inside ? { inside, steps: steps + 1 } : {}, '', '#work/' + id);
  await openLinkedWork(id);
  $('work-title').focus();
}

// --- a note about a work, for yourself: under it, and all of them on #notebook ---
// What you typed waits on this device until the server has it: a cut line, another work or a closed tab lose nothing.
// { owner, notes: { "work/tab": { text, was: what the server had when you began, sent: what left and wasn't answered } } }
const THIS_TAB = Math.random().toString(36).slice(2);  // two tabs don't write over each other
const NOTE_MAX = 4000;  // the server's limit
let notesHere = null;  // the same, when the browser blocks its storage
let notesBlocked = false;
let noteTimer, noteOnScreen = null, sendingNotes = null;
const noteTold = new Map();  // note -> why it waits: said once
function notesWaiting() {
  const all = notesBlocked ? notesHere : kept('notes');
  return me && all?.owner === me.username ? all.notes : {};
}
const someNoteWaits = () => Object.keys(notesWaiting()).length > 0;
function noteWaits(key, note) {
  const notes = notesWaiting();
  if (note) notes[key] = note;
  else delete notes[key];
  notesHere = { owner: me.username, notes };
  if (!notesBlocked) keep('notes', notesHere);
  if (note && notesWaiting()[key]?.text !== note.text) notesBlocked = true;  // blocked or full
}
function forgetNotes() {  // the next person here can't read them
  notesHere = noteOnScreen = null;
  noteTold.clear();
  clearTimeout(noteTimer);
  keep('notes', null);
}
// before you log out: they get 3 seconds to leave, then you choose
async function notesLeft() {
  await Promise.race([sendNotes(), new Promise(done => setTimeout(done, 3000))]);
  return !someNoteWaits() || confirm(t('A note isn’t saved yet. Log out and lose what you typed?'));
}

// one at a time, always the last text, and only for the person who typed it
function sendNotes() {
  return sendingNotes ||= sendAllNotes().finally(() => { sendingNotes = null; });
}
async function sendAllNotes() {
  clearTimeout(noteTimer);
  const refused = new Set();
  const owner = me?.username;
  for (;;) {
    const next = Object.entries(notesWaiting()).find(([key]) => !refused.has(key));
    if (!next) return;
    const [key, note] = next;
    const id = parseInt(key);
    const here = () => noteOnScreen?.key === key ? noteOnScreen : null;
    const { text, was } = note;
    const sent = [...note.sent || [], text].filter(text => text.length <= NOTE_MAX).slice(-9);
    noteWaits(key, { ...note, sent });  // now: the answer may never come
    const tooLong = new AbortController();  // a line can also stay open and give nothing
    const timer = setTimeout(() => tooLong.abort(), 20000);
    const { body, problem } = text.length > NOTE_MAX ? { problem: { message: lettersOver(text), answer: {} } }
      : await post('/api/notes', { art_id: id, text, was, sent }, {}, undefined, tooLong.signal).catch(problem => ({ problem }));
    clearTimeout(timer);
    if (me?.username !== owner) return;
    const last = notesWaiting()[key];  // you typed on meanwhile, or another tab sent it
    if (!problem) {
      const more = last && last.text !== text;
      noteWaits(key, more ? { text: last.text, was: body } : null);
      noteTold.delete(key);
      if (here()) {
        here().was = body;
        here().said.textContent = more || !body ? '' : t('Saved');
      } else if (noteOnScreen?.id === id && noteOnScreen.ready && !notesWaiting()[noteOnScreen.key]) {  // another tab's
        noteOnScreen.input.value = noteOnScreen.was = body;
        noteOnScreen.said.textContent = body ? t('Saved') : '';
      }
      continue;
    }
    if (problem.message === LOGGED_OUT) return;  // it's said already; they go when you're back
    const theirs = problem.answer?.now;
    if (theirs === undefined) {
      if (here()) here().said.textContent = t('Not saved yet: kept on this device.') + ' ' + problem.message;
      else if (noteTold.get(key) !== problem.message) toast(t('Your note isn’t saved yet: it’s kept on this device'));
      noteTold.set(key, problem.message);
      if (!problem.answer) {  // the line is cut
        noteTimer = setTimeout(sendNotes, 10000);
        return;
      }
      refused.add(key);
      continue;
    }
    if (!last) continue;
    // it changed in another tab or on another device: both texts stay
    const mine = last.text;
    const both = theirs.includes(mine) ? theirs : mine.includes(theirs) ? mine : theirs + '\n\n' + mine;
    noteWaits(key, { text: both, was: theirs });
    if (here()) here().input.value = both;
    toast(t('This note changed somewhere else too: both texts are here'));
  }
}
const lettersOver = text => t`Letters to take out: ${text.length - NOTE_MAX}`;

function showNote(work) {
  sendNotes();
  noteOnScreen = null;
  const box = $('work-note');
  box.hidden = true;
  box.replaceChildren();
  $('take-note').hidden = !me;
  if (!me || work.isPicture) return;
  const { label, input } = field(t('Your note. Only you can read it'), 'textarea');
  const said = make('p', 'soft');
  said.role = 'status';
  input.rows = 3;
  input.dir = 'auto';
  const key = work.id + '/' + THIS_TAB;
  const here = noteOnScreen = { id: work.id, key, input, said, was: '', ready: false };
  input.oninput = () => {
    noteWaits(key, { was: here.was, ...notesWaiting()[key], text: input.value });
    said.textContent = input.value.length > NOTE_MAX ? lettersOver(input.value) : '';
    clearTimeout(noteTimer);
    noteTimer = setTimeout(sendNotes, 700);
  };
  input.onblur = sendNotes;
  box.append(label, said);
  const show = () => {
    box.hidden = false;
    $('take-note').hidden = true;
  };
  const ofThis = () => Object.entries(notesWaiting()).filter(([other]) => parseInt(other) === work.id);
  const waits = () => notesWaiting()[key] || ofThis().at(-1)?.[1];  // or from another tab
  const load = here.load = async () => {
    const before = input.value;
    const [from, left] = !here.ready && !notesWaiting()[key] && (ofThis().findLast(([, note]) => note.left) || ofThis().at(-1)) || [];
    if (from && (left.left || !await isOpen(from.split('/')[1]))) {  // its tab is closed, was reloaded or killed: it's this one's now
      const note = notesWaiting()[from];
      if (note) {
        noteWaits(from, null);
        noteWaits(key, { ...note, left: undefined });
      }
    }
    const waiting = waits();
    const body = waiting ? waiting.text : (await getJSON(`/api/work/${work.id}/note`)).body;
    if (here.ready && (input.value !== before || waits())) return;  // you typed meanwhile
    here.was = waiting ? waiting.was : body;
    if (input.value !== body) input.value = body;
    here.ready = true;
    const notYet = t('Not saved yet: kept on this device.');
    if (waiting) said.textContent = body.length > NOTE_MAX ? lettersOver(body) : notYet;
    else if (said.textContent.startsWith(notYet)) said.textContent = '';  // another tab saved it
    if (body && noteOnScreen === here) show();
  };
  let coming = load();
  coming.catch(() => {});
  $('take-note').onclick = async () => {
    try {
      await coming.catch(() => coming = load());
    } catch {
      coming.catch(() => {});
      return toast(SERVER_DOWN);  // you may have one: never write over it
    }
    if (noteOnScreen !== here) return;
    show();
    input.focus();
  };
}
$('viewer').addEventListener('close', () => {
  noteOnScreen = null;
  sendNotes();
});
// Is that tab still open? It answers through the storage, where its note is too. A killed one never does
const isOpen = tab => new Promise(done => {
  const answer = yes => {
    removeEventListener('storage', listen);
    done(yes);
  };
  const listen = ({ key }) => key === 'tab-here' && kept('tab-here')?.tab === tab && answer(true);
  addEventListener('storage', listen);
  keep('tab-asked', { tab, at: Date.now() });
  setTimeout(answer, 400, false);
});
addEventListener('storage', ({ key }) => {
  if (key === 'tab-asked' && kept('tab-asked')?.tab === THIS_TAB) keep('tab-here', { tab: THIS_TAB, at: Date.now() });
  if (key === 'notes' && noteOnScreen?.ready && !someNoteWaits()) noteOnScreen.load().catch(() => {});  // another tab saved it
});
const markNotes = left => {
  for (const [key, note] of Object.entries(notesWaiting())) if (key.endsWith('/' + THIS_TAB)) noteWaits(key, { ...note, left });
};
addEventListener('pagehide', () => {
  markNotes(true);  // another tab may take them over
  sendNotes();
});
addEventListener('pageshow', ({ persisted }) => persisted && markNotes());  // Back to it: they're this one's again
addEventListener('online', () => sendNotes());
// back on this tab: the note may have changed in another one, or on your phone
addEventListener('focus', () => { if (noteOnScreen?.ready && !someNoteWaits()) noteOnScreen.load().catch(() => {}); });

// on paper, once the pictures on their way have come (8 seconds at most)
const askPictures = page => page.querySelectorAll('img').forEach(image => image.ask?.());  // also those far from the screen
addEventListener('beforeprint', () => askPictures($('account-body')));
function printButton(page, prepare = () => {}) {
  const print = make('button', '', t('Print'));
  print.onclick = async () => {
    prepare();
    askPictures(page);
    print.disabled = true;
    const until = Date.now() + 8000;
    while (Date.now() < until && [...page.querySelectorAll('img')].some(image => !image.src || !image.complete)) await new Promise(done => setTimeout(done, 100));
    print.disabled = false;
    if (page.isConnected) window.print();
  };
  return print;
}

function notebookRow() {
  const row = make('button', 'quiet row', t('Your notebook'));
  row.onclick = showNotebook;
  return row;
}

async function showNotebook() {
  if (!me) return showLogin(showNotebook);
  if (someNoteWaits()) {  // the last one is in it too, if it gets there
    openAccount(make('p', 'loading', t('Loading…')));
    const mine = pageNumber;
    const gone = sendNotes();
    await Promise.race([gone, new Promise(done => setTimeout(done, 3000))]);
    if (mine !== pageNumber) return;  // you went elsewhere
    if (someNoteWaits()) gone.then(async () => {
      if (pageShown !== '#notebook' || !$('account').open || someNoteWaits()) return;
      const box = () => $('account-body').querySelector('.notes-search');
      const before = box(), focused = before && document.activeElement === before;
      await showNotebook();
      const now = box();
      if (!before || !now || now === before) return;
      now.value = before.value;  // what you were looking for
      now.oninput();
      if (focused) now.focus({ preventScroll: true });
    });
  }
  const notes = await fetchPage('/api/notes', '#notebook', showNotebook, []);
  if (!notes) return;
  const list = make('div', 'notes');
  const cards = notes.map(({ art_id, body, changed, art }) => {
    const card = make('article', 'a-note');
    const words = make('p', '', body);
    words.dir = 'auto';
    const write = make('button', 'quiet', t('Make a poem of it'));
    write.onclick = async () => {
      await showWriting(art_id, '', { body, public: false });
      const form = $('account-body').querySelector('.poem-form');
      const box = form?.querySelector('textarea');
      if (!box || box.value.includes(body)) return;
      const add = make('button', 'quiet', t('Add your note to it'));
      add.type = 'button';
      add.onclick = () => {
        box.value = (box.value + '\n\n' + body).trim();
        form.querySelector('.check input').checked = false;  // it was for you only
        box.oninput();
        was.remove();
        box.focus();
      };
      const was = make('p', 'soft', t('You had begun this poem about the same work.') + ' ');
      was.append(add);
      form.before(was);
    };
    const foot = make('p', 'soft');
    foot.append(longDate(fromSqlite(changed)), ' ', ...(art ? [write] : []));
    card.append(...(art ? [aboutWork(art)] : []), words, foot);
    card.words = plainText(`${art?.title || ''} ${body}`);
    return card;
  });
  const none = make('p', 'soft');
  none.role = 'status';
  const search = field(t('Search in your notes'), 'search');
  search.input.className = 'notes-search';
  search.input.oninput = () => {
    const words = plainText(search.input.value).split(/\s+/);
    for (const card of cards) card.hidden = !words.every(word => card.words.includes(word));
    none.textContent = cards.every(card => card.hidden) ? t('No note with these words') : '';
  };
  list.append(...cards);
  const empty = make('p', 'soft', t('Nothing yet. Open a work and press “A note for yourself”.'));
  const tools = make('div', 'poem-tools');
  tools.classList.add('middle');
  if (notes.length && window.print) tools.append(printButton(list));
  showPage('#notebook', t('Your notebook'), make('h2', '', t('Your notebook')), make('p', 'soft', t('Only you see this page.')), tools, ...(notes.length > 3 ? [search.label] : []), none, notes.length ? list : empty);
}
const plainText = text => text.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');

// --- two works side by side: #pair/1 to choose the second one, then #pair/1/2 ---
$('side-by-side').onclick = () => leaveViewer('#pair/' + shown()[current].id);

// a picture is asked for when it comes near the screen: a page of 40 doesn't ask the Met for 40
const nearby = new IntersectionObserver(entries => entries.forEach(({ isIntersecting, target }) => {
  if (!isIntersecting) return;
  nearby.unobserve(target);
  target.ask();
}), { root: $('account'), rootMargin: '400px 0px' });

// --- through time: #time, and a year: #time/1789 or #time/-300 ---
$('see-time').onclick = () => showTime();
const ROMAN = ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX'];
function centuryName(century) {
  const n = Math.abs(century);
  if (language === 'fr') return 'X'.repeat(n / 10) + ROMAN[n % 10] + (n === 1 ? 'er' : 'e') + ' siècle' + (century < 0 ? ' av. J.-C.' : '');
  const end = n % 100 > 10 && n % 100 < 14 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th';
  return n + end + ' century' + (century < 0 ? ' BCE' : '');
}
const yearName = year => year > 0 ? String(year) : t`${-year} BCE`;

// "1789", "300BC", "−300", "300 av. J.-C.", "1 500", "avril 1889", "1789-1799" (its first), "18th century" (its middle). 0 = not a year
function yearOf(typed) {
  const words = typed.trim().replace(/(\d)[\s.,](?=\d{3}(?!\d))/g, '$1')
    .replace(/\b\d{1,2}(er|st|nd|rd|th)?\s+(?=(jan|f[eé]v|feb|mar|a[vp]r|ma[iy]|ju[inl]|ao[uû]|aug|sep|o[ck]t|nov|d[eé]c)[a-zéû]*\.?\s+\d)/i, '')  // the day: "15 mars 44 av. J.-C."
    .replace(/([a-z]{3,}\.?)\s+\d{1,2}(st|nd|rd|th)?,\s*(?=\d)/i, '$1 ');  // "March 15, 44 BC"
  const numbers = words.match(/\d+/g) || [];
  let number = Number(numbers.find(digits => digits.length > 2) || numbers[0]);  // "14 juillet 1789"
  if (number < 100 && /\d\s*(st|nd|rd|th|e|er|ère|ème|eme)?[\s-]+(century|si[eè]cle)|\d\s*(st|nd|rd|th|e|er|ère|ème|eme)[\s-]+(c|cent|s)\b/i.test(words)) number = number * 100 - 50;
  return /^[-−–]\s*\d/.test(words) || /(^|\d|[\s(])(b\.?\s?c|av|avant)(?![a-df-zé])/i.test(words) ? -number : number || 0;
}

function yearForm(year) {
  const box = field(t('A year'), 'text', year ? yearName(year) : '');
  box.input.placeholder = t('1789, or 300 BCE');
  box.input.maxLength = 20;
  const form = makeForm('', [box], t('See what was made then'), async () => {
    const asked = yearOf(box.input.value);
    if (!asked || asked > new Date().getFullYear() || asked < -9999) throw new Error(t('Type a year, like 1789 or 300 BCE'));
    form.remove();
    showTime(asked);
  });
  form.classList.add('year-form');
  return form;
}

async function showTime(year = 0) {
  const hash = '#time' + (year ? '/' + year : '');
  const found = await fetchPage('/api/time' + (year ? '/' + year : ''), hash, () => showTime(year), [t('No such year'), t('Type a year, like 1789 or 300 BCE')]);
  if (!found) return;
  const page = make('article', 'through-time');
  if (!year) {
    const walk = make('button', '', t('Walk through it'));
    walk.prepend(iconOf('play'));
    const all = found.map(({ century, work }) => ({ ...work, line: centuryName(century) }));
    walk.onclick = () => {
      viewing = all;
      openWork(0);
      startSlideshow();
    };
    const tools = make('div', 'poem-tools');
    tools.append(walk);
    const list = make('ol', 'ages');
    list.append(...found.map(({ century, work }, i) => {
      const age = make('li');
      age.append(make('h3', '', centuryName(century)), workCard(work, [...new Set([makerOf(work), dateText(work.date)])].filter(Boolean).join(', '), () => {
        viewing = all;
        openWork(i);
      }));
      return age;
    }));
    const jump = make('label', 'field', t('Go to a century'));
    const choice = make('select');
    choice.append(...found.map(({ century }, i) => new Option(centuryName(century), i)));
    choice.selectedIndex = -1;
    choice.onchange = () => {
      const age = list.children[choice.value];
      age.scrollIntoView({ block: 'start' });
      age.querySelector('button').focus({ preventScroll: true });
    };
    jump.append(choice);
    page.append(make('h2', '', t('Through time')), make('p', 'soft', t('A masterpiece for each century. Others tomorrow.')), tools, yearForm(), jump, list);
    return showPage(hash, t('Through time'), page);
  }
  const cards = make('div', 'work-cards');
  const more = make('button', 'quiet', t('Show more'));
  const add = works => {
    cards.append(...works.map(work => workCard(work, [...new Set([makerOf(work), dateText(work.date)])].filter(Boolean).join(', '), () => {
      viewing = found.works;
      openWork(found.works.indexOf(work));
    })));
    more.hidden = found.works.length >= found.count || !works.length;
  };
  more.onclick = async () => {
    const at = found.works.length;
    more.disabled = true;
    const next = await getJSON(`/api/time/${year}?skip=${at}`).catch(() => null);
    more.disabled = false;
    if (!next) return toast(SERVER_DOWN);
    found.works.push(...next.works);
    add(next.works);
    cards.children[at]?.focus({ preventScroll: true });
  };
  add(found.works);
  const around = make('div', 'poem-tools');
  for (const other of [year - 1 || -1, year + 1 || 1]) {
    if (other > new Date().getFullYear() || other < -9999) continue;
    const go = make('button', 'quiet', yearName(other));
    go.onclick = () => showTime(other);
    around.append(go);
  }
  const back = make('button', 'quiet back', t('Through time'));
  back.prepend(iconOf('previous'));
  back.onclick = () => showTime();
  page.append(make('h2', '', yearName(year)), make('p', 'soft', found.count ? t`Made that year, or around it: ${plural(found.count, 'work')}` : t('Nothing here was surely made that year.')), around, cards, more, ...(found.poems.length ? [writtenAbout(found.poems, t('Written about these works'))] : []), yearForm(year));
  showPage(hash, yearName(year), back, page);
}

// a work to press: its picture, its title, and a line under it
function workCard(work, under, onclick) {
  const card = make('button', 'quiet work-card');
  const image = make('img');
  image.alt = '';
  image.onerror = () => image.remove();
  image.ask = () => getImages(work).then(({ small, large }) => { small || large ? image.src = small || large : image.remove(); }).catch(() => image.remove());
  nearby.observe(image);
  const title = make('b', '', work.title);
  title.dir = 'auto';
  card.append(image, title, make('span', 'soft', under));
  card.onclick = onclick;
  return card;
}

async function showChoosing(id) {
  const hash = '#pair/' + id;
  const first = await fetchPage('/api/work/' + id, hash, () => showChoosing(id), [t('That work isn’t here'), '']);
  if (!first) return;
  const cards = make('div', 'work-cards');
  const why = make('p', 'soft');
  why.role = 'status';
  const fill = (works, text) => {
    why.textContent = text;
    cards.replaceChildren(...works.filter(work => work.id !== id && !work.isPicture).slice(0, 12).map(work =>
      workCard(work, [makerOf(work), dateText(work.date)].filter(Boolean).join(', '), () => {
        history.replaceState(history.state, '', `#pair/${id}/${work.id}`);  // Back goes to the work, not to the choice
        showPair(id, work.id);
      })));
  };
  const search = field(t('Search for the other work'), 'search');
  search.input.placeholder = $('search').placeholder;
  let asked = 0, typing;
  const first4 = getJSON(`/api/work/${id}/elsewhere`).catch(() => []);
  const look = async () => {
    const mine = ++asked;
    const q = search.input.value.trim();
    if (q.length < 2) {
      const near = await first4;
      if (mine === asked) fill(near, near.length ? t('At the same time, elsewhere') : '');
      return;
    }
    const found = await getJSON('/api/search?' + new URLSearchParams({ q, sort: 'best' })).catch(() => null);
    if (mine !== asked) return;
    fill(found?.items || [], !found ? SERVER_DOWN : found.items.length ? '' : t('No work with these words'));
  };
  search.input.oninput = () => {
    clearTimeout(typing);
    typing = setTimeout(look, TYPING_PAUSE);
  };
  look();
  showPage(hash, t('Side by side'), make('h2', '', t('Side by side')), aboutWork(first), search.label, why, cards);
  search.input.focus({ preventScroll: true });
}

async function showPair(one, other) {
  const hash = `#pair/${one}/${other}`;
  const pair = await fetchPage('/api/pair/' + one + '/' + other, hash, () => showPair(one, other), [t('That work isn’t here'), '']);
  if (!pair) return;
  const two = make('div', 'two-works');
  const result = make('p', 'soft');
  result.role = 'status';
  const say = () => {
    const all = pair.counts && pair.counts[0] + pair.counts[1];
    const shares = pair.works.map((work, i) => all ? `${Math.round(pair.counts[i] / all * 100)}%` : '');
    buttons.forEach((button, i) => {
      button.ariaPressed = String(pair.mine === pair.works[i].id);
      button.lastChild.textContent = shares[i];
    });
    result.textContent = !pair.mine ? t('Choose one, and see what the others prefer.') : all === 1 ? t('You are the first to choose.') : t`${all} people chose`;
    if (all > 1) result.append(make('span', 'sr-only', '. ' + pair.works.map((work, i) => `${short(work.title)}: ${shares[i]}`).join('. ')));
  };
  const buttons = pair.works.map(work => {
    const prefer = make('button', 'prefer');
    prefer.append(make('span', '', t('I prefer this one')), make('b'));
    prefer.setAttribute('aria-label', t`I prefer “${short(work.title)}”`);
    prefer.onclick = async () => {
      if (!me) return showLogin(() => showPair(one, other), t('To say which one you prefer'));
      buttons.forEach(button => { button.disabled = true; });
      const now = await post('/api' + hash.slice(1).replace('pair', '/pair'), { art_id: pair.mine === work.id ? null : work.id }).catch(problem => toast(problem.message));
      if (now) Object.assign(pair, now);
      buttons.forEach(button => { button.disabled = false; });
      say();
      prefer.focus({ preventScroll: true });
    };
    const side = make('article', 'one-work');
    side.append(workCard(work, [...new Set([makerOf(work), dateText(work.date), t(work.department)])].filter(Boolean).join(' · '), () => openLinkedWork(work.id)), prefer);
    two.append(side);
    return prefer;
  });
  say();
  const tools = make('div', 'poem-tools');
  const change = make('button', 'quiet', t('Another work'));
  change.onclick = () => showChoosing(one);
  tools.append(shareButton(location.origin + '/' + hash), change);
  showPage(hash, t('Side by side'), make('h2', '', t('Side by side')), two, result, tools);
}

// What others made in the same years, in other rooms of the museum
async function showElsewhere(work) {
  const box = $('work-elsewhere');
  box.hidden = true;
  box.replaceChildren();
  if (work.isPicture) return;
  const found = await getJSON(`/api/work/${work.id}/elsewhere`).catch(() => []);
  if (shown()[current] !== work || !found.length) return;
  box.append(make('h3', '', t('At the same time, elsewhere')), ...found.map(other => {
    const row = make('button', 'quiet');
    const image = make('img');
    image.alt = '';
    getImages(other).then(({ small }) => {
      if (small) return image.src = small;
      row.remove();
      if (!box.querySelector('button')) box.hidden = true;
    }).catch(() => {});
    const words = make('span');
    const title = make('b', '', other.title);
    title.dir = 'auto';
    words.append(title, make('span', 'soft', [dateText(other.date), t(other.department)].filter(Boolean).join(' · ')));
    row.append(image, words);
    row.onclick = () => onToWork(other.id);
    return row;
  }));
  box.hidden = false;
}

// The collections people hung it in
async function showHungIn(work) {
  const box = $('work-collections');
  box.hidden = true;
  box.replaceChildren();
  if (work.isPicture) return;
  const found = (await getJSON(`/api/work/${work.id}/collections`).catch(() => [])).filter(({ id }) => location.hash !== '#collection/' + id);
  if (shown()[current] !== work || !found.length) return;
  box.append(make('h3', '', t('Hung in')), ...found.map(({ id, name, display_name, words }) => {
    const row = make('button', 'quiet');
    const title = make('b', '', name);
    title.dir = 'auto';
    row.append(title, make('span', 'soft', t`by ${display_name}`));
    if (words) {
      const said = make('span', 'said', words);
      said.dir = 'auto';
      row.append(said);
    }
    row.onclick = () => leaveViewer('#collection/' + id);
    return row;
  }));
  box.hidden = false;
}

// Spots are on the work's first picture: back to it from another view
let mySpot = () => {};         // shows the spot of the comment you're writing, if there is one
async function firstPicture() {
  const [first] = $('other-views').children;
  if (first?.getAttribute('aria-current') === 'false') await first.onclick();
}

async function showWorkComments(work) {
  const box = $('work-comments');
  box.hidden = $('woken').hidden = true;
  box.replaceChildren();
  if (work.isPicture) return;
  const url = `/api/work/${work.id}/comments`;
  const said = await getJSON(url + '?last=3').catch(() => null);  // a long talk would hide the rest of the page
  if (!said || shown()[current] !== work) return;  // you moved on
  fillComments(box, url, said, t`To say something about “${short(work.title)}”`, true);
  box.hidden = false;
  sayWoken(work, said.woken);
}

// A masterpiece that is awake: who answered it first, and a way there
function sayWoken(work, by) {
  const line = $('woken');
  line.hidden = !by;
  if (!by) return;
  const { what, id, first, display_name: name } = by;
  line.textContent = ({ poem: t`${name} woke it up with a poem`, story: t`${name} woke it up with a story`, song: t`${name} woke it up with a song`, book: t`${name} woke it up with a book`,
    recording: t`${name} woke it up with a recording`, comment: t`${name} woke it up with a few words` })[what];
  line.title = shortDate(by.created);
  line.onclick = () => {
    if (what === 'poem' || what === 'story') return leaveViewer('#poem/' + id);
    if (what !== 'comment') return $('work-shelf').scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    newsOf = { url: `/api/work/${work.id}/comments`, comment: id, first };
    showWorkComments(work);
  };
}

// "@lina" is a way to her profile, if she was told
function withNames({ body, names }, openProfile) {
  const known = new Map(names.map(name => [name.toLowerCase(), name]));
  return body.split(/(^|[^\p{L}\p{N}_@.])(@[A-Za-z0-9_]{3,20})(?![\p{L}\p{N}_])/u).map(part => {
    const name = part[0] === '@' && known.get(part.slice(1).toLowerCase());
    if (!name) return part;
    const link = make('button', 'quiet named', part);
    link.onclick = openProfile(name);
    return link;
  });
}

// Type "@li": who it may be, under the box. Press one, and the name is written
// whole = the box is only for a name, without "@"
function suggestNames(box, whole = false) {
  const list = make('div', 'names');
  list.setAttribute('role', 'group');
  list.setAttribute('aria-label', t('People'));
  const count = make('span', 'sr-only');
  count.setAttribute('role', 'status');
  let timer;
  const close = () => {
    list.replaceChildren();
    count.textContent = '';
  };
  const typed = () => whole ? box.value.trim().replace(/^@/, '').slice(0, 60) : box.value.slice(0, box.selectionStart).match(/(?:^|[^\p{L}\p{N}_@.])@([\p{L}\p{N}_]{2,20})$/u)?.[1];
  for (const event of ['keyup', 'click']) box.addEventListener(event, () => typed() || close());  // the cursor left the name
  for (const part of [box, list]) part.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !list.firstChild) return;
    event.preventDefault();  // only the list closes, not the page
    event.stopPropagation();
    close();
    box.focus();
  });
  box.addEventListener('input', () => {
    clearTimeout(timer);
    const start = typed();
    if (!start || start.length < 2) return close();
    const end = box.selectionStart;
    timer = setTimeout(async () => {
      const people = await getJSON('/api/people?q=' + encodeURIComponent(start)).catch(() => []);
      if (typed() !== start) return;
      list.replaceChildren(...people.filter(({ username }) => username !== me?.username).slice(0, 4).map(({ username, display_name }) => {
        const pick = make('button', 'quiet', display_name + ' ');
        pick.type = 'button';
        pick.append(make('span', 'soft', '@' + username));
        pick.onclick = () => {
          if (whole) box.value = username;
          else box.setRangeText(username + ' ', end - start.length, end, 'end');  // where it was typed, not where the cursor is now
          close();
          box.focus();
          if (!whole) box.dispatchEvent(new Event('input'));
        };
        return pick;
      }));
      count.textContent = list.children.length ? plural(list.children.length, 'person') : '';
    }, 200);
  });
  const both = document.createDocumentFragment();
  both.append(list, count);
  return both;
}

let newsOf = null;  // { url, comment, first }: the comment you pressed in your news
const halfSaid = new Map();  // url -> { by, text }, a comment you began: still there when you come back, not for the next account
// "Point at a spot", for a box where you write about a work. pointed = where you did already. keep = called when it changes
// above = the spot of the comment you answer, as in showLights(): it stays in sight
function spotButtons(input, pointed, keep, above) {
  pointed ||= null;
  const point = make('button', 'quiet point');
  point.type = 'button';
  const move = make('button', 'quiet point move', t('Move the spot'));
  move.type = 'button';
  const sayPoint = () => {
    point.textContent = pointed ? t('Remove the spot') : t('Point at a spot');
    move.hidden = !pointed;
  };
  const clear = () => {
    if (!pointed) return;
    pointed = null;
    hideSpot();
    sayPoint();
    keep();
  };
  const isElsewhere = () => Boolean($('other-views').querySelector('[aria-current=true]:not(:first-child)'));  // another view of the work
  const ring = onMove => {
    showSpot(pointed, onMove);
    if (above && !isSame(above.at, pointed)) showLights([above]);
  };
  const place = () => ring(at => {
    if (at) pointed = at;
    else {  // done: on to the words
      ring();
      input.focus({ preventScroll: true });
      input.scrollIntoView({ block: 'center', behavior: calm.matches ? 'auto' : 'smooth' });
    }
    keep();
  });
  point.onclick = () => pointed ? clear() : move.onclick();
  move.onclick = async () => {
    await firstPicture();
    pointed ??= middleSpot();
    sayPoint();
    keep();
    place();
    bringSpot();
    $('spot').focus({ preventScroll: true });
    $('stage').scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    toast(t('Press the picture where you mean, then the ring to go on writing'));
  };
  const show = () => {
    mySpot = () => pointed && ring();
    if (!isElsewhere()) mySpot();
  };
  input.addEventListener('focus', show);  // back from someone else's
  sayPoint();
  const buttons = make('div', 'two');
  buttons.append(move, point);
  return { buttons, clear, show, spot: () => pointed };
}

// What people say about a work or under a poem, in order, and a box to answer. why = what the account is for
// onPicture = a comment can point at a spot of it
function fillComments(box, url, { count, total = count, comments, spots = 0 }, why, onPicture = false) {
  const title = make('h3');
  const list = make('ul', 'comments');
  const countBy = by => {
    total += by;
    title.textContent = total ? t`Comments · ${total}` : t('Comments');
  };
  const openProfile = username => () => $('viewer').open ? leaveViewer('#user/' + username) : showProfile(username);
  // A box under a comment, to answer it or to change it. What you typed waits in halfSaid, like in the big one
  const smallForm = (key, label, before, button, send, closed, canPoint, above) => {
    const began = isMine(key) && halfSaid.get(key);
    const { label: box, input } = field(label, 'textarea', began ? began.text : before);
    input.maxLength = 1000;
    input.required = true;
    input.rows = 2;
    const keep = () => input.value.trim() && input.value !== before || points?.spot() ? halfSaid.set(key, { by: me?.username, text: input.value, spot: points?.spot() }) : halfSaid.delete(key);
    const points = canPoint ? spotButtons(input, began?.spot, keep, above) : null;
    input.oninput = keep;
    const form = makeForm('', [{ label: box, input }], button, async () => {
      if (!me) {
        onceLoggedIn = () => {};
        onceLoggedIn.why = why;
        return logInAgain();
      }
      await send(input.value, () => {
        points?.clear();
        halfSaid.delete(key);
      }, points?.spot());
    });
    form.classList.add('comment-form', 'small');
    box.after(suggestNames(input));
    const cancel = make('button', 'quiet', t('Cancel'));
    cancel.type = 'button';
    cancel.onclick = () => {
      points?.clear();
      halfSaid.delete(key);
      form.remove();
      closed();
    };
    const buttons = make('div', 'two');
    buttons.append(form.querySelector('[type=submit]'), cancel);
    if (points) form.querySelector('.names').after(points.buttons);
    form.append(buttons);
    return form;
  };
  const isMine = key => halfSaid.has(key) && [undefined, me?.username].includes(halfSaid.get(key).by);
  const see = row => row.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
  const answersTo = comment => comment.answers.length + comment.more;
  // first = the comment this one answers, and its row
  // open = all its answers are there, and stay there
  const rowOf = (comment, first, open) => {
    const top = first?.comment || comment;
    const row = make('li');
    row.dataset.id = comment.id;
    row.isOpen = open;
    // the whole conversation again, as it is now; the keyboard goes back to what you pressed
    const refresh = async (id, button) => {
      const old = first?.row || row;
      const now = (await getJSON(`${url}?only=${top.id}`).catch(() => null))?.comments[0];
      if (!now || !old.isConnected) return;
      const wasOpen = old.isOpen || !now.answers.slice(-3).concat(now).some(one => one.id === id);
      const fresh = rowOf(now, undefined, wasOpen);
      old.replaceWith(fresh);
      countBy(now.answers.length - answersTo(top));
      const said = [fresh, ...fresh.querySelectorAll('li')].find(one => one.dataset.id === String(id));
      if (!said) return;
      said.querySelector(button)?.focus({ preventScroll: true });
      see(said);
    };
    const face = makeAvatar('avatar', comment.avatar);
    face.onclick = openProfile(comment.username);  // for a finger or a mouse: the name beside it is the real button
    const writer = make('button', 'quiet', comment.display_name);
    writer.onclick = openProfile(comment.username);
    const body = make('p');
    body.append(...withNames(comment, openProfile));
    body.dir = 'auto';
    const who = make('div', 'who');
    who.append(writer);
    if (comment.to) who.append(make('span', 'soft', t`to ${comment.to}`));
    who.append(make('span', 'soft', shortDate(comment.created) + (comment.edited ? t(' · edited') : '')));
    const foot = make('div', 'soft');
    const heart = heartOf(comment, comment.username === me?.username, `/api/comments/${comment.id}`, t`the comment by ${comment.display_name}`, t`To like “${short(comment.body)}”`);
    const words = make('div');
    const answer = make('button', 'quiet answer', t('Answer'));
    answer.setAttribute('aria-label', t`Answer ${comment.display_name}`);
    const answerKey = `${url}#answer${comment.id}`;
    const openAnswer = () => {
      const form = smallForm(answerKey, t`Your answer to ${comment.display_name}`, '', t('Answer'), async (body, sent, at) => {
        const { id } = await post(url, { body, answers: comment.id, ...at && { spot: at } });
        toast(t('Posted'));
        sent();
        if (at) countSpots();
        await refresh(id, '.answer');
      }, () => {
        answer.hidden = false;
        answer.focus({ preventScroll: true });
      }, onPicture, [comment, top].filter(said => said.spot).map(said => ({ at: said.spot, label: t`The spot of ${said.display_name}`, press: () => seeOne(said) }))[0]);
      answer.hidden = true;
      foot.after(form);
      return form;
    };
    answer.onclick = () => openAnswer().querySelector('textarea').focus();
    foot.append(...[heart, !comment.alone && answer].filter(Boolean));
    if (comment.username === me?.username) {
      const edit = make('button', 'quiet edit', t('Edit'));
      edit.setAttribute('aria-label', t('Edit your comment'));
      const editKey = `${url}#edit${comment.id}`;
      const openEdit = () => {
        const form = smallForm(editKey, t('Your comment'), comment.body, t('Save'), async (text, sent) => {
          await post(`/api/comments/${comment.id}/edit`, { body: text });
          toast(t('Saved'));
          sent();
          await refresh(comment.id, '.edit');
        }, () => {
          body.hidden = foot.hidden = false;
          edit.focus({ preventScroll: true });
        });
        body.hidden = foot.hidden = true;
        body.after(form);
        return form;
      };
      edit.onclick = () => openEdit().querySelector('textarea').focus();
      foot.append(edit);
      if (isMine(editKey)) setTimeout(openEdit);
    }
    if (isMine(answerKey)) setTimeout(openAnswer);
    if (comment.deletable) {
      const remove = make('button', 'quiet', t('Delete'));
      remove.setAttribute('aria-label', t`Delete the comment by ${comment.display_name}`);
      remove.onclick = async () => {
        if (!confirm(comment.answers.length ? t('Delete this comment and its answers? This cannot be undone.') : t('Delete this comment? This cannot be undone.'))) return;
        if (!await postOrToast(`/api/comments/${comment.id}/delete`)) return;
        if (isSpot(comment.spot)) hideSpot();
        for (const { id } of [comment, ...comment.answers]) for (const key of ['answer', 'edit']) halfSaid.delete(`${url}#${key}${id}`);
        row.remove();
        if (first) top.answers.splice(top.answers.indexOf(comment), 1);
        countBy(-1 - answersTo(comment));
        countSpots();
        title.tabIndex = -1;
        title.focus({ preventScroll: true });
      };
      foot.append(remove);
    }
    if (onPicture && comment.spot) {
      const see = make('button', 'quiet see-spot', isSpot(comment.spot) && !spotMoved ? t('Hide the spot') : t('See the spot'));
      see.spot = comment.spot;
      see.onclick = async () => {
        if (isSpot(comment.spot) && !spotMoved) return hideSpot();  // again: enough seen
        await firstPicture();
        lookAt(comment.spot, first && lightAbove(comment, top));
        $('stage').scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
      };
      foot.append(see);
    }
    if (me && comment.username !== me.username) foot.append(reportButton('comment', comment.id, t`the comment by ${comment.display_name}`));
    if (comment.alone) words.append(make('p', 'soft', t('Your answer to a comment you don’t see any more')));
    words.append(who, body, foot);
    const more = open ? 0 : Math.max(0, answersTo(comment) - 3);
    if (more) {
      const all = make('button', 'quiet more', t`Show ${more} earlier`);
      all.onclick = () => openTalk(comment.id, comment.answers[0].id, row);
      words.append(all);
    }
    if (comment.answers.length) {
      const answers = make('ul', 'comments answers');
      answers.append(...(open ? comment.answers : comment.answers.slice(-3)).map(said => rowOf(said, { comment, row })));
      words.append(answers);
    }
    row.append(face, words);
    return row;
  };
  // a whole conversation, with one of its comments in sight. row = where it is now, if it's on the page
  const openTalk = async (first, id, row = list.querySelector(`:scope > [data-id="${first}"]`)) => {
    const now = (await getJSON(`${url}?only=${first}`).catch(() => null))?.comments[0];
    if (!list.isConnected) return;
    if (!now) return toast(t('This comment is gone'));
    const fresh = rowOf(now, undefined, true);
    if (row) row.replaceWith(fresh);
    else list.prepend(fresh);
    const said = [fresh, ...fresh.querySelectorAll('li')].find(one => one.dataset.id === String(id)) || fresh;
    said.querySelector('.who button').focus({ preventScroll: true });
    said.scrollIntoView({ block: 'center' });
    setTimeout(() => said.contains(document.activeElement) && said.scrollIntoView({ block: 'center' }), 800);  // what came above it meanwhile
  };
  // two looks at one picture: the spot of the comment above, for its answer
  const lightAbove = (one, above) => above?.spot && !isSame(above.spot, one.spot) ? { at: above.spot, label: t`The spot of ${above.display_name}`, press: () => seeOne(above) } : null;
  const seeOne = (one, above) => {
    lookAt(one.spot, lightAbove(one, above));
    openTalk(one.first || one.id, one.id);
  };
  // from three on: all of them at once, a light each, left to right
  const all = make('button', 'quiet see-spots');
  const saySpots = () => {
    all.textContent = all.label = t`See the ${spots} spots`;
    all.hidden = spots < 3;
  };
  const getSpots = () => getJSON(url.replace(/comments$/, 'spots')).catch(() => null);
  const countSpots = async () => {  // after yours came or went
    if (!onPicture) return;
    spots = (await getSpots())?.length ?? spots;
    if (!all.isConnected) return;
    if ($('stage').classList.contains('dark')) showLights([]);
    saySpots();
  };
  saySpots();
  all.onclick = async () => {
    if ($('stage').classList.contains('dark')) return showLights([]);
    const found = await getSpots();
    if (!found) return toast(SERVER_DOWN);
    if (!all.isConnected || !found.length) return;
    await firstPicture();
    hideSpot();
    resetZoom();
    showLights(found.sort((a, b) => b.spot[0] - a.spot[0]).map(one => ({ at: one.spot, label: `${one.display_name}: ${short(one.text)}`, press: () => seeOne(one, found.find(({ id }) => id === one.first && id !== one.id)) })), true);
    $('stage').scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    $('spot').nextElementSibling.focus({ preventScroll: true });
  };
  const addEarlier = left => {
    if (left <= 0) return;
    const more = make('button', 'quiet more', t`Show ${Math.min(left, 20)} earlier`);
    more.onclick = async () => {
      if (more.ariaBusy === 'true') return;
      more.ariaBusy = 'true';
      const found = await getJSON(`${url}?before=${comments[0].id}`).catch(() => null);
      more.ariaBusy = 'false';
      if (!more.isConnected) return;
      if (!found) return toast(SERVER_DOWN);
      comments = [...found.comments, ...comments];
      const rows = found.comments.map(said => rowOf(said));
      more.remove();
      for (const { id } of found.comments) list.querySelector(`:scope > [data-id="${id}"]`)?.remove();  // one that news showed you already
      list.prepend(...rows);
      addEarlier(found.count - rows.length);
      rows[0]?.querySelector('button').focus({ preventScroll: true });
    };
    list.before(more);
  };
  const began = halfSaid.get(url);
  const answer = field(t('Your comment'), 'textarea', began && (!began.by || began.by === me?.username) ? began.text : '');
  answer.input.maxLength = 1000;
  answer.input.required = true;
  answer.input.rows = 2;
  const keep = () => answer.input.value.trim() || points?.spot() ? halfSaid.set(url, { by: me?.username, text: answer.input.value, spot: points?.spot() }) : halfSaid.delete(url);
  const points = onPicture ? spotButtons(answer.input, (!began?.by || began.by === me?.username) && began?.spot, keep) : null;
  answer.input.oninput = keep;
  const rest = (now, body) => now.startsWith(body) ? now.slice(body.length).trimStart() : now;
  // it's posted. By this form, or by the one you left
  const arrived = async (id, body, at) => {
    if (at && String(points?.spot()) === String(at)) points.clear();
    answer.input.value = rest(answer.input.value, body);  // what you typed meanwhile is for the next one
    answer.input.dispatchEvent(new Event('input'));  // it's kept, or forgotten; and no names under an empty box
    const said = await getJSON(url).catch(() => null);
    const mine = said?.comments.find(comment => comment.id === id);
    if (!mine || list.querySelector(`[data-id="${id}"]`)) return;
    const row = rowOf(mine);
    list.append(row);
    countBy(1);
    row.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
  };
  const form = makeForm('', [answer], t('Post'), async () => {
    if (commentsSent.has(url)) await commentsSent.get(url).over;  // the same one, from the form you left?
    const body = answer.input.value;
    if (!body.trim()) return;
    if (!me) {  // what you typed waits here
      onceLoggedIn = () => {};
      onceLoggedIn.why = why;
      return logInAgain();
    }
    const at = points?.spot();
    const mine = Object.assign(onItsWay(commentsSent, url, form), { arrived });
    const { id } = await post(url, { body, ...at && { spot: at } }).finally(mine.end);
    toast(t('Posted'));  // a screen reader says it
    if (at) countSpots();
    if (mine.form.isConnected) return mine.arrived(id, body, at);
    const kept = halfSaid.get(url);  // you left. What you typed after it waits for the next one
    if (!kept) return;
    const next = { ...kept, text: rest(kept.text, body), spot: String(kept.spot) === String(at) ? null : kept.spot };
    if (next.text.trim() || next.spot) halfSaid.set(url, next);
    else halfSaid.delete(url);
  });
  if (commentsSent.has(url)) Object.assign(commentsSent.get(url), { form, arrived });  // you came back before it was sent
  form.classList.add('comment-form');
  answer.label.after(suggestNames(answer.input));
  if (points) {
    form.querySelector('.names').after(points.buttons);
    points.show();
  }
  countBy(0);
  list.append(...comments.map(said => rowOf(said)));
  box.replaceChildren(title, all, list, form);
  addEarlier(count - comments.length);
  if (newsOf?.url === url) setTimeout(openTalk, 0, newsOf.first, newsOf.comment);
  newsOf = null;
}

// "Add a song" under a work: its own page, like "Write a poem"
async function showAdding(kind, id) {
  const hash = `#add/${kind}/${id}`;
  await refreshMe().catch(() => {});
  const work = await fetchPage('/api/work/' + id, hash, () => showAdding(kind, id),
    [t('That work isn’t here'), t('So there is nothing to add to it.')]);
  if (!work) return;
  if (!me) return showLogin(() => showAdding(kind, id), SHELF[kind].login(short(work.title)));
  const leave = () => {
    $('account-body').replaceChildren();
    pageHash = '';  // the next one makes a new form
    if (history.state?.inside) history.back();  // to the work
    else $('account').close();
  };
  const form = thingForm(kind, { art: { id: work.id, title: work.title } }, t('Add'), () => {
    if (stillOn(form)) leave();
    toast(t('Added to your profile'));
  });
  canClose(form, leave);
  showPage(hash, SHELF[kind].title, make('h2', '', SHELF[kind].title), form);
  form.querySelector('.field input').focus();
}

// The heart under a poem, and how many people like it. On your own: just how many (null = nobody yet)
function likeOf(poem, mine) {
  return heartOf(poem, mine, `/api/poems/${poem.id}`, poem.title, t`To like the poem “${short(poem.title)}”`, () => {
    saveCount++;  // like a star: your profile under the viewer asks again
    repaintPoem(poem.art?.id || poem.art_id || shown()[current]?.id);  // its card on the wall counts too
  });
}

function heartOf(poem, mine, url, name, why, after = () => {}) {
  if (mine) return poem.likes ? make('span', 'like', plural(poem.likes, 'like')) : null;  // words: a heart would look like a button
  const heart = make('button', 'like');
  const count = make('span');
  const show = () => {
    count.textContent = poem.likes || '';
    heart.setAttribute('aria-label', t`Like ${name}: ${plural(poem.likes, 'like')}`);
    heart.ariaPressed = String(Boolean(poem.liked));
  };
  heart.append(iconOf('heart'), count);
  show();
  heart.title = t('Like');
  const logInFirst = () => {
    onceLoggedIn = () => post(url + '/like').catch(() => {});  // it's yours, or it's gone: the page says so
    onceLoggedIn.why = why;
    logInAgain();
  };
  heart.onclick = async () => {
    if (!me) return logInFirst();
    heart.disabled = true;
    try {
      const { likes } = await post(url + (poem.liked ? '/unlike' : '/like'));
      Object.assign(poem, { likes, liked: !poem.liked });
      show();
      after();
    } catch (problem) {
      if (problem.message === LOGGED_OUT) return logInFirst();  // your session ended while you were reading
      toast(problem.message);
    }
    heart.disabled = false;
    heart.focus();
  };
  return heart;
}

// On your profile, only for you: the poems you liked, to find them again
function likedPoems(liked) {
  const card = cardWith();
  const rowOf = poem => {
    const open = make('button', 'quiet open-row liked-poem');
    const text = make('span', 'row-text');
    const title = make('b', '', poem.title);
    title.dir = 'auto';
    text.append(title, make('span', 'soft', t`${kindName(poem)} by ${poem.display_name}`));
    open.append(text);
    open.onclick = () => showPoem(poem.id);
    return open;
  };
  const first = liked.length > 7 && !unfolded.has('liked:') ? 5 : liked.length;
  card.append(...liked.slice(0, first).map(rowOf));
  if (first < liked.length) {
    const more = make('button', 'quiet row more', t`Show ${liked.length - first} more`);
    more.onclick = () => {
      unfolded.add('liked:');  // no username has a colon
      const rest = liked.slice(first).map(rowOf);
      more.replaceWith(...rest);
      rest[0].focus({ preventScroll: true });
    };
    card.append(more);
  }
  return sectionOf(liked.some(isStory) ? t('Poems and stories you like') : t('Poems you like'), card);
}

function deletePoemButton(poem, then) {
  const remove = make('button', 'quiet danger', t('Delete'));
  remove.setAttribute('aria-label', t('Delete ') + poem.title);
  remove.onclick = async () => {
    if (!confirm(t`Delete “${poem.title}”? This cannot be undone.`)) return;
    if (!await postOrToast(`/api/poems/${poem.id}/delete`)) return;
    keepDraft(me?.username, 'poem' + poem.id, null);
    then();
    toast(t`Deleted “${short(poem.title)}”`);
    repaintPoem(poem.art?.id);
  };
  return remove;
}

// The poems on a profile, the newest first. A long one is folded until you open it.
const openPoems = new Map();   // id -> open or folded, the poems where you chose: still so when you come back
const unfolded = new Set();  // the profiles where you pressed "Show more": still so when you come Back from a poem
// Booklets: your poems one after the other, in the order you chose
function bookletSection({ mine, booklets, poems }) {
  const card = cardWith(...booklets.map(({ id, title, poems: count }) => {
    const row = make('button', 'quiet row', title);
    row.append(make('span', 'soft whose', plural(count, 'poem')));
    row.onclick = () => showBooklet(id);
    return row;
  }));
  if (mine) {
    const add = make('button', 'quiet add', t('+ New booklet'));
    add.onclick = () => {
      const form = bookletForm({ poems: [] }, poems, showBooklet, () => {
        form.replaceWith(add);
        add.focus({ preventScroll: true });
      });
      add.replaceWith(form);
      form.querySelector('input').focus();
    };
    card.append(add);
  }
  return sectionOf(t('Booklets'), card);
}

// booklet = { id, title, poems }, or without an id for a new one. poems: all yours. Press them in the order you want
function bookletForm(booklet, poems, then, close) {
  const title = field(t('Title'), 'text', booklet.title);
  Object.assign(title.input, { required: true, maxLength: 100, saved: booklet.title });
  const chosen = booklet.poems.map(({ id }) => id);
  const box = make('div', 'pick-poems');
  box.role = 'group';
  box.ariaLabel = t('Its poems, in the order you press them');
  const order = make('input');  // not to see: closing the form looks at it, like at what you typed
  order.type = 'hidden';
  order.value = order.saved = chosen.join();
  const rows = new Map(poems.map(({ id, title, public: open }) => {
    const row = make('div', 'pick-row');
    const button = make('button', 'choose');
    const number = make('span', 'number');
    const name = make('span', '', title + (open ? '' : t(' · Private')));
    name.dir = 'auto';
    button.append(number, name);
    const up = make('button', 'quiet up');
    up.append(iconOf('previous'));
    up.setAttribute('aria-label', t`${t('Move earlier')}: ${title}`);
    up.title = t('Move earlier');
    button.type = up.type = 'button';
    row.say = () => {
      const at = chosen.indexOf(id) + 1;
      button.ariaPressed = String(at > 0);
      number.textContent = at || '';
      up.hidden = at < 2;
    };
    button.onclick = () => {
      chosen.includes(id) ? chosen.splice(chosen.indexOf(id), 1) : chosen.push(id);
      say();
    };
    up.onclick = () => {
      const at = chosen.indexOf(id);
      chosen.splice(at - 1, 2, id, chosen[at - 1]);
      sort();
      (up.hidden ? button : up).focus();
    };
    row.append(button, up);
    return [id, row];
  }));
  const say = () => {
    order.value = chosen.join();
    rows.forEach(row => row.say());
  };
  const sort = () => {  // the chosen ones on top, in their order. Not at each press: the next one would move from under your finger
    box.append(...chosen.map(id => rows.get(id)), ...poems.filter(({ id }) => !chosen.includes(id)).map(({ id }) => rows.get(id)));
    say();
  };
  sort();
  const label = make('div');
  label.append(make('p', 'soft', t('Its poems, in the order you press them')), box, order);
  const all = [title, { label, input: order }];
  const form = makeForm('', all, t('Save'), async () => {
    const was = stateOf(all);
    const { id } = await post('/api/booklets' + (booklet.id ? '/' + booklet.id : ''), { title: title.input.value, poems: chosen });
    booklet = { ...booklet, id };
    form.finish = () => then(id);
    if (saved(form, all, was)) return;
    if (!stillOn(form)) return toast(t('Saved'));  // you left meanwhile: stay where you are
    form.remove();  // saved: nothing for offerUnsaved()
    then(id);
  });
  canClose(form, close);
  return form;
}

// #booklet/12: a cover, then a poem a page. Printed: all its pages
async function showBooklet(id) {
  const booklet = await fetchPage('/api/booklets/' + id, '#booklet/' + id, () => showBooklet(id), [t('This booklet isn’t here'), t('It was deleted, or it’s private.')]);
  if (!booklet) return;
  const back = make('button', 'quiet back', booklet.mine ? t('Your profile') : booklet.display_name);
  back.prepend(iconOf('previous'));
  back.onclick = () => showProfile(booklet.username);
  const book = make('article', 'booklet');
  const pages = [make('section', 'poem-page front')];
  const art = booklet.poems.find(poem => poem.art)?.art;
  if (art) {
    const image = make('img');
    image.alt = '';
    image.onerror = () => image.remove();
    getImages(art).then(images => { image.src = images.large || images.small; }).catch(() => {});
    pages[0].append(image);
  }
  pages[0].append(make('h2', '', booklet.title), make('p', 'soft', booklet.display_name));
  const mark = kept('bookmark-' + id);  // one each: two tabs don't write over each other
  if (mark && mark < booklet.poems.length) {
    const goOn = make('button', 'quiet bookmark', t`Go on at page ${mark}`);
    goOn.onclick = () => {
      turnTo(mark);
      after.focus({ preventScroll: true });
    };
    pages[0].append(goOn);
  }
  const reads = booklet.poems.map(poem => {
    const page = make('section', 'poem-page');
    const title = make('h3', '', poem.title);
    title.dir = 'auto';
    const verses = versesOf(poem);
    page.append(title, ...(poem.public ? [] : [make('p', 'soft only-you', t('Only you see this page.'))]), verses);
    const sound = poem.reading && soundPlayer(poem.reading);
    if (sound) page.append(sound);
    pages.push(page);
    return { poem, page, verses, sound };
  });
  const draw = i => {  // its work, once you're near: a booklet of 100 doesn't ask for 100 pictures
    const { poem, page } = reads[i] || {};
    if (poem?.art && !page.querySelector('.about-work')) page.prepend(aboutWork(poem.art));
  };
  const drawAll = () => {
    if (!book.isConnected) return removeEventListener('beforeprint', drawAll);
    reads.forEach((_, i) => draw(i));
    askPictures(book);
  };
  addEventListener('beforeprint', drawAll);

  const turn = make('nav', 'turn-page');
  const [before, after] = [['previous', t('Previous page'), -1], ['next', t('Next page'), 1]].map(([icon, name, step]) => {
    const button = make('button');
    button.append(iconOf(icon));
    button.ariaLabel = button.title = name;
    button.onclick = () => {
      stop();
      turnTo(at + step);
    };
    return button;
  });
  const where = make('span', 'soft');
  where.role = 'status';
  turn.append(before, where, after);
  let at = 0;
  const turnTo = page => {
    at = Math.min(Math.max(page, 0), pages.length - 1);
    pages.forEach((other, i) => other.classList.toggle('open', i === at));
    draw(at - 1);
    draw(at);
    if (at) keep('bookmark-' + id, at < reads.length ? at : 0);  // read to the end: no more mark
    if (pages[at].getBoundingClientRect().top < 0) pages[at].scrollIntoView();  // you read the last one to its end
    where.textContent = at ? t`${at} of ${reads.length}` : t('Cover');
    if (at === 0 && document.activeElement === before) after.focus({ preventScroll: true });
    if (at === pages.length - 1 && document.activeElement === after) before.focus({ preventScroll: true });
    before.disabled = at === 0;
    after.disabled = at === pages.length - 1;
  };

  // read it all: with the writer's own voice where there is one
  const hear = make('button', 'listen');
  hear.append(...$('listen').cloneNode(true).childNodes);
  let heard = -1;
  const say = now => {
    heard = now;
    hear.lastChild.textContent = heard < 0 ? t('Hear it') : t('Stop');
  };
  const stop = () => {
    if (heard < 0) return;
    const { sound } = reads[heard];
    say(-1);
    if (speaking?.button === hear) hush();
    const audio = sound?.querySelector('audio');
    if (audio) {
      audio.wanted = false;  // also while the server is asked where it is
      audio.pause();
    }
    say(-1);  // hush() writes its own word
  };
  const read = i => {
    while (i < reads.length && !reads[i].sound && !window.speechSynthesis) i++;
    if (i >= reads.length) return say(-1);
    const { poem, verses, sound } = reads[i];
    turnTo(i + 1);
    say(i);
    if (sound) return sound.querySelector('audio').paused && sound.querySelector('button').click();  // it may play already
    listenToPoem(poem, verses, hear, () => read(i + 1));
  };
  reads.forEach(({ sound }, i) => {
    const audio = sound?.querySelector('audio');
    audio?.addEventListener('ended', () => heard === i && !audio.error && read(i + 1));
    audio?.addEventListener('pause', () => heard === i && !audio.ended && !audio.wanted && say(-1));  // wanted: it stopped by itself, see soundPlayer()
    audio?.addEventListener('stopped', () => heard === i && say(-1));
    // it can't be heard: on to the next. The line is cut: the booklet waits on this page
    audio?.addEventListener('gone', ({ detail: status }) => heard === i && (status && status < 500 ? read(i + 1) : say(-1)));
  });
  hear.onclick = () => heard >= 0 && (speaking?.button === hear || reads[heard].sound) ? stop() : read(Math.max(0, at - 1));
  say(-1);

  const tools = make('div', 'poem-tools');
  if (reads.length && (window.speechSynthesis || reads.some(({ sound }) => sound))) tools.append(hear);
  if (booklet.poems.some(poem => poem.public)) tools.append(shareButton(location.origin + '/#booklet/' + id));
  if (window.print) tools.append(printButton(book, drawAll));
  if (booklet.mine) {
    const edit = make('button', 'quiet', t('Edit'));
    edit.onclick = async () => {
      const mine = await getJSON('/api/profile/' + encodeURIComponent(booklet.username)).catch(() => null);
      if (!mine) return toast(SERVER_DOWN);
      stop();
      const form = bookletForm(booklet, mine.poems, showBooklet, () => {
        form.replaceWith(book);
        edit.focus({ preventScroll: true });
      });
      form.classList.add('card');
      book.replaceWith(form);
      form.querySelector('input').focus();
    };
    const remove = make('button', 'quiet danger', t('Delete'));
    remove.onclick = async () => {
      if (!confirm(t`Delete the booklet “${booklet.title}”? Its poems stay.`)) return;
      if (!await postOrToast(`/api/booklets/${id}/delete`)) return;
      history.replaceState(history.state, '', '#user/' + booklet.username);  // Back mustn't find it
      showProfile(booklet.username);
    };
    tools.append(edit, remove);
  } else if (me) tools.append(reportButton('booklet', id, booklet.title));
  book.append(...pages, turn, tools);
  let from = null;  // a finger that goes sideways turns the page
  book.ontouchstart = ({ touches }) => { from = touches.length === 1 && !touches[0].target.closest('input') ? touches[0] : null; };
  book.ontouchend = ({ changedTouches: [to] }) => {
    const x = from ? to.clientX - from.clientX : 0;
    if (Math.abs(x) > 60 && Math.abs(to.clientY - from.clientY) < 40) (x < 0 ? after : before).click();
  };
  turnTo(0);
  showPage('#booklet/' + id, booklet.title, back, book);
}
window.addEventListener('keydown', event => {
  if (!/^Arrow(Left|Right)$/.test(event.key) || event.ctrlKey || event.metaKey || event.altKey || event.target.closest?.('input, textarea, select') || $('viewer').open) return;
  if ($('account').open) $('account-body').querySelector(event.key === 'ArrowLeft' ? '.turn-page button:first-child' : '.turn-page button:last-child')?.click();
});

function poemSection(profile) {
  const { mine, poems, username } = profile;
  const list = cardWith();
  const section = sectionOf(mine ? t('Your poems and stories') : poems.some(isStory) ? t('Poems and stories') : t('Poems'), list);
  const cards = new Map();  // poem id -> its card
  const forms = new Map();  // poem id -> the form in its place, while you edit it
  const pin = async (poem, on) => {
    if (!await postOrToast(`/api/poems/${poem.id}/${on ? 'pin' : 'unpin'}`)) return;
    for (const other of poems) other.pinned = on && other.id === poem.id ? 1 : 0;
    arrange();
    cards.get(poem.id).querySelector('.pin').focus({ preventScroll: true });
    cards.get(poem.id).scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    toast(on ? t('First on your profile now') : t('Not pinned any more'));
  };
  const arrange = () => {  // the pinned one, then the newest first
    poems.sort((a, b) => b.pinned - a.pinned || b.id - a.id);
    const end = list.querySelector(':scope > .more');
    for (const { id } of poems) {
      const card = cards.get(id);
      if (!card) continue;  // still behind "Show more"
      card.sayPinned();
      list.insertBefore(forms.get(id) || card, end);
    }
  };
  // a poem you left half written: easy to forget, so it says so. One press, and you go on
  const draftRows = () => Object.entries(draftsOf(username)).map(([about, draft]) => {
    const edited = about.startsWith('poem') && poems.find(({ id }) => 'poem' + id === about);
    if (about.startsWith('poem') && !edited) return '';  // that poem is gone
    const name = draft.title.trim() || draft.body.trim().split('\n')[0] || t('Untitled');
    const row = make('button', 'quiet row draft', t`Finish “${short(name)}”`);
    row.append(make('span', 'soft', edited ? t('Changes not saved') : t('Draft, only on this device')));
    row.onclick = async () => {
      if (about.startsWith('word')) return showWordWriting(about.slice(4));
      if (about.startsWith('reply')) return showReplying(Number(about.slice(5)));
      if (about === 'profile') section.querySelector('.add:not(.new-story)')?.click();  // none: that form is open already
      else if (about === 'story') section.querySelector('.new-story')?.click();
      else if (!edited) {
        const left = await getJSON('/api/work/' + about).then(() => false, problem => problem.message === '404');
        if (!left) return showWriting(Number(about));
        // the work is not in the museum any more: your words stay, as a poem about nothing in particular
        keepDraft(me?.username, about, { ...draft, art: null });
        return row.replaceWith(newPoem({ art: { id: Number(about) } }, []));
      }
      else if (!forms.has(edited.id)) {
        if (!cards.has(edited.id)) list.querySelector(':scope > .more').click();
        await cards.get(edited.id).querySelector('.edit').onclick();
        if (!forms.has(edited.id)) return;  // the server is away
      }
      row.remove();
      (forms.get(edited?.id) || section.querySelector('.poem-form')).scrollIntoView({ block: 'nearest' });
    };
    return row;
  });
  // a profile comes with the start of its long stories only: 100 whole ones are 3 MB. -> is it whole now?
  const makeWhole = async poem => {
    if (!poem.cut) return true;
    const { body } = await getJSON('/api/poems/' + poem.id).catch(() => ({}));
    if (body === undefined) toast(SERVER_DOWN);
    else Object.assign(poem, { body, cut: 0 });
    return !poem.cut;
  };
  const isShort = poem => poem.body.length < 800 && poem.body.split('\n').length < 20;
  const poemCard = (poem, open = isShort(poem)) => {
    const card = make('details', 'poem');
    card.open = openPoems.get(poem.id) ?? open;
    const summary = make('summary');
    summary.onclick = () => openPoems.set(poem.id, !card.open);
    const about = make('span', 'soft');
    const pinned = () => Boolean(poems.find(({ id }) => id === poem.id)?.pinned);  // an edit makes a new object
    cards.set(poem.id, card);
    const title = make('span', 'title', poem.title);
    title.dir = 'auto';  // Arabic and Hebrew start on the right, like their lines
    summary.append(title, about);
    const firstLine = make('span', 'first-line', poem.body.trim().split('\n')[0]);  // folded: enough to know which one it is
    firstLine.dir = 'auto';
    summary.append(firstLine);
    let verses = versesOf(poem);
    card.append(summary, verses);
    const showWhole = () => {
      const all = versesOf(poem);
      verses.replaceWith(all);
      verses = all;
      card.ontoggle = null;
    };
    if (poem.cut) card.ontoggle = async () => {  // you open it: now the rest
      if (card.open && await makeWhole(poem)) showWhole();
    };
    if (poem.art) card.append(aboutWork(poem.art));
    const page = make('button', 'quiet', t('Open'));
    page.setAttribute('aria-label', t('Open ') + poem.title);
    page.onclick = () => showPoem(poem.id);
    const tools = make('div', 'poem-tools');
    tools.append(page);
    const heart = likeOf(poem, mine);
    if (heart) tools.append(heart);
    card.append(tools);
    const pinButton = make('button', 'quiet pin');
    card.sayPinned = () => {
      about.textContent = kindName(poem) + (poem.public ? '' : t(' · Private')) + (pinned() ? t(' · Pinned') : '');
      pinButton.textContent = pinned() ? t('Unpin') : t('Pin');
      pinButton.setAttribute('aria-label', (pinned() ? t('Unpin ') : t('Pin ')) + poem.title);
    };
    card.sayPinned();
    if (!mine) return card;
    pinButton.onclick = () => pin(poem, !pinned());
    const edit = make('button', 'quiet edit', t('Edit'));
    edit.setAttribute('aria-label', t('Edit ') + poem.title);
    edit.onclick = async () => {
      if (!await makeWhole(poem) || forms.has(poem.id)) return;  // the form must never save half of it
      if (card.ontoggle) showWhole();  // for when you come back with Cancel
      const form = poemForm(poem, t('Save changes'), saved => {
        forms.delete(poem.id);
        const fresh = poemCard(saved, true);
        form.replaceWith(fresh);
        fresh.querySelector('summary').focus();
        toast(t('Saved'));
      }, () => {
        forms.delete(poem.id);
        putBack(card)(form);
      });
      forms.set(poem.id, form);
      card.replaceWith(form);
      form.querySelector('textarea').focus();
    };
    tools.append(edit, pinButton, deletePoemButton(poem, () => {
      card.remove();
      poems.splice(poems.findIndex(({ id }) => id === poem.id), 1);
      countAgain(profile);
      section.querySelector('.add, input').focus();
    }));
    return card;
  };
  // back = what comes back when the form is done
  const newPoem = (about, back) => {
    const form = poemForm(about, about?.kind === 'story' ? t('Add') : t('Add poem'), saved => {
      poems.unshift(saved);
      const fresh = poemCard(saved, true);
      form.replaceWith(...back);
      arrange();
      countAgain(profile);
      fresh.querySelector('summary').focus();
      toast(t('Added to your profile'));
    }, back.length ? putBack(...back) : form => form.remove());
    return form;
  };
  if (mine) {
    const hint = emptyRow('poem', t('No poems yet. Write your first one: a haiku is only 3 lines.'));
    hint.classList.add('no-poems');  // it shows while there is no poem, draft or form: see style.css
    const story = addButton(t('+ New story'), button => newPoem({ kind: 'story' }, [button]));
    story.classList.add('new-story');
    const adds = make('div', 'adds');
    adds.append(addButton(t('+ New poem'), button => newPoem(null, [button])), story);
    list.append(hint, adds, ...draftRows());
  }
  const first = poems.length > 12 && !unfolded.has(username) ? 10 : poems.length;  // never a button for one or two
  // up to 4 poems are all open. More: the 2 newest, and the others as a list of titles, not metres of page
  list.append(...poems.slice(0, first).map((poem, i) => poemCard(poem, isShort(poem) && (poems.length <= 4 || i < 2))));
  const others = poems.slice(first);  // now: the list changes when you add one
  if (others.length) {
    const more = make('button', 'quiet row more', t`Show ${others.length} more`);
    more.onclick = () => {
      unfolded.add(username);
      const rest = others.map(poem => poemCard(poem, false));
      more.replaceWith(...rest);
      arrange();  // one unpinned meanwhile goes back between them
      rest[0].querySelector('summary').focus({ preventScroll: true });
    };
    list.append(more);
  }
  return section;
}

// Which voice reads it. shortcut: by its letters, else French or English, by their most common words; a third language needs a field in the form
const FRENCH_WORDS = new Set('le la les un une des du de et est dans je tu il elle que qui sur mon ma au l d j n s c m t qu'.split(' '));
const ENGLISH_WORDS = new Set('the a an of and is in i you he she it that who on my to with was'.split(' '));
const SCRIPTS = { ar: /\p{Script=Arabic}/u, he: /\p{Script=Hebrew}/u, ja: /[\p{Script=Hiragana}\p{Script=Katakana}]/u, zh: /\p{Script=Han}/u,
  ko: /\p{Script=Hangul}/u, ru: /\p{Script=Cyrillic}/u, el: /\p{Script=Greek}/u };  // ja before zh: Japanese has Han letters too
function voiceOf(body) {
  const letters = Object.keys(SCRIPTS).find(lang => SCRIPTS[lang].test(body));
  if (letters) return letters;
  const words = body.toLowerCase().split(/[^\p{L}]+/u);
  const count = known => words.filter(word => known.has(word)).length;
  return count(FRENCH_WORDS) + words.filter(word => /[àâçèéêîôùûœ]/.test(word)).length > count(ENGLISH_WORDS) ? 'fr-FR' : 'en-US';
}

function listenToPoem(poem, verses, whole, next, pitch) {  // whole = the button of a booklet: it starts at once, reads only this one, then next()
  const button = make('button', 'listen');
  button.append(...$('listen').cloneNode(true).childNodes);
  button.lastChild.textContent = t('Listen');
  // a poem line by line, a story sentence by sentence: Chrome goes quiet in a long paragraph
  const partsOf = line => (isStory(poem) ? [...line.textContent.matchAll(/[^.!?…]*[.!?…]+[\s"'»”’)]*|[^.!?…]+$/g)] : [{ 0: line.textContent, index: 0 }])
    .filter(part => part[0].trim()).map(part => ({ text: line.firstChild, index: part.index, words: part[0].trimEnd() }));
  if (whole) return readAloud(whole, [...verses.querySelectorAll('.verse')].flatMap(partsOf), voiceOf(poem.body), !poem.public, next, pitch);
  button.onclick = () => readAloud(button, [...(verses.closest('.poem-page') || verses).querySelectorAll('.verse')].flatMap(partsOf), voiceOf(poem.body), !poem.public);
  return button;
}

// The poem as a picture to keep or send: 1080 wide, as tall as it needs. Without the photo of its work: the Met's
// server doesn't let a page copy those into a new picture.
async function posterOf(poem, verses) {
  const [WIDTH, SIDE] = [1080, 120];
  const letters = size => `600 ${size}px "Cormorant Garamond", Georgia, serif`;
  const small = '400 28px Inter, sans-serif';
  await Promise.allSettled([letters(46), small].map(font => document.fonts.load(font)));
  const canvas = make('canvas');
  const context = canvas.getContext('2d');
  const wrap = (words, font, width) => {
    context.font = font;
    const rows = [''];
    for (const word of words.match(/\s+|\S+/g) || []) {
      if (rows.at(-1).trim() && context.measureText(rows.at(-1) + word).width > width) rows.push('');
      if (rows.length > 1 && !rows.at(-1)) rows.push(rows.pop() + word.trimStart());
      else if (context.measureText(word).width <= width) rows.push(rows.pop() + word);
      else for (const letter of word) {  // one word wider than the picture
        if (context.measureText(rows.at(-1) + letter).width > width) rows.push('');
        rows.push(rows.pop() + letter);
      }
    }
    return rows;
  };

  const room = WIDTH - 2 * SIDE;
  const title = wrap(poem.title, letters(84), room);
  const centred = getComputedStyle(verses).textAlign === 'center';
  const direction = getComputedStyle(verses).direction;
  const all = [...verses.closest('.poem-page')?.querySelectorAll('.verses') || [verses]];  // with the lines of those who went on from it
  const lines = all.flatMap((part, n) => [...n ? [make('span', 'gap')] : [], ...part.children]).map(line => ({
    words: line.className === 'gap' ? '' : line.textContent.trimEnd(),
    indent: !centred && parseFloat(getComputedStyle(line).marginInlineStart) ? 1.4 : 0,  // the types' own shapes: style.css
  }));
  // the letters are as big as the longest line allows, and a short poem fills its picture. Lines too long for small letters break
  context.font = letters(100);
  const wide = Math.max(...lines.map(({ words, indent }) => context.measureText(words).width / 100 + indent));
  const high = lines.reduce((sum, { words }) => sum + (words ? 1.48 : .74), 0);
  const fits = Math.floor(Math.min(64, room / wide, Math.max(46, (790 - title.length * 92) / high)));
  const SIZE = fits < 34 ? 46 : fits;
  const LINE = Math.round(SIZE * 1.48);
  const step = centred ? 0 : SIZE * 1.4;
  const rows = lines.flatMap(({ words: line, indent }) => {
    if (!line) return [{ words: '', height: LINE / 2 }];
    const start = SIZE * indent;
    context.font = letters(SIZE);
    const whole = context.measureText(line).width <= room - start;
    return (whole ? [line] : wrap(line, letters(SIZE), room - start - step))
      .map((words, i) => ({ words, x: start + (i ? step : 0), height: LINE, first: !i }));
  });
  context.font = letters(SIZE);
  const widest = Math.max(...rows.map(({ words, x = 0 }) => x + context.measureText(words).width));
  const others = [...new Set((poem.turns || []).map(turn => turn.display_name))].filter(name => name && name !== poem.display_name);
  const about = [...others.length ? wrap(t`With ${others.join(', ')}`, small, room) : [], ...poem.art ? wrap(t`About “${poem.art.title}”`, small, room) : []];
  const poemHeight = rows.reduce((sum, { height }) => sum + height, 0);
  const content = title.length * 92 + 180 + poemHeight + (about.length ? 50 + about.length * 40 : 0);
  canvas.width = WIDTH;
  canvas.height = Math.max(1350, content + 380);
  if (canvas.height > 15000) throw new Error(t('This poem is too long for one picture'));  // the most an iPhone can draw

  const { blue, soft, text } = { blue: '#0e4c6e', soft: '#636366', text: '#1d1d1f' };
  context.fillStyle = '#fff';
  context.fillRect(0, 0, WIDTH, canvas.height);
  const write = (words, x, y, font, color, align = 'center') => {
    Object.assign(context, { font, fillStyle: color, textAlign: align, direction: align === 'start' ? direction : 'ltr' });
    context.fillText(words, x, y);
  };
  let y = (canvas.height - 100 - content) / 2 + 80;  // in the middle, above the museum's name
  for (const row of title) {
    write(row, WIDTH / 2, y, letters(84), blue);
    y += 92;
  }
  write(t`${kindName(poem)} by ${poem.display_name}`, WIDTH / 2, y - 20, small, soft, 'center');
  context.fillStyle = blue;
  context.fillRect(WIDTH / 2 - 35, y + 30, 70, 2);
  y += 130;
  for (const { words, x, height, first } of rows) {
    const edge = (WIDTH - widest) / 2 + x;
    const start = direction === 'rtl' ? WIDTH - edge : edge;
    if (centred) write(words, WIDTH / 2, y, letters(SIZE), text);
    else write(words, start, y, letters(SIZE), text, 'start');
    if (poem.kind === 'acrostic' && first && direction === 'ltr' && /^\p{L}/u.test(words)) write([...words][0], start, y, letters(SIZE), blue, 'start');  // not one of Arabic's joined letters, nor half an emoji
    y += height;
  }
  for (const row of about) {
    write(row, WIDTH / 2, y + 30, small, soft);
    y += 40;
  }
  write('Bleu Museum', WIDTH / 2, canvas.height - 80, letters(36), blue);
  return new Promise(done => canvas.toBlob(done, 'image/png'));
}

function savePicture(poem, verses) {
  const button = make('button', '', t('Picture'));
  button.title = t('Save it as a picture');
  button.setAttribute('aria-label', t('Picture: save the poem as one'));
  button.onclick = async () => {
    button.disabled = true;
    try {
      const file = new File([await posterOf(poem, verses)], (poem.title.replace(/[^\p{L}\p{N}]+/gu, ' ').trim() || t('Poem')) + '.png', { type: 'image/png' });
      // a phone: its own share sheet, with "Save Image" and your friends
      if (matchMedia('(hover: none)').matches && navigator.canShare?.({ files: [file] })) return await navigator.share({ files: [file] });
      const link = Object.assign(make('a'), { href: URL.createObjectURL(file), download: file.name });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    } catch (problem) {
      if (problem.name !== 'AbortError') toast(problem.message);  // Abort: you closed the share sheet
    } finally {
      button.disabled = false;
    }
  };
  return button;
}

// ← and → go through the poems, like through the works in the viewer
$('account').addEventListener('keydown', event => {
  if (event.repeat || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || event.target.matches('input, select, textarea, audio')) return;
  const side = { ArrowLeft: '.previous', ArrowRight: '.next' }[event.key];
  if (side && !$('account-body').querySelector('.poem-form')) $('account-body').querySelector('.other-poems ' + side)?.click();  // not away from your changes
});

// The writer's poems before and after this one, in the order of their profile
function otherPoems({ newer, older }) {
  const nav = make('nav', 'other-poems');
  nav.setAttribute('aria-label', t('More poems'));
  for (const [other, label, icon, key] of [[newer, t('Previous'), 'previous', '←'], [older, t('Next'), 'next', '→']]) {
    if (!other) continue;
    const button = make('button', icon);
    button.title = `${label} (${key})`;
    const words = make('span');
    words.append(make('span', 'soft', label), make('b', '', other.title));
    button.append(words);
    button[icon === 'next' ? 'append' : 'prepend'](iconOf(icon));
    button.onclick = () => showPoem(other.id);
    nav.append(button);
  }
  return nav;
}

// A poem on its own page, to read and to share
// something on the page that isn't a button, ready to take the keyboard
function focusable(selector) {
  const element = [...$('account-body').querySelectorAll(selector)].at(-1);
  element?.setAttribute('tabindex', '-1');
  return element;
}

// "Your turn": how others went on from a haiku, and the box for the next lines
function turnsOf(poem) {
  if (!poem.turns.length && !poem.next_lines) return null;
  const box = make('div', 'turns');
  for (const turn of poem.turns) {
    if (!turn.body) {  // deleted, and others had gone on from them
      box.append(make('p', 'soft', t('Lines removed')));
      continue;
    }
    const writer = make('button', 'quiet', turn.display_name);
    writer.onclick = () => showProfile(turn.username);
    const by = make('p', 'soft');
    by.append(writer);
    if (turn.deletable) {
      const remove = make('button', 'quiet', t('Delete'));
      remove.setAttribute('aria-label', t`Delete the lines by ${turn.display_name}`);
      remove.onclick = async () => {
        if (!confirm(t('Delete these lines? This cannot be undone.'))) return;
        if (!await postOrToast(`/api/turns/${turn.id}/delete`)) return;
        await showPoem(poem.id);
        ($('account-body').querySelector('.turns .go-on') || focusable('.poem-page h2')).focus({ preventScroll: true });
      };
      by.append(remove);
    }
    if (me && turn.username !== me.username) by.append(reportButton('turn', turn.id, t`the lines by ${turn.display_name}`));
    const reading = poem.readings.find(({ turn_id }) => turn_id === turn.id);
    box.append(versesOf({ kind: 'haiku', body: turn.body }), by, ...(reading ? [readingRow(poem, reading)] : turn.username === me?.username ? [lendVoice(poem, turn.id)] : []));
  }
  if (poem.next_lines) {
    const go = make('button', 'go-on', t('Your turn: go on from here'));
    const url = `/api/poems/${poem.id}/turns`;
    const last = poem.turns.at(-1)?.id || 0;
    const began = halfSaid.get(url);  // lines you typed before you left, or before someone was faster
    const draft = began && began.by === me?.username ? began.text : '';
    go.onclick = () => {
      if (!me) {
        onceLoggedIn = () => {};
        onceLoggedIn.why = t`To go on from the poem “${short(poem.title)}”`;
        return logInAgain();
      }
      const lines = field(poem.next_lines === 2 ? t('The next 2 lines') : t('The next 3 lines'), 'textarea', draft);
      lines.input.oninput = () => lines.input.value.trim() ? halfSaid.set(url, { by: me?.username, text: lines.input.value }) : halfSaid.delete(url);
      Object.assign(lines.input, { rows: poem.next_lines, maxLength: 300, required: true });
      addRule(lines, t('Up to 5 people write one poem, each from the lines before.'));
      const form = makeForm('', [lines], t('Add my lines'), async () => {
        try {
          await post(url, { body: lines.input.value, after: last });
        } catch (problem) {
          const now = await getJSON('/api/poems/' + poem.id).catch(() => null);
          if (!now || (now.turns.at(-1)?.id || 0) === last) throw problem;
          await showPoem(poem.id);  // someone was faster: their lines, and yours still in the box
          $('account-body').querySelector('.turns textarea')?.focus();
          return toast(problem.message);
        }
        halfSaid.delete(url);
        await showPoem(poem.id);
        focusable('.turns .verses')?.focus({ preventScroll: true });
        toast(t('Your lines are in the poem'));
      });
      canClose(form, () => {
        halfSaid.delete(url);
        lines.input.value = '';
        putBack(go)(form);
      });
      go.replaceWith(form);
      lines.input.focus({ preventScroll: Boolean(draft) });
    };
    box.append(go);
    if (draft) go.click();
  }
  return box;
}

// The museum wakes up: a square for each highlight, in color once someone here said something about it
$('see-awake').onclick = () => showAwake();

// ---------- POSTCARDS ----------

// A work, and a few words for one person. #send/436535, or #send/436535/lina to write back
async function showSending(id, to = '') {
  const hash = `#send/${id}` + (to && '/' + to);
  await refreshMe().catch(() => {});
  const work = await fetchPage('/api/work/' + id, hash, () => showSending(id, to), [t('That work isn’t here'), t('So there is nothing to send.')]);
  if (!work) return;
  if (!me) return showLogin(() => showSending(id, to), t`To send “${short(work.title)}”`);
  const leave = () => {
    $('account-body').replaceChildren();
    pageHash = '';
    if (history.state?.inside) history.back();
    else $('account').close();
  };
  const who = field(t('To'), 'text', to);
  const key = hash;  // what you wrote waits, for this person, like a comment: your session may end
  const began = halfSaid.get(key)?.by === me.username && halfSaid.get(key);
  if (began) who.input.value = began.to;
  who.input.saved = to;
  let spot = began?.spot || null;
  asTyped(who.input);
  Object.assign(who.input, { required: true, maxLength: 60, placeholder: t('A name') });
  const words = field(t('A few words'), 'textarea', began?.text);
  words.input.saved = '';
  words.input.oninput = () => words.input.value.trim() || spot ? halfSaid.set(key, { by: me?.username || owner, text: words.input.value, to: who.input.value, spot, hunt: hunt.input.checked, day: arrives.input.value }) : halfSaid.delete(key);
  who.input.addEventListener('change', words.input.oninput);
  const owner = me.username;
  Object.assign(words.input, { required: true, maxLength: 200, rows: 3, dir: 'auto' });
  addRule(words, t('200 letters at most. Only the two of you can read it.'));
  const hunt = publicField(Boolean(began?.hunt), t('They find the detail before they can read it'));
  hunt.label.hidden = !spot;
  const arrives = field(t('It arrives on, in the morning your time (optional: now)'), 'date');
  const dayFromNow = days => new Date(Date.UTC(new Date().getFullYear(), new Date().getMonth(), new Date().getDate() + days)).toISOString().slice(0, 10);  // your day, not London's
  Object.assign(arrives.input, { min: dayFromNow(1), max: dayFromNow(366), value: began?.day || '' });
  for (const { input } of [hunt, arrives]) input.addEventListener('change', () => words.input.oninput());
  const form = makeForm('', [who, words, hunt, arrives], t('Send'), async () => {
    await post('/api/postcards', { to: who.input.value, art_id: work.id, text: words.input.value, spot, hunt: Boolean(spot) && hunt.input.checked, day: arrives.input.value, zone: ZONE });
    halfSaid.delete(key);
    leave();
    toast(arrives.input.value ? t('Your postcard will arrive that morning') : t('Your postcard is on its way'));
  });
  who.label.after(suggestNames(who.input, true));
  canClose(form, () => {
    halfSaid.delete(key);
    leave();
  });
  showPage(hash, t('A postcard'), make('h2', '', t('A postcard')), postcardOf(work, spot, at => {
    spot = at;
    hunt.label.hidden = !spot;
    words.input.oninput();
  }), form);
  (to ? words : who).input.focus();
}

// The picture side
// spot = the detail it shows, very close. onPick = it's yours to choose: called with the new one, or with null for the whole work
function postcardOf(work, spot, onPick) {
  const side = make('figure', 'postcard');
  const front = make('div', 'front');  // its place from the start: nothing moves when the picture comes
  const image = make('img');
  image.alt = '';
  const hint = make('span', 'soft', t('Press the picture to send only a detail of it'));
  const bare = () => {
    front.replaceChildren(make('span', 'soft', t('No picture')));
    hint.hidden = whole.hidden = true;
  };
  image.onerror = bare;
  getImages(work).then(({ small, large }) => large || small ? image.src = large || small : bare()).catch(bare);
  const frame = make(onPick ? 'button' : 'span', 'window');
  frame.append(image);
  front.append(frame);
  const whole = make('button', 'quiet');
  let close = Boolean(spot);
  const show = () => {
    image.style.transform = close ? `translate(${spot.map(n => Math.min(Math.max(50 - 3 * n / 10, -200), 0) + '%')}) scale(3)` : '';  // the spot in the middle, or as near as its edge allows
    whole.hidden = !spot;
    whole.textContent = close ? t('See the whole work') : t('See the detail');
  };
  const pick = (x, y) => {
    spot = [x, y].map(n => Math.round(Math.min(Math.max(n, 0), 1000)));
    close = true;
    show();
    onPick(spot);
  };
  whole.type = frame.type = 'button';
  whole.onclick = () => {
    close = !close;
    if (onPick) {
      spot = null;
      onPick(null);
      frame.focus();
    }
    show();
  };
  if (onPick) {
    frame.setAttribute('aria-label', t('Choose a detail: press the picture, then move with the arrow keys'));
    frame.onclick = event => {
      if (!event.detail) return pick(...spot || [500, 500]);  // with the keyboard
      const box = image.getBoundingClientRect();  // as it is on the screen: three times bigger, once close
      pick((event.clientX - box.left) / box.width * 1000, (event.clientY - box.top) / box.height * 1000);
    };
    frame.onkeydown = event => {
      const [x, y] = ARROWS[event.key] || [];
      if (x === undefined || !spot) return;
      event.preventDefault();
      pick(spot[0] - x * 50, spot[1] - y * 50);
    };
  }
  show();
  const open = make('button', 'quiet', work.title);
  open.dir = 'auto';
  open.onclick = () => openLinkedWork(work.id);
  const caption = make('figcaption', '');
  caption.append(whole, open, make('span', 'soft', makerOf(work)));
  if (onPick) caption.prepend(hint);
  side.append(front, caption);
  return side;
}

async function showPostcard(id) {
  if (!me) await refreshMe().catch(() => {});
  if (!me) return showLogin(() => showPostcard(id));
  const card = await fetchPage('/api/postcards/' + id, '#postcard/' + id, () => showPostcard(id), [t('This postcard isn’t here'), t('It was thrown away, or it isn’t for you.')]);
  if (!card) return;
  const back = make('button', 'quiet back', t('Your profile'));
  back.prepend(iconOf('previous'));
  back.onclick = () => showProfile(me.username);
  const words = make('p', 'written', card.body);
  words.dir = 'auto';
  const from = make('p', 'soft', shortDate(card.created) + ' · ');
  const writer = make('button', 'quiet', card.display_name);
  writer.onclick = () => showProfile(card.username);
  from.append(writer);
  const tools = make('div', 'poem-tools');
  const answer = make('button', '', t('Write back'));
  answer.onclick = () => showSending(card.art_id, card.username);
  const out = make('button', 'quiet danger', t('Throw away'));
  out.onclick = async () => {
    if (!confirm(t('Throw this postcard away? This cannot be undone.'))) return;
    if (await postOrToast(`/api/postcards/${id}/delete`)) showProfile(me.username);
  };
  tools.append(answer, out, reportButton('postcard', id, t`the postcard by ${card.display_name}`));
  const page = make('article', 'postcard-page');
  if (card.to_find) {
    answer.remove();  // read it first
    const find = make('button', 'to-find');
    const read = async () => {
      if (await postOrToast(`/api/postcards/${id}/found`)) showPostcard(id);
    };
    find.append(pieceOf({ id: card.art_id }, card.spot, () => find.remove()), make('b', '', t('Find this')), make('span', 'soft', t('Where is it in the picture? Then you can read the words.')));
    find.onclick = async () => {
      await openLinkedWork(card.art_id);
      if (shown()[current]?.id === card.art_id) startHunt({ ...card, found: () => post(`/api/postcards/${id}/found`).then(() => {
        pageHash = '';  // the page under it, with its words
        if (!$('viewer').open && location.hash === '#postcard/' + id) showPostcard(id);
      }, () => {}) }, find.querySelector('.piece').cloneNode(true));
    };
    const skip = make('button', 'quiet', t('Just read it'));
    skip.onclick = read;
    page.append(...(card.art ? [find] : []), from, skip, tools);
  } else page.append(...(card.art ? [postcardOf(card.art, card.spot)] : []), words, from, tools);
  showPage('#postcard/' + id, t`A postcard from ${card.display_name}`, back, page);
}

// On your profile, only for you
function postcardSection(cards, sentSome) {
  const row = make('div', 'recent-row');
  const miniOf = ({ id, art_id, display_name, body, to_find }) => {
    if (to_find) body = t('Find this');
    const open = make('button', 'recent-work from');
    open.title = body;
    open.setAttribute('aria-label', t`A postcard from ${display_name}` + ': ' + body);
    const image = make('img');
    image.alt = '';
    getImages({ id: art_id }).then(({ small, large }) => { image.src = small || large; }).catch(() => {});
    open.append(image, make('span', '', display_name));
    open.onclick = () => showPostcard(id);
    return open;
  };
  const add = (found, last) => {
    row.append(...found.map(miniOf));
    if (found.length < 50) return;
    const more = make('button', 'quiet', t('Show more'));
    more.onclick = async () => {
      const older = await getJSON('/api/postcards?before=' + last).catch(() => null);
      if (!older) return toast(SERVER_DOWN);
      more.remove();
      if (!older.length) return;
      const first = row.children.length;
      add(older, older.at(-1).id);
      row.children[first].focus();
    };
    row.append(more);
  };
  const card = make('div', 'taste');
  if (cards.length) {
    add(cards, cards.at(-1).id);
    card.append(row);
  }
  if (sentSome) {
    const sent = make('button', 'quiet', t('The ones you sent'));
    sent.onclick = () => showSent();
    card.append(sent);
  }
  return sectionOf(t('Postcards'), card);
}

// On someone's profile: what you both love
function commonSection({ common: { artists, works } }) {
  const section = sectionOf(t('You both love'), ...(works.length ? [recentCard(works)] : []));
  if (artists.length) {
    const names = make('div', 'both-artists');
    names.append(...artists.map(name => searchLink(name)));
    section.append(names);
  }
  return section;
}

// The postcards you sent. Not what became of them: only the ones still on their way say so
async function showSent() {
  if (!me) await refreshMe().catch(() => {});
  if (!me) return showLogin(() => showSent());
  const cards = await fetchPage('/api/postcards/sent', '#sent', () => showSent());
  if (!cards) return;
  const back = make('button', 'quiet back', t('Your profile'));
  back.prepend(iconOf('previous'));
  back.onclick = () => showProfile(me.username);
  const list = make('div', 'sent-cards');
  const cardOf = card => {
    const box = make('article');
    const open = make('button', 'quiet');
    open.title = card.art?.title || '';
    open.setAttribute('aria-label', open.title);
    const image = make('img');
    image.alt = '';
    getImages({ id: card.art_id }).then(({ small, large }) => small || large ? image.src = small || large : open.remove()).catch(() => open.remove());
    open.append(image);
    open.onclick = () => openLinkedWork(card.art_id);
    const side = make('div');
    const line = make('p', 'soft', t('To') + ' ');
    const when = make('p', 'soft');
    const day = longDate(fromSqlite(card.created));
    line.append(nameLink(card.username, card.display_name));
    when.textContent = card.on_its_way ? t`arrives on ${day}` : day;
    const words = make('p', 'said', card.body);
    words.dir = 'auto';
    side.append(line, when, words);
    if (card.on_its_way) {
      const stop = make('button', 'quiet danger', t('Take it back'));
      stop.onclick = async () => {
        if (!confirm(t('Take this postcard back? It will not arrive.'))) return;
        await postOrToast(`/api/postcards/${card.id}/back`);
        await showSent();  // also after a no: another tab did it, or it has arrived
        focusable('#account-body h2')?.focus({ preventScroll: true });
      };
      side.append(stop);
    }
    box.append(...(card.art ? [open] : []), side);
    return box;
  };
  const add = found => {
    list.append(...found.map(cardOf));
    if (found.length < 50) return;
    const more = make('button', 'quiet', t('Show more'));
    more.onclick = async () => {
      const older = await getJSON('/api/postcards/sent?before=' + found.at(-1).id).catch(() => null);
      if (!older) return toast(SERVER_DOWN);
      const first = list.children.length - 1;
      more.remove();
      add(older);
      list.children[first]?.querySelector('button')?.focus();
    };
    list.append(more);
  };
  if (cards.length) add(cards);
  else list.append(make('p', 'soft', t('None yet. Open a work, then Add…, Send as a postcard.')));
  showPage('#sent', t('Postcards you sent'), back, make('h2', '', t('Postcards you sent')), list);
}

const PIECE = 88;  // pixels, as in style.css

// A round piece of a picture, three times bigger than what fills it, the spot in its middle
function pieceOf(work, spot, noPicture) {
  const piece = make('span', 'piece');
  const image = make('img');
  image.alt = '';
  image.onerror = noPicture;
  image.onload = () => {
    const { naturalWidth: width, naturalHeight: height } = image;
    const scale = 3 * PIECE / Math.min(width, height);
    image.style.width = width * scale + 'px';
    image.style.height = height * scale + 'px';
    image.style.transform = `translate(${[width, height].map((side, n) => Math.min(Math.max(PIECE / 2 - spot[n] / 1000 * side * scale, PIECE - side * scale), 0) + 'px')})`;
  };
  getImages(work).then(({ small, large }) => small || large ? image.src = small || large : noPicture()).catch(noPicture);
  piece.append(image);
  return piece;
}

// A piece of a picture, very close, and what someone said about it. Press it: where is it in the whole picture?
function showDetail(detail) {
  const open = $('see-detail');
  open.hidden = !detail;
  if (!detail) return open.replaceChildren();
  const piece = pieceOf(detail.work, detail.spot, () => { open.hidden = true; });  // no picture: nothing to look at
  const words = make('span');
  words.append(make('span', 'soft', t('The detail of the day')), make('b', '', t`“${short(detail.text, 80)}”`), make('span', 'soft', detail.display_name));
  words.dir = 'auto';
  open.replaceChildren(piece, words);
  open.onclick = async () => {
    await openLinkedWork(detail.art_id);
    if (shown()[current]?.id === detail.art_id) startHunt(detail, piece.cloneNode(true));
  };
}

// The hunt: put the ring where you think the piece is, press it, and see
function startHunt(detail, piece) {
  const bar = $('hunt');
  const say = make('span', '', t('Where is it? Press it, then the ring'));
  say.setAttribute('role', 'status');
  const giveUp = make('button', '', t('Show me'));
  const reveal = words => {
    if (!artSize()[0]) {  // a slow picture: nothing to show yet
      giveUp.disabled = true;
      return $('big-image').addEventListener('load', () => bar.contains(say) && setTimeout(() => reveal(words)), { once: true });
    }
    hunting = null;
    if (bar.contains(document.activeElement) || document.activeElement === $('spot')) $('work-title').focus({ preventScroll: true });  // what you were on goes away
    say.textContent = words;
    giveUp.remove();
    lookAt(detail.spot);
    detail.found?.();
    const now = () => [zoom, moveX, moveY].join();
    const close = now();
    setTimeout(() => {
      if (!bar.contains(say)) return;  // you moved on
      endHunt();
      if (detail.found) return closeViewer();  // back to the postcard, to read it
      if (isSpot(detail.spot) && !spotMoved && now() === close) hideSpot(1600);  // not if you look around by yourself
    }, 3500);
    if (detail.found) return;
    newsOf = { url: `/api/work/${detail.art_id}/comments`, comment: detail.comment, first: detail.first };
    showWorkComments(shown()[current]);
  };
  giveUp.onclick = () => reveal(t('Here it is'));
  bar.replaceChildren(piece, say, giveUp);
  bar.classList.remove('low');
  bar.hidden = false;
  showSpot([500, 500], hunting = at => {
    if (at) {  // the bar makes room for the ring
      const top = (at[1] / 1000 - .5) * artSize()[1] * zoom + moveY;  // from the middle of the stage. Not where the ring is: it's still on its way
      return bar.classList.toggle('low', top < -.1 * $('stage').clientHeight);
    }
    const [width, height] = artSize();
    const away = Math.hypot((spot[0] - detail.spot[0]) * width, (spot[1] - detail.spot[1]) * height) / 1000 / Math.hypot(width, height);
    reveal(away < .06 ? t('You found it!') : away < .18 ? t('Very close! It’s here') : t('It was here'));
  });
  const start = () => bar.contains(say) && $('spot').focus({ preventScroll: true });
  if (artSize()[0]) start();
  else $('big-image').addEventListener('load', () => setTimeout(start), { once: true });  // no ring before the picture
}

let hunting = null;            // what the ring calls during the hunt

function endHunt() {
  hunting = null;
  $('hunt').hidden = true;
  $('hunt').replaceChildren();
}

// The theme of the week: a search like any other, the same for everyone. Its wall says so, and how long it lasts
function showTheme(theme) {
  $('theme-line').hidden = !theme || !$('search').value.trim();
  if (!theme) return;
  const name = theme[language === 'fr' ? 'fr' : 'en'];
  $('see-theme').textContent = t`This week: ${name}`;
  $('see-theme').onclick = () => searchFor(name);
  $('theme-line').replaceChildren(make('b', '', name), make('span', 'soft', t('The theme of the week') + ' · ' + (theme.days > 1 ? t`${plural(theme.days, 'day')} left` : t('last day'))));
}

// ---------- GUESS THE YEAR ----------

const GUESS = { from: 1400, to: 1950 };
// --- the word of the day: #word, or #word/2027-01-01 ---
$('see-word').onclick = () => showWord();
const firstOfMonth = (date, to = language) => to !== 'fr' ? date : date.replace(/(^|\s)1(?= [a-zéû])/, (one, before) => before + '1er');  // "1er janvier"
const longDate = (date, options) => firstOfMonth(date.toLocaleDateString(LOCALE, { day: 'numeric', month: 'long', year: 'numeric', ...options }));
const dayName = (day, options) => longDate(new Date(day + 'T12:00:00Z'), { timeZone: 'UTC', year: undefined, ...options });

async function showWord(day = '') {
  const hash = '#word' + (day && '/' + day);
  const found = await fetchPage('/api/word' + (day && '/' + day), hash, () => showWord(day), [t('No word for that day'), t('There is a new one every day.')]);
  if (!found) return;
  const today = found.days[0].day;
  const word = found.word[language] || found.word.en;
  const page = make('article', 'word-page');
  const top = make('div', 'word-top');  // not a <header>: the site's stays on top
  top.append(make('p', 'soft', found.day === today ? t`The word of the day, ${dayName(found.day)}` : dayName(found.day, { weekday: 'long', year: 'numeric' })), make('h2', '', word));
  const open = found.days.some(other => other.day === found.day);  // older: to read only
  if (open) {
    const write = make('button', 'main-button', t('Write from this word'));
    write.onclick = () => showWordWriting(found.day);
    top.append(write);
  }
  page.append(top);

  const list = make('div', 'word-poems');
  const add = ({ poems, more }) => {
    list.append(...poems.map(poem => {
      const card = make('article', 'word-poem');
      const title = make('button', 'quiet', poem.title);
      title.onclick = () => showPoem(poem.id);
      const name = make('h3');
      name.dir = 'auto';
      name.append(title);
      const by = make('p', 'soft', kindName(poem) + t(' by '));
      by.append(nameLink(poem.username, poem.display_name));
      card.append(name, versesOf(poem), by);
      return card;
    }));
    if (!more) return;
    const button = make('button', 'quiet', t('Show more'));
    button.onclick = async () => {
      const next = await getJSON(`/api/word/${found.day}?before=${poems.at(-1).id}`).catch(() => null);
      if (!next) return toast(SERVER_DOWN);
      const at = list.children.length - 1;
      button.remove();
      add(next);
      list.children[at]?.querySelector('button').focus({ preventScroll: true });
    };
    list.append(button);
  };
  add(found);
  if (!found.poems.length) list.append(make('p', 'soft', open ? t('Nobody has written from it yet. Yours would be the first.') : t('Nobody wrote from it.')));
  page.append(sectionOf(t('What people made of it'), list));
  if (found.works.length) {
    const cards = make('div', 'work-cards');
    cards.append(...found.works.map((work, i) => {
      const one = make('div', 'one-named');
      one.append(workCard(work, [makerOf(work), dateText(work.date)].filter(Boolean).join(', '), () => {
        viewing = found.works;
        openWork(i);
      }));
      if (open) {
        const write = make('button', 'quiet', t('Write about it'));
        write.setAttribute('aria-label', t`Write about “${work.title}”`);
        write.onclick = () => showWordWriting(found.day + '/' + work.id);
        one.append(write);
      }
      return one;
    }));
    page.append(sectionOf(t('On the walls'), cards));
  }

  const before = found.days.filter(other => other.day !== found.day);
  const rowOf = ({ day: date, word: its, count }) => {
    const row = make('button', 'quiet row fact');
    row.append(make('b', '', its[language] || its.en), ' ', make('span', 'soft', dayName(date) + (count ? ' · ' + plural(count, 'poem') : '')));
    row.onclick = () => showWord(date === today ? '' : date);
    return row;
  };
  const card = cardWith(...before.slice(0, 7).map(rowOf));
  const more = make('button', 'quiet row more', t`Show ${before.length - 7} more`);
  more.onclick = () => {
    const rest = before.slice(7).map(rowOf);
    more.replaceWith(...rest);
    rest[0].focus({ preventScroll: true });
  };
  card.append(more);
  page.append(sectionOf(t('Other days'), card));
  showPage(hash, t`The word “${word}”`, page);
}

async function showWordWriting(about) {  // a day, or a day and a work: "2027-01-01/123"
  const hash = '#word-poem/' + about;
  const [day, id] = about.split('/');
  await refreshMe().catch(() => {});
  const found = await fetchPage('/api/word/' + day, hash, () => showWordWriting(about), [t('No word for that day'), t('There is a new one every day.')]);
  if (!found) return;
  const word = found.word[language] || found.word.en;
  if (!me) return showLogin(() => showWordWriting(about), t`To write from the word “${word}”`);
  const form = poemForm({ draft: 'word' + about, word: day, art: found.works.find(work => work.id === Number(id)) }, t('Add poem'), saved => {
    poemIsSaved(form, saved.id, t('Added to your profile'));
  }, () => {
    $('account-body').replaceChildren();
    pageHash = '';
    if (history.state?.inside) history.back();
    else showWord(day);
  });
  const given = make('p', 'given-word', word);
  showPage(hash, t`The word “${word}”`, make('h2', '', t('New poem')), given, form);
  form.querySelector('.field input').focus();
}

$('see-guess').onclick = () => showGuess();

// Five works a day, the same for everyone. What you said so far waits in this browser; the whole game, on your account
async function showGuess() {
  const game = await fetchPage('/api/guess', '#guess', showGuess, []);
  if (!game) return;
  const who = me?.username || '';
  const saved = kept('guess');
  const mine = saved?.day === game.day && saved.by === who ? saved.guesses : [];  // played before you logged in: refreshMe() gave it to you
  const guesses = game.played ? game.played.guesses : mine;
  const offBy = (guess, [from, to]) => Math.max(from - guess, guess - to, 0);
  const points = n => Math.max(0, 100 - Math.floor(offBy(guesses[n], game.works[n].years) / 2));  // server.py counts the same way
  const total = () => guesses.reduce((sum, _, n) => sum + points(n), 0);
  const page = make('article', 'guess');

  const picture = n => {
    const image = make('img');
    image.alt = t`Work ${n + 1} of ${game.works.length}` + ': ' + game.works[n].title.replace(/\d{3,}/g, '…');  // heard, not seen: without what gives it away
    getImages(game.works[n]).then(({ small, large }) => { image.src = large || small; }).catch(() => { image.alt = game.works[n].title; });  // no picture: its title
    return image;
  };
  const ask = () => {
    const n = guesses.length;
    if (n >= game.works.length) return finish();
    const year = make('output', '', '1675');
    const slider = make('input');
    Object.assign(slider, { type: 'range', min: GUESS.from, max: GUESS.to, step: 1, value: 1675 });
    slider.setAttribute('aria-label', t('When was it made?'));
    const show = () => {
      year.textContent = slider.value;
      slider.style.setProperty('--played', (slider.value - GUESS.from) / (GUESS.to - GUESS.from));
    };
    slider.oninput = show;
    show();
    const nudge = (by, name) => {
      const button = make('button', '', by < 0 ? '−' : '+');
      button.setAttribute('aria-label', name);
      button.onclick = () => {
        slider.value = Number(slider.value) + by;
        show();
      };
      return button;
    };
    const line = make('div', 'sound years-line');
    line.append(nudge(-5, t('5 years earlier')), slider, nudge(5, t('5 years later')));
    const say = make('button', 'main', t('That’s my guess'));
    say.onclick = () => {
      guesses.push(Number(slider.value));
      keep('guess', { day: game.day, by: who, guesses });
      tell(n);
    };
    page.replaceChildren(make('h2', '', t('Guess the year')),
      make('p', 'soft', t`Work ${n + 1} of ${game.works.length}` + (n ? ' · ' + plural(total(), 'point') : ' · ' + t('100 points, and one less for every 2 years off'))), picture(n), year, line, say);
    const asked = game.rivals.filter(rival => rival.asked).map(rival => rival.display_name);
    if (!n && asked.length) page.querySelector('p').after(make('p', '', asked.length > 1 ? t`${new Intl.ListFormat(LOCALE).format(asked)} challenged you. Play, and you see what each of them said.` : t`${asked[0]} challenged you. Play, and you see what they said.`));
    if (n) slider.focus({ preventScroll: true });
  };
  const tell = n => {
    const work = game.works[n];
    const off = offBy(guesses[n], work.years);
    const said = make('div', 'told');
    said.setAttribute('role', 'status');
    said.append(make('b', '', dateText(work.date)), make('p', '', off ? t`You said ${guesses[n]}: ${plural(off, 'year')} off, ${plural(points(n), 'point')}` : t`You said ${guesses[n]}: exactly right, 100 points`),
      make('p', 'soft', work.title + ', ' + makerOf(work)));
    const next = make('button', 'main', guesses.length < game.works.length ? t('Next work') : t('See your score'));
    next.onclick = ask;
    for (const old of page.querySelectorAll('output, .years-line, .main')) old.remove();
    page.append(said, next);
    next.focus({ preventScroll: true });
  };
  const finish = async () => {
    const score = total();
    const result = make('p', 'soft');
    result.setAttribute('role', 'status');
    const say = ({ others, beaten }) => {
      const { row, best, games } = game.days;
      mineOnly.textContent = [row > 1 && t`${plural(row, 'day')} in a row`, games > 1 && t`your best: ${best}`].filter(Boolean).join(' · ');
      mineOnly.hidden = !mineOnly.textContent;
      compare();
      dare.hidden = false;
      result.textContent = (others ? t`Today, ${plural(others, 'other')} played too.` + (beaten ? ' ' + t`You did better than ${beaten}.` : '') : t('You are the first to play today.')) + ' ' + t('Five other works tomorrow.');
    };
    const mineOnly = make('p', 'streak');
    mineOnly.hidden = true;
    // what the others said, under each work, and who you play against
    const compare = () => {
      rows.forEach((row, n) => {
        const said = [...game.rivals.filter(rival => rival.game).slice(0, 5).map(rival => t`${rival.display_name} said ${rival.game.guesses[n]}`), ...game.middles ? [t`the others around ${game.middles[n]}`] : []];
        row.querySelector('.said').replaceChildren(...said.map(one => make('span', 'soft', one)));
      });
      against.hidden = !game.rivals.length;
      against.replaceChildren(...game.rivals.map(rival => {
        const row = make('div', 'row fact');
        const words = make('span');
        words.append(make('b', '', rival.display_name), make('span', 'soft', !rival.game ? t('You see their game when they show it to you') : rival.game.score > score ? t`${rival.game.score - score} more than you` : rival.game.score < score ? t`${score - rival.game.score} less than you` : t('The same as you')));
        row.append(words);
        if (rival.asked && !rival.shown) {
          const show = make('button', 'quiet', t('Show them yours'));
          show.setAttribute('aria-label', t`Show your game to ${rival.display_name}`);
          show.onclick = async () => {
            if (!await postOrToast('/api/guess/show', { to: rival.username, day: game.day })) return;
            rival.shown = true;
            compare();
            toast(t`${rival.display_name} can see your game`);
            against.focus({ preventScroll: true });
          };
          words.append(show);
        }
        if (rival.game) row.append(make('span', 'points', String(rival.game.score)));
        return row;
      }));
    };
    const against = cardWith();
    against.hidden = true;
    against.tabIndex = -1;
    const dare = make('button', '', t('Challenge someone'));
    dare.hidden = true;
    dare.onclick = () => {
      const who = field(t('Who'), 'text');
      Object.assign(who.input, { required: true, maxLength: 60, placeholder: t('A name') });
      asTyped(who.input);
      const form = makeForm('', [who], t('Challenge'), async () => {
        game.rivals = (await post('/api/guess/challenge', { to: who.input.value, day: game.day })).rivals;
        compare();
        form.remove();
        dare.hidden = false;
        dare.focus({ preventScroll: true });
        toast(t('They play the same five works, then see your guesses'));
      });
      who.label.after(suggestNames(who.input, true));
      canClose(form, () => {
        form.remove();
        dare.hidden = false;
        dare.focus({ preventScroll: true });
      });
      dare.hidden = true;
      buttons.after(form);
      who.input.focus();
    };
    const rows = guesses.map((guess, n) => {
      const work = game.works[n];
      const row = make('button', 'quiet row fact');
      const image = picture(n);
      image.alt = '';
      const words = make('span');
      words.append(make('b', '', work.title), make('span', 'soft', `${dateText(work.date)} · ` + t`you said ${guess}`), make('span', 'soft said'));
      row.append(image, words, make('span', 'points', String(points(n))));
      row.onclick = () => openLinkedWork(work.id);
      return row;
    });
    const buttons = make('div', 'poem-tools');
    buttons.append(shareButton(() => t`I got ${score} out of 500 at “Guess the year”` + ' ' + location.origin + '/#guess', location.origin + '/#guess'));
    buttons.append(dare);
    page.replaceChildren(make('h2', '', t('Your score today')), make('b', 'score', `${score} / 500`), mineOnly, result, buttons, against, cardWith(...rows));
    page.querySelector('h2').tabIndex = -1;
    page.querySelector('h2').focus({ preventScroll: true });
    $('account').scrollTop = 0;
    if (game.played) return say(game.played);
    if (!me) {
      const count = make('button', '', t('Log in to be counted'));
      count.onclick = () => showLogin(showGuess);
      buttons.prepend(count);
      result.textContent = t('Five other works tomorrow.');
      return;
    }
    try {
      Object.assign(game, await post('/api/guess', { day: game.day, guesses }));
      say(game.played);
    } catch (problem) {
      result.textContent = problem.message;
    }
  };
  showPage('#guess', t('Guess the year'), page);
  ask();
}
// You are the first to say something about a masterpiece
let justWoke = null;
function wokeUp({ id, title }) {
  // it comes late, by itself: never over a message with a way back (to what you typed, or Undo)
  if (document.querySelector('.toast button')) return setTimeout(wokeUp, 1500, { id, title });
  toast(t`You woke up “${short(title)}”`, {
    label: t('See it'),
    run: () => {
      justWoke = id;
      if ($('viewer').open) leaveViewer('#awake');
      else showAwake();
    },
  });
}
let lastSquare = null;  // the one you pressed: the keyboard goes back there
async function showAwake() {
  const museum = await fetchPage('/api/awake', '#awake', showAwake, []);
  if (!museum) return;
  const [on, yours] = [new Set(museum.awake), new Set(museum.yours)];
  const page = make('article', 'awake');
  page.append(make('h2', '', t('The museum wakes up')),
    make('p', 'soft', t`Awake: ${on.size.toLocaleString(LOCALE)} of ${plural(museum.works.length, 'masterpiece')}.` + ' ' + (yours.size ? t`${yours.size.toLocaleString(LOCALE)} thanks to you.` + ' ' : '')
      + t('A poem, a song or a few words wake one up. Press a square to see its work.')));
  const rooms = Map.groupBy ? Map.groupBy(museum.works, work => work[2]) : museum.works.reduce((map, work) => map.set(work[2], [...map.get(work[2]) || [], work]), new Map());
  let hue = 200;
  const awakeIn = ([, works]) => works.filter(([id]) => on.has(id)).length;
  for (const [department, works] of [...rooms].sort((a, b) => awakeIn(b) - awakeIn(a))) {  // the rooms with light first
    const squares = make('div', 'squares');
    squares.style.setProperty('--hue', hue = (hue + 47) % 360);
    squares.setAttribute('role', 'group');
    squares.setAttribute('aria-label', t(department));
    squares.append(...works.map(([id, title], n) => {
      const square = make('button', yours.has(id) ? 'on yours' : on.has(id) ? 'on' : '');
      square.title = title;
      square.setAttribute('aria-label', title + ', ' + (yours.has(id) ? t('awake thanks to you') : on.has(id) ? t('awake') : t('asleep')));
      square.tabIndex = n ? -1 : 0;  // Tab goes from room to room, the arrows from work to work
      square.dataset.id = id;
      square.onclick = () => {
        lastSquare = id;
        openLinkedWork(id);
      };
      return square;
    }));
    squares.onkeydown = event => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      const next = step && squares.children[[...squares.children].indexOf(event.target) + step];
      if (!step) return;
      event.preventDefault();
      if (!next) return;
      event.target.tabIndex = -1;
      next.tabIndex = 0;
      next.focus();
    };
    page.append(make('h3', '', `${t(department)} · ${works.filter(([id]) => on.has(id)).length} / ${works.length}`), squares);
  }
  showPage('#awake', t('The museum wakes up'), page);
  const lit = page.querySelector(`[data-id="${justWoke}"]`);
  justWoke = null;
  if (!lit) return;
  page.querySelectorAll('[tabindex="0"]').forEach(square => square.parentNode === lit.parentNode && (square.tabIndex = -1));
  lit.tabIndex = 0;
  lit.classList.add('lit');
  lit.scrollIntoView({ block: 'center' });
  lit.focus({ preventScroll: true });
}

// "Hang it": each line of a poem with a work that answers its words, then a walk from one to the next
let unkept = null;  // keeps the works you chose for your poem and left without keeping
async function showHung(id) {
  const hash = '#hang/' + id;
  const poem = await fetchPage(`/api/poems/${id}/hang`, hash, () => showHung(id), [t('This poem isn’t here'), t('It was deleted, or it’s private.')]);
  if (!poem) return;
  const back = make('button', 'quiet back', poem.title);
  back.prepend(iconOf('previous'));
  back.onclick = () => showPoem(id);
  const page = make('article', 'hung');
  const by = make('p', 'soft', t`A poem by ${poem.display_name}, on the walls of the museum`);
  const walk = make('button', '', t('Walk through it'));
  walk.prepend(iconOf('play'));
  const tools = make('div', 'poem-tools');
  tools.append(walk);
  if (poem.public) tools.append(shareButton(location.origin + '/' + hash));
  const keep = make('button', 'keep', t('Keep these works'));  // the writer chose others: everyone sees those
  const showKeep = on => {
    keep.classList.toggle('waiting', !on);  // its place is there from the start: "Another one" doesn't move under your finger
    unkept = on ? () => keep.onclick() : null;
  };
  keep.onclick = async () => {
    if (!await postOrToast(`/api/poems/${id}/hang`, { works: chosen.map(({ works, at }) => works[at].id), lines: poem.lines.map(({ text }) => text) })) return;
    showKeep(false);
    if (keep.isConnected) walk.focus({ preventScroll: true });
    toast(poem.public ? t('Kept: everyone sees these works') : t('Kept'));
  };
  showKeep(false);
  page.append(make('h2', '', poem.title), by, tools, ...(poem.mine ? [keep] : []));
  if (poem.more) page.append(make('p', 'soft', t`The first ${poem.lines.length} lines are here. The poem has ${poem.more} more.`));
  const chosen = poem.lines.filter(({ works }) => works.length).map(({ text, works }) => ({ text, works, at: 0 }));
  const visit = first => {
    viewing = chosen.map(({ text, works, at }) => ({ ...works[at], line: text }));
    openWork(first);
  };
  chosen.forEach((line, n) => {
    const figure = make('figure');
    const open = make('button', 'hung-picture');
    open.onclick = () => visit(n);
    const name = make('span', 'soft');
    const paint = async (tries = line.works.length, again = 0) => {
      const work = line.works[line.at];
      name.textContent = name.title = [work.title, makerOf(work)].filter(Boolean).join(', ');
      open.setAttribute('aria-label', t('See the work: ') + work.title);
      const image = make('img');
      image.alt = '';
      open.replaceChildren(image);
      open.classList.add('waiting');
      const images = await getImages(work).catch(() => null);
      if (work !== line.works[line.at]) return;
      const failed = () => {  // like the wall: two more tries, then say so
        if (work !== line.works[line.at] || !open.isConnected) return;
        if (again < 2) return setTimeout(() => work === line.works[line.at] && open.isConnected && paint(tries, again + 1), (again + 1) * RETRY_AFTER);
        open.replaceChildren(make('span', 'soft', t('Image did not load')));
      };
      image.onload = () => open.classList.remove('waiting');
      image.onerror = failed;
      if (!images) return failed();
      if (images && !images.small && tries > 1) {  // the Met has no picture of it: the next one
        line.at = (line.at + 1) % line.works.length;
        return paint(tries - 1);
      }
      if (images?.small) image.src = images.small;
    };
    const caption = make('figcaption');
    const another = make('button', 'quiet', t('Another one'));
    another.setAttribute('aria-label', t`Another work for “${short(line.text)}”`);
    another.onclick = () => {
      line.at = (line.at + 1) % line.works.length;
      paint();
      if (poem.mine) showKeep(true);
    };
    const verse = versesOf({ kind: 'free', body: line.text });
    caption.append(verse, name);
    if (line.works.length > 1) caption.append(another);
    figure.append(open, caption);
    page.append(figure);
    paint();
  });
  walk.onclick = () => {
    visit(0);
    startSlideshow();
  };
  showPage(hash, poem.title, back, page);
}

// "Answer with a poem": yours says which one it answers
async function showReplying(id) {
  const hash = '#reply/' + id;
  await refreshMe().catch(() => {});
  const poem = await fetchPage('/api/poems/' + id, hash, () => showReplying(id), [t('This poem isn’t here'), t('It was deleted, or it’s private.')]);
  if (!poem) return;
  if (!me) return showLogin(() => showReplying(id), t`To answer the poem “${short(poem.title)}”`);
  const form = poemForm({ art: poem.art, draft: 'reply' + id, reply: id }, t('Add poem'), saved => {
    poemIsSaved(form, saved.id, saved.refused ? fromServer(saved.refused) : t`Your poem answers “${short(poem.title)}”`);
  }, () => {
    $('account-body').replaceChildren();
    pageHash = '';
    if (history.state?.inside) history.back();
    else showPoem(id);
  });
  const theirs = make('blockquote', 'answered-poem');
  theirs.dir = 'auto';
  theirs.append(make('b', '', poem.title), make('span', 'soft', t(' by ') + poem.display_name), make('p', '', poem.body.split('\n').slice(0, 8).join('\n')));
  showPage(hash, t('Answer with a poem'), make('h2', '', t('Answer with a poem')), theirs, form);
  form.querySelector('.field input').focus();
}

// The line people love most in a poem, and a way to choose yours
function lovedLines(poem, verses, tools) {
  const box = make('div', 'loved-line');
  const lines = () => [...verses.querySelectorAll('.verse')];
  const words = poem.body.split('\n').map(line => line.trim()).filter(Boolean);  // as they were written: the page puts other spaces
  const show = () => {
    const { loved_line: best } = poem;
    lines().forEach((line, i) => line.classList.toggle('loved', words[i] === best?.line));
    const said = make('p', 'soft', best ? t`${plural(best.count, 'heart')} on the line “${best.line}”` : '');
    said.dir = 'auto';
    box.replaceChildren(...(best ? [said] : []));
  };
  show();
  if (poem.mine || poem.public === 0) return box;
  const choose = make('button', '', poem.my_line ? t('Your line') : t('Love a line'));
  const stop = () => {
    verses.classList.remove('choosing');
    for (const line of lines()) {
      for (const name of ['role', 'tabindex', 'aria-pressed']) line.removeAttribute(name);
      line.onclick = line.onkeydown = null;
    }
    choose.textContent = poem.my_line ? t('Your line') : t('Love a line');
  };
  choose.onclick = () => {
    if (verses.classList.contains('choosing')) return stop();
    if (!me) return showLogin(() => showPoem(poem.id), t`To like “${short(poem.title)}”`);
    verses.classList.add('choosing');
    choose.textContent = t('Cancel');
    toast(t('Press the line you love'));
    for (const [i, line] of lines().entries()) {
      const isMine = words[i] === poem.my_line;
      line.role = 'button';
      line.tabIndex = 0;
      line.ariaPressed = String(isMine);
      line.onclick = async () => {
        if (!await postOrToast(`/api/poems/${poem.id}/line`, { line: isMine ? null : words[i] })) return;
        const now = await getJSON('/api/poems/' + poem.id).catch(() => null);
        if (now) Object.assign(poem, { loved_line: now.loved_line, my_line: now.my_line });
        stop();
        show();
        choose.focus({ preventScroll: true });
        toast(isMine ? t('You took your heart back') : t('Your heart is on this line'));
      };
      line.onkeydown = event => {
        if (event.key === 'Escape') {
          event.preventDefault();
          stop();
          return choose.focus();
        }
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
        line.onclick();
      };
    }
    const first = lines().find(line => line.ariaPressed === 'true') || lines()[0];
    first?.focus({ preventScroll: true });
    first?.scrollIntoView({ block: 'center', behavior: calm.matches ? 'auto' : 'smooth' });
  };
  tools.insertBefore(choose, tools.querySelector('.quiet'));  // before Report
  return box;
}

// People read it: one of their recordings each
function readingRow(poem, { id, turn_id, username, display_name, title, file, seconds }) {
  const row = make('div', 'reading');
  const line = make('p', 'soft');
  if (!turn_id) {  // under their own lines, their name is there already
    line.append(t('Read by') + ' ', nameLink(username, display_name), ' ');
  }
  if (poem.mine || username === me?.username) {
    const off = make('button', 'quiet danger', t('Remove'));
    off.setAttribute('aria-label', t`Remove the reading by ${display_name}`);
    off.onclick = async () => {
      if (username !== me?.username && !confirm(t('Take this reading off your poem? They can’t read it here any more.'))) return;
      if (!await postOrToast(`/api/readings/${id}/delete`)) return;
      await showPoem(poem.id);
      keepKeyboard($('account-body').querySelector('.readings button'), focusable('.poem-page h2'));
    };
    line.append(off);
  }
  row.append(soundPlayer({ title, file, seconds }));
  if (line.firstChild) row.prepend(line);
  return row;
}

function lendVoice(poem, turn) {
  if (poem.turned_away) return make('p', 'soft', t('Your reading was taken off this poem'));
  const ask = make('button', '', t('Lend your voice'));
  ask.onclick = async () => {
    if (!me) return showLogin(() => showPoem(poem.id), t`To read “${short(poem.title)}”`);
    const mine = await getJSON('/api/profile/' + me.username).catch(() => null);
    if (!mine) return toast(SERVER_DOWN);
    const recordings = mine.shelf.filter(thing => thing.kind === 'recording' && thing.public);
    if (!recordings.length) return toast(t('Record yourself, then add it to your profile, public: you can choose it here'), { label: t('Your profile'), run: () => showProfile(me.username) });
    const label = make('label', 'field', t('Which recording reads it?'));
    const select = make('select');
    select.append(...recordings.map(({ id, title }) => new Option(title, id)));
    label.append(select);
    const form = makeForm('', [{ label, input: select }], t('Save'), async () => {
      await post(`/api/poems/${poem.id}/voice`, { recording: Number(select.value), turn });
      form.remove();
      await showPoem(poem.id);
      keepKeyboard($('account-body').querySelector('.readings button'));
      toast(t('People can hear you now'));
    });
    canClose(form, () => {
      form.replaceWith(ask);
      ask.focus({ preventScroll: true });
    });
    ask.replaceWith(form);
    select.focus();
  };
  return ask;
}

// The haiku and the lines after it, each in the voice of who wrote them, one after the other
function hearAll(parts) {
  const button = make('button', 'listen');
  button.append(...$('listen').cloneNode(true).childNodes);
  const sounds = parts.map(({ player }) => player.querySelector('audio'));
  let at = -1, yours = null;
  const show = now => {
    at = now;
    if (at < 0) yours?.abort();
    else if (!yours?.signal.aborted) parts[at].verses.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    button.lastChild.textContent = at < 0 ? t('Hear them all') : t('Stop');
    parts.forEach(({ verses }, i) => verses.classList.toggle('being-read', i === at));
  };
  const play = i => {
    show(i);
    if (sounds[i].paused) parts[i].player.querySelector('button').click();
  };
  sounds.forEach((sound, i) => {
    sound.addEventListener('pause', () => at === i && !sound.ended && show(-1));
    sound.addEventListener('ended', () => at === i && !sound.error && (i + 1 < sounds.length ? play(i + 1) : show(-1)));
  });
  button.onclick = () => {
    if (at >= 0) return sounds[at].pause();
    for (const sound of sounds) if (sound.readyState) sound.currentTime = 0;  // one was stopped in the middle
    yours = new AbortController();  // once you scroll yourself, the page doesn't follow any more
    for (const name of ['wheel', 'touchmove']) $('account').addEventListener(name, () => yours.abort(), { signal: yours.signal, passive: true });
    play(0);
  };
  show(-1);
  return button;
}

// "For Inès", under the title. Its writer chooses; who it's for can take their name off
function forSomeone(poem, tools) {
  const line = make('p', 'soft for-someone');
  const reload = async () => {  // the keyboard stays there
    await showPoem(poem.id);
    const page = $('account-body');
    (page.querySelector('.for-someone :is(a, button)') || [...page.querySelectorAll('.poem-tools button')].find(button => button.textContent === t('For someone')) || focusable('.poem-page h2'))?.focus({ preventScroll: true });
  };
  if (poem.for) {
    line.append(t('For') + ' ', nameLink(poem.for.username, poem.for.display_name));
    const isMe = poem.for.username === me?.username;
    if (poem.mine || isMe) {
      const off = make('button', 'quiet danger', isMe ? t('Take my name off') : t('Remove'));
      if (!isMe) off.setAttribute('aria-label', t`Not for ${poem.for.display_name} any more`);
      off.onclick = async () => await postOrToast(`/api/poems/${poem.id}/for`, { to: '' }) && reload();
      line.append(' ', off);
    }
  } else if (poem.mine) {
    const choose = make('button', '', t('For someone'));
    choose.onclick = () => {
      const who = field(t('For'), 'text');
      Object.assign(who.input, { required: true, maxLength: 60, placeholder: t('A name') });
      asTyped(who.input);
      const form = makeForm('', [who], t('Save'), async () => {
        await post(`/api/poems/${poem.id}/for`, { to: who.input.value });
        form.remove();
        await reload();
        toast(poem.public ? t('They will hear about it') : t('They will hear about it once it’s public'));
      });
      who.label.after(suggestNames(who.input, true));
      canClose(form, () => {
        form.remove();
        choose.hidden = false;
        choose.focus({ preventScroll: true });
      });
      choose.hidden = true;
      tools.after(form);
      who.input.focus();
    };
    tools.append(choose);
  }
  return line.firstChild ? [line] : [];
}

// The poem it answers, then this one in a lower voice
function hearBoth(poem, verses, page) {
  const both = make('button', 'listen');
  both.append(...$('listen').cloneNode(true).childNodes);
  both.lastChild.textContent = both.calm = t('Hear them both');
  const ask = () => getJSON('/api/poems/' + poem.answers.id).catch(() => null);
  const coming = ask();  // now: an iPhone only speaks right after your finger
  const left = () => !both.isConnected || !$('account').open;  // closed, the page keeps what's in it
  let first = null;
  both.onclick = async () => {
    if (speaking?.button === both) return hush();
    const theirs = await coming || await ask();
    if (left()) return;
    if (!theirs) return toast(SERVER_DOWN);
    if (!first) {
      first = make('article', 'poem-page first-voice');
      first.verses = versesOf(theirs);
      const by = make('p', 'soft', kindName(theirs) + t(' by '));
      by.append(nameLink(theirs.username, theirs.display_name));
      first.append(make('h3', '', theirs.title), by, first.verses);
      page.before(first);
    }
    first.scrollIntoView({ block: 'center', behavior: calm.matches ? 'auto' : 'smooth' });
    listenToPoem(theirs, first.verses, both, () => {
      if (left()) return;
      verses.scrollIntoView({ block: 'center', behavior: calm.matches ? 'auto' : 'smooth' });
      listenToPoem(poem, verses, both, null, .8);
    });
  };
  const [bar, inside] = [make('div', 'both-bar'), make('div')];  // the player goes after what the button is in
  inside.append(both);
  bar.append(inside);
  return bar;
}

async function showPoem(id) {
  const from = pageShown;
  const poem = await fetchPage('/api/poems/' + id, '#poem/' + id, () => showPoem(id),
    [t('This poem isn’t here'), t('It was deleted, or it’s private.')]);
  if (!poem) return;
  const home = me && !poem.mine && from === '#user/' + me.username;  // from "Poems you like": back there, not to the writer
  const back = make('button', 'quiet back', home ? t('Your profile') : poem.display_name);
  back.prepend(iconOf('previous'));
  // never history.back(): what's before may be another site
  const toProfile = username => {
    pagePlace = placesLeft.get('#user/' + username) || null;  // where you left it, also some poems later
    showProfile(username);
  };
  back.onclick = () => toProfile(home ? me.username : poem.username);
  const writer = nameLink(poem.username, poem.display_name);
  const by = make('p', 'soft poem-by', kindName(poem) + t(' by '));
  by.append(writer, poem.public ? '' : t(' · Private, only you can see it'));
  const page = make('article', 'poem-page');
  const verses = versesOf(poem);
  if (poem.art) page.append(aboutWork(poem.art));
  const tools = make('div', 'poem-tools');
  const before = make('p', 'soft for-someone');
  if (poem.answers) {
    const open = make('button', 'quiet', poem.answers.title);
    open.onclick = () => showPoem(poem.answers.id);
    before.append(t('Answers') + ' ', open, t(' by ') + poem.answers.display_name);
  }
  const fromWord = make('p', 'soft from-word');
  if (poem.word) {
    const open = make('button', 'quiet', t`From the word “${poem.word[language] || poem.word.en}”`);
    open.onclick = () => showWord(poem.word.day);
    fromWord.append(open);
  }
  page.append(make('h2', '', poem.title), ...forSomeone(poem, tools), ...(poem.answers ? [before] : []), by, ...(poem.word ? [fromWord] : []), verses);
  const heart = likeOf(poem, poem.mine);
  if (heart) tools.append(heart);
  if (window.speechSynthesis && isStory(poem)) {  // up here: the end of a story is ten screens away
    const listen = make('div', 'poem-tools');
    listen.append(listenToPoem(poem, verses));
    verses.before(listen);
  } else if (window.speechSynthesis) tools.append(listenToPoem(poem, verses));
  if (poem.public) tools.append(shareButton(location.origin + '/#poem/' + id));
  if (!isStory(poem)) {
    const hang = make('button', '', t('Hang it'));
    hang.title = t('Each line gets a work that answers its words');
    hang.onclick = () => showHung(id);
    tools.append(hang);
  }
  if (!isStory(poem)) tools.append(savePicture(poem, verses));  // too long for a picture
  if (poem.mine) {
    const edit = make('button', 'quiet', t('Edit'));
    edit.onclick = () => {
      hush();
      const form = poemForm(poem, t('Save changes'), () => poemIsSaved(form, id, t('Saved')), putBack(page));
      page.replaceWith(form);
      form.querySelector('textarea').focus();
    };
    tools.append(edit, deletePoemButton(poem, () => {
      history.replaceState(history.state, '', '#user/' + poem.username);  // Back mustn't find the deleted poem
      toProfile(poem.username);
    }));
  }
  page.append(tools);
  if (me && !poem.mine) tools.append(reportButton('poem', id, poem.title));
  if (!isStory(poem)) verses.after(lovedLines(poem, verses, tools));
  if (poem.answered_by.length || poem.public && !poem.mine) {
    const replies = make('section', 'poem-replies');
    if (poem.answered_by.length) replies.append(make('h3', '', t('Poems that answer it')), cardWith(...poem.answered_by.map(reply => {
      const box = make('div', 'row');
      const row = make('button', 'quiet news-row');
      const words = make('span', '', reply.title);
      words.dir = 'auto';
      words.append(make('span', 'soft', t`${kindName(reply)} by ${reply.display_name}`));
      row.append(words);
      row.onclick = () => showPoem(reply.id);
      box.append(row);
      if (poem.mine) {
        const off = make('button', 'quiet danger', t('Remove'));
        off.setAttribute('aria-label', t`“${reply.title}” doesn’t answer yours any more`);
        off.onclick = async () => {
          if (!confirm(t('Take it off your poem? It stays on its writer’s profile.'))) return;
          if (!await postOrToast(`/api/poems/${id}/untie`, { poem: reply.id })) return;
          await showPoem(id);
          ($('account-body').querySelector('.poem-replies .row button') || focusable('.poem-page h2'))?.focus({ preventScroll: true });
        };
        box.append(off);
      }
      return box;
    })));
    if (!poem.mine) {
      const reply = make('button', '', t('Answer with a poem'));
      reply.onclick = () => showReplying(id);
      replies.append(reply);
    }
    page.append(replies);
  }
  const turns = turnsOf(poem);
  if (turns) verses.after(turns);
  if (poem.public && !isStory(poem)) {
    const whole = poem.readings.filter(({ turn_id }) => !turn_id);
    const read = make('section', 'readings');
    const rows = whole.map(reading => readingRow(poem, reading));
    read.append(...rows, ...(whole.some(({ username }) => username === me?.username) ? [] : [lendVoice(poem)]));
    const written = poem.turns.filter(({ body }) => body);
    const own = rows[whole.findIndex(({ username }) => username === poem.username)];
    const parts = [{ verses, player: own?.querySelector('.sound') }, ...[...turns?.querySelectorAll('.verses') || []].map(lines => ({ verses: lines, player: lines.nextElementSibling.nextElementSibling?.querySelector('.sound') }))];
    if (written.length && parts.every(({ player }) => player)) {  // up here: you see the lines being read
      const all = make('div', 'poem-tools');
      all.append(hearAll(parts));
      verses.before(all);
    }
    tools.after(read);
  }
  const talk = make('section', 'poem-comments');
  if (poem.public) getJSON(`/api/poems/${id}/comments`).then(said => fillComments(talk, `/api/poems/${id}/comments`, said, t`To answer the poem “${short(poem.title)}”`)).catch(() => {});
  showPage('#poem/' + id, poem.title, back, page, ...(poem.answers && window.speechSynthesis ? [hearBoth(poem, verses, page)] : []), talk, ...(poem.newer || poem.older ? [otherPoems(poem)] : []));
}

// "Write a poem about it", from the viewer
// on to its page, unless you left while it was sent: then only a word
const stillOn = form => form.isConnected && $('account').open;
function poemIsSaved(form, id, words) {
  const here = stillOn(form);
  form.remove();  // saved: nothing for offerUnsaved()
  if (here) {
    history.replaceState(history.state, '', '#poem/' + id);  // Back goes to the work, not to an empty form
    showPoem(id);
  }
  toast(words);
}

async function showWriting(id, kind = '', given = {}) {
  const hash = `#write/${id}${kind && '/' + kind}`;
  await refreshMe().catch(() => {});  // another tab may have changed the account: a draft is only for who wrote it
  const work = await fetchPage('/api/work/' + id, hash, () => showWriting(id, kind, given),
    [t('That work isn’t here'), t('So there is nothing to write about.')]);
  if (!work) return;
  if (!me) return showLogin(() => showWriting(id, kind, given), kind === 'story' ? t`To write a story about “${short(work.title)}”` : t`To write a poem about “${short(work.title)}”`);
  const form = poemForm({ kind: kind || undefined, art: { id: work.id, title: work.title }, ...given }, kind === 'story' ? t('Add') : t('Add poem'), saved => {
    poemIsSaved(form, saved.id, t('Added to your profile'));
  }, () => {
    $('account-body').replaceChildren();
    pageHash = '';  // the next "Write a poem" makes a new form
    if (history.state?.inside) history.back();  // to the work
    else $('account').close();
  });
  const title = kind === 'story' ? t('New story') : t('New poem');
  showPage(hash, title, make('h2', '', title), form);
  form.querySelector('.field input').focus();
}

// Settings: your own account. Edit profile, password, feed, log out, delete.
// "Français" on the English page, "English" on the French one
function languageButton(button, text = language === 'fr' ? 'English' : 'Français') {
  button.textContent = text;
  button.lang = language === 'fr' ? 'en' : 'fr';
  button.onclick = () => {
    const typed = unsavedBox();  // a draft of a poem survives, half a bio doesn't
    if (!typed || isDraft(typed) || confirm(t('Discard what you typed?'))) switchLanguage();
  };
  return button;
}
languageButton($('language'), language === 'fr' ? 'EN' : 'FR').title = language === 'fr' ? 'EN: English' : 'FR: Français';

// Easy reading, for tired eyes and dyslexia: see html.easy in style.css. This browser remembers it
function setEasy(on) {
  document.documentElement.classList.toggle('easy', on);
  $('easy').ariaPressed = String(on);
}
$('easy').onclick = () => {
  const on = !isOn($('easy'));
  setEasy(on);
  keep('easy', on);
};
setEasy(kept('easy') === true);

// Day or night: like the computer, until you press the moon. Pressed back to the computer's side, it follows it again
const systemNight = matchMedia('(prefers-color-scheme: dark)');
const isNight = () => document.documentElement.classList.contains('dark') || systemNight.matches && !document.documentElement.classList.contains('light');
function sayNight() {
  $('night').ariaPressed = String(isNight());
  $('night').title = t('Dark colors');
  $('night').setAttribute('aria-label', t('Dark colors'));
  for (const row of document.querySelectorAll('.night-row')) row.textContent = isNight() ? t('Dark colors: on') : t('Dark colors: off');
}
$('night').onclick = () => {
  const night = !isNight();
  const chosen = night === systemNight.matches ? null : night ? 'dark' : 'light';
  document.documentElement.classList.remove('dark', 'light');
  if (chosen) document.documentElement.classList.add(chosen);
  keep('night', chosen);
  sayNight();
};
systemNight.addEventListener('change', sayNight);
$('night').hidden = !window.CSS?.supports('color', 'light-dark(#fff, #000)');
sayNight();

function nightRow() {
  const row = make('button', 'quiet row night-row', isNight() ? t('Dark colors: on') : t('Dark colors: off'));
  row.onclick = () => $('night').click();  // sayNight() says it here too
  return row;
}

function easyRow() {
  const row = make('button', 'quiet row');
  const say = () => { row.textContent = isOn($('easy')) ? t('Easy reading: on') : t('Easy reading: off'); };
  row.onclick = () => {
    $('easy').click();
    say();
  };
  say();
  return row;
}

function showSettings() {
  const back = make('button', 'quiet back', t('Your profile'));
  back.prepend(iconOf('previous'));
  back.onclick = () => showProfile(me.username);
  // you first, then keeping the account safe, then the feed, then your data (and leaving)
  showPage('#settings', t('Settings'), back, make('h2', '', t('Settings')),
              editProfileForm(me),
              passwordForm(),
              make('h3', '', t('Language and reading')), languageButton(make('button', 'quiet row')), easyRow(), ...($('night').hidden ? [] : [nightRow()]),
              make('h3', '', t('Two-step login')), mfaSection(),
              make('h3', '', t('Devices logged in')), sessionList(), logoutButton(),
              make('h3', '', t('Recent activity')), activityList(),
              make('h3', '', t('Feed')), hiddenList(), resetFeedButton(),
              ...(me.blocked.length ? [make('h3', '', t('People you blocked')), blockedList()] : []),
              make('h3', '', t('Your data')), exportButton(), deleteAccountForm());
}

// A checkbox field: "Public" (others can see it on your profile)
function publicField(on, text = t('Public: anyone can see it on your profile')) {
  const box = field(text, 'checkbox');
  box.label.classList.add('check');
  box.input.checked = on;
  box.label.prepend(box.input);   // box first, then its text
  return box;
}

function newCollectionForm() {
  const name = field(t('Name'));
  const description = field(t('Description (optional)'));
  name.input.maxLength = 60;           // the server's limits
  name.input.required = true;
  description.input.maxLength = 300;
  const isPublic = publicField(true);
  const all = [name, description, isPublic];
  for (const { input } of [name, description]) input.saved = '';  // see offerUnsaved()
  let id;
  const form = makeForm(t('New collection'), all, t('Create'), async () => {
    const was = stateOf(all);
    const made = await post(id ? `/api/collections/${id}/edit` : '/api/collections', {
      name: name.input.value, description: description.input.value, public: isPublic.input.checked,
    });
    id ||= made.id;
    await refreshMe();
    form.finish = () => showCollection(id);
    if (saved(form, all, was)) return;
    if (form.isConnected && $('account').open) showCollection(id);
    else toast(t('Saved'));  // you left meanwhile: stay where you are
  });
  return form;
}

function editProfileForm(profile) {
  const name = field(t('Display name'), 'text', profile.display_name);
  const bio = field(t('Bio'), 'textarea', profile.bio || '');
  const avatar = field(t('Avatar'), 'file');
  name.input.maxLength = 50;
  bio.input.maxLength = 500;
  for (const { input } of [name, bio]) input.saved = input.value;  // see offerUnsaved()
  avatar.input.accept = 'image/*';  // cleanPicture turns what the browser can read into JPEG or PNG

  // see the new picture before saving it
  const preview = makeAvatar(t('avatar preview'), profile.avatar);
  avatar.input.onchange = () => {
    const file = avatar.input.files[0];
    if (!file) return;
    if (preview.src.startsWith('blob:')) URL.revokeObjectURL(preview.src);
    preview.src = URL.createObjectURL(file);
  };
  avatar.label.classList.add('pick');
  avatar.input.before(preview);
  avatar.label.append(make('span', '', profile.avatar ? t('Change picture') : t('Choose a picture')));  // instead of the browser's own button

  const form = makeForm(t('Edit profile'), [name, bio, avatar], t('Save profile'), async () => {
    const sent = [name, bio].map(({ input }) => input.value);
    await post('/api/profile', { display_name: sent[0], bio: sent[1] });
    [name, bio].forEach(({ input }, i) => { input.saved = sent[i]; });  // what you typed since isn't saved
    const file = avatar.input.files[0];
    if (file) await postPicture('/api/avatar', file);
    avatar.input.value = '';  // sent: not a second time, if you stay here
    await refreshMe();
    // you left meanwhile, or are still typing, here or in a password below: stay where you are
    const typing = unsavedBox() || [...$('account-body').querySelectorAll('[type=password]')].some(input => input.value);
    if (form.isConnected && $('account').open && !typing) showProfile(profile.username);
    else toast(t('Saved'));
  });
  if (profile.avatar) {
    // your face off the site: the file is deleted, not just hidden
    const remove = make('button', 'quiet', t('Remove picture'));
    remove.onclick = async () => {
      if (!await postOrToast('/api/avatar/remove')) return;
      await refreshMe();
      preview.removeAttribute('src');
      remove.remove();
      toast(t('Picture removed'));
    };
    avatar.label.after(remove);
  }
  return form;
}

function passwordForm() {
  const old = field(t('Current password'), 'password');
  const fresh = field(t('New password (8+ characters)'), 'password');
  fresh.input.autocomplete = 'new-password';
  fresh.input.minLength = 8;
  return makeForm(t('Change password'), [old, fresh], t('Change password'), async () => {
    await post('/api/password', { old: old.input.value, new: fresh.input.value });
    old.input.value = fresh.input.value = '';
    document.querySelector('.session-list:not(.activity-list)')?.replaceWith(sessionList());
    document.querySelector('.activity-list')?.replaceWith(activityList());
    toast(t('Password changed. Other devices are logged out.'));  // good news: not in the red error line
  });
}

function deleteAccountForm() {
  const password = field(t('Type your password to confirm'), 'password');
  const form = makeForm(t('Delete account'), [password], t('Delete my account forever'), async () => {
    if (!confirm(t('Delete your account and everything in it: collections, pictures, poems, stories, songs, books and recordings? This cannot be undone.'))) return;
    await post('/api/account/delete', { password: password.input.value });
    halfSaid.clear();
    forgetNotes();
    keep('drafts', null);
    await refreshMe();
    showLogin();
    toast(t('Your account and everything in it are deleted'));
  });
  form.querySelector(':scope > button').classList.add('danger');
  return form;
}

// "Not interested" works, each with a way back. Folded away: most people never need it.
function blockedList() {
  return cardWith(...me.blocked.map(username => {
    const open = make('button', 'quiet row', '@' + username);
    open.onclick = () => showProfile(username);
    return open;
  }));
}

function hiddenList() {
  const details = make('details', 'hidden-works');
  const summary = make('summary', '', t('Works you said “Not interested” to'));
  const list = make('ul');
  details.append(summary, list);
  details.ontoggle = async () => {
    if (!details.open) return;
    let works;
    try {
      works = await getJSON('/api/hidden');  // fresh at every open: a failed load gets its retry, new hides show up
    } catch {
      return list.replaceChildren(make('li', 'soft', t('Could not load them. Close and open again to retry.')));
    }
    list.replaceChildren();
    if (!works.length) return list.append(make('li', 'soft', t('None. The feed shows you everything it finds.')));
    for (const work of works) {
      const item = make('li');
      const back = make('button', 'quiet', t('Bring back'));
      back.setAttribute('aria-label', t('Bring back ') + work.title);
      back.onclick = async () => {
        if (!await postOrToast('/api/unhide', { art_id: work.id })) return;
        item.remove();
        toast(t`“${short(work.title)}” can come back in your feed`);
      };
      item.append(make('span', '', short(work.title, 60)), back);
      list.append(item);
    }
  };
  return details;
}

function resetFeedButton() {
  const button = make('button', 'quiet row', t('Reset my feed: forget what I opened and hid'));
  button.onclick = async () => {
    if (!confirm(t('Forget every work you opened and every "Not interested"? Your collections stay.'))) return;
    if (!await postOrToast('/api/feed/reset')) return;
    button.textContent = t('Feed reset ✓');
    if ($('sort').value === 'foryou') newSearch();
  };
  return button;
}

// your copy of everything stored about you, as a JSON file (the server sends it as a download)
function exportButton() {
  const button = make('button', 'quiet row', t('Download my data'));
  // a download, not a step to another address: with your session over, the answer is an error, and would replace the page
  button.onclick = async () => {
    const problem = await getJSON('/api/export/ready').then(() => null, error => error.message);
    if (problem) return toast(problem === '401' ? LOGGED_OUT : problem === '429' ? t('Your data is already on its way') : SERVER_DOWN);
    toast(t('Your data is being packed: the download starts by itself'));
    Object.assign(make('a'), { href: '/api/export', download: '' }).click();
  };
  return button;
}

// The authenticator app's 6-digit code (the phone's keyboard shows numbers, and can fill it from a text)
function codeField() {
  const code = field(t('6-digit code from your authenticator app'));
  asTyped(code.input);
  code.input.inputMode = 'numeric';
  code.input.autocomplete = 'one-time-code';
  code.input.maxLength = 20;  // "123 456", or a recovery code "k3j9-x2pq-7mzt"
  return code;
}

// The phone's number pad can't type a recovery code: this switches the box to letters
function lostPhoneButton(code) {
  const button = make('button', 'quiet', t('Lost your phone? Use a recovery code'));
  button.onclick = () => {
    code.input.inputMode = 'text';
    code.input.autocomplete = 'off';
    code.label.firstChild.textContent = t('Recovery code');
    button.hidden = true;
    code.input.focus();
  };
  return button;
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
    const password = field(t('Password'), 'password');
    const code = codeField();
    // turning it off needs both: someone with only your session (or only your phone) can't
    const form = makeForm('', [password, code], t('Turn off two-step login'), async () => {
      await post('/api/mfa/disable', { password: password.input.value, code: code.input.value });
      await redraw(t('Two-step login is off'));
    });
    form.querySelector(':scope > button').classList.add('danger');
    // same password and code, other button: 8 new recovery codes (the old ones stop working)
    const renew = make('button', 'quiet', t('Get new recovery codes instead'));
    renew.onclick = async () => {
      try {
        const { recovery } = await post('/api/mfa/codes', { password: password.input.value, code: code.input.value });
        await redraw(t('New recovery codes: the old ones no longer work'));
        box.prepend(recoveryCard(recovery));
      } catch (problem) {
        form.querySelector('.error').textContent = problem.message;
      }
    };
    form.append(renew, lostPhoneButton(code));  // a recovery code turns it off too (it can't make new ones)
    const left = make('p', me.recovery_left < 3 ? 'error' : 'soft',  // running out: say it in red
      t`${plural(me.recovery_left, 'recovery code')} left. Type your password and the app's code below for new ones.`);
    return [make('p', '', t('On: logging in asks for a code from your authenticator app.')), left, form];
  };
  const whenOff = () => {
    // your password first: a stolen session must not turn it on with the thief's phone (you'd be locked out)
    const password = field(t('Password'), 'password');
    const start = makeForm('', [password], t('Turn on two-step login'), async () => {
      const setup = await post('/api/mfa/start', { password: password.input.value });
      const key = make('code', 'mfa-key', setup.secret.match(/.{1,4}/g).join(' '));
      const link = make('a', '', t('On this phone? Add it to your app'));
      link.href = setup.uri;  // otpauth://… opens the authenticator app
      const code = codeField();
      const form = makeForm('', [code], t('Turn on'), async () => {
        const { recovery } = await post('/api/mfa/confirm', { code: code.input.value });
        await redraw(t('Two-step login is on'));
        box.prepend(recoveryCard(recovery));
      });
      box.replaceChildren(
        make('p', '', t('In your authenticator app (Aegis, Google Authenticator, 1Password…), add an account with this key, then type the code it shows:')),
        key, link, form);
      code.input.focus();
    });
    return [make('p', 'soft', t('Off: your password alone logs you in.')), start];
  };
  box.append(...(me.mfa ? whenOn() : whenOff()));
  return box;
}

// Shown once, right after turning two-step login on: the way back in without the phone
function recoveryCard(codes) {
  const card = make('div', 'taste');
  const list = make('code', 'mfa-key recovery-codes', codes.join('\n'));
  const copy = make('button', '', t('Copy the codes'));
  copy.onclick = async () => {
    try {
      await copyText(codes.join('\n'));
      copy.textContent = t('Copied ✓');
    } catch {
      copy.textContent = t('Select them and copy');  // no clipboard here: the box selects all on click
    }
  };
  card.append(make('p', '', t('Recovery codes: if you lose your phone, each one works once instead of the app’s code. Save them somewhere safe now (a password manager): they won’t be shown again.')),
              list, copy);
  return card;
}

// Your devices logged in now. One you don't know means someone has your password:
// log it out here, then change the password (that logs out every other device too).
function sessionList() {
  const list = make('ul', 'session-list');
  list.setAttribute('aria-label', t('Devices logged in'));
  getJSON('/api/sessions').then(sessions => {
    for (const session of sessions) {
      const item = make('li');
      item.append(make('span', '', t`${deviceName(session.ua)} · ${session.ip || t('address not recorded')} · active ${shortDate(session.seen)}`));
      if (session.current) {
        item.append(make('span', 'soft', t('This device')));
      } else {
        const end = make('button', 'quiet', t('Log out'));
        end.setAttribute('aria-label', t`Log out ${deviceName(session.ua)}, ${session.ip || ''}`);  // which one, for screen readers
        end.onclick = async () => {
          if (!await postOrToast(`/api/sessions/${session.id}/end`)) return;
          item.remove();
          toast(t('That device is logged out'));
        };
        item.append(end);
      }
      list.append(item);
    }
  }).catch(() => list.append(make('li', 'soft', t('Could not load your devices.'))));
  return list;
}

// your account's last logins, wrong passwords and changes (from the server's audit log)
const ACTIVITY_TEXT = {
  signup: t('Account created'), login: t('Logged in'), login_failed: t('Wrong password'), mfa_failed: t('Wrong app code'),
  login_throttled: t('Too many wrong tries: paused'), recovery_code_used: t('Logged in with a recovery code'),
  password_changed: t('Password changed'), password_change_failed: t('Wrong current password'),
  mfa_enabled: t('Two-step login turned on'), mfa_disabled: t('Two-step login turned off'),
  mfa_change_failed: t('Two-step login not changed (refused)'),
  account_delete_failed: t('Wrong password (delete account)'),
  session_ended: t('A device was logged out'), logout_everywhere: t('Logged out everywhere'),
  data_exported: t('Data downloaded'), admin_reset_2fa: t('Two-step login reset by the admin'),
  admin_reset_password: t('Password reset by the admin'), admin_reset_sessions: t('Logged out everywhere by the admin'), recovery_codes_renewed: t('New recovery codes'),
  recovery_codes_failed: t('Wrong password or code (new recovery codes)'),
  session_new_ip: t('Device moved to a new address'),
};
const WARNING_EVENTS = ['login_failed', 'mfa_failed', 'login_throttled', 'password_change_failed', 'recovery_codes_failed',
  'account_delete_failed', 'mfa_change_failed'];

function activityList() {
  const list = make('ul', 'session-list activity-list');
  list.setAttribute('aria-label', t('Recent activity'));
  getJSON('/api/activity').then(events => {
    if (!events.length) return list.append(make('li', 'soft', t('Nothing yet.')));
    for (const event of events) {
      const item = make('li');
      const text = make('span');
      text.append(make('b', WARNING_EVENTS.includes(event.event) ? 'warning' : '', ACTIVITY_TEXT[event.event] || event.event),
                  ` · ${deviceName(event.ua)} · ${event.ip || t('no address')}${event.new_ip ? t(' (new)') : ''} · ${shortDate(event.time)}`);
      item.append(text);
      list.append(item);
    }
    if (events.some(event => WARNING_EVENTS.includes(event.event))) {
      list.append(make('li', 'soft', t('Wrong passwords you didn’t type? Someone is guessing: use a long password, and turn on two-step login.')));
    }
  }).catch(() => list.append(make('li', 'soft', t('Could not load your activity.'))));
  return list;
}

// "Mozilla/5.0 (Macintosh; Intel Mac OS X …) … Chrome/131 Safari/537" -> "Chrome on Mac"
function deviceName(ua) {
  if (!ua) return t('Unknown browser');
  const browser = /Edg(iOS|A)?\//.test(ua) ? 'Edge' : /Firefox\/|FxiOS/.test(ua) ? 'Firefox'
    : /Chrome\/|CriOS/.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari'
    : /iPhone.*AppleWebKit/.test(ua) ? 'App'  // opened from the Home Screen icon: it leaves Safari's name out
    : ua.split(/[\s/]/)[0];  // a script: "curl", "python-requests"
  const system = /iPhone|iPad/.test(ua) ? 'iPhone' : /Android/.test(ua) ? 'Android'  // before Mac: iPhones say "like Mac OS X"
    : /Mac OS X/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : '';
  return system ? t`${browser} on ${system}` : browser;
}

function logoutButton() {
  const leave = (button, url, left) => async () => {
    const name = button.textContent;
    button.disabled = true;
    button.textContent = t('Logging out…');
    try {
      if (!await notesLeft()) return;
      await post(url);
      halfSaid.clear();
      forgetNotes();
      keep('drafts', null);  // the next person here can't read them
      await refreshMe();
    } catch (problem) {
      return toast(problem.message);
    } finally {
      button.disabled = false;
      button.textContent = name;
    }
    showLogin();
    toast(left);
  };
  const button = make('button', 'quiet row', t('Log out'));
  button.onclick = leave(button, '/api/logout', t('Logged out'));
  // someone else may be logged in as you (a shared computer, a stolen cookie): end every session
  const everywhere = make('button', 'quiet row', t('Log out everywhere'));
  const leaveAll = leave(everywhere, '/api/logout/all', t('Logged out everywhere'));
  everywhere.onclick = () => confirm(t('Log out on every device, this one too?')) && leaveAll();
  const row = make('div', 'session-buttons');
  row.append(button, everywhere);
  return row;
}

// --- one collection ---

let editing = false;  // touch screens: are the tools on the works showing?

// the page was drawn again, or a box closed: the keyboard goes on from here, unless you went elsewhere
function keepKeyboard(...choices) {
  if (document.activeElement && document.activeElement !== document.body && document.activeElement !== $('account')) return;
  choices.find(Boolean)?.focus({ preventScroll: true });
}

// a name in the middle of a sentence. A link, not a button: a long one goes on from the word before it
function nameLink(username, name) {
  const link = make('a', 'name-link', name);
  link.href = '#user/' + username;
  link.onclick = event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    showProfile(username);
  };
  return link;
}

// The titles of its rooms, above the wall: press one to walk there
function roomNames(titles) {
  const nav = make('nav', 'rooms');
  nav.setAttribute('aria-label', t('Rooms'));
  nav.append(...titles.map(title => {
    const go = make('button', '', title.first.work.room);
    go.dir = 'auto';
    go.onclick = () => {
      title.focus({ preventScroll: true });
      // at once, and again while the works near it get their real height. Until you scroll yourself
      const page = $('account');
      const yours = new AbortController();
      for (const name of ['wheel', 'touchstart', 'keydown', 'pointerdown']) page.addEventListener(name, () => yours.abort(), { signal: yours.signal, passive: true });
      setTimeout(() => yours.abort(), 2000);
      const stay = () => {
        if (yours.signal.aborted || !title.isConnected) return;
        title.scrollIntoView();
        requestAnimationFrame(stay);
      };
      stay();
    };
    return go;
  }));
  return nav;
}

// A page each, like at the end of an exhibition
function guestBook(collection, reload) {
  const { id, mine, guests, name } = collection;
  const section = sectionOf(t('Guest book'));
  const own = guests.find(({ username }) => username === me?.username);
  const inBook = selector => $('account-body').querySelector('.guest-book ' + selector);
  const list = guests.map(guest => {
    const page = make('article', 'guest');
    const words = make('p', 'said', guest.body);
    words.dir = 'auto';
    const by = make('p', 'soft');
    by.append(nameLink(guest.username, guest.display_name), '\u00a0· ' + shortDate(guest.created));
    if (mine) {
      const out = make('button', 'quiet danger', t('Remove'));
      out.setAttribute('aria-label', t`Remove the page by ${guest.display_name}`);
      out.onclick = async () => {
        if (!confirm(t('Take this page out of your guest book? They can’t write in it any more.'))) return;
        if (!await postOrToast(`/api/guests/${guest.id}/delete`)) return;
        await reload();
        keepKeyboard(inBook('.danger'), $('account-body').querySelector('.owner'));
      };
      by.append(' ', out);
    }
    if (me && guest !== own) by.append(' ', reportButton('guest', guest.id, t`the page by ${guest.display_name}`));
    page.append(words, by);
    return page;
  });
  if (collection.turned_away) section.append(make('p', 'soft', t('Your page was taken out of this book')));
  else if (!mine && (collection.public || collection.shared !== 'invited')) {
    const ask = make('button', '', own ? t('Change your page') : t('Sign the guest book'));
    ask.onclick = () => {
      if (!me) return showLogin(() => showCollection(id), t`To sign the guest book of “${short(name)}”`);
      const words = field(t('How was it?'), 'textarea', own?.body);
      Object.assign(words.input, { maxLength: 300, rows: 3, dir: 'auto', saved: words.input.value, required: !own });
      const form = makeForm('', [words], t('Sign'), async () => {
        await post(`/api/collections/${id}/guest`, { text: words.input.value });
        form.remove();
        await reload();
        keepKeyboard(inBook('button'));
        toast(words.input.value.trim() ? t('You’re in the guest book') : t('Your page is gone'));
      });
      if (own) addRule(words, t('Empty: your page goes away.'));
      canClose(form, () => {
        form.replaceWith(ask);
        ask.focus({ preventScroll: true });
      });
      ask.replaceWith(form);
      words.input.focus();
    };
    section.append(ask);
  }
  section.append(...list.slice(0, 20));
  if (list.length > 20) {
    const more = make('button', 'quiet', t`Show ${list.length - 20} more`);
    more.onclick = () => {
      more.replaceWith(...list.slice(20));
      list[20].tabIndex = -1;
      list[20].focus({ preventScroll: true });
    };
    section.append(more);
  }
  section.classList.add('guest-book');
  return section;
}

// Other people's collections with the same works in them
function alikeSection(alike) {
  return sectionOf(t('If you liked this one'), cardWith(...alike.map(({ id, name, display_name, common, art_id }) => {
    const row = make('button', 'quiet row alike');
    const image = make('img');
    image.alt = '';
    getImages({ id: art_id }).then(({ small, large }) => small || large ? image.src = small || large : image.remove()).catch(() => image.remove());
    const words = make('span', '', name);
    words.dir = 'auto';
    words.append(make('span', 'soft', t`by ${display_name}` + ' · ' + t`${plural(common, 'work')} in common`));
    row.append(image, words);
    row.onclick = () => showCollection(id);
    return row;
  })));
}

async function showCollection(id) {
  const collection = await fetchPage('/api/collections/' + id, '#collection/' + id,
    () => showCollection(id), [t('This collection isn’t here'), t('It was deleted, or it’s private.')]);
  if (!collection) return;
  const again = pageShown === '#collection/' + id && $('account').open;  // the same page, after a change
  const place = again ? { top: $('account').scrollTop } : startOf('#collection/' + id);
  editing &&= again;
  // after a change; not if you left during it (a long upload): that would pull you back here
  const reload = async () => {
    if ($('account').open && location.hash === '#collection/' + id) await showCollection(id);
  };

  // everything in the owner's order, as viewer-ready works (pictures have their links already)
  const everything = collection.items.map(item => item.type === 'art'
    ? Object.assign(item.art, { position: item.position, by: item.by, line: item.words, room: item.room, voice: collection.voices[item.art_id] })
    : {
        id: 'picture-' + item.id,
        isPicture: true,
        picture: item,
        position: item.position,
        room: item.room,
        title: item.title || t('Picture'),
        artist: t`Uploaded by ${collection.display_name}`,
        images: Promise.resolve(uploaded(item.filename)),
      });
  makeSmallOnes(collection.items.filter(item => item.no_small));
  const metWorks = everything.filter(work => !work.isPicture);
  const openAt = (work, thumbnail) => {
    viewing = everything;
    openWork(everything.indexOf(work), thumbnail);
  };

  // --- header, on the petrol band ---
  const owner = make('button', 'quiet owner');
  if (collection.avatar) owner.append(makeAvatar('mini-avatar', collection.avatar));
  owner.append(collection.with ? t`by ${collection.display_name} and ${plural(collection.with, 'other')}` : t`by ${collection.display_name}`);
  owner.onclick = () => showProfile(collection.username);

  const meta = [plural(metWorks.length, 'work')];
  if (everything.length > metWorks.length) meta.push(plural(everything.length - metWorks.length, 'picture'));
  const voices = Object.keys(collection.voices).length;
  if (voices) meta.push(t`${plural(voices, 'work')} told by a voice: press Play`);
  if (!collection.public) meta.push(collection.mine && !collection.members.length ? t('Private: only you can see it') : t('Private: only the people in it see it'));

  const actions = make('div', 'collection-actions');
  if (everything.length) {
    const play = make('button', '', t('Play'));
    play.prepend(iconOf('play'));
    play.onclick = () => {
      openAt(everything[0]);
      startSlideshow();
    };
    actions.append(play);
  }
  const heart = heartOf(collection, collection.mine, '/api/collections/' + id, t`the collection “${short(collection.name)}”`, t`To like “${short(collection.name)}”`);
  if (heart && !collection.mine) actions.append(heart);
  if (collection.mine && collection.likes) meta.push(plural(collection.likes, 'heart'));
  if (collection.public) actions.append(shareButton(location.origin + '/#collection/' + id, t('Copy the address bar')));

  // --- the wall ---
  const grid = make('div', 'mini-grid masonry');
  const touch = matchMedia('(hover: none)').matches;
  miniWatcher.disconnect();  // the last wall's cards are gone
  const cards = everything.map(miniCard);
  const titles = cards.filter(({ work }) => work.room).map(roomTitle);
  if (everything.length === 0) {
    grid.classList.remove('masonry');
    grid.append(make('p', 'soft', collection.mine
      ? t('Empty for now. Open any work and press Save, or add your own pictures below.')
      : t('Nothing here yet.')));
  }
  const canMove = collection.mine && everything.length > 1;

  // With several columns a moved work can land in another one, and another work under your finger:
  // quick taps in the same spot go on moving the first
  let lastMove = null;
  grid.addEventListener('click', event => {
    if (!lastMove || !event.detail || lastMove.move.contains(event.target)) return;
    const { move, x, y, time } = lastMove;
    lastMove = null;
    if (event.timeStamp - time > 1000 || Math.hypot(event.clientX - x, event.clientY - y) > 12) return;
    event.stopPropagation();
    move.dispatchEvent(new MouseEvent('click', { detail: 1, clientX: x, clientY: y }));
  }, true);
  const hint = make('p', 'hint', (touch ? t('Use the arrows on a work to change the order.') : t('Drag works to change their order.')) +  // touch screens can't drag
    t(' The first one is the cover.'));

  // a mouse shows a work's tools as it passes over; a finger can't, and always there they'd hide the art
  if (touch && (collection.mine || everything.some(work => work.by && work.by === me?.username)) && everything.length) {
    const edit = make('button');
    const show = () => {
      edit.textContent = editing ? t('Done') : t('Arrange');  // not "Edit": Settings is beside it
      grid.classList.toggle('editing', editing);
      hint.hidden = !editing;
    };
    edit.onclick = () => {
      editing = !editing;
      show();
    };
    show();
    actions.append(edit);
  }

  // its name, who sees it and your own pictures: under the wall, which can be very long
  if (collection.mine && everything.length) {
    const settings = make('button', '', t('Settings'));
    settings.onclick = () => {
      const details = $('account-body').querySelector('.edit-collection');
      details.open = true;
      details.previousElementSibling.scrollIntoView();  // the box for your pictures
      details.firstChild.focus({ preventScroll: true });
    };
    actions.append(settings);
  }

  const foot = make('div', 'profile-foot');
  if (me && !collection.mine) foot.append(reportButton('collection', id, collection.name));
  if (collection.shared === 'joined') foot.append(leaveButton(collection));
  showPage('#collection/' + id, collection.name, owner, make('h2', '', collection.name), ...(collection.shared === 'invited' ? [invitation(collection, reload)] : []), make('p', 'bio', collection.description || ''),
              make('p', 'collection-meta', meta.join(' · ')), actions,
              ...(titles.length > 1 ? [roomNames(titles)] : []), ...(canMove ? [hint] : []),
              grid, ...(collection.mine ? [dropZone(id, reload), editCollection(collection, reload)] : []),
              ...(collection.mine || collection.members.length ? [togetherSection(collection, reload)] : []),
              ...(everything.length && (collection.guests.length || !collection.mine) ? [guestBook(collection, reload)] : []), ...(collection.alike.length ? [alikeSection(collection.alike)] : []), ...(foot.firstChild ? [foot] : []));
  const wall = everything.length ? makeWall(grid) : null;  // now that the page is open: it needs its width
  wall?.add(cards.flatMap(card => [...titles.filter(title => title.first === card), card]));
  const reorder = wall?.reorder;
  if (wall) wall.reorder = held => {  // a room starts with the work after its title
    for (const title of titles) {
      title.first = title.nextElementSibling?.work ? title.nextElementSibling : null;  // null: its last work left. It waits here, until the page is drawn again
      title.say?.();
    }
    reorder(held);
  };
  if (canMove) enableDragging(grid.querySelectorAll('.mini'), wall, saveOrder, titles);
  goDown(place);

  // the order you see on the wall becomes the order on the server (and in the viewer)
  let saving = Promise.resolve();
  async function saveOrder() {
    const cards = [...grid.querySelectorAll('.mini')];
    const rooms = new Map(titles.filter(title => title.first).map(title => [title.first.work, title.room]));
    if (cards.every(({ work }, i) => work === everything[i] && work.room === (rooms.get(work) || ''))) return;  // nothing moved
    for (const { work } of cards) work.room = rooms.get(work) || '';
    everything.splice(0, everything.length, ...cards.map(card => card.work));
    everything.forEach((work, i) => { work.position = i + 1; });
    const body = { order: everything.map(keyOf), rooms: Object.fromEntries([...rooms].map(([work, room]) => [keyOf(work), room])) };
    // one after the other: pressed fast, an older order mustn't get there last
    const sent = saving = saving.then(() => postOrToast(`/api/collections/${id}/order`, body));
    if (await sent) {
      if (sent !== saving) return;  // the last one says it
      const empty = titles.find(title => !title.first);
      toast(empty ? t`“${empty.room}” is empty: put a work under its title, or the room goes away` : t('New order saved'));
    }
    else reload();
  }

  function roomTitle(card) {
    const { work } = card;
    const title = make('h3', 'room');
    title.isTitle = true;
    title.first = card;
    title.room = work.room;
    title.dir = 'auto';
    title.tabIndex = -1;
    if (!collection.mine) title.textContent = work.room;
    else {
      const input = roomInput(() => title.first?.work);
      const off = make('button', 'quiet danger', t('Remove'));
      off.setAttribute('aria-label', t`Remove the title “${work.room}”. Its works stay`);
      off.onclick = () => input.save('');
      title.say = input.say;
      title.append(input, off);
    }
    return title;
  }

  // workOf() = the work the room starts with: it changes when you arrange
  function roomInput(workOf) {
    const input = make('input', 'caption');
    Object.assign(input, { value: workOf().room, maxLength: 60, placeholder: t('Title of this room'), dir: 'auto' });
    input.say = () => input.setAttribute('aria-label', workOf() ? t`Title of the room that starts with ${short(workOf().title)}` : t('Title of this room'));
    input.say();
    input.save = async title => {
      if (!workOf()) return reload();  // empty: it goes away
      const item = keyOf(workOf());
      if (title === workOf().room || !await postOrToast(`/api/collections/${id}/room`, { item, title })) return;
      await reload();
      const card = [...$('account-body').querySelectorAll('.mini')].find(({ work }) => keyOf(work) === item);
      keepKeyboard(title ? card?.previousElementSibling?.querySelector('input') : card?.querySelector('.new-room'));
    };
    input.onchange = () => input.save(input.value.trim());
    input.onkeydown = event => {
      if (event.isComposing) return;
      if (event.key === 'Enter') input.blur();
      if (event.key !== 'Escape') return;
      event.preventDefault();  // or the whole page closes
      input.value = workOf()?.room ?? input.defaultValue;
      input.blur();
    };
    return input;
  }

  function miniCard(work) {
    const card = make('figure', 'mini');
    card.work = work;
    const image = make('img');
    image.alt = work.isPicture ? (work.picture.title || t`Uploaded picture ${work.position}`) : work.title;  // a number: several have no caption
    const shape = shapeOf(work);
    if (shape) image.style.aspectRatio = 1 / shape;
    image.draggable = false;  // drag the whole card, not just the picture
    miniWatcher.observe(card);  // its picture, when it's near the screen

    const opener = make('button', 'open-work');
    opener.setAttribute('aria-label', t('Open ') + image.alt);
    opener.append(image);
    opener.onclick = () => openAt(work, image);
    card.append(opener);

    if (!work.isPicture) card.append(make('figcaption', '', work.title), ...(work.by ? [make('p', 'soft saved-by', t`saved by @${work.by}`)] : []), ...wordsUnder(work, image.alt));
    else if (collection.mine) card.append(captionField(work));
    else if (work.picture.title) card.append(make('figcaption', '', work.picture.title));

    if (collection.mine || (work.by && work.by === me?.username)) {
      const tools = make('div', 'mini-tools');
      if (collection.mine && everything.length > 1) {
        // keyboard and touch can't drag: these move the card one step
        for (const [label, icon, step] of [[t('Move earlier'), 'previous', -1], [t('Move later'), 'next', 1]]) {
          const move = make('button', 'quiet');
          move.append(iconOf(icon));
          move.setAttribute('aria-label', t`${label}: ${image.alt}`);  // every card has these: say which work
          move.title = label;
          move.onclick = event => {
            const { previousElementSibling: before, nextElementSibling: after } = card;
            const other = step < 0 ? before : after;
            // going over a title is a step: into the room before, or the next one
            if (event.detail) lastMove = { move, x: event.clientX, y: event.clientY, time: event.timeStamp };  // not the keyboard
            if (!other) return;
            step < 0 ? other.before(card) : other.after(card);
            wall.reorder(card);
            move.focus();
            saveOrder();
          };
          tools.append(move);
        }
      }
      if (collection.mine) {  // hidden on the first work of a room (style.css)
        const start = make('button', 'quiet new-room', t('New room here'));
        start.onclick = () => {
          const input = roomInput(() => work);
          start.replaceWith(input);
          input.focus();
          input.onblur = () => {
            if (input.value.trim()) return;
            input.replaceWith(start);
            keepKeyboard(start);
          };
        };
        tools.append(start);
      }
      const remove = make('button', 'quiet danger', t('Remove'));
      remove.setAttribute('aria-label', t('Remove ') + image.alt);
      remove.onclick = async () => {
        const place = everything.indexOf(work);
        const byKeyboard = remove.matches(':focus-visible');
        await removeItem(work);
        if (!byKeyboard || remove.isConnected) return;
        const others = $('account-body').querySelectorAll('.mini-tools .danger');
        (others[place] || others[place - 1] || $('account-body').querySelector('.owner'))?.focus();  // the one that took its place: not back to the top
      };
      tools.append(remove);
      card.append(tools);
    }
    return card;
  }

  // a few words under it: a box for who saved it, text for the others. The owner can take someone's off
  function wordsUnder(work, name) {
    const canWrite = work.by ? work.by === me?.username : collection.mine;
    if (!canWrite) {
      if (!work.line) return [];
      const said = make('p', 'wall-words', work.line);
      said.dir = 'auto';
      if (!collection.mine) return [said];
      const empty = make('button', 'quiet danger', t('Remove these words'));
      empty.onclick = async () => {
        if (!await postOrToast(`/api/collections/${id}/words`, { art_id: work.id, words: '' })) return;
        work.line = '';
        said.remove();
        empty.remove();
      };
      return [said, empty];
    }
    const input = make('textarea', 'caption');
    Object.assign(input, { placeholder: t('A few words about it'), maxLength: 200, rows: 1, value: work.line, dir: 'auto' });
    input.setAttribute('aria-label', t`A few words about ${name}`);
    input.onchange = async () => {
      const words = input.value.trim();
      if (words === work.line || !await postOrToast(`/api/collections/${id}/words`, { art_id: work.id, words })) return;
      work.line = words;
      toast(t('Saved'));
    };
    const grow = () => {  // where CSS can't yet
      if (CSS.supports('field-sizing', 'content') || !input.scrollHeight) return;
      input.style.height = 'auto';
      input.style.height = input.scrollHeight + 2 + 'px';
    };
    input.oninput = grow;
    setTimeout(grow, 300);  // once it's on the page
    return [input];
  }

  async function removeItem(work) {
    if (work.isPicture) {
      if (!confirm(t('Delete this picture? This cannot be undone.'))) return;
      if (!await postOrToast(`/api/pics/${work.picture.id}/delete`)) return;
    } else {
      if (!await postOrToast(`/api/collections/${id}/unart`, { art_id: work.id })) return;
      toast(t`Removed “${short(work.title)}”`, {
        label: t('Undo'),
        run: async () => {  // back in the same place
          await post(`/api/collections/${id}/art`, { art_id: work.id, position: work.position, by: work.by, words: work.line, room: work.room });
          await Promise.all([refreshMe(), reload()]);
        },
      });
    }
    await Promise.all([work.isPicture || refreshMe(), reload()]);  // pictures aren't in me.saved
  }
}

// "art:436535" or "pic:7": how the server names an item of a collection
function keyOf(work) {
  return work.isPicture ? 'pic:' + work.picture.id : 'art:' + work.id;
}

// Drag cards to reorder them. onDone runs once you let go.
function enableDragging(cards, wall, onDone, titles = []) {
  let dragged = null;
  for (const title of titles) {  // over the title of a room: the first of that room
    title.ondragover = event => {
      if (!dragged) return;
      event.preventDefault();
      if (title.nextElementSibling === dragged) return;
      title.after(dragged);
      wall.reorder();
    };
    title.ondrop = event => event.preventDefault();
  }
  for (const card of cards) {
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
      // left half of a card: go before it; right half: after it (a phone's one column: top and bottom)
      const box = card.getBoundingClientRect();
      const after = wall.isOneColumn() ? event.clientY > box.top + box.height / 2 : event.clientX > box.left + box.width / 2;
      if (after ? card.nextElementSibling !== dragged : card.previousElementSibling !== dragged) {
        card[after ? 'after' : 'before'](dragged);
        wall.reorder();
      }
    };
    card.ondrop = event => event.preventDefault();
  }
}

// Owner: a caption under your own picture, saved when you leave the box or press Enter
function captionField(work) {
  const picture = work.picture;
  const input = make('input', 'caption');
  input.placeholder = t('Add a caption');
  input.maxLength = 120;
  input.value = picture.title || '';
  input.setAttribute('aria-label', t`Caption of uploaded picture ${work.position}`);  // one box per picture: say which
  const save = async () => {
    if (input.value === (picture.title || '')) return;
    if (!await postOrToast(`/api/pics/${picture.id}/caption`, { title: input.value })) return;
    picture.title = input.value;
    work.title = input.value || t('Picture');  // the viewer shows it right away
    toast(t('Caption saved'));
  };
  input.onchange = save;
  input.onkeydown = event => { if (event.key === 'Enter') input.blur(); };
  return input;
}

// Owner: drop pictures anywhere on the page (or click here to choose). Several at once, one after the other.
function dropZone(id, reload) {
  const zone = make('label', 'dropzone');
  const input = make('input');
  input.type = 'file';
  input.accept = 'image/*';
  input.multiple = true;
  const text = make('span', '', matchMedia('(hover: none)').matches ? t('Add your pictures') : t('Drop your pictures anywhere on this page, or click to choose'));
  const hint = make('span', 'soft', t('Photos and pictures. Big ones are made smaller, and their hidden data (like the GPS place) removed.'));
  zone.append(input, text, hint);

  const upload = async list => {
    if (!list.length) return;
    const failed = [];
    for (const [i, file] of list.entries()) {
      text.textContent = t`Uploading ${i + 1} of ${list.length}…`;
      try {
        await postPicture(`/api/collections/${id}/pics`, file);
      } catch (problem) {
        failed.push(`${file.name}: ${problem.message}`);
      }
    }
    await reload();
    const added = list.length - failed.length;
    // they go at the end: show the first one, or they'd be out of sight under the last work
    if (added && $('account').open && pageShown === '#collection/' + id) {
      for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);  // the cards have their real height then
      [...$('account-body').querySelectorAll('.mini')].at(-added)?.scrollIntoView({ block: 'center' });
    }
    toast([!added ? '' : added === 1 ? t('1 picture added') : t`${added} pictures added`, ...failed].filter(Boolean).join(' · '));
  };
  let queue = Promise.resolve();  // more files while the first ones go up: after them
  zone.add = files => {
    const list = [...files];  // now: the browser empties a drop's list right after
    queue = queue.then(() => upload(list));
  };
  input.onchange = () => zone.add(input.files);
  return zone;
}

// A file dragged onto the page: to your collection if one is open. Never the browser's own way,
// which is to leave the site and show the file.
const dropTarget = () => ($('viewer').open ? null : document.querySelector('#account[open] .dropzone'));
const isFileDrag = event => event.dataTransfer?.types.includes('Files') && !event.target.closest?.('input[type=file]');
let dropTimer = null;
function showDropping(on) {
  $('account-body').classList.toggle('dropping', on);
  clearTimeout(dropTimer);
  // dragover comes several times a second: when it stops, the file is gone (left the window, Esc)
  if (on) dropTimer = setTimeout(() => showDropping(false), 600);
}
addEventListener('dragover', event => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = dropTarget() ? 'copy' : 'none';
  showDropping(Boolean(dropTarget()));
});
addEventListener('drop', event => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  showDropping(false);
  dropTarget()?.add(event.dataTransfer.files);
});

// Owner: rename, describe, public/private, delete. Folded away until you ask for it.
// --- a collection filled together ---

function invitation(collection, reload) {
  const card = make('div', 'card invitation');
  const yes = make('button', '', t('Join'));
  const no = make('button', 'quiet', t('No, thank you'));
  yes.onclick = async () => {
    if (!await postOrToast(`/api/collections/${collection.id}/join`)) return;
    await Promise.all([refreshMe(), reload()]);
    focusable('h2')?.focus({ preventScroll: true });
    toast(t`Press Save on any work, and pick “${short(collection.name)}”`);
  };
  no.onclick = async () => {
    if (!await postOrToast(`/api/collections/${collection.id}/leave`)) return;
    showProfile(me.username);
  };
  card.append(make('p', '', t`${collection.display_name} asks you to fill this collection together. Your public recordings about its works will be heard when someone presses Play.`), yes, no);
  const band = make('div', 'invitation-band');  // each thing on the band paints its own blue: the white card is inside one
  band.append(card);
  return band;
}

function leaveButton(collection) {
  const button = make('button', 'quiet danger', t('Leave this collection'));
  button.onclick = async () => {
    if (!confirm(t`Leave “${collection.name}”? The works you saved stay in it.`)) return;
    if (!await postOrToast(`/api/collections/${collection.id}/leave`)) return;
    await refreshMe();
    showProfile(me.username);
  };
  return button;
}

// Who fills it, and for its owner: someone more
function togetherSection(collection, reload) {
  const rows = collection.members.map(member => {
    const row = personRow({ ...member, followed: true }, '@' + member.username + (member.joined ? '' : t(' · no answer yet')));
    row.querySelector('.follow').remove();
    if (collection.mine) {
      const out = make('button', 'quiet danger', t('Remove'));
      out.setAttribute('aria-label', t`Remove ${member.display_name} from this collection`);
      out.onclick = async () => {
        if (!await postOrToast(`/api/collections/${collection.id}/leave`, { username: member.username })) return;
        await reload();
        $('account-body').querySelector('.people-card input, .people-card button')?.focus({ preventScroll: true });
      };
      row.append(out);
    }
    return row;
  });
  const card = cardWith(...rows);
  card.classList.add('people-card');
  if (collection.mine) {
    const name = field(t('Username'));
    asTyped(name.input);
    Object.assign(name.input, { required: true, maxLength: 21 });
    addRule(name, t('They can save works here, and take out their own. The rest stays yours.'));
    card.append(makeForm('', [name], t('Invite'), async () => {
      await post(`/api/collections/${collection.id}/invite`, { username: name.input.value });
      await reload();
      [...$('account-body').querySelectorAll('.people-card input')].at(-1)?.focus({ preventScroll: true });
      toast(t('Invited: it’s in their news'));
    }));
    name.label.after(suggestNames(name.input, true));  // not in the label: it would be part of the name of the box
  }
  return sectionOf(t('Fill it together'), card);
}

function editCollection(collection, reload) {
  const details = make('details', 'edit-collection');
  details.append(make('summary', '', t('Edit collection')));
  const name = field(t('Name'), 'text', collection.name);
  const description = field(t('Description'), 'text', collection.description || '');
  const isPublic = publicField(Boolean(collection.public));
  name.input.maxLength = 60;
  name.input.required = true;
  description.input.maxLength = 300;
  for (const { input } of [name, description]) input.saved = input.value;  // see offerUnsaved()
  const all = [name, description, isPublic];
  const form = makeForm('', all, t('Save changes'), async () => {  // the summary is its title
    const was = stateOf(all);
    await post(`/api/collections/${collection.id}/edit`, {
      name: name.input.value, description: description.input.value, public: isPublic.input.checked,
    });
    const typing = saved(form, all, was);
    await Promise.all([refreshMe(), typing || reload()]);  // the Save menu shows the new name
    toast(t('Saved'));
  });
  const remove = make('button', 'quiet danger', t('Delete this collection'));
  remove.onclick = async () => {
    if (!confirm(t`Delete “${collection.name}” and everything in it? This cannot be undone.`)) return;
    if (!await postOrToast(`/api/collections/${collection.id}/delete`)) return;
    await refreshMe();
    details.remove();  // with what was typed in it: offerUnsaved() must not offer to go back to it
    showProfile(collection.username);
    toast(t`Deleted “${short(collection.name)}”`);
  };
  form.append(remove);
  details.append(form);
  return details;
}

// --- "Save" in the viewer ---

function fillSaveBox() {
  const chosen = $('save-to').value;
  if (!me) askName(false);  // else it stays: you may be typing a name when this refreshes
  $('save-box').hidden = !me || !$('new-collection').hidden;
  $('login-to-save').hidden = Boolean(me);
  const options = (me ? me.collections : []).map(collection => new Option(collection.name + (collection.owner ? ' · ' + collection.owner : ''), collection.id));
  $('save-to').replaceChildren(...options, new Option(t('+ New collection…'), 'new'));
  // the collection you used last time (this visit or the last one) comes first
  const remembered = chosen && chosen !== 'new' ? chosen : String(kept('lastCollection') || '');
  if (remembered && options.some(o => o.value === remembered)) $('save-to').value = remembered;
  else if (options.length) $('save-to').value = options[0].value;  // not on "+ New collection…"
  paintSave();
}

// Is the open work already in the chosen collection? Then the button says so, and removes it.
function isSavedHere(work) {
  return Boolean(me && work && me.saved[work.id]?.includes(Number($('save-to').value)));
}

// saved in a collection you share, by someone else
function isTheirs(work) {
  return isSavedHere(work) && me.not_yours.includes(`${work.id}/${$('save-to').value}`);
}

function paintSave() {
  const work = shown()[current];
  const saved = isSavedHere(work);
  $('save').textContent = saved ? t('Saved ✓') : t('Save');
  $('save').ariaPressed = saved ? 'true' : 'false';
  $('save').title = isTheirs(work) ? t('Someone else saved it here: only they or the owner can take it out') : saved ? t('Click to remove it from this collection (S)') : t('Save (S)');
  // "In: Prints, Waves": every collection of yours this work is already in
  const names = (me && work ? me.saved[work.id] || [] : [])
    .map(cid => me.collections.find(c => c.id === cid)?.name).filter(Boolean);
  $('saved-in').textContent = names.length ? t`In: ${names.join(', ')}` : '';
}

// "+ New collection…": the menu makes place for a name box; then make it and save the work in it
$('save-to').onchange = () => {
  if ($('save-to').value === 'new') return askName(true);
  keep('lastCollection', $('save-to').value);
  paintSave();
};

function askName(on) {
  $('new-collection').hidden = !on;
  $('save-box').hidden = on || !me;
  if (!on) return;
  // the first one ever: a name is ready, so saving is one tap (typing replaces it)
  if (!me.collections.length) $('new-name').value ||= t('Favorites');
  $('new-name').focus();
  $('new-name').select();
}

function closeName() {
  askName(false);
  fillSaveBox();  // the menu goes back to a real collection
}

$('new-collection').onsubmit = async event => {
  event.preventDefault();
  try {
    const { id } = await post('/api/collections', { name: $('new-name').value });
    $('new-name').value = '';
    keep('lastCollection', id);
    askName(false);
    await refreshMe();  // the menu has the new one now
    $('save-to').value = String(id);
    $('save').focus();
    $('save').click();
  } catch (problem) {
    toast(problem.message);
  }
};
// Esc: back to the menu, not out of the viewer
$('new-name').onkeydown = event => {
  if (event.key !== 'Escape' || event.isComposing) return;
  event.preventDefault();
  closeName();
  $('save-to').focus();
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
  if (isTheirs(work)) return toast($('save').title);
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
  if (message === LOGGED_OUT) action = { label: t('Log in'), run: logInAgain };
  if (message === OTHER_ACCOUNT) action = { label: t('Reload'), run: () => location.reload() };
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
  const host = document.fullscreenElement || document.querySelector('#viewer[open], #account[open]') || document.body;  // the viewer is on top
  host.append(box);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    if (calm.matches) return box.remove();
    box.animate({ opacity: 0 }, 250).finished.then(() => box.remove(), () => box.remove());
  }, action ? 10000 : 5000);  // more time to reach Undo
}

// log in, then back to the work or the page you were on
function logInAgain() {
  if ($('viewer').open) $('login-to-save').click();
  else showLogin(location.hash ? route : undefined);
}

let stayHere = false;          // the viewer closes to go somewhere else, not Back
// logged out in the viewer: log in (or change your mind), then come straight back to this work,
// with the collection it was in still under it
$('login-to-save').onclick = () => {
  const list = viewing;
  const position = current;
  const collection = $('account').open && pageShown.match(/^#collection\/(\d+)$/);
  let isBack = false;
  const back = async () => {
    if (isBack) return;
    isBack = true;
    if (collection) {
      await showCollection(Number(collection[1]));
      return $('account-body').querySelectorAll('.open-work')[position]?.click();
    }
    $('account').close();
    viewing = list;
    openWork(position);
  };
  stayHere = true;  // stay at this address: going Back would close the login page
  $('viewer').close();
  showLogin(back);
  // (pageShown: the browser's Back already took you to another page)
  $('account').addEventListener('close', () => pageShown || back(), { once: true });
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
  toast(t`You won't see “${short(work.title)}” again`, {
    label: t('Undo'),
    run: () => post('/api/unhide', { art_id: work.id }).then(() => toast(t('It can come back in your feed'))),
  });
};

$('account-button').onclick = () => (me ? showProfile(me.username) : showLogin());
$('account-close').onclick = () => $('account').close();

// the first box on the page with text you typed and didn't save
const unsavedBoxes = () => [...$('account-body').querySelectorAll('input, textarea')].filter(input => 'saved' in input && input.value !== input.saved);
const unsavedBox = () => unsavedBoxes()[0];

// the museum's name, with text you didn't save: like the X, with a way back to it. A new page would lose it
$('account-home').onclick = event => {
  if (!unsavedBox() || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  $('account').close();
};

// closing the tab or reloading with something half written, and no draft of it (only poems have one): the browser asks first
addEventListener('beforeunload', event => {
  if ($('account').open && unsavedBoxes().some(box => !isDraft(box)) || [...halfSaid.values()].some(({ text }) => text.trim()) || notesBlocked && someNoteWaits()) event.preventDefault();
});

// you left a page with text you typed and didn't save: a way back to it
function offerUnsaved() {
  if (unkept && me) {
    const [run, owner] = [unkept, me.username];
    unkept = null;
    return toast(t('You left without keeping these works'), { label: t('Keep'), run: () => me?.username === owner && run() });
  }
  const typed = unsavedBox();
  if (!typed || !me) return;
  const [hash, title, owner] = [pageShown, document.title.replace(' · Bleu Museum', ''), me.username];
  const parts = [...$('account-body').children];
  toast(isDraft(typed) ? t('Your draft is kept') : t('Your changes weren’t saved'), {
    label: t('Go back'),
    run: async () => {
      if (me?.username !== owner) return;  // someone else's account now
      showPage(hash, title, ...parts);
      for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);  // after Safari's scroll, see goDown()
      typed.scrollIntoView({ block: 'center' });
      typed.focus({ preventScroll: true });
    },
  });
}
// closing the account page: the address goes back to the plain gallery
$('account').addEventListener('close', () => {
  if ($('account').open) return;  // open again already: that page has the address and the tab now
  leavePage();
  pageHash = '';
  if ($('viewer').open) return;  // opening a work from a collection: the viewer has the address and the tab now
  offerUnsaved();
  // your new poem is there when you come back to the wall. Not if you were far down: you'd lose your place
  if (wallIsOld && scrollY < innerHeight) newSearch();
  wallIsOld = false;
  if (location.hash) history.pushState(null, '', location.pathname + location.search);
  setTitle();
});

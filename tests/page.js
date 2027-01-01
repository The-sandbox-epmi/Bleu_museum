// A visit to the site, played in a real browser. test_page.py adds this script to the page, after the others:
// it can use what they use (works, me, $…). What went wrong goes to the test with POST /test-done.

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

function check(what, ok) {
  if (!ok) wrong.push(what);
}

// a slow computer gets its time; what never comes ends the visit
// every message it shows, for when a step fails
const toasted = [];
{
  const show = toast;
  toast = (...args) => {
    toasted.push(`${Math.round(performance.now() / 100) / 10}s ${args[0]}`);
    return show(...args);
  };
}

async function until(what, test) {
  for (const end = Date.now() + 15000; Date.now() < end; await wait(20)) {
    if (await test()) return;
  }
  const screen = document.querySelector('dialog[open] #account-body') || document.body;
  throw new Error(`never happened: ${what} (at ${location.hash || 'the wall'}: “${screen.innerText.slice(0, 150).replace(/\s+/g, ' ')}”, now ${Math.round(performance.now() / 1000)}s, messages: ${toasted.slice(-4).join(' | ')})`);
}

// the work of the day changes: it comes on top of the others
const wall = () => [...document.querySelectorAll('#grid .work:not(.day) .label b')].map(title => title.textContent).sort().join(', ');
const card = title => [...document.querySelectorAll('#grid .work:not(.day)')].find(card => card.work.title === title);
const middle = element => { const box = element.getBoundingClientRect(); return box.left + box.width / 2; };

function set(id, value, event) {  // type or choose, like a person does
  $(id).value = value;
  $(id).dispatchEvent(new Event(event));
}

async function open(title) {
  card(title).click();
  await until(title + ' opens', () => $('viewer').open && $('work-title').textContent === title && !$('big-image').classList.contains('changing'));
}

async function back(what) {
  history.back();
  await until('Back closes ' + what, () => !document.querySelector('dialog[open]') && location.hash === '');
}

// a silent MP3 in the form: 40 pieces make a second
function chooseSound(form, name, pieces) {
  const mp3 = new Uint8Array(417 * pieces);
  for (let i = 0; i < mp3.length; i += 417) mp3.set([0xff, 0xfb, 0x90, 0], i);
  const files = new DataTransfer();
  files.items.add(new File([mp3], name, { type: 'audio/mpeg' }));
  const box = form.querySelector('[type=file]');
  box.files = files.files;
  box.dispatchEvent(new Event('change'));
}

// a recording on a bad line. They are not in the page, so they don't stop each other
async function badLines() {
  const said = [], realToast = toast;
  toast = (...args) => {
    said.push(args[0]);
    return realToast(...args);
  };
  const on = async (kind, line) => {
    const name = `${kind}-${visit}.mp3`;
    const go = line => fetch(`/line?${name}=${line}`);
    await go(line);
    const box = soundPlayer({ title: kind, file: 'line-' + name, seconds: 200 });
    const [sound, button, bar] = ['audio', 'button', 'input'].map(tag => box.querySelector(tag));
    sound.muted = true;
    const tries = [];
    sound.addEventListener('emptied', () => tries.push(sound.currentTime));
    return { box, sound, button, bar, go, tries, move: seconds => {
      bar.value = seconds;
      bar.dispatchEvent(new Event('change'));
    } };
  };
  const slow = async () => {
    const { sound, button, tries } = await on('slow', 'slow');
    button.click();
    await until('a slow sound', () => sound.currentTime > 0);
    await wait(6000);
    check(`a slow line is left alone: ${sound.currentTime}, ${tries.length} new tries`, sound.currentTime > 4 && !tries.length);
    sound.pause();
  };
  const lost = async line => {
    const { sound, button, go, move } = await on('lost-' + line, 'short');
    button.click();
    await until('it plays, before: ' + line, () => sound.currentTime > .3);
    await go(line);
    move(150);
    await until('it stops and says why, line ' + line, () => button.ariaLabel.startsWith('Play') && said.includes(SERVER_DOWN));
    said.length = 0;
    await go('good');
    button.click();
    const went = [];
    for (const event of ['play', 'playing', 'pause', 'waiting', 'stalled', 'error', 'emptied', 'loadedmetadata', 'seeked', 'canplay']) sound.addEventListener(event, () => went.push(event));
    await until(`one press, and it goes on from there, line ${line}`, () => !sound.paused && sound.currentTime > 150.3).catch(problem => {
      throw new Error(`${problem.message} ${JSON.stringify({ went, paused: sound.paused, at: sound.currentTime, ready: sound.readyState, network: sound.networkState, error: sound.error?.code })}`);
    });
    check(`from there: ${sound.currentTime}`, sound.currentTime < 155);
    sound.pause();
  };
  const gone = async () => {
    const { button } = await on('gone', 'gone');
    button.click();
    await until('it says that it is gone', () => said.includes('This recording is no longer here'));
  };
  const toTheEnd = async () => {
    const { sound, button, go, move } = await on('end', 'good');
    button.click();
    await until('it plays, before the end', () => sound.currentTime > .3);
    move(199);
    await until('the end', () => sound.ended);
    await go('cut');
    button.click();
    await wait(1500);
    if (sound.paused) {  // it had to ask the server again
      await go('good');
      button.click();
    }
    await until('after the end, one press starts it again', () => !sound.paused && sound.currentTime > .3 && sound.currentTime < 20);
    sound.pause();
  };
  const goneLater = async () => {
    const { sound, button, go, move } = await on('gone-later', 'short');
    button.click();
    await until('it plays, before it is deleted', () => sound.currentTime > .3);
    await go('gone');
    said.length = 0;
    move(150);
    await until('deleted while it plays: it says so', () => said.includes('This recording is no longer here'));
    check('and it stopped', button.ariaLabel.startsWith('Play'));
  };
  const loading = async () => {
    const { sound, button, bar, box, move } = await on('loading', 'slow');
    move(100);
    button.click();
    await wait(300);
    check('nothing said at once: ' + box.textContent, box.textContent === '1:40 / 3:20');
    await until('it says that it loads', () => box.querySelector('[role=status]').textContent === 'Loading…');
    const places = new Set();
    for (const end = Date.now() + 15000; sound.currentTime <= 100.1 && Date.now() < end; await wait(50)) places.add(Math.round(bar.value));
    check('the bar stays where you put it: ' + [...places], places.size === 1 && places.has(100));
    await until('no more "Loading"', () => box.textContent.startsWith('1:4') && !box.querySelector('[role=status]').textContent);
    sound.pause();
  };
  const oldPress = async () => {
    const { sound, button } = await on('old-press', 'silent');
    button.click();
    await wait(5500);  // the server was asked after 4, for 9 seconds at most
    button.click();
    button.click();
    await wait(8500);
    check('the answer to the first press does not stop the second', !sound.paused);
    sound.pause();
  };
  // cut while it plays, then you go to another one: the first doesn't come back
  const other = async () => {
    const [one, two] = [await on('one', 'short'), await on('two', 'good')];
    document.body.append(one.box, two.box);
    one.button.click();
    await until('the first plays', () => one.sound.currentTime > .3);
    one.sound.currentTime = 11;  // near the end of what came
    await one.go('cut');
    await wait(300);
    await one.go('silent');
    await until('the first is out of sound', () => one.sound.paused || one.sound.ended || one.box.querySelector('[role=status]').textContent);
    await wait(500);
    two.button.click();
    await until('the second plays', () => two.sound.currentTime > .3);
    await one.go('good');
    await wait(5000);
    check('the first stays silent, the second goes on', one.sound.paused && !two.sound.paused && two.sound.currentTime > 4);
    two.sound.pause();
    one.box.remove();
    two.box.remove();
  };
  const blink = async () => {
    const { sound, button, go } = await on('blink', 'cut');
    const real = window.fetch;
    window.fetch = async (url, ...rest) => {
      if (String(url).includes('line-blink')) await go('good');  // the line is back before the server is asked
      return real(url, ...rest);
    };
    said.length = 0;
    button.click();
    await until('cut at once, and back: it plays', () => sound.currentTime > .3);
    window.fetch = real;
    check('without a word: ' + said, !said.length);
    sound.pause();
  };
  await gone();
  await blink();
  await goneLater();
  await Promise.all([slow(), lost('silent'), oldPress()]);  // a browser has 6 connections: not all at once
  await Promise.all([lost('cut'), loading()]);
  await toTheEnd();
  await other();
  toast = realToast;
}

// two fingers move apart around the middle of a zoomed picture: it must stay in place. Then one finger moves it
function twoFingers() {
  const { left, top, width, height } = stage.getBoundingClientRect();
  const at = away => ({ clientX: left + width / 2 + away, clientY: top + height / 2 + away, bubbles: true, cancelable: true });
  const finger = (type, pointerId, away) => stage.dispatchEvent(new PointerEvent(type, { ...at(away), pointerId, pointerType: 'touch' }));
  const safari = (type, scale) => window.GestureEvent && stage.dispatchEvent(Object.assign(new MouseEvent(type, at(0)), { scale }));
  stage.setPointerCapture = () => {};  // only for real fingers
  setZoom(2);
  finger('pointerdown', 1, -20);
  finger('pointerdown', 2, 20);
  safari('gesturestart', 1);
  for (const away of [30, 40]) {
    finger('pointermove', 1, -away);
    finger('pointermove', 2, away);
    safari('gesturechange', away / 20);
  }
  check(`a pinch zooms where it is: ${[zoom, moveX, moveY]}`, Math.abs(zoom - 4) < .01 && Math.hypot(moveX, moveY) < 5);
  finger('pointerup', 1, -40);
  finger('pointerup', 2, 40);
  safari('gestureend', 2);
  finger('pointermove', 2, 90);
  check('after it, nothing moves', Math.hypot(moveX, moveY) < 5);
  finger('pointerdown', 3, 0);
  finger('pointermove', 3, 50);
  check('one finger moves the picture', Math.hypot(moveX, moveY) > 40);
  finger('lostpointercapture', 3, 50);
  resetZoom();
}

async function play() {
  // the address is a shared link to a work: it opens over the gallery
  await until('the linked work opens', () => $('viewer').open && $('work-title').textContent === 'Vase' && !$('big-image').classList.contains('changing'));
  toast('Hello');
  await until('a message is in the middle, under the picture', () => Math.abs(middle(document.querySelector('.toast')) - middle($('stage'))) < 2);
  $('lights').click();
  check('the lights go off', $('viewer-layout').classList.contains('lights-off'));
  $('close').click();
  await until('the viewer closes', () => !$('viewer').open && location.hash === '');

  await until('the wall has its pictures', () => document.querySelectorAll('#grid .work:not(.day) img.loaded').length === 4);
  await until('the work without one leaves it', () => wall() === 'Bowl, Sleeping cat, Two cats, Vase');
  await until('the page knows nobody is logged in', () => !$('account-button').classList.contains('asking'));

  set('search', 'cat', 'input');
  await until('the search finds the cats', () => wall() === 'Cat in the snow, Sleeping cat, Two cats');
  check('the address has the search', new URLSearchParams(location.search).get('q') === 'cat');

  // one work, the next one, and Back to the wall
  await open('Sleeping cat');
  check('the work has its address', location.hash === '#work/1');
  const makers = [...$('work-maker').querySelectorAll('button')].map(link => link.title);
  check('each maker is a link: ' + makers, makers.join('; ') === 'See more: Utagawa Kuniyoshi; See more: Hobbs, Brockunier and Company');
  twoFingers();
  await until('it has two views', () => $('other-views').children.length === 2);
  $('other-views').lastChild.click();
  await until('the other view shows', () => $('big-image').src.endsWith('?back'));
  check('"Full-size image" is the view you see', $('full-image').href === $('big-image').src);
  (works[0].id === 1 ? $('next') : $('previous')).click();
  await until('the other cat', () => $('work-title').textContent === 'Two cats' && location.hash === '#work/2');
  await back('the viewer');
  await until('the keyboard is at the work you ended on', () => document.activeElement === card('Two cats'));
  set('search', '', 'input');
  await until('everything is back', () => document.querySelectorAll('#grid .work:not(.day) img.loaded').length === 4);

  // a work opened before the answer to what you typed: it stays, with its neighbours
  await open('Sleeping cat');
  newSearch();
  check('a search leaves the open work alone', shown()[current]?.id === 1);
  await until('the search behind it is done', () => works.length && !loading);
  await back('the viewer over a search');
  await until('the wall has the new search', () => shown() === works);  // the viewer's close event comes a moment later
  await until('the wall is drawn', () => document.querySelectorAll('#grid .work:not(.day) img.loaded').length === 4);

  // the slideshow, closed while it asks for its first picture: it must not come back by itself, picture or not
  const first = works.find(work => !work.gone);
  const known = await first.images;
  for (const late of [known, { small: '', large: '', extra: [] }]) {
    let answer;
    first.images = new Promise(resolve => { answer = resolve; });
    $('start-slideshow').click();
    check('the slideshow is on', $('viewer').open && slideTimer);
    check('its X is in the corner, out of the caption', $('close').parentElement === $('viewer-layout'));
    $('close').click();
    await until('the slideshow closes', () => !$('viewer').open && location.hash === '');
    answer(late);
    await wait(100);
    check('a closed slideshow stays closed', !slideTimer && !$('viewer').open);
    check('the X is back in the toolbar', $('play').nextElementSibling === $('close'));
  }
  first.images = Promise.resolve(known);

  // an audio guide: Listen in the slideshow reads this work, then the next one, until Stop
  if (window.speechSynthesis) {
    const ownSpeech = Object.getOwnPropertyDescriptor(window, 'speechSynthesis');
    const read = [];
    Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: { getVoices: () => [{ name: 'Samantha', lang: 'en-US', localService: true }], cancel() {}, speak: sentence => read.push(sentence.text) } });
    $('start-slideshow').click();
    showText({ ...first, about: 'About one.' });
    check('the slideshow is silent until you press Listen', !read.length && !$('listen').hidden);
    $('listen').click();
    showText({ ...first, about: 'About two.' });
    check('the audio guide goes on with the next work', read.join() === 'About one.,About two.' && $('listen').textContent.trim() === 'Stop');
    $('listen').click();
    showText({ ...first, about: 'About three.' });
    check('Stop ends it', read.length === 2 && $('listen').textContent.trim() === 'Listen');
    $('listen').focus();
    showText({ ...first, about: '' });
    check('no text, no Listen: the keyboard goes to the button beside it', $('listen').hidden && document.activeElement === $('play'));
    $('close').click();
    await until('the slideshow closes again', () => !$('viewer').open && location.hash === '');
    if (ownSpeech) Object.defineProperty(window, 'speechSynthesis', ownSpeech);
    else delete window.speechSynthesis;
  }

  // a picture that never comes: said in the middle of its plate, which keeps its size
  const failed = card('Bowl');
  const frame = failed.querySelector('.frame');
  frame.replaceChildren();
  frame.style.aspectRatio = '';  // never seen: its shape isn't known
  failed.tries = 2;
  failed.work.images = Promise.reject(new Error('no answer'));
  await showCardImage(failed);
  const words = document.createRange();
  words.selectNodeContents(frame.firstChild);
  const [plate, said] = [frame.getBoundingClientRect(), words.getBoundingClientRect()];
  check('a failed picture says so', frame.textContent === 'Image did not load');
  check('in the middle of a plate', plate.height > plate.width && Math.abs(plate.top + plate.bottom - said.top - said.bottom) < 4);

  // an account
  $('account-button').click();
  const form = $('account-body').querySelector('form');
  form.querySelector('.show-password').click();
  const [name, password] = form.querySelectorAll('input');
  [...form.querySelectorAll('button')].find(button => button.textContent.startsWith('New here')).click();
  name.value = visit;
  password.value = 'a long pass phrase';
  form.requestSubmit();
  await until('the new account is logged in', () => me?.username === visit && $('account-button').textContent === visit);
  await until('its profile opens', () => location.hash === '#user/' + visit);
  $('account-close').click();
  await until('the profile closes', () => !$('account').open && location.hash === '');
  location.hash = '#user/' + visit.toUpperCase();
  await until('a link with other capitals opens it too', () => $('account').open && location.hash === '#user/' + visit);
  await back('the profile');

  // a card's shape before its picture is here: from the size of a flat work only
  const guesses = ['28 13/16 × 36 3/4 in. (73.2 × 93.4 cm)', '5 x 9 in. (12 cm x 24 cm)', '(28.4 x 36.7 x 28.9 cm)', '(28 cm × 36 cm × 9 cm)',
    'Diam. 9 in. (23.8 cm)', '(5 × 0 cm)', ''].map(dimensions => shapeOf({ id: -1, dimensions })?.toFixed(2));
  check('shapes: ' + guesses, guesses.join() === '0.78,0.50,,,,,');

  // the first save makes a collection
  await open('Sleeping cat');
  const key = new KeyboardEvent('keydown', { key: 's', bubbles: true, cancelable: true });
  $('next').dispatchEvent(key);
  check('the S that saves isn’t typed into the name', key.defaultPrevented);
  check('a name is ready', $('new-name').value === 'Favorites');
  $('new-collection').requestSubmit();
  await until('the work is saved', () => $('save').textContent === 'Saved ✓');
  await until('the server has it', () => !saving.size);
  const mine = await getJSON('/api/me');
  check('saved on the server', mine.saved[1]?.length === 1);
  await back('the viewer');

  // a photo kept as PNG, over the limit: it goes up as JPEG. A small PNG stays one
  const picture = (width, height = width) => new Promise(done => {
    const canvas = Object.assign(make('canvas'), { width, height });
    const noise = new ImageData(width, height);
    for (let i = 0; i < noise.data.length; i += 65536) crypto.getRandomValues(noise.data.subarray(i, i + 65536));
    for (let i = 3; i < noise.data.length; i += 4) noise.data[i] = 255;
    canvas.getContext('2d').putImageData(noise, 0, 0);
    canvas.toBlob(blob => done(new File([blob], width + '.png', { type: 'image/png' })));
  });
  const id = mine.collections[0].id;
  const files = [await picture(1500), await picture(20)];
  check('the big one is over the limit', files[0].size > MAX_PICTURE);
  await showCollection(id);
  $('account-body').querySelector('.dropzone').add(files);
  await until('the pictures are in', () => document.querySelector('.toast')?.textContent === '2 pictures added');
  const kinds = (await getJSON('/api/collections/' + id)).items.filter(item => item.type === 'pic').map(item => item.filename.split('.')[1]);
  check('as JPEG and PNG: ' + kinds, kinds.join() === 'jpg,png');
  await until('the collection shows them', () => [...document.querySelectorAll('.mini img')].filter(image => image.naturalWidth).length === 3);
  const edit = $('account-body').querySelector('.edit-collection form');
  check('"Delete this collection" only deletes: ' + edit.querySelector('.danger').type, edit.querySelector('.danger').type === 'button');
  const { avatar } = await postPicture('/api/avatar', await picture(1600, 900));
  const face = await loadPicture('/uploads/' + avatar);
  check(`a wide profile picture is small, and fills its circle: ${face?.naturalWidth} x ${face?.naturalHeight}`, face?.naturalWidth === 683 && face.naturalHeight === FACE_SIDE);
  await back('the collection');

  // the profile: a favorite artist and a poem, without a reload
  await until('the collection is closed for good', () => document.title === 'Bleu Museum');  // its close event comes a moment later
  location.hash = '#user/' + visit;
  await until('the profile has its forms', () => $('account-body').querySelectorAll('.add').length === 7);
  const adds = [...$('account-body').querySelectorAll('.add')];
  for (const add of adds.slice(0, 2)) {
    add.click();
    const stop = () => [...$('account-body').querySelectorAll('.can-close button')].at(-1);
    stop().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    check('Escape closes only the form', add.isConnected && $('account').open);
    add.click();
    check('Cancel closes the form of ' + add.textContent, !add.isConnected && (stop().click(), add.isConnected && document.activeElement === add && !$('account-body').querySelector('.can-close')));
  }
  // a song that goes with a work: on the profile, next to the work, and gone with Undo in reach
  adds.find(button => button.textContent === '+ Song').click();
  const song = $('account-body').querySelector('form:has(.more-fields)');
  song.querySelector('input').value = '<i>La mer</i>';
  song.querySelector('.more-fields').open = true;
  const songLink = song.querySelector('[inputmode=url]'), addSong = song.querySelector('[type=submit]');
  songLink.value = 'ftp://example.com';
  addSong.focus();
  song.requestSubmit();
  await until('a bad link is refused', () => song.querySelector('.error').textContent && !addSong.disabled);
  check('the keyboard is still on the button', document.activeElement === addSong);  // or Escape closes everything
  songLink.value = 'www.example.com/la-mer';
  song.querySelector('[type=search]').value = 'vase';
  song.querySelector('[type=search]').dispatchEvent(new Event('input'));
  await until('works for the song', () => song.querySelector('.work-choices button'));
  song.querySelector('.work-choices button').click();
  song.requestSubmit();
  await until('the song is there', () => $('account-body').querySelector('.thing b')?.textContent === '<i>La mer</i>');
  const link = $('account-body').querySelector('.thing a');
  check('its link says where it goes: ' + link?.textContent, link?.textContent === 'Listen on example.com' && link.href === 'https://www.example.com/la-mer' && link.rel.includes('noopener'));
  check('it has its work', $('account-body').querySelector('.thing .goes-with button')?.textContent === 'Vase');
  const tools = () => $('account-body').querySelector('.thing .danger').checkVisibility();
  const toolsBefore = tools();
  $('account-body').querySelector('[aria-label="Edit your music and books"]').click();
  check('Edit shows Edit and Delete on each row', !toolsBefore && tools());
  $('account-body').querySelector('[aria-label="Done with your music and books"]').click();
  check('Done hides them again', !tools());
  check('the form is a button again', adds.every(add => add.isConnected));
  // from a work, the same forms on their own page. A recording goes with its file, half a second of silent MP3
  const shelfOf4 = async kind => (await getJSON('/api/work/4/shelf')).filter(thing => thing.kind === kind && thing.username === visit);
  for (const kind of ['song', 'recording']) {
    location.hash = `#add/${kind}/4`;
    const adding = () => $('account-body').querySelector('form:has(.more-fields)');
    await until('the page to add a ' + kind, () => $('account-body').querySelector('h2')?.textContent === 'Add a ' + kind && adding());
    if (kind === 'recording') {
      chooseSound(adding(), 'My_waves.mp3', 20);
      check('the file gives the title', [...adding().querySelectorAll('input')].some(input => input.value === 'My waves'));
    } else adding().querySelector('input').value = 'Waves';
    adding().requestSubmit();
    await until(`the ${kind} goes with the work`, async () => (await shelfOf4(kind)).length === 1);
    await until('its page is gone', () => !location.hash.startsWith('#add'));
    const [{ id, file }] = await shelfOf4(kind);
    if (file) check('its sound is there', (await fetch('/uploads/' + file)).status === 200);
    await post(`/api/shelf/${id}/delete`);
  }
  location.hash = '#user/' + visit;
  await until('back on the profile', () => $('account-body').querySelector('.thing b')?.textContent === '<i>La mer</i>');
  // Escape while a recording is on its way: the form closes, not the profile, and nothing arrives
  const [realConfirm, onProfile] = [window.confirm, async () => (await getJSON('/api/profile/' + visit)).shelf.length];
  const wereThere = await onProfile();
  window.confirm = () => true;
  [...$('account-body').querySelectorAll('.add')].find(button => button.textContent === '+ Recording').click();
  const sending = $('account-body').querySelector('form:has([type=file])');
  chooseSound(sending, 'Too_long.mp3', 30000);
  sending.requestSubmit();
  await wait(300);
  check('it says so while it goes: ' + sending.textContent, sending.textContent.includes('Sending…'));
  check('the keyboard is still in the form', sending.contains(document.activeElement));
  document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  check('only the form is gone', !sending.isConnected && $('account').open);
  await wait(3000);
  check('the recording did not arrive', await onProfile() === wereThere && $('account-body').querySelectorAll('.sound').length === 0);
  // Cancel once all of it has gone, and the line is cut for a moment: the page asks again to delete it
  const realPost = post;
  let deletes = 0;
  post = async (...args) => {
    if (args[0].endsWith('/delete') && !deletes++) throw new Error(SERVER_DOWN);
    const answer = await realPost(...args);
    if (args[0] === '/api/recordings') await wait(1500);
    return answer;
  };
  [...$('account-body').querySelectorAll('.add')].find(button => button.textContent === '+ Recording').click();
  const late = $('account-body').querySelector('form:has([type=file])');
  chooseSound(late, 'Too_late.mp3', 20);
  late.requestSubmit();
  await until('all of it has gone', () => late.textContent.includes('100%'));
  [...late.querySelectorAll('button')].find(button => button.textContent === 'Cancel').click();
  await until('a second try to delete it', () => deletes === 2);
  post = realPost;
  await until('it did not stay', async () => await onProfile() === wereThere);
  window.confirm = realConfirm;
  // a long story: only its start beside the work, with a way on; all of it in the form, and after Cancel
  const { id: storyId } = await post('/api/poems', { title: 'Long', body: 'word '.repeat(250) + 'END', kind: 'story', public: true, art_id: 8 });
  $('account').close();
  await until('closed, to see the story', () => document.title === 'Bleu Museum' && !loading);
  location.hash = '#work/8';
  await until('its start is beside the work', () => $('viewer').open && $('work-poems').textContent.includes('Long'));
  await until('and "Read it all"', () => [...$('work-poems').querySelectorAll('button')].some(button => button.textContent === 'Read it all'));
  check('it says it goes on', $('work-poems').querySelector('.verses').textContent.endsWith('…'));
  $('close').click();
  await until('the viewer is closed again', () => !$('viewer').open && !loading && document.title === 'Bleu Museum');  // the title: its close event came. Late, it would undo the profile's
  location.hash = '#user/' + visit;
  const longCard = () => [...$('account-body').querySelectorAll('details.poem')].find(card => card.textContent.includes('Long'));
  await until('the story is on the profile, cut', () => longCard() && !longCard().textContent.includes('END'));
  longCard().querySelector('.edit').click();
  await until('the form has all of it', () => $('account-body').querySelector('.poem-form textarea')?.value.endsWith('END'));
  [...$('account-body').querySelectorAll('.poem-form button')].find(button => button.textContent === 'Cancel').click();
  check('and so has the page, after Cancel', longCard().textContent.includes('END'));
  await post(`/api/poems/${storyId}/delete`);
  $('account').close();
  await until('closed, without the story', () => document.title === 'Bleu Museum' && !loading);
  location.hash = '#user/' + visit;
  await until('the profile, as before', () => $('account-body').querySelector('.thing b') && !longCard());
  // our player, with the sound of the browser behind it: no controls of its own, and the arrows move in it
  const player = soundPlayer({ title: 'Waves', file: 'none.mp3' });
  const [heard, bar] = [player.querySelector('audio'), player.querySelector('input')];
  check('a sound whose length is known is not asked for', !soundPlayer({ title: 'Waves', file: 'none.mp3', seconds: 75 }).querySelector('audio').src);
  check('the player has names', player.querySelector('button').ariaLabel === 'Play Waves' && bar.ariaLabel === 'Position in Waves' && !heard.controls);
  Object.defineProperties(heard, { duration: { value: 75 }, currentTime: { value: 0, writable: true }, readyState: { value: 1 } });
  heard.dispatchEvent(new Event('loadedmetadata'));
  check('it says how long it is: ' + player.textContent, player.textContent === '1:15' && !bar.disabled);
  bar.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', cancelable: true }));
  if (visit === 'computer') await badLines();  // 25 seconds, the same in both
  check('an arrow key moves 5 seconds: ' + player.textContent, heard.currentTime === 5 && player.textContent === '0:05 / 1:15');
  check('anyone sees it next to the work', (await getJSON('/api/work/3/shelf')).filter(thing => thing.username === visit).length === 1);
  // a second song, half changed, while the first is deleted: what you typed stays. Then Undo, in the same place
  await post('/api/shelf', { kind: 'song', title: 'Clair de lune' });
  $('account').close();
  await until('closed, to see the second song', () => document.title === 'Bleu Museum' && !loading);
  location.hash = '#work/3';  // its row stays in the closed viewer
  await until('the song beside its work', () => $('work-shelf').textContent.includes('<i>La mer</i>'));
  $('close').click();
  await until('the work is closed', () => !$('viewer').open && location.hash === '' && !loading);
  location.hash = '#user/' + visit;
  const songs = () => [...$('account-body').querySelectorAll('.thing b')].map(title => title.textContent).join();
  await until('two songs', () => songs() === 'Clair de lune,<i>La mer</i>');
  check('the song is still in the closed work too', $('work-shelf').querySelector('#' + $('account-body').querySelector('.shelf').lastChild.id));
  $('account-body').querySelector('.shelf').lastChild.querySelector('.edit').click();
  const here = $('account-body').querySelector('.shelf form');
  check('one press opens the form here, not in the work behind', here);
  [...here?.querySelectorAll('button') || []].find(button => button.textContent === 'Cancel').click();
  $('account-body').querySelector('.thing .edit').click();
  const half = $('account-body').querySelector('.shelf form input');
  half.value = 'Clair de l';
  $('account-body').querySelector('.thing .danger').click();
  await until('the song is gone', () => !$('account-body').querySelector('.thing'));
  check('the form is still there, with its text', half.isConnected && half.value === 'Clair de l');
  document.querySelector('.toast button').click();
  await until('the song is back', () => songs() === '<i>La mer</i>');
  check('after the other one, where it was', $('account-body').querySelector('.shelf').lastChild.matches('.thing'));
  half.value = half.saved;
  half.form.querySelector('.quiet[type=button]:last-child').click();
  check('Cancel puts its row back', songs() === 'Clair de lune,<i>La mer</i>');
  // a row that doesn't change never leaves the page, or a recording in it would stop
  const [stays, left] = [$('account-body').querySelector('.shelf').lastChild, []];
  const leaving = new MutationObserver(changes => left.push(...changes.flatMap(change => [...change.removedNodes])));
  leaving.observe($('account-body').querySelector('.shelf'), { childList: true });
  [...$('account-body').querySelectorAll('.add')].find(button => button.textContent === '+ Song').click();
  const third = $('account-body').querySelector('.adds form');
  third.querySelector('input').value = 'Third';
  third.requestSubmit();
  await until('a third song', () => songs() === 'Third,Clair de lune,<i>La mer</i>');
  $('account-body').querySelector('.thing .danger').click();
  await until('and gone', () => songs() === 'Clair de lune,<i>La mer</i>');
  await wait(0);
  check('the last row never moved', stays.isConnected && left.length > 0 && !left.includes(stays));
  leaving.disconnect();
  adds.splice(0, adds.length, ...$('account-body').querySelectorAll('.add'));

  adds.find(button => button.textContent.includes('artist')).click();
  const artist = $('account-body').querySelector('input[list=artist-names]');
  artist.value = 'Hokusai';
  artist.form.requestSubmit();
  await until('the artist is there', () => $('account-body').querySelector('.artist b')?.textContent === 'Hokusai');
  // a second one: moved to the first place, removed, and Undo puts it back there
  artist.value = 'Rodin';
  artist.form.requestSubmit();
  const artists = () => [...$('account-body').querySelectorAll('.artist b')].map(name => name.textContent).join();
  await until('two artists', () => artists() === 'Hokusai,Rodin');
  $('account-body').querySelectorAll('.move-artist')[1].firstChild.click();
  check('it moved to the first place', artists() === 'Rodin,Hokusai');
  $('account-body').querySelector('.remove-artist').click();
  await until('it is removed', () => artists() === 'Hokusai');
  [...document.querySelectorAll('.toast button')].find(button => button.textContent === 'Undo').click();
  await until('Undo puts it back in its place', () => artists() === 'Rodin,Hokusai');
  const stats = () => $('account-body').querySelector('.stats').textContent;
  const jump = [...$('account-body').querySelectorAll('.stats button')].at(-1);
  if (jump) {
    jump.click();
    check('a count takes you to its part: ' + document.activeElement.textContent, document.activeElement.matches('h3'));
  }
  check('each part of the profile has one card: ' + $('account-body').querySelectorAll('section > .card').length, [...$('account-body').querySelectorAll('section:not(:has(.taste))')].every(part => part.querySelectorAll('.card').length === 1));
  check('the count follows: ' + stats(), stats().endsWith('2 artists2 songs') && !/(^|\D)0 /.test(stats()));
  await until('the server has that order', async () => (await getJSON('/api/profile/' + visit)).artists?.map(({ name }) => name).join() === 'Rodin,Hokusai');
  const newPoem = adds.find(button => button.textContent.includes('poem'));
  newPoem.click();
  $('account-body').querySelector('.poem-form input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  check('Escape closes only the poem’s form', newPoem.isConnected && !$('account-body').querySelector('.poem-form') && $('account').open);
  newPoem.click();
  const poem = $('account-body').querySelector('.poem-form');
  check('you start in its title', document.activeElement === poem.querySelector('input:not([type=search])'));
  const search = poem.querySelector('input[type=search]');
  search.value = 'sword';
  search.dispatchEvent(new Event('input'));
  await until('works to choose from', () => poem.querySelector('.work-choices button')?.textContent.startsWith('Sword'));
  poem.querySelector('.work-choices button').click();
  check('the work is chosen: ' + poem.querySelector('.poem-about')?.textContent, poem.querySelector('.poem-about')?.textContent === 'SwordRemove');
  check('then you write the title', document.activeElement === poem.querySelector('input[type=text]'));
  poem.querySelector('input[type=text]').value = '<b>Blue</b>';
  poem.querySelector('textarea').value = 'The sea\n  the sky';
  // a work opened over it, and something saved there: the poem you're writing stays
  $('account-body').querySelector('.recent-work').click();
  await until('a work over the profile', () => $('viewer').open);
  saveCount++;
  $('close').click();  // not Back: that one never asked for the profile again
  await until('the viewer is gone', () => !$('viewer').open && location.hash === '#user/' + visit);
  await new Promise(done => setTimeout(done, 300));  // a profile asked for again would be here by now
  check('the poem you were writing is still there', poem.isConnected);
  poem.requestSubmit();
  await until('the poem is there', () => $('account-body').querySelector('.poem p')?.textContent === 'The sea\n  the sky');
  check('its title is text, not HTML', $('account-body').querySelector('.poem summary').firstChild.textContent === '<b>Blue</b>');
  await back('the profile, with a poem');

  // a haiku about a work: beside it on the wall at once, and in the viewer
  await until('the page is closed for good', () => document.title === 'Bleu Museum');  // its close event comes a moment later
  location.hash = '#write/3/Haïku';
  await until('the poem form', () => $('account-body').querySelector('.poem-form select'));
  const haiku = $('account-body').querySelector('.poem-form');
  check('the link chose the haiku', haiku.querySelector('select').value === 'haiku');
  haiku.querySelector('select').dispatchEvent(new Event('change'));
  haiku.querySelector('input').value = 'Pond of ' + visit;
  haiku.querySelector('textarea').value = 'An old silent pond\nA frog jumps into the pond\nSplash! Silence again';
  haiku.querySelector('textarea').dispatchEvent(new Event('input'));
  check('the form counts: ' + haiku.textContent, haiku.textContent.includes('3 of 3 lines · about 5, 7, 5 syllables'));
  // the draft: kept while you type (not on the tablet, which blocks storage), gone once the poem is added
  const draft = () => draftsOf(visit)[3]?.title;
  if (kept('drafts')) check('the draft is kept', draft() === 'Pond of ' + visit && !draftsOf('someone_else')[3]);
  // your session ends meanwhile (you logged out in another tab): what you type is still kept
  const writer = me;
  me = null;
  haiku.querySelector('input').value = 'Pond of ' + visit;
  haiku.querySelector('input').dispatchEvent(new Event('input'));
  me = writer;
  haiku.requestSubmit();
  await until('the haiku has its page', () => $('account-body').querySelector('.poem-page')?.textContent.includes('Haiku by'));
  check('no draft once it is added', !draft());
  await until('it is beside its work on the wall', () => card('Vase')?.querySelector('.card-poem'));
  await back('the haiku');
  await until('the haiku is closed for good, and the wall has it', () => document.title === 'Bleu Museum' && !loading);
  await open('Vase');
  $('write').click();
  check('Add has its six choices, in sight', $('add-menu').children.length === 6 && $('add-menu').offsetHeight > 200 && document.activeElement === $('add-menu').firstChild);
  $('add-menu').firstChild.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  check('Escape closes only the menu', $('add-menu').hidden && $('viewer').open && document.activeElement === $('write'));
  await until('it is in the viewer', () => !$('work-poems').hidden);
  [...$('work-poems').children].at(-1).matches('button') && $('work-poems').lastChild.click();
  [...$('work-poems').querySelectorAll('article > button')].find(button => button.textContent === 'Pond of ' + visit).click();
  await until('its page opens', () => $('account').open && location.hash.startsWith('#poem/') && $('account-body').querySelector('.poem-page') && document.title.startsWith('Pond'));
  check('a French poem gets a French voice', voiceOf('La mer s’endort\nsous le ciel d’hiver') === 'fr-FR' && voiceOf('A frog jumps into the pond') === 'en-US');
  const arabic = versesOf({ kind: 'free', body: 'البحر يعرف اسمي،' });
  $('account-body').append(arabic);
  check('an Arabic poem starts on the right, with an Arabic voice', getComputedStyle(arabic).direction === 'rtl' && voiceOf(arabic.textContent) === 'ar');
  check('a Japanese voice, a Chinese one', voiceOf('古池や蛙飛びこむ') === 'ja' && voiceOf('床前明月光') === 'zh');
  check('no syllables counted in Arabic', progressOf('haiku', 'البحر\nالليل') === '2 of 3 lines' && progressOf('haiku', 'l’été').includes('syllables'));
  const syllables = (lang, words) => words.split(' ').map(word => syllablesIn(word, lang)).join('');
  check('syllables in French', syllables('fr-FR', 'été liberté feuilles océan poème soleil l’eau étoiles cœur tombent dorment pleurent souvent doucement accident') === '231322121111233');
  check('and in verse', ['La neige tombe sans bruit', 'les roses ont froid', 'le vent, la mer', 'des pays', 'elles tombent une à une'].map(line => versesCount(line, 'fr-FR')).join() === '5–7,4–5,4,3,5–7' && versesCount('the rose falls', 'en-US') === 3);
  check('syllables in English', syllables('en-US', 'leaves loved wanted roses little poem quiet sea station idea') === '1122222123');
  check('a double count is explained', progressOf('haiku', 'La neige tombe sans bruit').endsWith('5–7 syllables (spoken\u00a0/\u00a0in\u00a0verse)') && progressOf('haiku', 'le vent').endsWith('2 syllables'));
  arabic.remove();
  const verses = $('account-body').querySelector('.poem-page .verses');
  const poster = await createImageBitmap(await posterOf({ title: 'Pond', kind: 'haiku', display_name: 'V' }, verses));
  check(`its picture is a portrait: ${poster.width} x ${poster.height}`, poster.width === 1080 && poster.height === 1350);
  const alexandrines = 'D’une femme inconnue, et que j’aime, et qui m’aime,\n'.repeat(14).trim();
  const tall = await createImageBitmap(await posterOf({ title: 'Mon rêve', kind: 'sonnet', display_name: 'V' }, versesOf({ kind: 'sonnet', body: alexandrines })));
  check(`a sonnet's lines don't break in its picture: ${tall.height} high`, tall.height < 1600);
  const long = await posterOf({ title: 'Long', kind: 'free', display_name: 'V' }, versesOf({ kind: 'free', body: 'la\n'.repeat(400) })).catch(problem => problem.message);
  check('a very long one says so', long === 'This poem is too long for one picture');
  $('account-body').querySelector('.other-poems .next').click();
  await until('on to the poem before it', () => $('account-body').querySelector('.poem-page h2')?.textContent === '<b>Blue</b>');
  $('account-body').querySelector('.poem-page').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
  await until('and back to the haiku, with the arrow key', () => $('account-body').querySelector('.poem-page h2')?.textContent === 'Pond of ' + visit);
  history.go(-3);  // each poem was a step
  await until('Back to the work', () => $('viewer').open && location.hash === '#work/3');
  $('viewer').close();
  await until('the gallery', () => !document.querySelector('dialog[open]') && location.hash === '');

  // phones: the chosen filters beside the Filters button, one press takes one off
  const chosen = () => [...$('chosen').children].map(button => button.textContent).join();
  $('sort').value = 'old';
  $('sort').onchange();
  check('the order is shown: ' + chosen(), chosen().endsWith('Oldest first'));
  $('chosen').lastChild.click();
  check('one press, and it is gone', $('sort').value === 'best' && !chosen().includes('Oldest'));

  // the poems, one press away
  $('poems-only').click();
  check('Poems shows the works with a poem', $('sort').value === 'poems' && isOn($('poems-only')) && !isOn($('highlights')));
  $('for-you').click();
  check('For you takes its place', $('sort').value === 'foryou' && isOn($('for-you')) && !isOn($('poems-only')));
  $('for-you').click();
  check('and back', $('sort').value === 'best' && !isOn($('for-you')) && !isOn($('poems-only')) && isOn($('highlights')));

  $('sort').value = 'old';
  $('poems-only').click();
  $('poems-only').click();
  check('Poems off: the order from before is back', $('sort').value === 'old');
  $('sort').value = 'best';
  $('sort').onchange();

  // the Met's dates in French
  for (const [date, french] of Object.entries({
    '1860s–70s': 'années 1860–70',
    'ca. late 1st millennium BCE': 'vers la fin du 1er millénaire av. J.-C.',
    'Second quarter of the 5th century BCE': '2e quart du 5e siècle av. J.-C.',
    'second half of the 1790s': '2e moitié des années 1790',
    'before 16th century': 'avant le 16e siècle',
    'April 1, 1860': '1er avril 1860',
    'early to mid-16th century': 'du début au milieu du 16e siècle',
    '300 BCE–CE 400': '300 av. J.-C.–400 apr. J.-C.',
    'late 1400s': 'fin du 15e siècle',
    'ca. first half of the 10th century': 'vers la 1re moitié du 10e siècle',
    'a rainy day in 1860': 'a rainy day in 1860',
  })) check(date + ' in French: ' + dateText(date, 'fr'), dateText(date, 'fr') === french);

  draftsOf(undefined);  // nobody logged in and no draft: it must not break

  // easy reading: one press, and one more to go back
  const letters = () => getComputedStyle(document.documentElement).getPropertyValue('--serif');
  const logo = () => getComputedStyle($('site-name')).fontFamily;
  const oldLogo = logo();
  const before = letters();
  $('easy').click();
  check('easy reading changes the letters', letters() !== before && isOn($('easy')));
  check('but not the logo', logo() === oldLogo && oldLogo.includes('Cormorant'));
  $('easy').click();
  check('and back', letters() === before && !isOn($('easy')));

  // Settings: a change you didn't save, a page that isn't there, and "Go back"
  showSettings();
  const senders = [...document.querySelectorAll('form')].map(form => [...form.elements].filter(box => box.type === 'submit').length);
  check('each form has one button that sends it: ' + senders, senders.every(count => count === 1));
  $('account-body').querySelector('form input').value = 'Half a new na';
  location.hash = '#user/nobody_here';
  await until('nobody there', () => document.title.startsWith('Not found'));
  document.querySelector('.toast button').click();
  await until('"Go back" goes back', () => location.hash === '#settings');
  check('the tab has the right name again: ' + document.title, document.title.startsWith('Settings'));
  showProfile(visit);
  await until('the profile, from Settings', () => location.hash === '#user/' + visit);
  document.querySelector('.toast')?.remove();
  $('account').close();

  // a search for a name: the person and their poem, above the art
  set('search', visit, 'input');
  await until('the person is found', () => $('people').querySelector('.person')?.textContent.includes('@' + visit));
  check('with their poem', [...$('people').querySelectorAll('.poem-link')].some(poem => poem.textContent === 'Pond of ' + visit + 'An old silent pondHaiku'));
  $('people').querySelector('.person').click();
  await until('their profile opens', () => location.hash === '#user/' + visit && $('account').open);
  await back('the profile found by name');
  await until('it is closed for good', () => document.title === 'Bleu Museum');
  set('search', '', 'input');
  await until('nobody is left above the art', () => $('people').hidden && !loading && works.length);

  // not among the highlights: it looks everywhere by itself, until the search is cleared
  set('search', 'sword', 'input');
  await until('the sword is found', () => wall() === 'Sword' && !loading);
  check('highlights are off', !isOn($('highlights')));
  check('the address is only the word', location.search === '?q=sword');
  set('search', 'cat', 'input');
  await until('the cats, the highlights first', () => !loading && wall().includes('Cat in the snow'));
  check('no other cat goes before a highlight: ' + wall(), works.every((work, i) => !i || !work.highlight || works[i - 1].highlight) && works[0].highlight);
  check('it says so', $('count').textContent.endsWith('highlights first'));
  $('highlights').click();
  await until('only the highlights, if you ask', () => !loading && !wall().includes('Cat in the snow') && location.search === '?q=cat&hl=1');
  $('highlights').click();
  await until('and all of them again', () => !loading && wall().includes('Cat in the snow'));
  set('search', '', 'input');
  await until('nothing is asked', () => !loading);
  if (!isOn($('highlights'))) $('highlights').click();
  set('search', 'sword', 'input');
  await until('the sword again', () => wall() === 'Sword' && !loading);
  $('poems-only').click();
  await until('the poem about the sword', () => !loading && location.search === '?q=sword&sort=poems' && wall() === 'Sword');
  set('search', '', 'input');
  await until('all the poems, not only the highlights', () => !loading && works.length > 1 && !isOn($('highlights')));
  $('poems-only').click();
  await until('back on the wall of highlights', () => !loading && works.length);
  check('the highlights are on again', isOn($('highlights')));
  set('search', 'sword', 'input');
  await until('the sword, once more', () => wall() === 'Sword' && !loading);
  set('search', '', 'input');
  await until('the highlights are back', () => isOn($('highlights')) && !loading && works.length > 1);
  $('sort').value = 'poems:haiku';
  $('sort').dispatchEvent(new Event('change'));
  await until('only works with a haiku', () => wall() === 'Vase' && !loading);
  set('sort', 'poems:sonnet', 'change');
  await until('no sonnet yet', () => $('message').textContent.startsWith('No poem like this yet'));

  // the feed: from everything, not only the highlights
  set('sort', 'foryou', 'change');
  await until('the feed has the cat outside the highlights', () => wall().includes('Cat in the snow') && !loading);
  check('it says why', card('Cat in the snow').querySelector('.reason')?.textContent.startsWith('Because you like'));
  check('a poem is beside its work', card('Vase').querySelector('.card-poem .verses').textContent.startsWith('An old silent pond\nA frog'));
  scrollTo(0, 1e6);  // the last page comes when you get there
  await until('its end says that is everything', () => $('message').textContent === 'That’s everything.');
  $('highlights').click();
  await until('only its highlights', () => !loading && !wall().includes('Cat in the snow'));
  scrollTo(0, 1e6);
  await until('its end says that is every highlight', () => $('message').textContent.startsWith('That’s every highlight.'));

  // log out, a wrong password, and in again
  $('account-button').click();
  await until('the profile is back', () => $('account-body').querySelector('.profile-actions button'));
  $('account-body').querySelector('.profile-actions button').click();
  [...$('account-body').querySelectorAll('.session-buttons button')].find(button => button.textContent === 'Log out').click();
  await until('logged out', () => !me && $('account-button').textContent === 'Log in' && document.querySelector('.toast')?.textContent === 'Logged out');
  // Settings still open when the session ends: this answer is an error, and must not replace the page
  let asked = '';
  HTMLAnchorElement.prototype.click = function () { asked = this.pathname + ' ' + this.hasAttribute('download'); };
  exportButton().click();
  await until('no download for someone logged out', () => document.querySelector('.toast')?.textContent.includes(LOGGED_OUT));
  check('nothing was asked', !asked);
  delete HTMLAnchorElement.prototype.click;
  const login = $('account-body').querySelector('form');
  const [user, secret] = login.querySelectorAll('input');
  user.value = visit;
  secret.value = 'not my password';
  secret.focus();
  login.requestSubmit();
  await until('a wrong password is refused', () => login.querySelector('.error').textContent);
  check('nobody is logged in', !me);
  check('the wrong password is ready to type again, not ' + document.activeElement.outerHTML.slice(0, 60), document.activeElement === secret && secret.selectionEnd - secret.selectionStart === secret.value.length);
  secret.value = 'a long pass phrase';
  login.requestSubmit();
  await until('the right one works', () => me?.username === visit);

  // someone else's favorite artists: a star to make one yours, none on your own profile or logged out
  const stars = (mine, who) => {
    const was = me;
    me = who;
    const section = artistSection({ mine, artists: [{ name: 'Rodin', works: 0 }, { name: 'Degas', works: 0 }] });
    me = was;
    return [...section.querySelectorAll('.star')].map(star => star.ariaPressed).join();
  };
  check('a star on the artists of others', stars(false, { artists: ['Rodin'] }) === 'true,false' && !stars(true, { artists: [] }) && !stars(false, null));

  // the voice that reads: a natural one if there is one, never a joke voice, and a private poem stays on this computer
  const voices = [['Zarvox', 'en-US', true], ['Samantha', 'en-US', true], ['Google 日本語', 'ja-JP', false], ['Google US English', 'en-US', false], ['Google français', 'fr-FR', false], ['Thomas (Enhanced)', 'fr-FR', true]]
    .map(([name, lang, localService]) => ({ name, lang, localService }));
  const ownVoices = Object.getOwnPropertyDescriptor(window, 'speechSynthesis');
  Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: { getVoices: () => voices } });
  const voice = (...asked) => naturalVoice(...asked)?.name;
  check('the most natural voice', voice('en-US') === 'Google US English' && voice('fr-FR') === 'Thomas (Enhanced)' && voice('ar') === undefined);
  check('a private poem: a voice of this device or none, never the choice of the browser', voice('en-US', true) === 'Samantha' && naturalVoice('ja', true) === undefined);
  voices[1].voiceURI = 'sam';
  const voicesBefore = listening.voices;
  listening.voices = { en: 'sam' };
  check('the voice you chose comes first', voice('en-US') === 'Samantha' && voice('fr-FR') === 'Thomas (Enhanced)');
  listening.voices = voicesBefore;
  check('short years and centuries are said in full', sayable('1200–50, 1704–9, 1200–30 BCE, 27 BCE–14 CE, 1868–ca. 1870', 'en-US') === '1200 to 1250, 1704 to 1709, 1200 to 30 BCE, 27 BCE to 14 CE, 1868 to circa 1870'
    && sayable('late 15th–early 16th century, late 6th/early 5th century, 690 AH/1291 CE', 'en-US') === 'late 15th to early 16th century, late 6th or early 5th century, 690 AH, 1291 CE');
  check('years are said, not only shown', sayable('Van Gogh (1853–1890), ca. 1889', 'en-US') === 'Van Gogh (1853 to 1890), circa 1889' && sayable('1853–1890', 'fr-FR') === '1853 à 1890');
  voices.length = 0;
  check('no list of voices yet: nothing for a private poem', naturalVoice('en-US', true) === undefined && naturalVoice('en-US') === null);
  if (ownVoices) Object.defineProperty(window, 'speechSynthesis', ownVoices);
  else delete window.speechSynthesis;

  const thisYear = new Date().getFullYear();
  check('the year only when it is another one', shortDate(`${thisYear - 1}-06-15 12:00:00`).includes(thisYear - 1) && !shortDate(`${thisYear}-06-15 12:00:00`).includes(thisYear));

  // a draft shows on the profile of who wrote it, never on another account's (the tablet blocks storage: no drafts)
  const linesOn = username => poemSection({ mine: true, username, poems: [] }).querySelectorAll('.draft').length;
  keepDraft(visit, 'profile', { title: 'Half', body: 'x', kind: 'free', public: true, art: null });
  if (kept('drafts')) check('your draft shows', linesOn(visit) === 1);
  check('not on the profile of another account', linesOn('someone_else') === 0);
  keepDraft(visit, 'profile', null);

  // a long list of poems (the newest first, as the server sends them) starts with ten
  const many = poemSection({ mine: false, username: 'many', poems: Array.from({ length: 30 }, (_, i) => ({ id: 30 - i, title: 'Poem ' + i, likes: 0, body: 'x', kind: 'free', public: 1 })) });
  check('ten poems first', many.querySelectorAll('.poem').length === 10);
  many.querySelector('.card > .more').click();
  check('then all of them, in order', [...many.querySelectorAll('.poem summary')].map(title => title.firstChild.textContent).join() === Array.from({ length: 30 }, (_, id) => 'Poem ' + id).join());

  // a new password ends the other sessions: the list of devices says so at once
  await post('/api/login', { username: visit, password: 'a long pass phrase' });
  showSettings();
  const devices = () => $('account-body').querySelectorAll('.session-list:not(.activity-list) li').length;
  await until('two devices', () => devices() === 2);
  // Back to a collection: the same work at the same height, though its pictures' heights weren't known yet
  await showCollection(id);
  await until('the collection has works', () => $('account-body').querySelectorAll('.mini').length > 1);
  await goDown({ top: 60, key: null });
  const seen = placeNow();
  await goDown({ ...seen, top: 1 });  // as if everything above were 59px shorter
  const top = [...$('account-body').querySelectorAll('.mini')].find(card => keyOf(card.work) === seen.key).getBoundingClientRect().top;  // not placeNow(): its neighbour may be as high
  check(`the work is back where it was: ${top} for ${seen.at}`, Math.abs(top - seen.at) < 2);
  showSettings();
  await until('Settings again', () => devices() === 2);

  // Back to a page: where you were on it. Opened again: at its top
  $('account').scrollTop = 300;
  await showProfile(visit);
  check('a page opens at its top', $('account').scrollTop === 0);
  history.back();
  await until('Back to the same place in Settings', () => location.hash === '#settings' && $('account').scrollTop === 300);
  await until('two devices again', () => devices() === 2);
  const change = $('account-body').querySelector('input[autocomplete=new-password]').form;
  const [old, fresh] = change.querySelectorAll('input');
  const bio = $('account-body').querySelector('textarea'), send = change.querySelector('[type=submit]');
  old.value = 'a long pass phrase';
  fresh.value = 'password123';  // too easy: refused, and not one of the 5 tries a minute that the two visits share
  change.requestSubmit();
  bio.focus();
  await until('an easy password is refused', () => change.querySelector('.error').textContent && !send.disabled);
  check('what you type in the bio meanwhile stays in the bio', document.activeElement === bio);
  fresh.value = 'another pass phrase';
  send.focus();
  for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);  // Safari scrolls to it a frame later
  change.requestSubmit();
  $('account').scrollTop = 0;
  await until('one device', () => devices() === 1 && !send.disabled);
  check('the page stays where you scrolled it meanwhile', $('account').scrollTop === 0);
  // the answers come late, and you don't wait for them
  const realFetch = window.fetch;
  window.fetch = async (url, options) => {
    const answer = await realFetch(url, options);
    if (options?.method === 'POST') await wait(700);
    return answer;
  };
  old.value = 'not this one';
  fresh.value = 'password123';
  old.focus();
  change.requestSubmit();
  old.value = 'another pass';
  await until('the late refusal', () => change.querySelector('.error').textContent && !send.disabled);
  check('the password you retype is not selected', old.selectionStart === old.selectionEnd && old.value === 'another pass');
  old.value = fresh.value = '';
  bio.value = 'One';
  bio.form.requestSubmit();
  bio.value = 'One two';
  await until('the bio is saved', () => bio.saved === 'One' && !bio.form.querySelector('[type=submit]').disabled);
  await wait(300);
  check('what you typed since is still there', bio.isConnected && bio.value === 'One two' && $('account').open && location.hash === '#settings');
  bio.form.requestSubmit();
  $('account').close();
  await until('saved after you left', () => bio.saved === 'One two' && !bio.form.querySelector('[type=submit]').disabled);
  await wait(300);
  check('a late save leaves you where you are', !$('account').open && location.hash === '');
  await showProfile(visit);
  [...$('account-body').querySelectorAll('.add')].find(button => button.textContent === '+ New poem').click();
  const lines = $('account-body').querySelector('.poem-form'), [heading, stanza] = lines.querySelectorAll('input:not([type=checkbox]), textarea');
  heading.value = 'Typed on';
  stanza.value = 'First';
  lines.requestSubmit();
  stanza.value = 'First, second';
  lines.querySelector('[type=checkbox]').checked = false;
  await until('the poem is saved, the form changes it from now on', () => lines.querySelector('[type=submit]').textContent === 'Save changes' && !lines.querySelector('[type=submit]').disabled);
  check('the new words are still there', lines.isConnected && stanza.value === 'First, second');
  lines.requestSubmit();
  await until('the whole poem', () => !lines.isConnected);
  const typedOn = (await getJSON('/api/profile/' + visit)).poems.filter(poem => poem.title === 'Typed on');
  check('one poem, with all its words', typedOn.length === 1 && typedOn[0].body === 'First, second' && !typedOn[0].public);
  await post(`/api/poems/${typedOn[0]?.id}/delete`);
  {
    // the same in the other forms: the first press saves the start, the form stays with the rest
    const typeOn = async (form, change, what) => {
      const send = form.querySelector('[type=submit]');
      form.requestSubmit();
      change();
      await until(what + ': saved, and still open', () => form.isConnected && send.textContent === 'Save changes' && !send.disabled);
      form.requestSubmit();
      await until(what + ': closed', () => !form.isConnected);
    };
    const addNew = text => [...$('account-body').querySelectorAll('.add')].find(button => button.textContent === text).click();
    await showProfile(visit);
    addNew('+ Song');
    const late = $('account-body').querySelector('form:has(.more-fields)'), [lateTitle, lateMaker] = late.querySelectorAll('input');
    lateTitle.value = 'Late song';
    await typeOn(late, () => { lateMaker.value = 'Late singer'; }, 'a song');
    const lateSongs = (await getJSON('/api/profile/' + visit)).shelf.filter(thing => thing.title === 'Late song');
    check('one song, with its singer', lateSongs.length === 1 && lateSongs[0].maker === 'Late singer');
    await post(`/api/shelf/${lateSongs[0]?.id}/delete`);
    const names = $('account-body').querySelector('input[list=artist-names]') || (addNew('+ Add an artist'), $('account-body').querySelector('input[list=artist-names]'));
    names.value = 'Zzyzx';
    names.form.requestSubmit();
    names.value = 'The next one';
    await until('the artist is added', () => $('account-body').textContent.includes('Zzyzx') && !names.form.querySelector('[type=submit]').disabled);
    check('the next name is still there', names.value === 'The next one');
    names.value = '';
    await post('/api/artists/remove', { name: 'Zzyzx' });
    await showProfile(visit);
    addNew('+ New collection');
    const fresher = [...$('account-body').querySelectorAll('form')].find(form => form.querySelector('[type=submit]').textContent === 'Create');
    fresher.querySelector('input').value = 'Late shelf';
    await typeOn(fresher, () => { fresher.querySelectorAll('input')[1].value = 'Its story'; }, 'a collection');
    await until('its page', () => location.hash.startsWith('#collection/') && $('account-body').textContent.includes('Its story'));
    const lateId = location.hash.split('/')[1];
    const settings = [...$('account-body').querySelectorAll('form')].find(form => form.querySelector('[type=submit]').textContent === 'Save changes');
    settings.querySelector('input').value = 'Later shelf';
    settings.requestSubmit();
    settings.querySelectorAll('input')[1].value = 'Its whole story';
    await until('the new name is saved', () => settings.querySelector('input').saved === 'Later shelf' && !settings.querySelector('[type=submit]').disabled);
    check('its words are still there', settings.isConnected && settings.querySelectorAll('input')[1].value === 'Its whole story');
    settings.requestSubmit();
    await until('both are saved', () => !settings.isConnected && $('account-body').textContent.includes('Its whole story'));
    await post(`/api/collections/${lateId}/delete`);
    await refreshMe();
    const talk = document.body.appendChild(make('div'));
    fillComments(talk, '/api/work/8/comments', { count: 0, comments: [] }, '');
    const say = talk.querySelector('textarea');
    say.value = 'One.';
    say.form.requestSubmit();
    say.value = 'One. Two';
    await until('the comment is there', () => talk.querySelector('li') && !say.form.querySelector('[type=submit]').disabled);
    check('the next words are still in the box: ' + say.value, say.value === 'Two' && talk.querySelector('li p').textContent === 'One.');
    say.value = '';
    say.oninput();
    talk.remove();
  }
  window.fetch = realFetch;
  await showProfile(visit);
  // Safari can run app.js before style.css is there: no gap between the columns yet, but the works
  const bare = document.body.appendChild(make('div'));
  let drawn = true;
  try { makeWall(bare).add([]); } catch { drawn = false; }
  bare.remove();
  check('the wall draws before its styles are there', drawn);
  // an empty collection: you see it, a visitor doesn't
  await post('/api/collections', { name: 'Empty shelf', public: true });
  const shelf = () => $('account-body').querySelector('.collections')?.textContent.includes('Empty shelf') === true;
  await showProfile(visit);
  check('you see your empty collection', shelf());
  // logged out from another device: your profile says so, instead of showing you a visitor's view
  await fetch('/api/logout', { method: 'POST' });
  await showProfile(visit);
  check('a visitor does not see an empty collection', !shelf() && $('account').open);
  check('it says you were logged out', !me && document.querySelector('.toast')?.textContent.startsWith(LOGGED_OUT));
  // someone else likes a poem, and finds it again on their own profile
  const fan = visit.slice(0, 17) + 'fan';
  await showProfile(visit);
  $('account-body').querySelector('.poem .like').click();  // logged out: the login asks who you are, then the like counts
  const join = () => $('account-body').querySelector('form');
  await until('the login', () => join()?.querySelector('[type=password]'));
  [...join().querySelectorAll('button')].find(button => button.textContent.startsWith('New here')).click();
  join().querySelector('input').value = fan;
  join().querySelector('[type=password]').value = 'a long pass phrase';
  join().requestSubmit();
  await until('liked, once logged in', () => me?.username === fan && $('account-body').querySelector('.poem .like')?.ariaPressed === 'true');
  const heart = $('account-body').querySelector('.poem .like');
  heart.click();
  await until('not any more', () => heart.ariaPressed === 'false' && heart.textContent === '' && !heart.disabled);
  heart.click();
  await until('one like', () => heart.ariaPressed === 'true' && heart.textContent === '1' && !heart.disabled);
  // they follow the writer: the writer's things are on the Following wall
  const follow = () => $('account-body').querySelector('.profile-actions .follow');
  follow().click();
  await until('followed', () => follow().classList.contains('on') && $('account-body').querySelector('.joined').textContent.includes('1 follower'));
  $('account').close();
  await until('closed', () => location.hash === '');
  $('following').click();
  await until('what they made is there', () => $('count').textContent === 'From the people you follow' && $('grid').children.length);
  check('only what they made', [...$('grid').children].every(card => card.classList.contains('made') || card.work.poem));
  await showProfile(fan);
  const people = () => $('account-body').querySelector('.people-card');
  check('they are in your list', people().textContent.includes('@' + visit));
  people().querySelector('.follow').click();
  await until('not followed any more', () => people().querySelector('.follow').textContent === 'Follow');
  // a log out: not one of their cards stays for the next person here
  people().querySelector('.follow').click();
  await until('followed again', () => people().querySelector('.follow').classList.contains('on'));
  $('account').close();
  await until('closed', () => location.hash === '');
  await until('their things again', () => $('grid').children.length && !$('grid').classList.contains('stale'));
  check('no highlights here', $('highlights').disabled);
  await fetch('/api/logout', { method: 'POST' });
  await refreshMe();
  await until('nothing left on the wall', () => !$('grid').children.length && $('message').querySelector('button')?.textContent === 'Log in');
  await post('/api/login', { username: fan, password: 'a long pass phrase' });
  await refreshMe();
  await until('and back with you', () => $('grid').children.length);
  await post('/api/people/' + visit + '/unfollow');
  newSearch();
  await until('nothing there now', () => !$('grid').children.length && $('message').querySelector('h2')?.textContent === 'Nothing here yet');
  $('following').click();
  await until('the wall is back', () => $('sort').value === 'best' && $('grid').children.length);
  await showProfile(fan);
  check('it is in the poems you like', $('account-body').querySelectorAll('.liked-poem').length === 1);
  $('account-body').querySelector('.liked-poem').click();
  await until('its page', () => $('account-body').querySelector('.poem-page'));
  check('the arrow goes back to your list', $('account-body').querySelector('.back').textContent === 'Your profile');
  // a comment by the writer, after theirs: it's in their news, once
  await until('its comments first', () => $('account-body').querySelector('.poem-comments form'));
  const firstTalk = $('account-body').querySelector('.poem-comments');
  firstTalk.querySelector('textarea').value = 'First';
  firstTalk.querySelector('form').requestSubmit();
  await until('said', () => firstTalk.querySelector('.comments li'));
  const spoken = location.hash.match(/\d+/)[0];
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: visit, password: 'another pass phrase' });
  await refreshMe();
  await post(`/api/poems/${spoken}/comments`, { body: 'Thank you' });
  await refreshMe();
  check('the writer has news: ' + me.news, me.news >= 2 && $('account-button').querySelector('.badge').textContent === String(me.news));
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: fan, password: 'a long pass phrase' });
  await refreshMe();
  check('an answer is news', me.news === 1);
  await showProfile(fan);
  const news = $('account-body').querySelector('.news-row');
  check('with its words: ' + news.textContent, news.textContent.includes('Thank you') && news.querySelector('.dot') && !$('account-button').querySelector('.badge'));
  news.click();
  await until('its poem again', () => $('account-body').querySelectorAll('.poem-comments .comments li').length === 2);
  await until('read', async () => (await getJSON('/api/me')).news === 0);
  await post(`/api/comments/${(await getJSON(`/api/poems/${spoken}/comments`)).comments[0].id}/delete`);
  await showPoem(Number(spoken));
  await until('one left', () => $('account-body').querySelectorAll('.poem-comments .comments li').length === 1);
  // a comment points at a spot: with the mouse, then the arrow keys, and anyone can go and see it
  {
    $('account').close();
    await until('the wall, before the spot', () => !$('account').open && document.title === 'Bleu Museum' && location.hash === '' && !loading);
    const shot = Promise.resolve({ small: '/icon.png', large: '/icon.png', extra: [] });
    viewing = [{ ...works[0], images: shot }];
    openWork(0);
    await until('its comments', () => document.querySelector('#work-comments .point') && $('big-image').naturalWidth && !$('big-image').classList.contains('changing'));
    document.querySelector('#work-comments .point').click();
    await until('the ring is there', () => !$('spot').hidden && document.activeElement === $('spot'));
    const frame = $('stage').getBoundingClientRect(), [wide] = artSize();
    const at = { bubbles: true, clientX: frame.left + frame.width / 2 + wide / 4, clientY: frame.top + frame.height / 2 };
    $('stage').dispatchEvent(new PointerEvent('pointerdown', at));
    $('stage').dispatchEvent(new MouseEvent('click', at));
    check('the ring went where you pressed', Math.abs(spot[0] - 750) < 3 && Math.abs(spot[1] - 500) < 3);
    $('spot').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
    check('an arrow moves it', spot[1] > 515 && current === 0);
    $('spot').click();
    check('then on to the words', document.activeElement.matches('#work-comments textarea'));
    document.activeElement.value = 'Look here, ' + visit;
    document.querySelector('#work-comments form').requestSubmit();
    await until('it is said', () => [...document.querySelectorAll('#work-comments li')].some(row => row.textContent.includes('Look here, ' + visit)));
    check('no ring left', $('spot').hidden);
    const see = [...document.querySelectorAll('#work-comments .see-spot')].at(-1);
    see.click();
    await until('it takes you there', () => !$('spot').hidden && $('spot').disabled && zoom === 2.5);
    check('the button hides it now', see.textContent === 'Hide the spot');
    see.click();
    await until('hidden', () => $('spot').hidden && see.textContent === 'See the spot');
    check('and the whole picture is back', zoom === 1);
    setZoom(3, -200, -200);  // you look at a corner: a new ring starts there
    const inSight = () => { const [ring, all] = [$('spot'), $('stage')].map(part => part.getBoundingClientRect()); return ring.left + 22 >= all.left - 1 && ring.right - 22 <= all.right + 1 && ring.top + 22 >= all.top - 1 && ring.bottom - 22 <= all.bottom + 1; };
    // yours, and someone else's in between; Escape only ends the placing
    document.querySelector('#work-comments .point:not([hidden])').click();
    await until('yours again', () => document.activeElement === $('spot'));
    await until('where you look', inSight);
    for (let i = 0; i < 9; i++) $('spot').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', shiftKey: true, bubbles: true, cancelable: true }));
    await until('the ring stays on the stage', () => zoom > 2 && $('spot').getBoundingClientRect().right - 22 <= $('stage').getBoundingClientRect().right + 1);  // once the picture has glided
    $('viewer').dispatchEvent(new Event('cancel', { cancelable: true }));
    check('Escape ends the placing only', $('viewer').open && !spotMoved && !$('spot').hidden);
    see.click();
    await until('theirs', () => $('spot').disabled && see.textContent === 'Hide the spot');
    document.querySelector('#work-comments textarea').blur();
    document.querySelector('#work-comments textarea').focus();
    check('yours comes back with the words', spot[0] === 1000);
    [...document.querySelectorAll('#work-comments .point')].find(button => button.textContent === 'Remove the spot').click();
    check('taken away', $('spot').hidden);
    // asked before the picture is here: it waits
    resetZoom();
    $('big-image').removeAttribute('src');
    lookAt([250, 250]);
    check('no zoom without a picture', $('spot').hidden && moveX === 0);
    $('big-image').src = '/icon.png';
    await until('then it goes there', () => !$('spot').hidden && zoom === 2.5 && Number.isFinite(moveX));
    closeViewer();
    await until('closed after the spot', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
  }

  // "@someone": their name comes as you type, and is a link once it's said
  {
    openWork(0);
    await until('the box for a comment', () => document.querySelector('#work-comments textarea') && !$('work-comments').hidden);
    const box = document.querySelector('#work-comments textarea');
    box.value = 'Hello @' + visit.slice(0, 5);
    box.setSelectionRange(99, 99);
    box.dispatchEvent(new Event('input'));
    const offered = () => [...document.querySelectorAll('.names button')].some(pick => pick.textContent.includes('@' + visit));
    await until('who it may be', offered);
    check('a screen reader hears how many', /^\d+ (person|people)$/.test(box.closest('form').querySelector('.sr-only').textContent));
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    check('Escape closes the list only', !offered() && $('viewer').open);
    box.dispatchEvent(new Event('input'));
    await until('who it may be, again', offered);
    box.setSelectionRange(2, 2);  // the cursor went away: the name still goes where "@" was
    [...document.querySelectorAll('.names button')].find(pick => pick.textContent.includes('@' + visit)).click();
    check('the name is written', box.value === `Hello @${visit} ` && !document.querySelector('.names button'));
    document.querySelector('#work-comments form').requestSubmit();
    await until('it is a link', () => [...document.querySelectorAll('#work-comments .named')].some(link => link.textContent === '@' + visit));
    closeViewer();
    await until('closed after the name', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
  }

  // answer yourself, change it, and take it all away
  {
    openWork(0);
    const talk = () => $('work-comments');
    await until('the comment is there again', () => !talk().hidden && [...talk().querySelectorAll('.named')].some(link => link.textContent === '@' + visit));
    const mine = [...talk().querySelectorAll('.comments:not(.answers) > li')].at(-1).dataset.id;
    const row = () => talk().querySelector(`li[data-id="${mine}"]`);
    const heading = () => talk().querySelector('h3').textContent;
    const before = heading();
    check('no heart to press on your own', !row().querySelector('button.like'));
    row().querySelector('.answer').click();
    let box = row().querySelector('.small textarea');
    check('the keyboard is in the box', document.activeElement === box);
    box.value = 'An answer';
    box.dispatchEvent(new Event('input'));
    closeViewer();
    await until('closed with an answer begun', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
    openWork(0);
    await until('your answer waited', () => !talk().hidden && row()?.querySelector('.small textarea')?.value === 'An answer');
    row().querySelector('.small').requestSubmit();
    await until('the answer is under it', () => row().querySelector('.answers li p')?.textContent === 'An answer');
    check('counted too', heading() !== before);
    await until('and has the keyboard', () => document.activeElement === row().querySelector('.answers .answer'));
    const workHere = Number(location.hash.split('/')[1]);
    for (let n = 1; n < 5; n++) await post(`/api/work/${workHere}/comments`, { body: 'Answer ' + n, answers: Number(mine) });
    newsOf = null;
    closeViewer();
    await until('closed with five answers', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
    openTold({ comment: Number(row()?.querySelector('.answers li').dataset.id), first: Number(mine), art_id: workHere });  // like a line of the news
    await until('the news takes you to the answer', () => row()?.querySelectorAll('.answers li').length === 5 && document.activeElement === row().querySelector('.answers .who button'));
    check('and the viewer stays in place', $('viewer').scrollTop === 0);
    await until('in sight', () => { const { top, bottom } = document.activeElement.getBoundingClientRect(); return top >= 0 && bottom <= innerHeight; });
    closeViewer();
    await until('closed after the news', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
    openWork(0);
    await until('only the last three', () => !talk().hidden && row()?.querySelectorAll('.answers li').length === 3);
    row().querySelector('button.more').click();
    await until('all of them', () => row().querySelectorAll('.answers li').length === 5);
    halfSaid.set(`/api/work/${workHere}/comments#answer${mine}`, { by: 'someone else', text: 'theirs' });
    row().querySelector('.answer').click();
    check('not the words of the account before', row().querySelector('.small textarea').value === '');
    row().querySelector('.small .quiet[type=button]:last-child').click();
    row().querySelector('.answers .edit').click();
    box = row().querySelector('.answers .small textarea');
    box.value = 'A better answer';
    row().querySelector('.answers .small').requestSubmit();
    await until('changed', () => row().querySelector('.answers li p')?.textContent === 'A better answer');
    check('it says so', row().querySelector('.answers .who').textContent.includes('edited'));
    const ask = window.confirm;
    window.confirm = question => question.includes('its answers');
    [...row().querySelectorAll(':scope > div > .soft button')].find(button => button.textContent === 'Delete').click();
    await until('gone with its answer', () => !row());
    window.confirm = ask;
    closeViewer();
    await until('closed after the answers', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
  }

  // your year
  await showYear(new Date().getFullYear());
  check('no wider than the screen', $('account').scrollWidth <= $('account').clientWidth);
  check('your year counts', document.querySelectorAll('.year .numbers li').length > 1);

  // the visit with voices: hear it, pause, go on, and a line that hangs doesn't stop it
  $('account').close();
  await until('the wall, before the visit', () => !$('account').open && document.title === 'Bleu Museum' && location.hash === '' && !loading);
  const icon = Promise.resolve({ small: '/icon.png', large: '/icon.png', extra: [] });  // one of the test's works has no picture
  const voiceFile = `line-voice-${visit}.mp3`;
  viewing = [{ ...works[0], room: 'Blue', images: icon, voice: { file: voiceFile, display_name: 'Bob' } }, { ...works[1], images: icon, gone: false }];
  const teller = $('voice');  // the site's <audio>
  teller.muted = true;  // Firefox and Safari: a script may only play a muted sound. The page turns the sound on: not here
  Object.defineProperty(teller, 'muted', { configurable: true, get: () => false, set() {} });
  VOICE_PATIENCE = 3;
  await fetch(`/line?voice-${visit}.mp3=good`);
  openWork(0);
  startSlideshow();
  check('the name of the room on the picture, and above the title', !$('room-sign').hidden && $('room-sign').textContent === 'Blue' && $('in-room').textContent === 'In the room “Blue”');
  await until('Bob is heard', () => !teller.paused && !teller.muted && teller.currentTime > .3 && $('told-by').textContent === 'Bob tells you about it');
  $('play').click();
  check('pause stops him', teller.paused && $('told-by').hidden);
  const bobAt = teller.currentTime;
  $('play').click();
  await until('he goes on from there', () => !teller.paused && teller.currentTime > bobAt);
  check('not from the start, nor the next work', teller.currentTime < bobAt + 5 && current === 0);
  $('listen').hidden || $('listen').click();
  check('Listen stops him', $('listen').hidden || teller.paused && $('told-by').hidden);
  hush();
  closeViewer();
  await until('the visit is over', () => !$('viewer').open && teller.paused && document.title === 'Bleu Museum' && location.hash === '');
  await fetch(`/line?voice2-${visit}.mp3=silent`);
  viewing = [{ ...works[0], images: icon, voice: { file: `line-voice2-${visit}.mp3`, display_name: null } }, { ...works[1], images: icon, gone: false }];
  openWork(0);
  startSlideshow();
  await until('a silent line: the next work', () => current === 1);
  closeViewer();
  await until('closed after the visit', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
  delete teller.muted;
  // night, then day again
  $('night').click();
  check('dark letters turn light', isNight() && getComputedStyle(document.body).color === 'rgb(242, 242, 244)');
  $('night').click();
  check('and back', !isNight() && kept('night') === null);
  // they answer the work of the day: its card knows it without a reload
  await post('/api/work/8/comments', { body: 'A helmet for a day' });
  await refreshDay();
  check('who was first', !$('grid').querySelector('.day') || $('grid').querySelector('.day .reason').textContent.endsWith('was the first here to answer it'));
  let packed = '';
  HTMLAnchorElement.prototype.click = function () { packed = this.pathname + ' ' + this.hasAttribute('download'); };
  exportButton().click();
  await until('"Download my data" is a download', () => packed === '/api/export true');
  delete HTMLAnchorElement.prototype.click;
  // an artist's room, from a work and back; and the detail of the day, to find
  {
    await openLinkedWork(1);
    await until('its maker', () => $('work-maker').querySelector('button'));
    $('work-maker').querySelector('button').click();
    await until('their room', () => location.hash === '#artist/Utagawa%20Kuniyoshi' && $('account-body').querySelector('.artist-wall button'));
    check('the same name', $('account-body').querySelector('.artist-room h2').textContent === 'Utagawa Kuniyoshi');
    const { works } = await getJSON('/api/artist?name=Utagawa%20Kuniyoshi');
    $('account-close').click();
    await until('out of the room', () => !$('account').open);
    if ($('viewer').open) closeViewer();
    await until('the wall again', () => !$('viewer').open && !$('account').open && location.hash === '');
    showDetail({ art_id: works[0].id, work: works[0], spot: [300, 600], text: 'There', display_name: visit, comment: 0, first: 0 });
    $('see-detail').click();
    await until('the hunt', () => !$('hunt').hidden && document.activeElement === $('spot'));
    moveSpot(500, 20);
    check('the bar makes room', $('hunt').classList.contains('low'));
    moveSpot(310, 590);
    $('spot').click();
    check('the keyboard is still there', document.activeElement === $('work-title'));
    check('found', $('hunt').textContent.includes('You found it!') && String(spot) === '300,600');
    closeViewer();
    await until('the hunt is over', () => !$('viewer').open && location.hash === '');
    $('see-detail').click();
    await until('again', () => !$('hunt').hidden);
    $('hunt').querySelector('button:last-child').click();
    await until('shown', () => $('hunt').textContent.includes('Here it is'));
    closeViewer();
    await until('closed after the hunt', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
    showDetail(null);
  }
  // from a work to others, Back one at a time, and out in one go
  {
    await showProfile(visit);
    const under = location.hash;
    leavePage();
    await openLinkedWork(1);
    await onToWork(2);
    await onToWork(7);
    check('the keyboard is at its name', document.activeElement === $('work-title') && location.hash === '#work/7');
    history.back();
    await until('the work before', () => location.hash === '#work/2' && shown()[current]?.id === 2);
    await onToWork(7);
    closeViewer();
    await until('the page under them', () => !$('viewer').open && location.hash === under);
    $('account').close();
    await until('closed after the works', () => !$('account').open && location.hash === '');
  }
  // three spots: all of them at once, then one, and an answer that points too
  {
    openWork(0);
    const talk = () => $('work-comments');
    await until('the comments', () => !talk().hidden && talk().querySelector('form'));
    const url = `/api/work/${location.hash.split('/')[1]}/comments`;
    // three at one place are one light with its number, then come apart
    await firstPicture();
    const same = ['a', 'b', 'c'].map(word => ({ at: [500, 500], label: word, press: () => {} }));
    resetZoom();
    showLights([...same, { at: [900, 100], label: 'far', press: () => {} }], true);
    const seen = () => [...document.querySelectorAll('#stage .light:not([hidden])')];
    check('one light for three', seen().length === 2 && seen().some(light => light.textContent === '3'));
    seen().find(light => light.textContent === '3').click();
    check('the keyboard starts on one you see', !$('spot').nextElementSibling.hidden);
    check('apart', seen().length === 4 && seen().every(light => !light.textContent));
    startSlideshow();
    check('no dark picture in the slideshow', !$('stage').classList.contains('dark') && !seen().length);
    stopSlideshow();
    const y = innerWidth > 1000 ? 200 : 800;  // the other visit points here too
    for (const x of [200, 500, 800]) await post(url, { body: `Spot ${x} ${visit}`, spot: [x, y] });
    await showWorkComments(shown()[current]);
    talk().querySelector('.see-spots').click();
    await until('a light each', () => document.querySelectorAll('#stage .light').length >= 3);
    const lights = [...document.querySelectorAll('#stage .light')];
    check('the keyboard is on the first', document.activeElement === lights[0]);
    lights.find(light => light.title.endsWith('Spot 800 ' + visit)).click();
    await until('its words', () => document.activeElement.closest('li')?.querySelector('p').textContent === 'Spot 800 ' + visit && String(spot) === '800,' + y);
    check('the lights are out', !document.querySelector('#stage .light') && !$('stage').classList.contains('dark'));
    const row = document.activeElement.closest('li');
    row.querySelector('.answer').click();
    row.querySelector('.small .point:not([hidden])').click();
    await until('the ring to place', () => document.activeElement === $('spot') && spotMoved);
    check('the spot above stays', document.querySelectorAll('#stage .light.ring').length === 1);
    moveSpot(300, 500);
    $('spot').click();
    check('back to the words', document.activeElement === row.querySelector('.small textarea'));
    row.querySelector('.small textarea').value = 'And there? ' + visit;
    row.querySelector('.small').requestSubmit();
    const mine = () => [...talk().querySelectorAll('.answers li')].find(said => said.querySelector('p').textContent === 'And there? ' + visit);  // the other visit speaks here too
    await until('answered', mine);
    check('the ring is gone', $('spot').hidden);
    mine().querySelector('.see-spot').click();
    await until('two rings', () => String(spot) === '300,500' && document.querySelectorAll('#stage .light.ring').length === 1);
    // the button follows
    await until('the button counts', () => +talk().querySelector('.see-spots').label.match(/\d+/)[0] >= 4);
    await until('both in sight', () => [$('spot'), document.querySelector('#stage .light')].every(ring => { const [a, b] = [ring, $('stage')].map(part => part.getBoundingClientRect()); return a.left >= b.left - 1 && a.right <= b.right + 1; }));
    closeViewer();
    await until('closed after the spots', () => !$('viewer').open && document.title === 'Bleu Museum' && location.hash === '');
  }

  // a postcard you began waits for you
  {
    await showSending(1);
    const words = () => $('account-body').querySelector('textarea');
    const frame = $('account-body').querySelector('button.window');
    frame.click();  // like Enter: the middle
    frame.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
    check('a detail, moved to the right', frame.querySelector('img').style.transform.startsWith('translate(-115%, -100%)'));
    words().value = 'Wait for me';
    words().dispatchEvent(new Event('input'));
    check('still on the postcard', $('account').open && location.hash === '#send/1' && unsavedBox() === words());
    $('account-close').click();
    await until('a way back to it', () => document.querySelector('.toast button')?.textContent === 'Go back');
    await until('closed with a postcard begun', () => !$('account').open && location.hash === '' && document.title === 'Bleu Museum');
    await showSending(1, 'someone');
    check('not for someone else', words().value === '');
    await showSending(1);
    check('your words are there', words().value === 'Wait for me' && halfSaid.get('#send/1').spot.join() === '550,500');
    words().value = '';
    words().dispatchEvent(new Event('input'));
    $('account-close').click();
    await until('closed, nothing begun', () => !$('account').open && location.hash === '' && document.title === 'Bleu Museum');
    for (const [lang, lines] of Object.entries(FIVE_SYLLABLES)) {
      const counts = lines.map(line => versesCount(line, lang === 'fr' ? 'fr-FR' : 'en-GB'));
      check(`five syllables (${lang}): ${counts}`, counts.every(count => String(count).split('–').includes('5')));
    }
  }

  // a postcard to someone, whose name comes as you type
  {
    await showSending(1);
    const form = $('account-body').querySelector('form');
    const [who, words] = form.querySelectorAll('input, textarea');
    check('ready to type a name', document.activeElement === who);
    who.value = visit.slice(0, -1);
    who.dispatchEvent(new Event('input'));
    await until('the name', () => [...form.querySelectorAll('.names button')].some(pick => pick.textContent.includes('@' + visit)));
    [...form.querySelectorAll('.names button')].find(pick => pick.textContent.includes('@' + visit)).click();
    check('written', who.value === visit);
    words.value = 'For you';
    form.requestSubmit();
    await until('sent', () => document.querySelector('.toast')?.textContent === 'Your postcard is on its way');
    check('nothing waits any more', !halfSaid.has('#send/1'));
    await until('back at the wall', () => !$('account').open && location.hash === '' && document.title === 'Bleu Museum');
    // one to find, and one for next week that you take back
    await post('/api/postcards', { to: visit, art_id: 1, text: 'You found me', spot: [300, 600], hunt: true });
    await post('/api/postcards', { to: visit, art_id: 1, text: 'Too soon', day: new Date(Date.now() + 7 * 86400e3).toISOString().slice(0, 10), zone: ZONE });
    await showSent();
    const list = () => [...$('account-body').querySelectorAll('.sent-cards article')];
    check('the ones you sent', list().length === 3 && list()[0].textContent.includes('arrives on') && !list()[1].textContent.includes('arrives on'));
    const ask = window.confirm;
    window.confirm = () => true;
    list()[0].querySelector('.danger').click();
    await until('taken back', () => list().length === 2);
    window.confirm = ask;
    $('account').close();
    await until('closed after the postcards', () => !$('account').open && location.hash === '');
  }

  // guess the year: five works, or what there is. Not the game of the person before
  keep('guess', { day: new Date().toISOString().slice(0, 10), by: 'someone else', guesses: [1500] });
  $('see-guess').click();
  await until('a work to guess', () => location.hash === '#guess' && $('account-body').querySelector('.guess'));
  const game = await getJSON('/api/guess');
  for (const { years } of game.works) {
    await until('the slider', () => $('account-body').querySelector('.guess [type=range]'));
    const slider = $('account-body').querySelector('.guess [type=range]');
    slider.value = years[0] - 20;
    slider.dispatchEvent(new Event('input'));
    $('account-body').querySelector('.guess .main').click();
    check('90 points', $('account-body').querySelector('.told').textContent.includes('90 points') && document.activeElement.matches('.main'));
    $('account-body').querySelector('.guess .main').click();
  }
  await until('the score', () => $('account-body').querySelector('.score')?.textContent === `${90 * game.works.length} / 500`);
  if (game.works.length) {
    await until('a way to challenge', () => [...$('account-body').querySelectorAll('.guess .poem-tools button')].some(button => button.textContent === 'Challenge someone' && !button.hidden));
    [...$('account-body').querySelectorAll('.guess .poem-tools button')].find(button => button.textContent === 'Challenge someone').click();
    const dare = $('account-body').querySelector('.guess form');
    dare.querySelector('input').value = visit;
    dare.requestSubmit();
    await until('you wait for their game', () => [...$('account-body').querySelectorAll('.guess .card div.fact')].some(row => row.textContent.includes('You see their game when')));
  }
  if (game.works.length) await until('kept', async () => (await getJSON('/api/guess')).played?.score === 90 * game.works.length);
  $('account-close').click();
  await until('closed after the game', () => !$('account').open && location.hash === '');
  check('the theme of the week', $('see-theme').textContent.startsWith('This week: '));
  const wayIn = $('see-awake');
  check('the way to the squares can be seen', wayIn.offsetHeight > 20);
  wayIn.click();
  await until('the squares', () => $('account-body').querySelector('.squares'));
  const squares = [...$('account-body').querySelectorAll('.squares button')];
  check('a square for each highlight', squares.length === 5);
  squares.find(square => square.title === 'Vase').click();
  await until('its work', () => $('viewer').open && $('work-title').textContent === 'Vase');
  await post('/api/work/3/comments', { body: 'Wake up' });
  closeViewer();
  await until('it is awake', () => location.hash === '#awake' && [...$('account-body').querySelectorAll('.squares .yours')].some(square => square.title === 'Vase') && document.activeElement.title === 'Vase');
  // they go on from the writer's haiku
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: visit, password: 'another pass phrase' });
  await refreshMe();
  // challenged: you play, see theirs, then show yours
  if (game.works.length) {
    await showGuess();
    check('who asked', $('account-body').querySelector('.guess').textContent.includes(fan + ' challenged you'));
    await post('/api/guess', { day: game.day, guesses: game.works.map(({ years }) => years[0]) });
    await showGuess();
    const row = () => $('account-body').querySelector('.guess div.fact');
    await until('their score', () => row()?.textContent.includes('less than you'));
    check('their guesses', $('account-body').querySelector('.guess .said').textContent.includes(`${fan} said ${game.works[0].years[0] - 20}`));
    row().querySelector('button').click();
    await until('yours is shown', () => !row().querySelector('button') && document.querySelector('.toast')?.textContent === fan + ' can see your game');
    $('account-close').click();
    await until('closed after the challenge', () => !$('account').open && location.hash === '');
  }
  const pond = (await post('/api/poems', { title: 'Pond', body: 'An old pond\nA frog\nSplash', kind: 'haiku', public: true })).id;
  await showPoem(pond);
  [...$('account-body').querySelectorAll('.poem-tools button')].find(button => button.textContent === 'Hang it').click();
  await until('the poem is on the walls', () => location.hash === '#hang/' + pond && $('account-body').querySelectorAll('.hung-picture img[src]').length === 3);
  $('account-body').querySelector('.hung .poem-tools button').click();
  await until('its first line is under a work', () => !$('told-by').hidden && $('told-by').textContent === 'An old pond');
  await until('and you can read it', () => $('told-by').offsetHeight > 20);
  closeViewer();
  await until('back on its page', () => !$('viewer').open && location.hash === '#hang/' + pond);
  $('account-body').querySelector('.hung figcaption button').click();
  const theirs = $('account-body').querySelector('.hung figcaption span').textContent;
  $('account-body').querySelector('.keep').click();
  await until('kept', () => $('account-body').querySelector('.keep').classList.contains('waiting'));
  await showHung(pond);
  check('the walls stay as they hung them', $('account-body').querySelector('.hung figcaption span').textContent === theirs);
  await showPoem(pond);
  check('not after yourself', !$('account-body').querySelector('.turns'));
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: fan, password: 'a long pass phrase' });
  await refreshMe();
  await showPoem(pond);
  $('account-body').querySelector('.turns .go-on').click();
  $('account-body').querySelector('.turns textarea').value = 'Rings\nReeds';
  $('account-body').querySelector('.turns form').requestSubmit();
  await until('their lines are in the poem', () => $('account-body').querySelector('.turns .verses')?.textContent === 'Rings\nReeds' && !$('account-body').querySelector('.turns .go-on') && document.activeElement.matches('.turns .verses'));
  // each reads their own lines, and you hear them all
  {
    const bytes = new Uint8Array(40 * 417);
    for (let i = 0; i < bytes.length; i += 417) bytes.set([0xff, 0xfb, 0x90, 0x64], i);
    const record = async title => (await post('/api/recordings', new Blob([bytes]), { 'X-Fields': encodeURIComponent(JSON.stringify({ kind: 'recording', title, public: true })) })).id;
    const lend = async box => {
      [...$('account-body').querySelectorAll(box + ' button')].find(button => button.textContent === 'Lend your voice').click();
      await until('which one', () => $('account-body').querySelector(box + ' form select'));
      $('account-body').querySelector(box + ' form').requestSubmit();
      await until('heard', () => $('account-body').querySelector(box + ' .reading'));
    };
    const number = await record('My lines');
    await lend('.turns');
    check('not all of them yet', !$('account-body').querySelector('.poem-page .listen')?.textContent.includes('Hear them all'));
    await fetch('/api/logout', { method: 'POST' });
    await post('/api/login', { username: visit, password: 'another pass phrase' });
    await refreshMe();
    const other = await record('My haiku');
    await showPoem(pond);
    await lend('.readings');
    const all = [...$('account-body').querySelectorAll('.poem-page .listen')].find(button => button.textContent === 'Hear them all');
    for (const sound of $('account-body').querySelectorAll('audio')) sound.muted = true;
    all.click();
    await until('the haiku is read', () => $('account-body').querySelector('.being-read')?.textContent.startsWith('An old pond'));
    all.click();
    await until('one press stops it', () => !$('account-body').querySelector('.being-read') && all.textContent === 'Hear them all');
    await showProfile(visit);
    check('the recording says what it reads', document.getElementById('thing-' + other).textContent.includes('Reads “Pond”'));
    await post(`/api/shelf/${other}/delete`);
    await fetch('/api/logout', { method: 'POST' });
    await post('/api/login', { username: fan, password: 'a long pass phrase' });
    await refreshMe();
    await post(`/api/shelf/${number}/delete`);
    await showPoem(pond);
    check('gone with the recordings', !$('account-body').querySelector('.reading'));
  }
  {  // "You woke up…" comes late: it waits for a message with a button
    toast('Gone', { label: 'Undo', run() {} });
    wokeUp({ id: 1, title: 'X' });
    check('Undo stays', document.querySelector('.toast').textContent === 'GoneUndo');
    document.querySelector('.toast').remove();
    await until('then it says it', () => document.querySelector('.toast')?.textContent.startsWith('You woke up “X”'));
  }

  // a poem from the word of the day, about a work that has it in its title
  {
    const body = $('account-body');
    const real = getJSON;
    const today = (await getJSON('/api/word')).day;
    getJSON = async (url, ...rest) => {
      const found = await real(url, ...rest);
      return url.startsWith('/api/word/') ? { ...found, works: [{ id: 1, title: 'The stone' }] } : found;
    };
    try {
      await showWord(today);
      await until('the work of the word', () => body.querySelector('.one-named > .quiet:last-child'));
      body.querySelector('.one-named > .quiet:last-child').click();
      await until('a poem with both', () => location.hash === `#word-poem/${today}/1` && body.querySelector('.poem-form')?.textContent.includes('The stone'));
    } finally {
      getJSON = real;
    }
    body.querySelector('.poem-form').remove();
    await showProfile(me.username);
  }

  // through time: a century, and a year before our era
  {
    const body = $('account-body');
    check('centuries have names', [-5, -1, 1, 2, 3, 11, 21].map(centuryName).join() === '5th century BCE,1st century BCE,1st century,2nd century,3rd century,11th century,21st century');
    const years = { '1789': 1789, '300BC': -300, '300 BCE': -300, '300av': -300, '−300': -300, '-300': -300, '300 av. J.-C.': -300, 'avril 1889': 1889, '1789-1799': 1789, '1 500': 1500, '1,500': 1500, '18th century': 1750, '3e siècle av. J.-C.': -250, 'soon': 0, '14 juillet 1789': 1789, 'July 14, 1789': 1789, '14/07/1789': 1789, '19e s.': 1850, '44 av. J.-C.': -44, '18th c.': 1750, '18th cent.': 1750, '19e s': 1850, '15 mars 44 av. J.-C.': -44, 'March 15, 44 BC': -44, '5 May 1821': 1821, '44 C.E.': 44 };
    check('the first of the month in French', ['1 janvier 2027', 'ven. 1 janv., 18:35', '11 août', '21 mai'].map(date => firstOfMonth(date, 'fr')).join() === '1er janvier 2027,ven. 1er janv., 18:35,11 août,21 mai' && firstOfMonth('1 January') === '1 January');
    for (const [typed, year] of Object.entries(years)) check(`a year: ${typed} is ${yearOf(typed)}`, yearOf(typed) === year);
    await showTime();
    await until('the centuries', () => body.querySelector('.through-time .year-form'));
    const form = body.querySelector('.year-form');
    form.querySelector('input').value = 'soon';
    form.requestSubmit();
    await until('not a year', () => form.textContent.includes('Type a year'));
    form.querySelector('input').value = '300 av. J.-C.';
    form.requestSubmit();
    await until('the year', () => location.hash === '#time/-300' && body.querySelector('h2').textContent === '300 BCE');
    await showProfile(me.username);
  }

  // a note for yourself: it saves itself, and it's in your notebook
  {
    const body = $('account-body');
    $('account').close();
    await until('the wall, before the note', () => !$('account').open && location.hash === '');
    await openLinkedWork(1);
    await until('no note yet', () => !$('take-note').hidden);
    $('take-note').click();
    await until('a place to write', () => document.activeElement.matches('#work-note textarea'));
    document.activeElement.value = 'The éléphant waits';
    document.activeElement.dispatchEvent(new Event('input'));
    closeViewer();  // before it saved itself
    await until('closed after the note', () => !$('viewer').open && location.hash === '');
    await until('the note is kept', async () => (await getJSON('/api/work/1/note')).body === 'The éléphant waits');
    await openLinkedWork(1);
    await until('there it is', () => !$('work-note').hidden && $('work-note').querySelector('textarea').value === 'The éléphant waits' && $('take-note').hidden);
    closeViewer();
    await until('closed again', () => !$('viewer').open && location.hash === '');
    await showNotebook();
    check('in the notebook', body.querySelector('.a-note p').textContent === 'The éléphant waits');
    [...body.querySelectorAll('.a-note button')].at(-1).click();
    await until('a poem of it', () => body.querySelector('.poem-form textarea')?.value === 'The éléphant waits');
    check('a note was for you only', !body.querySelector('.poem-form .check input').checked && !draftsOf(me.username)[1]);
    body.querySelector('.poem-form').remove();

    const realFetch = window.fetch;
    const cutNotes = (url, ...rest) => toNotes(url) ? Promise.reject(new TypeError('cut')) : realFetch(url, ...rest);
    const noteOf = async id => (await getJSON(`/api/work/${id}/note`)).body;
    const box = () => $('work-note').querySelector('textarea');
    const type = text => {
      box().value = text;
      box().dispatchEvent(new Event('input'));
    };
    const open = async () => {
      $('account').close();
      await until('the wall, before the note', () => !$('account').open && location.hash === '');
      await openLinkedWork(1);
      await until('the note to change', () => box()?.value && !$('work-note').hidden);
    };
    const leave = async () => {
      closeViewer();
      await until('the note is closed', () => !$('viewer').open && location.hash === '');
    };
    const toNotes = url => String(url).includes('/api/notes');
    try {
      // the line is cut: it waits here, and it's there when you open the work again
      await open();
      window.fetch = (url, ...rest) => toNotes(url) ? Promise.reject(new TypeError('cut')) : realFetch(url, ...rest);
      type('typed in a tunnel');
      await leave();
      await until('it says so', () => document.querySelector('.toast')?.textContent.includes('kept on this device'));
      await openLinkedWork(1);
      await until('still there', () => box()?.value === 'typed in a tunnel' && !sendingNotes);
      window.fetch = realFetch;
      dispatchEvent(new Event('online'));
      await until('sent when the line is back', async () => await noteOf(1) === 'typed in a tunnel');
      // a slow line: the last text wins
      let first = true;
      window.fetch = async (url, ...rest) => {
        if (toNotes(url) && first) {
          first = false;
          await new Promise(done => setTimeout(done, 600));
        }
        return realFetch(url, ...rest);
      };
      type('first');
      box().onblur();
      type('first and second');
      box().onblur();
      await until('the last text', async () => await noteOf(1) === 'first and second' && !Object.keys(notesWaiting()).length);
      // another tab changed it: both stay
      await post('/api/notes', { art_id: 1, text: 'from the other tab' });
      type('from this one');
      await until('both texts', async () => await noteOf(1) === 'from the other tab\n\nfrom this one' && box().value.startsWith('from the other tab'));
      // two tabs and a cut line: nobody writes over the other
      window.fetch = cutNotes;
      type('tab one');
      noteWaits('1/othertab', { text: 'tab two', was: box().value && noteOnScreen.was });
      await until('both wait', () => !sendingNotes && Object.keys(notesWaiting()).length === 2);
      window.fetch = realFetch;
      dispatchEvent(new Event('online'));
      await until('tab one and tab two', async () => !someNoteWaits() && ['tab one', 'tab two'].every(words => box().value.includes(words)) && await noteOf(1) === box().value);
      // saved, but the answer was lost: what you take out after it stays out
      window.fetch = async (url, ...rest) => {
        const answer = await realFetch(url, ...rest);
        if (toNotes(url)) throw new TypeError('cut');
        return answer;
      };
      type('I hate this blue');
      box().onblur();
      await until('the answer is lost', async () => !sendingNotes && await noteOf(1) === 'I hate this blue');
      window.fetch = realFetch;
      type('I love it');
      box().onblur();
      await until('only the last', async () => await noteOf(1) === 'I love it' && !someNoteWaits());
      // it changed on your phone while you looked elsewhere
      await post('/api/notes', { art_id: 1, text: 'from the phone' });
      dispatchEvent(new Event('focus'));
      await until('the text of now', () => box().value === 'from the phone');
      type('x'.repeat(4003));
      check('too long: it says so', $('work-note').textContent.includes('Letters to take out: 3'));
      box().onblur();
      await until('too long: not sent', () => !sendingNotes);
      type('x'.repeat(3999));
      await until('short enough: saved at once', () => $('work-note').textContent.includes('Saved') && !someNoteWaits());
      // a reload: what its old tab left waiting is this one's, with what the server may have had
      await leave();
      window.fetch = cutNotes;
      noteWaits('1/oldtab', { text: 'I hate this blue', was: 'x'.repeat(3999), sent: ['I hate this blue'], left: true });
      await post('/api/notes', { art_id: 1, text: 'I hate this blue', was: 'x'.repeat(3999) }).catch(() => {});
      await realFetch('/api/notes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ art_id: 1, text: 'I hate this blue' }) });
      await openLinkedWork(1);
      await until('it says that it waits', () => box()?.value === 'I hate this blue' && $('work-note').textContent.includes('Not saved yet'));
      check('one note waits, not two', Object.keys(notesWaiting()).length === 1);
      type('I love it');
      window.fetch = realFetch;
      box().onblur();
      await until('what you took out stays out', async () => !someNoteWaits() && await noteOf(1) === 'I love it');
      type('short');
      await until('short again', async () => await noteOf(1) === 'short' && !someNoteWaits());
      // a tab that was killed never said goodbye, and one that is open answers
      if (visit !== 'tablet') for (const open of [false, true]) {  // it blocks storage: no other tab to ask
        await leave();
        keep('tab-asked', null);
        window.fetch = cutNotes;
        noteWaits('1/other', { text: 'y'.repeat(4050), was: 'short' });
        const ask = (key, tab) => {
          keep(key, { tab });
          dispatchEvent(new StorageEvent('storage', { key }));
        };
        if (open) until('the other tab is asked', () => kept('tab-asked')?.tab === 'other').then(() => ask('tab-here', 'other'));
        await openLinkedWork(1);
        await until('the letters to take out', () => $('work-note').textContent.includes('Letters to take out: 50'));
        check(open ? 'it stays the other one’s' : 'it is this one’s', Object.keys(notesWaiting()).join() === (open ? '1/other' : '1/' + THIS_TAB));
        ask('tab-asked', THIS_TAB);
        check('this one answers too', kept('tab-here').tab === THIS_TAB);
        noteWaits(Object.keys(notesWaiting())[0], null);
        window.fetch = realFetch;
        noteOnScreen.said.textContent = 'Not saved yet: kept on this device.';
        dispatchEvent(new StorageEvent('storage', { key: 'notes' }));
        await until('the other tab saved it', () => !noteOnScreen.said.textContent && box().value === 'short');
      }
      // a log out asks first
      window.fetch = cutNotes;
      type('not yet');
      const sure = window.confirm;
      let asked = 0;
      window.confirm = () => { asked++; return false; };
      check('you stay', await notesLeft() === false && asked === 1);
      window.confirm = sure;
      // the next person here gets nothing of it
      const you = me.username;
      window.fetch = (url, ...rest) => toNotes(url) ? Promise.reject(new TypeError('cut')) : realFetch(url, ...rest);
      type('a secret');
      await leave();
      await until('nothing is being sent', () => !sendingNotes);
      me = { ...me, username: 'someone_else' };
      check('not theirs', !Object.keys(notesWaiting()).length);
      me = { ...me, username: you };
      forgetNotes();
      check('forgotten', !Object.keys(notesWaiting()).length && !kept('notes'));
    } finally {
      window.fetch = realFetch;
    }
    await post('/api/notes', { art_id: 1, text: '' });
    {  // a note arrives while you look for another one: what you typed stays
      const [realJSON, realSend] = [getJSON, sendNotes];
      let arrive;
      getJSON = async url => url === '/api/notes' ? [1, 1, 1, 1].map((id, i) => ({ work: { id, title: 'Work ' + i }, art: { id, title: 'Work ' + i }, art_id: id, body: 'number ' + i, changed: '2027-01-01 10:00:00' })) : realJSON(url);
      sendNotes = () => new Promise(done => { arrive = done; });
      try {
        noteWaits('1/slow', { text: 'slow', was: '' });
        await showNotebook();
        const search = () => body.querySelector('.notes-search');
        const old = search();
        old.value = 'number 3';
        old.focus();
        forgetNotes();
        arrive();
        await until('the notebook, drawn again', () => search() && search() !== old);
        await until('with your words', () => search().value === 'number 3' && document.activeElement === search());
      } finally {
        [getJSON, sendNotes] = [realJSON, realSend];
        forgetNotes();
      }
    }
    {  // "Log out everywhere" says what it waits for; Cancel asks once
      const [realLeft, sure] = [notesLeft, window.confirm];
      let answer;
      notesLeft = () => new Promise(done => { answer = done; });
      window.confirm = () => true;
      const all = logoutButton().lastChild;
      all.click();
      check('it waits for your note, and says so', all.disabled && all.textContent === 'Logging out…');
      answer(false);
      await until('you stay', () => !all.disabled && all.textContent === 'Log out everywhere');
      notesLeft = realLeft;
      await showProfile(me.username);
      const form = newCollectionForm();
      canClose(form, () => {});
      body.append(form);
      const name = form.querySelector('input');
      name.value = 'Half';
      form.requestSubmit();
      name.value = 'Half typed';
      await until('it is saved, and the form stays', () => form.finish && form.querySelector('[type=submit]').textContent === 'Save changes');
      toasted.length = 0;
      form.querySelector('button[type=button]').click();
      await until('the collection', () => location.hash.startsWith('#collection/'));
      await wait(300);
      check('no second question: ' + toasted, !toasted.some(text => text.includes('weren’t saved')));
      window.confirm = sure;
      await post(`/api/collections/${location.hash.split('/')[1]}/delete`);
      await refreshMe();
    }
    const you = me;
    me = null;
    await showNotebook();
    check('logged out: the login', body.querySelector('[type=password]'));
    me = you;
    await showProfile(me.username);
  }

  // two works side by side, and a minute with one
  {
    const body = $('account-body');
    await showPair(1, 2);
    const [one, other] = body.querySelectorAll('.prefer');
    check('two works, no numbers yet', body.querySelectorAll('.one-work').length === 2 && !one.querySelector('b').textContent);
    other.click();
    await until('what people prefer', () => other.ariaPressed === 'true' && other.querySelector('b').textContent.endsWith('%'));
    other.click();
    await until('taken back', () => other.ariaPressed === 'false' && !other.querySelector('b').textContent);
    await showChoosing(1);
    body.querySelector('[type=search]').value = 'cats';
    body.querySelector('[type=search]').dispatchEvent(new Event('input'));
    await until('the other work, found', () => [...body.querySelectorAll('.work-cards b')].some(title => title.textContent === 'Two cats'));
    [...body.querySelectorAll('.work-card')].find(card => card.textContent.startsWith('Two cats')).click();
    await until('side by side', () => location.hash.startsWith('#pair/1/') && body.querySelectorAll('.one-work').length === 2);
    await openLinkedWork(1);
    const lights = isOn($('lights'));
    await until('the box for your words', () => $('work-comments').querySelector('.comment-form textarea'));
    $('look-minute').click();
    check('only the work', !$('work-title').offsetWidth && !$('minute').hidden && isOn($('lights')) && document.activeElement === $('minute-stop'));
    $('viewer').dispatchEvent(new Event('cancel', { cancelable: true }));
    const later = setTimeout;
    window.setTimeout = (run, time, ...rest) => later(run, time === 60000 ? 0 : time, ...rest);
    $('look-minute').click();
    window.setTimeout = later;
    await until('a minute went by', () => document.querySelector('.toast')?.textContent.includes('A minute went by'));
    document.querySelector('.toast button').click();
    check('the cursor is in the box for your words', document.activeElement.matches('#work-comments textarea') && document.activeElement.offsetWidth);
    $('look-minute').click();
    $('viewer').dispatchEvent(new Event('cancel', { cancelable: true }));
    check('Esc ends it, not the work', $('viewer').open && $('minute').hidden && $('work-title').offsetWidth && isOn($('lights')) === lights && !slideTimer);
    closeViewer();
    await until('closed after the minute', () => !$('viewer').open && !location.hash.startsWith('#work'));
    await showProfile(me.username);
  }

  // the word of the day: write from it, and find the poem on its page
  {
    const body = $('account-body');
    const closed = new Promise(done => $('account').addEventListener('close', done, { once: true }));
    $('account').close();
    await closed;  // the event comes later
    await until('the wall', () => !location.hash);
    $('see-word').click();
    await until('the word of the day', () => body.querySelector('.word-top h2')?.textContent);
    const word = body.querySelector('.word-top h2').textContent;
    body.querySelector('.main-button').click();
    await until('a page to write on, with the word', () => body.querySelector('.given-word')?.textContent === word);
    const form = body.querySelector('.poem-form');
    form.querySelector('textarea').value = 'half a poem';
    form.querySelector('textarea').dispatchEvent(new Event('input'));
    check('a draft of its own', visit === 'tablet' || draftsOf(me.username)['word' + location.hash.slice(11)]?.body === 'half a poem' && !draftsOf(me.username).profile);
    form.querySelector('input').value = 'From a word by ' + visit;
    form.querySelector('textarea').value = 'only one line';
    form.requestSubmit();
    await until('the poem says its word', () => body.querySelector('.from-word button')?.textContent.includes(word));
    const id = Number(location.hash.slice(6));
    body.querySelector('.from-word button').click();
    await until('on the page of the word', () => body.querySelector('.word-poems')?.textContent.includes('From a word by ' + visit));
    await post(`/api/poems/${id}/delete`);
    await showProfile(me.username);
  }

  // a booklet: choose, read page by page, hear it all
  {
    const body = $('account-body');
    const two = [];
    for (const n of [1, 2]) two.push((await post('/api/poems', { title: 'Leaf ' + n, body: 'one leaf\nand ' + n, public: true, kind: 'free' })).id);
    await showProfile(me.username);
    [...body.querySelectorAll('button')].find(button => button.textContent === '+ New booklet').click();
    const form = body.querySelector('.pick-poems').closest('form');
    form.querySelector('input').value = 'Leaves';
    const pick = name => [...form.querySelectorAll('.pick-poems button')].find(button => button.textContent.includes(name));
    for (const name of ['Leaf 1', 'Leaf 2', 'Leaf 1', 'Leaf 1']) pick(name).click();  // off, and on again: now it's last
    check('the order you press', pick('Leaf 2').textContent === '1Leaf 2' && pick('Leaf 1').textContent === '2Leaf 1');
    {  // typed while it's saved: the form stays
      const real = window.fetch;
      window.fetch = async (...rest) => {
        await wait(300);
        return real(...rest);
      };
      form.requestSubmit();
      form.querySelector('input').value = 'Leaves and';
      await until('it changes that booklet now', () => form.isConnected && form.querySelector('[type=submit]').textContent === 'Save changes' && !form.querySelector('[type=submit]').disabled);
      window.fetch = real;
      form.querySelector('input').value = 'Leaves';
    }
    form.requestSubmit();
    await until('the cover', () => body.querySelector('.booklet .front.open')?.textContent.includes('Leaves'));
    const open = () => body.querySelector('.booklet > .open h3')?.textContent;
    const shown = () => [...body.querySelectorAll('.booklet > .poem-page')].filter(page => page.offsetHeight).length;
    dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    check('a page at a time', open() === 'Leaf 2' && shown() === 1);
    body.querySelector('.turn-page button:last-child').click();
    check('the last page', open() === 'Leaf 1' && body.querySelector('.turn-page button:last-child').disabled);
    body.querySelector('.turn-page button').click();
    await showBooklet(Number(location.hash.slice(9)));
    {
      const print = window.print;
      let printed = false;
      window.print = () => { printed = true; };
      const real = aboutWork({ id: 1, title: 'far' });  // on a closed page: never near the screen
      const far = real.querySelector('img');
      let wanted = 0;
      far.ask = () => { wanted++; far.src = '/icon.png'; };
      body.querySelector('.booklet').append(real);
      [...body.querySelectorAll('.poem-tools button')].find(button => button.textContent === 'Print').click();
      await until('printed, with every picture', () => printed && wanted && far.complete);
      window.print = print;
      real.remove();
    }
    if (visit === 'tablet') {  // it blocks storage: nothing to remember
      check('no page to go on at', !body.querySelector('.bookmark'));
      body.querySelector('.turn-page button:last-child').click();
    } else {
      check('on its cover, with the page you were on', body.querySelector('.front.open .bookmark')?.textContent === 'Go on at page 1');
      body.querySelector('.bookmark').click();
    }
    check('back where you stopped', open() === 'Leaf 2');
    if (window.speechSynthesis) {
      const own = Object.getOwnPropertyDescriptor(window, 'speechSynthesis');
      const read = [];  // a made-up voice: it says each line at once
      Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: { getVoices: () => [], cancel() {}, speak: line => setTimeout(() => {
        read.push(line.text);
        line.onstart?.();
        line.onend?.();
      }, 20) } });
      const hear = body.querySelector('.booklet .listen');
      hear.click();
      await until('it reads on to the next page', () => open() === 'Leaf 1');
      await until('and stops at the end', () => hear.textContent === 'Hear it');
      check('every line, in order', read.join() === 'one leaf,and 2,one leaf,and 1');
      if (own) Object.defineProperty(window, 'speechSynthesis', own);
      else delete window.speechSynthesis;
    }
    {  // recordings: one that is gone is skipped, a cut line waits on its page
      const real = getJSON, number = Number(location.hash.slice(9)), realFetch = window.fetch;
      const file = n => `leaf${n}-${visit}.mp3`;
      const line = (n, how) => realFetch(`/line?${file(n)}=${how}`);
      getJSON = async url => {
        const answer = await real(url);
        if (url === '/api/booklets/' + number) answer.poems.forEach((poem, i) => { poem.reading = { title: 'Voice ' + i, file: 'line-' + file(i), seconds: 200 }; });
        return answer;
      };
      const fresh = async (...how) => {
        for (const i of [0, 1]) await line(i, how[i]);
        $('account-body').replaceChildren();
        await showBooklet(number);
        for (const sound of body.querySelectorAll('audio')) sound.muted = true;
        return body.querySelector('.booklet .listen');
      };
      const voice = n => body.querySelectorAll('.booklet audio')[n];
      try {
        let hear = await fresh('gone', 'good');
        hear.click();
        await until('the first is gone: the second plays', () => open() === 'Leaf 1' && voice(1).currentTime > .3);
        hear.click();
        await until('it stops', () => voice(1).paused && hear.textContent === 'Hear it');
        hear = await fresh('cut', 'good');
        hear.click();
        await until('the line is cut: it stops', () => hear.textContent === 'Hear it');
        await wait(300);
        check('on its page', open() === 'Leaf 2' && voice(1).paused);
        hear = await fresh('good', 'good');
        hear.click();
        await until('it plays', () => voice(0).currentTime > .3);
        voice(0).pause();
        await until('paused by the browser: one press goes on', () => hear.textContent === 'Hear it');
        const place = voice(0).currentTime;
        body.querySelectorAll('.booklet .sound button')[0].click();
        await until('by its own button', () => voice(0).currentTime > place + .2);
        hear.click();
        await wait(300);
        check('"Hear it" goes on with what plays', !voice(0).paused && hear.textContent === 'Stop');
        hear.click();
        hear = await fresh('gone', 'good');
        window.fetch = async (url, ...rest) => {
          if (String(url).includes('/uploads/line-')) await wait(1200);
          return realFetch(url, ...rest);
        };
        hear.click();
        await wait(500);
        check('it looks for it: the button stops it', hear.textContent === 'Stop');
        body.querySelector('.turn-page button').click();
        await wait(1500);
        check('you turned the page: nothing starts by itself', body.querySelector('.booklet .front.open') && voice(1).paused && hear.textContent === 'Hear it');
      } finally {
        getJSON = real;
        window.fetch = realFetch;
      }
    }
    await post(`/api/booklets/${location.hash.slice(9)}/delete`);
    for (const id of two) await post(`/api/poems/${id}/delete`);
    await showProfile(me.username);
  }

  // the museum card: a stamp on your profile, and a room you never visited
  {
    await showCard();
    const body = $('account-body');
    const stamp = [...body.querySelectorAll('button.stamp')].find(stamp => stamp.textContent.includes('First look'));
    check('a stamp for the first work, not shown', stamp?.ariaPressed === 'false');
    check('how to get the others', body.querySelectorAll('.to-get').length + body.querySelectorAll('button.stamp').length === Object.keys(STAMPS).length);
    stamp.click();
    await until('the stamp is shown', () => stamp.ariaPressed === 'true' && stamp.ariaBusy === 'false');
    await showProfile(me.username);
    check('on the profile', body.querySelector('.profile-head .stamps')?.textContent === '1First look');
    await post('/api/card', { show: [] });
    await showCard();
    const room = [...body.querySelectorAll('.museum-card .fact')].at(-1);
    const name = room.querySelector('b').textContent;
    room.click();
    await until('the works of the room', () => !$('account').open && $('department').value === name && $('grid').querySelector('button, a'));
    $('department').value = '';
    newSearch();
    await showProfile(me.username);
  }

  // the rooms of a collection, its guest book, and one that looks like it
  {
    const mine = (await post('/api/collections', { name: 'Rooms of ' + visit, description: '', public: true })).id;
    for (const art of [1, 2, 7]) await post(`/api/collections/${mine}/art`, { art_id: art });
    await showCollection(mine);
    const cards = () => [...$('account-body').querySelectorAll('.mini')];
    const start = card => [...card.querySelectorAll('.mini-tools button')].find(button => button.textContent === 'New room here');
    for (const [n, name] of [[0, 'Winter'], [2, 'Spring']]) {
      const card = cards()[n];
      start(card).click();
      const input = card.querySelector('.mini-tools input');
      const key = name => input.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
      check('the keys write', key('a') && key('Tab'));
      input.value = name;
      input.dispatchEvent(new Event('change'));
      await until('the room ' + name, () => [...$('account-body').querySelectorAll('.room input')].some(input => input.value === name));
    }
    check('its rooms above the wall', [...$('account-body').querySelectorAll('.rooms button')].map(button => button.textContent).join() === 'Winter,Spring');
    {  // a step over a title goes into the next room, and never takes a work that didn't move
      const [a, b, c] = cards();
      const grid = a.parentElement;
      const now = () => [...grid.children].map(one => one.isTitle ? one.querySelector('input').value : 'abc'[[a, b, c].indexOf(one)]).join(' ');
      const step = (card, later) => card.querySelectorAll('.mini-tools button')[later].click();
      check('a wall of two rooms', now() === 'Winter a b Spring c');
      step(c, 0);
      check('out of its room: the title waits', now() === 'Winter a b c Spring');
      step(c, 1);
      check('and back in it', now() === 'Winter a b Spring c');
      step(b, 1);
      check('into the next room', now() === 'Winter a Spring b c');
      step(c, 0);
      check('the first in the same room', now() === 'Winter a Spring c b');
      step(c, 1);
      step(a, 1);
      check('alone in its room, it takes nobody', now() === 'Winter Spring a b c');
      await until('it says so', () => document.querySelector('.toast')?.textContent.startsWith('“Winter” is empty'));
      step(a, 0);
      check('one step back, the same wall', now() === 'Winter a Spring b c');
    }
    check('a title has all the width', cards()[1].previousElementSibling.getBoundingClientRect().width > cards()[1].getBoundingClientRect().width || innerWidth < 500);
    await until('the order is kept', () => document.querySelector('.toast')?.textContent === 'New order saved');
    await fetch('/api/logout', { method: 'POST' });
    await post('/api/login', { username: visit, password: 'another pass phrase' });
    await refreshMe();
    await showCollection(mine);
    check('titles to read', [...$('account-body').querySelectorAll('.room')].map(room => room.textContent).join() === 'Winter,Spring');
    [...$('account-body').querySelectorAll('.guest-book button')].find(button => button.textContent === 'Sign the guest book').click();
    $('account-body').querySelector('.guest-book textarea').value = 'I will come back';
    $('account-body').querySelector('.guest-book form').requestSubmit();
    await until('signed', () => $('account-body').querySelector('.guest')?.textContent.includes('I will come back'));
    await fetch('/api/logout', { method: 'POST' });
    await post('/api/login', { username: fan, password: 'a long pass phrase' });
    await refreshMe();
    await post(`/api/collections/${mine}/delete`);
    await showPoem(pond);
  }
  // the line they love, and a poem that answers it
  {
    const tool = name => [...$('account-body').querySelectorAll('.poem-page button')].find(button => button.textContent === name);
    await until('a line to love', () => tool('Love a line'));
    tool('Love a line').click();
    check('the first line has the keyboard', document.activeElement.matches('.verses .verse') && document.activeElement.textContent.startsWith('An old pond'));
    document.activeElement.nextElementSibling.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await until('their heart is on it', () => $('account-body').querySelector('.loved-line p')?.textContent === '1 heart on the line “A frog”' && $('account-body').querySelector('.verse.loved').textContent === 'A frog\n');
    check('back on the button', document.activeElement === tool('Your line') && !$('account-body').querySelector('.verse[role]'));
    {  // a slow line, and you don't wait for it
      const real = window.fetch;
      const slow = part => { window.fetch = async (url, options) => {
        if (options?.method === 'POST' && String(url).endsWith(part)) await wait(900);
        return real(url, options);
      }; };
      const url = `/api/poems/${pond}/comments`;
      const say = text => {
        const box = $('account-body').querySelector('.poem-comments form textarea');
        box.value = text;
        box.dispatchEvent(new Event('input'));
        return box.closest('form');
      };
      slow('/comments');
      await until('the comments', () => $('account-body').querySelector('.poem-comments form'));
      say('The first one').requestSubmit();
      await showProfile(me.username);
      await showPoem(pond);
      await until('the comments, again', () => $('account-body').querySelector('.poem-comments form'));
      say('The second one');
      toasted.length = 0;
      await until('the first is posted', () => toasted.some(text => text.endsWith('Posted')));
      check('the second still waits', halfSaid.get(url)?.text === 'The second one');
      // come back and change nothing: it's there once. The line is cut: it says so
      await showPoem(pond);
      const box = () => $('account-body').querySelector('.poem-comments form textarea');
      const rows = text => [...$('account-body').querySelectorAll('.poem-comments li')].filter(row => row.textContent.includes(text)).length;
      await until('the second is in its box', () => box()?.value === 'The second one');
      box().closest('form').requestSubmit();
      await showProfile(me.username);
      await showPoem(pond);
      await until('still in its box', () => box()?.value === 'The second one');
      box().closest('form').requestSubmit();
      await until('posted once', () => rows('The second one') === 1 && !box().value && !halfSaid.has(url));
      await wait(300);
      check('once on the server too', (await getJSON(url)).comments.filter(({ body }) => body === 'The second one').length === 1);
      window.fetch = async (address, options) => {
        if (options?.method !== 'POST' || !String(address).endsWith('/comments')) return real(address, options);
        await wait(400);
        throw new TypeError('cut');
      };
      say('Never there').requestSubmit();
      await showProfile(me.username);
      await until('it says it was not sent', () => toasted.some(text => text.includes('It wasn’t sent.')));
      check('and your words wait', halfSaid.get(url)?.text === 'Never there');
      halfSaid.delete(url);
      slow('/api/poems');
      // leave a poem and come back to its draft: one poem, and what you add is a change of it
      const countOf = async title => (await getJSON('/api/profile/' + me.username)).poems.filter(poem => poem.title.startsWith(title));
      if (visit !== 'tablet') for (const more of ['', ' and more']) {  // it blocks storage: no draft
        const write = () => $('account-body').querySelector('.poem-form');
        await showWriting(1);
        write().querySelector('.field input').value = 'Twice';
        write().querySelector('textarea').value = 'One line';
        write().querySelector('textarea').oninput();
        write().requestSubmit();
        await wait(50);
        await showProfile(me.username);
        await showWriting(1);
        check('the draft is back', write().querySelector('textarea').value === 'One line');
        write().querySelector('textarea').value += more;
        write().querySelector('textarea').oninput();
        if (more) {
          await until('from now on it changes that poem', () => write()?.querySelector('[type=submit]').textContent === 'Save changes');
          check('the draft is kept', Object.values(draftsOf(me.username)).some(({ body }) => body === 'One line and more'));
        }
        write().requestSubmit();
        await until('its page', () => location.hash.startsWith('#poem/') && $('account-body').querySelector('.poem-page')?.textContent.includes('One line' + more));
        const found = await countOf('Twice');
        check('one poem, not two: ' + found.length, found.length === 1);
        check('no draft left', !Object.values(draftsOf(me.username)).some(({ title }) => title === 'Twice'));
        await post(`/api/poems/${found[0].id}/delete`);
      }
      // a song, and you left
      slow('/api/shelf');
      toasted.length = 0;
      await showAdding('song', 1);
      $('account-body').querySelector('form .field input').value = 'Slow song';
      $('account-body').querySelectorAll('form .field input')[1].value = 'Someone';
      $('account-body').querySelector('form').requestSubmit();
      await showProfile(me.username);
      await until('the song is added', () => toasted.some(text => text.endsWith('Added to your profile')));
      check('and you stay', $('account').open && location.hash === '#user/' + me.username);
      toasted.length = 0;
      slow('/api/poems');
      await showWriting(1);
      const form = $('account-body').querySelector('.poem-form');
      form.querySelector('.field input').value = 'Slow boat';
      form.querySelector('textarea').value = 'It comes when it comes';
      form.requestSubmit();
      await wait(100);
      await showProfile(me.username);
      await until('it is saved', () => toasted.some(text => text.endsWith('Added to your profile')));
      check('you stay where you went', location.hash === '#user/' + me.username);
      window.fetch = real;
      const { poems } = await getJSON('/api/profile/' + me.username);
      await post(`/api/poems/${poems.find(poem => poem.title === 'Slow boat').id}/delete`);
      await showPoem(pond);
      await until('back on their poem', () => tool('Answer with a poem'));
    }
    tool('Answer with a poem').click();
    await until('the form', () => location.hash === '#reply/' + pond && $('account-body').querySelector('.poem-form'));
    check('with the poem above', $('account-body').querySelector('.answered-poem').textContent.includes('An old pond'));
    $('account-body').querySelector('.poem-form .field input').value = 'The frog’s side';
    $('account-body').querySelector('.poem-form textarea').value = 'I only wanted a bath';
    $('account-body').querySelector('.poem-form').requestSubmit();
    await until('it says what it answers', () => $('account-body').querySelector('.poem-page h2')?.textContent === 'The frog’s side' && $('account-body').querySelector('.for-someone')?.textContent.includes('Pond'));
    const frog = Number(location.hash.slice(6));
    tool('For someone').click();
    $('account-body').querySelector('.can-close input').value = visit;
    $('account-body').querySelector('.can-close').requestSubmit();
    await until('it is for the writer', () => [...$('account-body').querySelectorAll('.for-someone button')].some(button => button.textContent === 'Remove'));
    $('account-body').querySelector('.for-someone button.danger').click();
    await until('for nobody', () => $('account-body').querySelectorAll('.for-someone').length === 1 && tool('For someone'));
    if (window.speechSynthesis) {  // both voices, the first poem first
      const own = Object.getOwnPropertyDescriptor(window, 'speechSynthesis');
      const read = [];
      Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: { getVoices: () => ['en-US', 'fr-FR'].map(lang => ({ name: 'Made up', voiceURI: lang, lang, localService: true })), cancel() {}, speak: line => setTimeout(() => {
        read.push(line.text);
        line.onstart?.();
        line.onend?.();
      }, 20) } });
      await showPoem(frog);
      const both = $('account-body').querySelector('.both-bar .listen');
      both.click();
      await until('the pond, then the frog', () => read[0]?.startsWith('An old pond') && read.at(-1).startsWith('I only wanted a bath') && both.textContent === 'Hear them both');
      // closed while the other poem was on its way: nothing is read
      const real = getJSON;
      let come;
      getJSON = async (url, ...rest) => {
        if (url === '/api/poems/' + pond) await new Promise(done => { come = done; });
        return real(url, ...rest);
      };
      await showPoem(frog);
      getJSON = real;
      read.length = 0;
      $('account-body').querySelector('.both-bar .listen').click();
      $('account').close();
      come();
      await new Promise(done => setTimeout(done, 300));
      check('silence once it is closed', !read.length);
      await showPoem(frog);
      $('account-body').querySelector('.both-bar .listen').click();
      await until('both again', () => read.at(-1)?.startsWith('I only wanted a bath'));
      check('the first poem is there to read', $('account-body').querySelector('.first-voice').textContent.includes('An old pond'));
      if (own) Object.defineProperty(window, 'speechSynthesis', own);
      else delete window.speechSynthesis;
    }
    await showPoem(pond);
    check('the haiku shows its answer', $('account-body').querySelector('.poem-replies .row')?.textContent.startsWith('The frog’s side'));
  }
  // the writer asks them to fill a collection together
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: visit, password: 'another pass phrase' });
  await refreshMe();
  {
    const [card] = (await getJSON('/api/postcards')).filter(card => card.to_find);
    check('not its words', card.body === '');
    await showPostcard(card.id);
    $('account-body').querySelector('.to-find').click();
    await until('the hunt of the postcard', () => !$('hunt').hidden && document.activeElement === $('spot'));
    $('viewer').dispatchEvent(new Event('cancel', { cancelable: true }));
    check('Escape gives up without an answer', $('hunt').hidden && $('viewer').open && $('spot').hidden);
    closeViewer();
    await until('still to find', () => !$('viewer').open && $('account-body').querySelector('.to-find'));
    $('account-body').querySelector('.to-find').click();
    await until('the hunt again', () => !$('hunt').hidden && document.activeElement === $('spot'));
    moveSpot(300, 600);
    $('spot').click();
    await until('back to read it', () => !$('viewer').open && location.hash === '#postcard/' + card.id && $('account-body').querySelector('.written')?.textContent === 'You found me');
  }
  await post('/api/collections', { name: 'Together', description: '', public: false });
  await refreshMe();
  const both = me.collections.find(({ name }) => name === 'Together').id;
  await showCollection(both);
  const invite = [...$('account-body').querySelectorAll('.people-card form')].at(-1);
  invite.querySelector('input').value = fan;
  invite.requestSubmit();
  await until('invited', () => $('account-body').querySelector('.person-row')?.textContent.includes('no answer yet'));
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: fan, password: 'a long pass phrase' });
  await refreshMe();
  await showProfile(fan);
  [...$('account-body').querySelectorAll('.news-row')].find(row => row.textContent.includes('Together')).click();  // someone else's news may be above
  await until('the invitation', () => $('account-body').querySelector('.invitation button'));
  $('account-body').querySelector('.invitation button').click();
  await until('they are in', () => !$('account-body').querySelector('.invitation') && me.collections.some(({ id }) => id === both));
  await post(`/api/collections/${both}/art`, { art_id: 7 });
  await showCollection(both);
  {
    const box = $('account-body').querySelector('textarea.caption');
    box.value = 'For you two';
    box.dispatchEvent(new Event('change'));
    await until('their words are kept', async () => (await getJSON('/api/collections/' + both)).items.some(({ words }) => words === 'For you two'));
    const heart = $('account-body').querySelector('.collection-actions .like');
    heart.click();
    await until('a heart for it', () => heart.ariaPressed === 'true' && heart.textContent === '1');
  }
  check('what they saved says so', $('account-body').querySelector('.saved-by')?.textContent === 'saved by @' + fan && $('account-body').querySelector('.mini-tools .danger'));
  window.confirm = () => true;
  $('account-body').querySelector('.profile-foot .danger').click();
  await until('they left', () => location.hash === '#user/' + fan && !me.collections.some(({ id }) => id === both));
  await showPoem(Number(spoken));
  // they answer it, report it, then block who wrote it
  const talk = () => $('account-body').querySelector('.poem-comments');
  await until('its comments', () => talk().querySelector('form'));
  talk().querySelector('textarea').value = ' <i>So</i> true ';
  talk().querySelector('form').requestSubmit();
  await until('the comment is there', () => talk().querySelector('.comments li:last-child p')?.textContent === '<i>So</i> true');
  check('and counted: ' + talk().querySelector('h3').textContent, talk().querySelector('h3').textContent === 'Comments · 2' && !talk().querySelector('textarea').value);
  window.confirm = () => true;
  [...talk().querySelectorAll('.comments button')].find(button => button.textContent === 'Delete').click();
  await until('and deleted', () => talk().querySelectorAll('.comments li').length === 1);
  [...$('account-body').querySelectorAll('.poem-tools button')].find(button => button.textContent === 'Report').click();
  check('the report asks why', document.activeElement.matches('.report-form select'));
  document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  check('Escape only closes the report', $('account').open && !$('account-body').querySelector('.report-form') && document.activeElement.textContent === 'Report');
  document.activeElement.click();
  $('account-body').querySelector('.report-form').requestSubmit();
  await until('reported', () => $('account-body').querySelector('.poem-tools').textContent.endsWith('Reported') && document.activeElement.textContent === 'Reported');
  halfSaid.set(location.hash, { by: 'someone else', text: 'theirs' });
  fillComments(talk(), location.hash, { count: 0, comments: [] }, '');
  check('not what another account began', talk().querySelector('textarea').value === '');
  await showProfile(visit);
  $('account-body').querySelector('.profile-foot .danger').click();
  await until('blocked', () => $('account-body').querySelector('.profile-actions').textContent.startsWith('Unblock'));
  check('and in your list', me.blocked.join() === visit && $('account-body').querySelector('.profile-foot').textContent === 'Report' && document.activeElement.textContent === 'Unblock');
  $('account-body').querySelector('.profile-actions button').click();
  await until('not blocked any more', () => $('account-body').querySelector('.profile-actions .follow') && !me.blocked.length);
  await fetch('/api/logout', { method: 'POST' });
  await post('/api/login', { username: visit, password: 'another pass phrase' });
  await refreshMe();

  // a collection deleted with half a name typed in it: no "Go back" to what is gone
  await showCollection(id);
  const box = $('account-body').querySelector('.edit-collection');
  box.querySelector('input').value = 'Half a na';
  window.confirm = () => true;
  box.querySelector('.danger').click();
  await until('the profile, without the collection', () => location.hash === '#user/' + visit);
  const message = document.querySelector('.toast').textContent;
  check('it says what is deleted: ' + message, message === 'Deleted “Favorites”');
}

play().catch(problem => wrong.push(String(problem)))
  .then(() => fetch('/test-done?' + visit, { method: 'POST', body: JSON.stringify(wrong) }));

// ZOOM for the big image in the viewer.
//   Scroll or pinch = zoom where the mouse is
//   Drag            = move around
//   Double-click    = zoom in, or back to normal
//   Keys + - 0      = zoom in, zoom out, normal; arrows move around when zoomed


// ========== SETTINGS AND STATE ==========

const MAX_ZOOM = 10;
const BUTTON_STEP = 1.5;       // one click on + or -
const DOUBLE_CLICK_ZOOM = 3;

const stage = $('stage');      // the area around the image
const picture = $('big-image');

let zoom = 1;                  // 1 = the whole image fits
let moveX = 0;                 // how far the image is moved, in pixels
let moveY = 0;

// a click or a key jumps to a new zoom: glide there. A finger, a trackpad or a drag is already smooth.
function glide(duration = 300) {
  picture.style.transition = `transform ${duration}ms cubic-bezier(.32, .72, 0, 1), opacity .25s`;
}

// From here the picture moves with your hand. Caught in the middle of a glide, it stays where you caught it.
function follow() {
  if (!picture.style.transition) return;
  const now = new DOMMatrix(getComputedStyle(picture).transform);
  picture.style.transition = '';
  zoom = Math.max(1, now.a);
  moveX = now.e;
  moveY = now.f;
  drawZoom();
}


// ========== ZOOM ==========

function isZoomed() {
  return zoom > 1;
}

function resetZoom() {
  zoom = 1;
  zoomedForSpot = false;
  pinchAt = null;              // a new picture: a pinch that never said it ended doesn't count any more
  drawZoom();
}

// a drag, a pinch or a swipe (app.js) is going on
function handOnPicture() {
  return Boolean(drag || pinchAt || swipe?.way);
}

// Zoom so that the point under the mouse stays in place.
// pointX, pointY = distance from the center of the stage.
function setZoom(newZoom, pointX = 0, pointY = 0) {
  newZoom = Math.min(Math.max(newZoom, 1), MAX_ZOOM);
  const ratio = newZoom / zoom;
  moveX = pointX - (pointX - moveX) * ratio;
  moveY = pointY - (pointY - moveY) * ratio;
  zoom = newZoom;
  if (isZoomed()) fullDetail();
  drawZoom();
}

function drawZoom() {
  keepInside();
  picture.style.transform = `translate(${moveX}px, ${moveY}px) scale(${zoom})`;
  stage.classList.toggle('zoomed', isZoomed());
  placeSpot();
  $('zoom-level').textContent = Math.round(zoom * 100) + '%';
  $('zoom-out').disabled = zoom <= 1;
  $('zoom-in').disabled = zoom >= MAX_ZOOM;
}

// Do not let the art be dragged off the screen.
function keepInside() {
  if (isZoomed() && !picture.naturalWidth) return;  // just put there: its size isn't known for a moment
  const boxWidth = picture.clientWidth;
  const boxHeight = picture.clientHeight;
  const fit = Math.min(boxWidth / picture.naturalWidth, boxHeight / picture.naturalHeight);
  const artWidth = picture.naturalWidth ? picture.naturalWidth * fit * zoom : 0;
  const artHeight = picture.naturalHeight ? picture.naturalHeight * fit * zoom : 0;

  const limitX = Math.max(0, (artWidth - boxWidth) / 2);
  const limitY = Math.max(0, (artHeight - boxHeight) / 2);
  moveX = Math.min(Math.max(moveX, -limitX), limitX);
  moveY = Math.min(Math.max(moveY, -limitY), limitY);
}

// How big the whole picture is on the screen, before any zoom
function artSize() {
  if (!picture.naturalWidth) return [0, 0];  // not here yet
  const fit = Math.min(picture.clientWidth / picture.naturalWidth, picture.clientHeight / picture.naturalHeight);
  return [picture.naturalWidth * fit, picture.naturalHeight * fit];
}


// ========== A SPOT ==========

// A comment can point at a spot of the picture: a ring that stays on it, whatever the zoom.
// [x, y] in thousandths of the picture. onMove = it's yours to place: called with the new spot, or with nothing when you're done
let spot = null;
let spotMoved = null;
const isSame = (one, other) => String(one) === String(other);
const isSpot = at => Boolean(spot && at) && isSame(spot, at);
let zoomedForSpot = false;     // "See the spot" came closer: hiding it goes back

// The spots of other comments: [{ at, label, press }], a light each. One ring at most is more than a light: see showSpot()
// Those that would touch become one light with their number: press it to come closer, until they're apart
let otherSpots = [];
const TOUCHING = 36;  // pixels between two lights
function showLights(spots, dark = false) {
  for (const { light } of otherSpots) light.remove();
  stage.classList.toggle('dark', dark);
  for (const button of document.querySelectorAll('.see-spots')) button.textContent = dark ? t('Hide the spots') : button.label;
  otherSpots = spots.map(({ at, label, press }) => {
    const light = document.createElement('button');
    light.className = dark ? 'light' : 'light ring';
    const other = { at, light, label, off: null, group: [] };
    light.onclick = () => other.group.length > 1 ? takeApart(other.group) : press();
    $('spot').after(light);
    return other;
  });
  placeSpot();
}

function groupLights(width, height) {
  const firsts = [];
  const apart = (a, b) => Math.hypot((a.at[0] - b.at[0]) / 1000 * width, (a.at[1] - b.at[1]) / 1000 * height) * zoom;
  for (const other of [...otherSpots].reverse()) {  // the first on the page is the one you see: the keyboard starts there
    const first = stage.classList.contains('dark') && !other.off && firsts.find(one => !one.off && apart(one, other) < TOUCHING);
    other.group = first ? [] : [other];
    if (first) first.group.push(other);
    else firsts.push(other);
  }
  for (const { light, label, group } of otherSpots) {
    const many = group.length > 1;
    light.hidden = !width || !group.length;
    light.textContent = many ? group.length : '';
    light.title = many ? t`${group.length} spots, one on the other` : label;
    light.setAttribute('aria-label', light.title);
  }
}

// Closer, so that these lights don't touch any more. At the same place, or as close as it gets: in a spiral around it
function takeApart(group) {
  const [width, height] = artSize();
  const [[left, right], [top, bottom]] = [0, 1].map(n => [Math.min(...group.map(({ at }) => at[n])) / 1000, Math.max(...group.map(({ at }) => at[n])) / 1000]);
  const closer = Math.min(MAX_ZOOM, .7 * stage.clientWidth / ((right - left) * width || 1), .7 * stage.clientHeight / ((bottom - top) * height || 1));
  const enough = 1.5 * TOUCHING * (group.length - 1) / (Math.hypot((right - left) * width, (bottom - top) * height) || .001);
  if (enough <= closer && enough > zoom) zoom = enough;
  else {
    const step = Math.min(38, (Math.min(stage.clientWidth, stage.clientHeight) / 2 - 24) / Math.sqrt(group.length));
    group.forEach((other, i) => { other.off = [Math.cos(i * 2.4), Math.sin(i * 2.4)].map(n => n * step * Math.sqrt(i + .5)); });
  }
  glide(600);
  zoomedForSpot = true;
  moveX = -((left + right) / 2 - .5) * width * zoom;
  moveY = -((top + bottom) / 2 - .5) * height * zoom;
  fullDetail();
  drawZoom();
}

function showSpot(at, onMove = null) {
  showLights([]);
  if (hunting && onMove !== hunting) endHunt();
  spot = at;
  spotMoved = at && onMove;
  const ring = $('spot');
  ring.hidden = !at;
  ring.disabled = !spotMoved;
  ring.title = spotMoved ? t('The spot: press it when it’s in place') : '';
  ring.setAttribute('aria-label', spotMoved ? t('The spot: move it with the arrow keys, then press Enter') : t('The spot'));
  stage.classList.toggle('pointing', Boolean(spotMoved));
  for (const button of document.querySelectorAll('.see-spot')) button.textContent = !onMove && isSpot(button.spot) ? t('Hide the spot') : t('See the spot');
  if (at) placeSpot();
}

function placeSpot() {
  const [width, height] = artSize();
  const place = (mark, at, [x, y] = [0, 0]) => {
    mark.hidden = !width;  // until the picture is here
    mark.style.transition = picture.style.transition;  // the same glide as the picture: they move together
    mark.style.transform = `translate(${moveX + (at[0] / 1000 - .5) * width * zoom + x}px, ${moveY + (at[1] / 1000 - .5) * height * zoom + y}px)`;
  };
  if (spot) place($('spot'), spot);
  for (const { light, at, off } of otherSpots) place(light, at, off || undefined);
  groupLights(width, height);
}

function hideSpot(slowly) {
  showSpot(null);
  if (!zoomedForSpot) return;
  glide(slowly);
  resetZoom();
}

// The middle of what you see
function middleSpot() {
  const [width, height] = artSize();
  if (!width) return [500, 500];
  return [-moveX / zoom / width, -moveY / zoom / height].map(n => Math.round(Math.min(Math.max((n + .5) * 1000, 0), 1000)));
}

// Zoomed in, the picture comes along: the ring stays where you see it
function bringSpot() {
  const [width, height] = artSize();
  if (!spot || !width) return;
  const out = (at, room) => at - onStage(at, room);
  const [outX, outY] = [out(moveX + (spot[0] / 1000 - .5) * width * zoom, stage.clientWidth), out(moveY + (spot[1] / 1000 - .5) * height * zoom, stage.clientHeight)];
  if (!outX && !outY) return;
  moveX -= outX;
  moveY -= outY;
  drawZoom();
}
const onStage = (at, room) => Math.min(Math.max(at, 30 - room / 2), room / 2 - 30);

// other = a second spot to keep in sight: { at, label, press }
function lookAt(at, other) {
  showSpot(at);
  if (other) showLights([other]);
  const [width, height] = artSize();
  if (!width) return picture.addEventListener('load', () => spot === at && lookAt(at, other), { once: true });
  const apart = n => other ? Math.abs(at[n] - other.at[n]) / 1000 : 0;
  const closer = Math.min(2.5, .7 * stage.clientWidth / (apart(0) * width || 1), .7 * stage.clientHeight / (apart(1) * height || 1));
  const middle = n => (other ? (at[n] + other.at[n]) / 2 : at[n]) / 1000 - .5;
  glide(600);
  zoomedForSpot ||= !isZoomed();
  zoom = other ? Math.max(1, closer) : Math.max(zoom, 2.5);
  moveX = -middle(0) * width * zoom;
  moveY = -middle(1) * height * zoom;
  fullDetail();
  drawZoom();
}

function moveSpot(x, y) {
  spot = [x, y].map(n => Math.round(Math.min(Math.max(n, 0), 1000)));
  $('spot').style.transition = '';
  placeSpot();
  spotMoved(spot);
}

// The ring follows a finger or a mouse, and a press on it that doesn't move ends it. The picture under it stays where it is
let held = null;               // from the middle of the ring to your finger
let carried = false;
$('spot').addEventListener('pointerdown', event => {
  if (!spotMoved || event.button !== 0) return;
  event.stopPropagation();
  const [x, y] = pointOf(event);
  const [width, height] = artSize();
  held = [x - moveX - (spot[0] / 1000 - .5) * width * zoom, y - moveY - (spot[1] / 1000 - .5) * height * zoom, event.clientX, event.clientY];
  carried = false;
  $('spot').setPointerCapture(event.pointerId);
});
$('spot').addEventListener('pointermove', event => {
  if (!held || !spotMoved) return;
  event.stopPropagation();
  carried ||= Math.hypot(event.clientX - held[2], event.clientY - held[3]) > 8;
  if (carried) moveSpotTo(onStage(pointOf(event)[0] - held[0], stage.clientWidth), onStage(pointOf(event)[1] - held[1], stage.clientHeight));
});
$('spot').addEventListener('lostpointercapture', () => { held = null; });

function moveSpotTo(x, y) {
  const [width, height] = artSize();
  if (width) moveSpot(((x - moveX) / zoom / width + .5) * 1000, ((y - moveY) / zoom / height + .5) * 1000);
}

let pressedAt = null;          // where the finger went down: a drag or a swipe isn't a press
stage.addEventListener('pointerdown', event => { pressedAt = fingers.size > 1 ? null : [event.clientX, event.clientY]; });
stage.addEventListener('click', event => {
  if (!spotMoved || isOnZoomButtons(event)) return;
  if (event.target === $('spot')) {
    if (carried) carried = false;
    else spotMoved();
    return;
  }
  if (!pressedAt || Math.hypot(event.clientX - pressedAt[0], event.clientY - pressedAt[1]) > 8) return;
  moveSpotTo(...pointOf(event));
});
$('spot').addEventListener('keydown', event => {
  const [x, y] = ARROWS[event.key] || [];
  if (x === undefined || !spotMoved) return;
  event.preventDefault();
  event.stopPropagation();     // not the next work
  const far = event.shiftKey ? 100 : 20;
  carried = false;
  moveSpot(spot[0] - x * far, spot[1] - y * far);
  bringSpot();
});


// Mouse position, measured from the center of the stage.
function pointOf(event) {
  const box = stage.getBoundingClientRect();
  return [
    event.clientX - box.left - box.width / 2,
    event.clientY - box.top - box.height / 2,
  ];
}

function isOnZoomButtons(event) {
  return event.target.closest('#zoom-buttons, .light') !== null;
}


// ========== SCROLL AND PINCH ==========

stage.addEventListener('wheel', event => {
  event.preventDefault();
  const isPinch = event.ctrlKey;                     // trackpad pinch looks like this
  const speed = isPinch ? 0.01 : 0.002;
  const pixels = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
  if (!isPinch && Math.abs(pixels) >= 48) glide(150);  // a mouse wheel comes in big steps
  else follow();
  setZoom(zoom * Math.exp(-pixels * speed), ...pointOf(event));
}, { passive: false });

// Safari has its own pinch events.
let zoomBeforePinch = 1;
let pinchAt = null;            // the middle of the fingers, last time: moving both moves the picture
stage.addEventListener('gesturestart', event => {
  event.preventDefault();
  follow();
  zoomBeforePinch = zoom;
  pinchAt = pointOf(event);
});
stage.addEventListener('gesturechange', event => {
  event.preventDefault();
  pinchTo(zoomBeforePinch * event.scale, pointOf(event));
});
// touchcancel: a phone call or a notification took over, and no gestureend comes
for (const end of ['gestureend', 'touchcancel']) stage.addEventListener(end, () => { pinchAt = drag = null; });

function pinchTo(newZoom, middle) {
  pinchAt ??= middle;          // the slideshow changed the picture under your fingers
  moveX += middle[0] - pinchAt[0];
  moveY += middle[1] - pinchAt[1];
  pinchAt = middle;
  setZoom(newZoom, ...middle);
}


// Two fingers on other phones (Android): pinch. Safari has its gesture events above, so not there.
const fingers = new Map();     // finger id -> where it is
let pinch = null;              // finger distance and zoom when the pinch started, or null

function fingerGap() {
  const [a, b] = [...fingers.values()];
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
}

function fingerMiddle() {
  const [a, b] = [...fingers.values()];
  return pointOf({ clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2 });
}

if (!('GestureEvent' in window)) {
  stage.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'touch') return;
    fingers.set(event.pointerId, event);
    if (fingers.size === 2) {
      follow();
      pinch = { gap: fingerGap(), zoom };
      pinchAt = fingerMiddle();
      drag = null;             // the first finger was moving the picture: now both zoom it
    }
  });
  stage.addEventListener('pointermove', event => {
    if (!fingers.has(event.pointerId)) return;
    fingers.set(event.pointerId, event);
    if (!pinch || fingers.size !== 2) return;
    pinchTo(pinch.zoom * fingerGap() / pinch.gap, fingerMiddle());
  });
  const lift = event => {
    fingers.delete(event.pointerId);
    if (fingers.size < 2 && pinch) {
      pinch = pinchAt = null;
      drag = null;             // lift and touch again to move: no jump to where the other finger was
    }
  };
  stage.addEventListener('pointerup', lift);
  stage.addEventListener('pointercancel', lift);
}


// ========== DRAG ==========

let drag = null;               // where the mouse was, or null

stage.addEventListener('pointerdown', event => {
  if (!isZoomed() || event.button !== 0 || isOnZoomButtons(event)) return;
  drag = { x: event.clientX, y: event.clientY, time: event.timeStamp, speedX: 0, speedY: 0 };
  follow();
  stage.setPointerCapture(event.pointerId);
});

stage.addEventListener('pointermove', event => {
  if (!drag || pinchAt) return;  // two fingers: they zoom, on every phone
  const byX = event.clientX - drag.x;
  const byY = event.clientY - drag.y;
  const time = Math.max(1, event.timeStamp - drag.time);
  moveX += byX;
  moveY += byY;
  drag = {
    x: event.clientX, y: event.clientY, time: event.timeStamp,
    speedX: (drag.speedX + byX / time) / 2,  // pixels per ms, evened out over the last few moves
    speedY: (drag.speedY + byY / time) / 2,
  };
  drawZoom();
});

const COAST = 600;             // ms: let go while moving, and the picture glides to a stop

stage.addEventListener('lostpointercapture', event => {
  const flick = drag && !calm.matches && event.timeStamp - drag.time < 60 && Math.hypot(drag.speedX, drag.speedY) > 0.3;
  if (flick) {
    glide(COAST);
    moveX += drag.speedX * COAST / 2.25;  // 2.25 = how fast glide()'s curve starts: no change of speed as you let go
    moveY += drag.speedY * COAST / 2.25;
    drawZoom();
  }
  drag = null;
});


// ========== DOUBLE-CLICK, BUTTONS, KEYS ==========

stage.addEventListener('dblclick', event => {
  if (isOnZoomButtons(event) || spotMoved) return;  // two quick presses to place a spot
  glide();
  if (isZoomed()) resetZoom();
  else setZoom(DOUBLE_CLICK_ZOOM, ...pointOf(event));
});

function step(newZoom) {
  glide();
  setZoom(newZoom, 0, 0);
}
$('zoom-in').onclick = () => step(zoom * BUTTON_STEP);
$('zoom-out').onclick = () => step(zoom / BUTTON_STEP);
$('zoom-level').onclick = () => step(1);

// zoomed in, the arrow keys move around the picture (what a drag does), so the keyboard can see it all
const ARROWS = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

$('viewer').addEventListener('keydown', event => {
  if (event.metaKey || event.ctrlKey || event.target.matches('input, select, textarea')) return;  // shortcuts, typing
  if (event.key === '+' || event.key === '=') step(zoom * BUTTON_STEP);
  if (event.key === '-') step(zoom / BUTTON_STEP);
  if (event.key === '0') step(1);
  if (isZoomed() && ARROWS[event.key]) {
    event.preventDefault();  // not a page scroll
    const [x, y] = ARROWS[event.key];
    glide();
    moveX += x * stage.clientWidth * 0.15;
    moveY += y * stage.clientHeight * 0.15;
    drawZoom();
  }
});


// ========== KEEP IT TIDY ==========

// The window or the image changed size.
new ResizeObserver(drawZoom).observe(stage);
picture.addEventListener('load', drawZoom);

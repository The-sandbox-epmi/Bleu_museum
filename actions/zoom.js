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

// Mouse position, measured from the center of the stage.
function pointOf(event) {
  const box = stage.getBoundingClientRect();
  return [
    event.clientX - box.left - box.width / 2,
    event.clientY - box.top - box.height / 2,
  ];
}

function isOnZoomButtons(event) {
  return event.target.closest('#zoom-buttons') !== null;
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
  if (isOnZoomButtons(event)) return;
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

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


// ========== ZOOM ==========

function isZoomed() {
  return zoom > 1;
}

function resetZoom() {
  zoom = 1;
  drawZoom();
}

// Zoom so that the point under the mouse stays in place.
// pointX, pointY = distance from the center of the stage.
function setZoom(newZoom, pointX = 0, pointY = 0) {
  newZoom = Math.min(Math.max(newZoom, 1), MAX_ZOOM);
  const ratio = newZoom / zoom;
  moveX = pointX - (pointX - moveX) * ratio;
  moveY = pointY - (pointY - moveY) * ratio;
  zoom = newZoom;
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
  setZoom(zoom * Math.exp(-pixels * speed), ...pointOf(event));
}, { passive: false });

// Safari has its own pinch events.
let zoomBeforePinch = 1;
stage.addEventListener('gesturestart', event => {
  event.preventDefault();
  zoomBeforePinch = zoom;
});
stage.addEventListener('gesturechange', event => {
  event.preventDefault();
  setZoom(zoomBeforePinch * event.scale, ...pointOf(event));
});


// Two fingers on other phones (Android): pinch. Safari has its gesture events above, so not there.
const fingers = new Map();     // finger id -> where it is
let pinch = null;              // finger distance and zoom when the pinch started, or null

function fingerGap() {
  const [a, b] = [...fingers.values()];
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
}

if (!('GestureEvent' in window)) {
  stage.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'touch') return;
    fingers.set(event.pointerId, event);
    if (fingers.size === 2) {
      pinch = { gap: fingerGap(), zoom };
      drag = null;             // the first finger was moving the picture: now both zoom it
    }
  });
  stage.addEventListener('pointermove', event => {
    if (!fingers.has(event.pointerId)) return;
    fingers.set(event.pointerId, event);
    if (!pinch || fingers.size !== 2) return;
    const [a, b] = [...fingers.values()];
    const middle = pointOf({ clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2 });
    setZoom(pinch.zoom * fingerGap() / pinch.gap, ...middle);
  });
  const lift = event => {
    fingers.delete(event.pointerId);
    if (fingers.size < 2 && pinch) {
      pinch = null;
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
  drag = { x: event.clientX, y: event.clientY };
  stage.setPointerCapture(event.pointerId);
});

stage.addEventListener('pointermove', event => {
  if (!drag || pinch) return;
  moveX += event.clientX - drag.x;
  moveY += event.clientY - drag.y;
  drag = { x: event.clientX, y: event.clientY };
  drawZoom();
});

stage.addEventListener('lostpointercapture', () => {
  drag = null;
});


// ========== DOUBLE-CLICK, BUTTONS, KEYS ==========

stage.addEventListener('dblclick', event => {
  if (isOnZoomButtons(event)) return;
  if (isZoomed()) resetZoom();
  else setZoom(DOUBLE_CLICK_ZOOM, ...pointOf(event));
});

$('zoom-in').onclick = () => setZoom(zoom * BUTTON_STEP);
$('zoom-out').onclick = () => setZoom(zoom / BUTTON_STEP);
$('zoom-level').onclick = resetZoom;

// zoomed in, the arrow keys move around the picture (what a drag does), so the keyboard can see it all
const ARROWS = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

$('viewer').addEventListener('keydown', event => {
  if (event.metaKey || event.ctrlKey || event.target.matches('input, select, textarea')) return;  // shortcuts, typing
  if (event.key === '+' || event.key === '=') setZoom(zoom * BUTTON_STEP);
  if (event.key === '-') setZoom(zoom / BUTTON_STEP);
  if (event.key === '0') resetZoom();
  if (isZoomed() && ARROWS[event.key]) {
    event.preventDefault();  // not a page scroll
    const [x, y] = ARROWS[event.key];
    moveX += x * stage.clientWidth * 0.15;
    moveY += y * stage.clientHeight * 0.15;
    drawZoom();
  }
});


// ========== KEEP IT TIDY ==========

// The window or the image changed size.
new ResizeObserver(drawZoom).observe(stage);
picture.addEventListener('load', drawZoom);

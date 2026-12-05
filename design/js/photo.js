// Bind navigation elements. Back is for returning to the album grid.
const back = document.getElementById("back");
const prev = document.getElementById("prev");
const next = document.getElementById("next");

// Keyboard navigation (ArrowLeft, ArrowRight, Escape)
document.addEventListener("keydown", (ev) => {
  if (ev.altKey || ev.ctrlKey || ev.metaKey) {
    return;
  }
  switch (ev.key) {
    case "ArrowLeft":
      if (prev != null) { prev.click(); }
      break;
    case "ArrowRight":
      if (next != null) { next.click(); }
      break;
    case "Escape":
      if (back != null) { back.click(); }
      break;
  }
});

// Touch swipe navigation on mobile
let touchStartX = null;
let touchStartY = null;

document.addEventListener("touchstart", (ev) => {
  if (ev.touches.length !== 1) {
    touchStartX = null;
    touchStartY = null;
    return;
  }
  touchStartX = ev.touches[0].clientX;
  touchStartY = ev.touches[0].clientY;
}, { passive: true });

document.addEventListener("touchend", (ev) => {
  if (touchStartX === null || touchStartY === null || ev.changedTouches.length !== 1) {
    return;
  }
  const dx = ev.changedTouches[0].clientX - touchStartX;
  const dy = ev.changedTouches[0].clientY - touchStartY;
  touchStartX = null;
  touchStartY = null;

  const SWIPE_MIN_X = 50;
  if (Math.abs(dx) < SWIPE_MIN_X || Math.abs(dx) < Math.abs(dy) * 1.5) {
    return;
  }
  if (dx < 0 && next != null) {
    next.click();
  } else if (dx > 0 && prev != null) {
    prev.click();
  }
}, { passive: true });

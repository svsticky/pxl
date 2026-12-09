(() => {
  const back = document.getElementById("back");
  const prev = document.getElementById("prev");
  const next = document.getElementById("next");
  const download = document.getElementById("download");

  // Keyboard navigation (ArrowLeft/K, ArrowRight/J, Escape, D)
  document.addEventListener("keydown", (ev) => {
    if (ev.altKey || ev.ctrlKey || ev.metaKey) {
      return;
    }
    const active = document.activeElement;
    if (
      active &&
      (active.tagName === "INPUT" ||
        active.tagName === "TEXTAREA" ||
        active.isContentEditable)
    ) {
      return;
    }

    switch (ev.key) {
      case "ArrowLeft":
      case "k":
      case "K":
        if (prev) {
          ev.preventDefault();
          prev.click();
        }
        break;
      case "ArrowRight":
      case "j":
      case "J":
        if (next) {
          ev.preventDefault();
          next.click();
        }
        break;
      case "Escape":
        if (back) {
          ev.preventDefault();
          back.click();
        }
        break;
      case "d":
      case "D":
        if (download) {
          ev.preventDefault();
          download.click();
        }
        break;
    }
  });

  // Touch swipe navigation on mobile (disabled while pinch-zoomed)
  let touchStartX = null;
  let touchStartY = null;

  function isPinchZoomed() {
    return Boolean(window.visualViewport && window.visualViewport.scale > 1.05);
  }

  document.addEventListener(
    "touchstart",
    (ev) => {
      if (ev.touches.length !== 1 || isPinchZoomed()) {
        touchStartX = null;
        touchStartY = null;
        return;
      }
      touchStartX = ev.touches[0].clientX;
      touchStartY = ev.touches[0].clientY;
    },
    { passive: true },
  );

  document.addEventListener(
    "touchcancel",
    () => {
      touchStartX = null;
      touchStartY = null;
    },
    { passive: true },
  );

  document.addEventListener(
    "touchend",
    (ev) => {
      if (
        touchStartX === null ||
        touchStartY === null ||
        ev.changedTouches.length !== 1 ||
        isPinchZoomed()
      ) {
        touchStartX = null;
        touchStartY = null;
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
      if (dx < 0 && next) {
        next.click();
      } else if (dx > 0 && prev) {
        prev.click();
      }
    },
    { passive: true },
  );
})();

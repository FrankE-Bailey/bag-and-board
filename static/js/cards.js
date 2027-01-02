// A grid of thousands of cards: only those down to a little below the screen are made, the rest as they're scrolled to.
// Making them all takes the browser seconds, and most are never looked at.
import {el} from "./core.js";

const AT_ONCE = 60, AHEAD = 1500;  // cards made in one go, and how many pixels below the screen are kept ready

// how tall the cards still to come will be, going by those already there, so the scrollbar is as long as with all of them
export function rest({left, across, drawn, tall}) {
  if (!left) return 0;
  const n = Math.max(1, across), rows = Math.ceil(drawn / n);
  return Math.ceil(left / n) * (rows && tall ? tall / rows : 340);
}

// how many cards bring the grid down to where it's needed, in whole rows; `far` is how many pixels short of it they stop
export function wanted({far, across, drawn, tall}) {
  const n = Math.max(1, across), rows = Math.ceil(drawn / n);
  return Math.max(AT_ONCE, rows && tall ? Math.ceil(far / (tall / rows)) * n : 0);
}

// makers: a function per card (or heading), in order. Returns a function that stops it.
export function fillGrid(grid, makers) {
  let next = 0, waiting = 0;
  const gap = el("div", {class: "to-come", "aria-hidden": "true"});
  grid.replaceChildren(gap);
  const more = () => {
    waiting = 0;
    for (;;) {
      const top = gap.getBoundingClientRect().top, far = window.innerHeight + AHEAD - top, drawn = next;
      const size = {across: getComputedStyle(grid).gridTemplateColumns.split(" ").length, drawn, tall: top - grid.getBoundingClientRect().top};
      if (drawn) gap.style.height = rest({left: makers.length - drawn, ...size}) + "px";
      if (drawn >= makers.length || (drawn && far <= 0)) break;
      next = Math.min(makers.length, drawn + wanted({far, ...size}));
      gap.before(...makers.slice(drawn, next).map((make) => make()));
    }
    if (next >= makers.length) stop();
  };
  const soon = () => { if (!waiting) waiting = requestAnimationFrame(more); };
  const stop = () => {
    cancelAnimationFrame(waiting);
    window.removeEventListener("scroll", soon);
    window.removeEventListener("resize", soon);
    gap.remove();
  };
  window.addEventListener("scroll", soon, {passive: true});
  window.addEventListener("resize", soon);
  more();
  return stop;
}

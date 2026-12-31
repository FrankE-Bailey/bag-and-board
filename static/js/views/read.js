// The reader: one issue, full window. Click or tap the right side (or →, Space) for the next page, the left side
// (or ←) for the previous, the middle to show or hide the bar. Swipe on a touch screen. Where you were is saved;
// reading to the last page marks the issue read, and the end offers what comes next.
import {el, api, store, relabel} from "../core.js";
import {href} from "../route.js";
import {visible, step, progressText, nextFit, swipe, pansFirst, pairs, barTime, nextBarTime, barName} from "../reader-model.js";

const FIT_KEY = "mad.reader.fit", SPREAD_KEY = "mad.reader.spread", BAR_KEY = "mad.reader.bar";
const ASKED = 3;  // seconds the bar stays when it was asked for: a click in the middle, or one of its own buttons
const FIT_NAMES = {screen: "Fit screen", width: "Fit width", height: "Fit height"};

export function render(root, params) {
  const key = params.key || "";
  const look = Number(params.page) || 0;  // from Damaged comics: opened at this page for a look, so your place isn't changed
  let issue = params.issue || "";  // in a bundle: which of its issues, read as its own pages
  let wide = null;  // the double pages' numbers, once asked for
  let book = null, n = 0, gone = false, saveTimer = null, hideTimer = null;
  let fit = store.get(FIT_KEY, "screen"), two = store.get(SPREAD_KEY, "0") === "1";  // two: what the button says
  const paired = () => pairs(two, window.innerWidth, window.innerHeight);
  let spread = paired();  // whether pages go in pairs right now
  const pageUrl = (i) => "/api/read/page?key=" + encodeURIComponent(key) + "&n=" + i + (issue ? "&issue=" + encodeURIComponent(issue) : "");

  const title = el("a", {class: "rd-title", text: "…"});
  const count = el("span", {class: "rd-count"});
  const fitBtn = el("button", {type: "button", icon: "fit", onclick: () => { fit = nextFit(fit); store.set(FIT_KEY, fit); draw(); }});
  const spreadBtn = el("button", {type: "button", onclick: () => { two = !two; store.set(SPREAD_KEY, two ? "1" : "0"); spread = paired(); draw(); findWide(); }});
  let hold = barTime(store.get(BAR_KEY, "")), mouse = "";
  const holdBtn = el("button", {type: "button", icon: "hide", text: barName(hold), title: "How long this bar stays up while you read",
    onclick: () => { hold = nextBarTime(hold); store.set(BAR_KEY, String(hold)); relabel(holdBtn, barName(hold)); }});
  const close = el("a", {icon: "close", class: "button", text: "Close", href: "#/"});
  const bar = el("div", {class: "rd-bar"}, title, count, el("span", {class: "rd-tools"}, fitBtn, spreadBtn, holdBtn, close));
  const stage = el("div", {class: "rd-stage"});
  const box = el("div", {class: "reader", tabindex: "-1", role: "dialog", "aria-label": "Reader"}, bar, stage);
  document.body.classList.add("reading");
  document.body.append(box);
  root.replaceChildren(el("div", {class: "empty", text: "Reading…"}));

  const turn = (dir) => go(step(n, book.pages, spread, dir, wide || []));
  // which are double pages, for the two-page view alone; until the answer comes, pages pair up as if there were none
  function findWide() {
    if (wide || !spread || !book) return;
    wide = [];
    api("/api/read/wide?key=" + encodeURIComponent(key) + (issue ? "&issue=" + encodeURIComponent(issue) : "")).then((r) => {
      if (gone || !r.wide.length) return;
      const was = n < book.pages ? visible(n, book.pages, spread, []).join() : "";
      wide = r.wide;
      if (n < book.pages && visible(n, book.pages, spread, wide).join() !== was) draw();
    }).catch(() => { wide = null; });
  }

  function showBar(secs) {
    bar.classList.remove("hide");
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => bar.classList.add("hide"), secs * 1000);
  }
  function onMouse(e) {
    const at = e.clientX + "," + e.clientY;
    if (at === mouse) return;  // it didn't move: the browser says so whenever a new page appears under it
    mouse = at;
    if (bar.contains(e.target)) return clearTimeout(hideTimer);  // stays while the mouse is on it
    if (hold || !bar.classList.contains("hide")) showBar(hold || 1);
  }

  function go(to) {
    if (!book) return;
    n = Math.max(0, Math.min(book.pages, to));
    draw();
    if (n < book.pages && !look) {
      clearTimeout(saveTimer);
      const at = visible(n, book.pages, spread, wide || []);
      const page = at[at.length - 1];  // a spread counts as read to its second page
      saveTimer = setTimeout(() => api("/api/read/position", {key, issue, page}).catch(() => {}), 700);
    }
  }

  function endPanel() {
    const next = [];
    if (book.next_series) next.push(el("a", {class: "button primary", href: href("read", {key: book.next_series.key, issue: book.next_series.issue}),
      icon: "read", text: "Next: " + book.next_series.label}));
    for (const l of book.next_lists) next.push(el("a", {class: "button", href: href("read", {key: l.key}),
      icon: "lists", text: "Next in " + l.name + ": " + l.label}));
    if (book.next_pile && !next.some((a) => a.getAttribute("href") === href("read", {key: book.next_pile.key, issue: book.next_pile.issue_id}))) {
      next.push(el("a", {class: "button", href: href("read", {key: book.next_pile.key, issue: book.next_pile.issue_id}), icon: "pages", text: "On your pile: " + book.next_pile.label}));
    }
    return el("div", {class: "rd-end"}, el("h2", {text: "Finished " + book.label}),
      el("div", {class: "acts"}, ...next, el("a", {icon: "left", class: "button", href: href("series", {id: book.comic_id}), text: "Back to the series"}),
        el("button", {icon: "undo", type: "button", text: "Start again", onclick: () => go(0)})));
  }

  function draw() {
    if (!book) return;
    relabel(fitBtn, FIT_NAMES[fit] || FIT_NAMES.screen);
    relabel(spreadBtn, two ? "Two pages" : "One page", two ? "pages" : "page");
    count.textContent = progressText(n, book.pages, spread, wide || []);
    if (n >= book.pages) {
      // the last page was saved when it was shown: the issue is read
      if (!look) api("/api/read/position", {key, issue, page: book.pages - 1}).catch(() => {});
      return stage.replaceChildren(endPanel());
    }
    const shown = visible(n, book.pages, spread, wide || []);
    stage.className = "rd-stage fit-" + fit + (shown.length > 1 ? " two" : "");
    stage.replaceChildren(...shown.map((i) => el("img", {src: pageUrl(i), alt: "Page " + (i + 1), decoding: "async"})));
    stage.scrollTop = stage.scrollLeft = 0;
    for (const i of [shown[shown.length - 1] + 1, shown[shown.length - 1] + 2]) {  // the next two, ready
      if (i < book.pages) { const im = new Image(); im.src = pageUrl(i); }
    }
  }

  // the screen was turned, or the window resized
  function onResize() {
    showTools();
    if (spread === paired()) return;
    spread = !spread;
    if (!book || n >= book.pages) return;
    draw();
    findWide();
  }
  // upright there's only one page at a time, so there's nothing to pick
  const showTools = () => { spreadBtn.style.display = window.innerWidth > window.innerHeight ? "" : "none"; };

  function onKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const k = e.key;
    if (k === "ArrowRight" || k === " " || k === "PageDown") turn(1);
    else if (k === "ArrowLeft" || k === "PageUp" || k === "Backspace") turn(-1);
    else if (k === "Home") go(0);
    else if (k === "End") go(book.pages - 1);
    else if (k === "Escape") location.hash = close.getAttribute("href");
    else if (k === "f") fitBtn.click();
    else if (k === "d") { if (window.innerWidth > window.innerHeight) spreadBtn.click(); }
    else return;
    e.preventDefault();
  }
  stage.addEventListener("click", (e) => {
    if (!book || n >= book.pages) return;
    const x = e.clientX / window.innerWidth;
    if (x > 0.65) turn(1);
    else if (x < 0.35) turn(-1);
    else showBar(ASKED);
  });
  let touch = null;
  stage.addEventListener("touchstart", (e) => { touch = e.touches.length === 1 ? [e.touches[0].clientX, e.touches[0].clientY, stage.scrollLeft] : null; }, {passive: true});
  stage.addEventListener("touchend", (e) => {
    if (!touch || !book) return;
    const t = e.changedTouches[0], dir = swipe(t.clientX - touch[0], t.clientY - touch[1]);
    const pans = dir && pansFirst(dir, touch[2], stage.scrollWidth, stage.clientWidth);
    touch = null;
    if (dir && !pans) turn(dir);
  });
  box.addEventListener("mousemove", onMouse);
  box.addEventListener("mouseleave", () => { if (!bar.classList.contains("hide")) showBar(hold || 1); });
  bar.addEventListener("click", () => showBar(ASKED));
  document.addEventListener("keydown", onKey);
  window.addEventListener("resize", onResize);
  showTools();

  api("/api/read/book?key=" + encodeURIComponent(key) + (issue ? "&issue=" + encodeURIComponent(issue) : "")).then((b) => {
    if (gone) return;
    book = b;
    issue = b.issue_id;  // so a bundle's pages and place are its issue's
    title.textContent = b.label;
    title.href = href("series", {id: b.comic_id});
    close.setAttribute("href", href("series", {id: b.comic_id}));
    document.title = b.label + " — Bag & Board";
    const s = b.state;
    n = s && !(s.finished && s.page >= b.pages - 1) && s.page < b.pages ? s.page : 0;  // a finished one starts over
    if (look) n = Math.min(look, b.pages) - 1;
    box.focus();
    showBar(ASKED);
    draw();
    findWide();
  }).catch((e) => { if (!gone) stage.replaceChildren(el("div", {class: "rd-end"}, el("p", {text: e.message}), close)); });

  return () => {
    gone = true;
    clearTimeout(hideTimer);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("resize", onResize);
    document.body.classList.remove("reading");
    box.remove();
  };
}

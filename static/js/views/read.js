// The reader: one issue, full window. Click or tap the right side (or →, Space) for the next page, the left side
// (or ←) for the previous, the middle to show or hide the bar. Swipe on a touch screen. Where you were is saved;
// reading to the last page marks the issue read, and the end offers what comes next. A series can be read right to left,
// or as one long strip going down. Pinch, double-click or Ctrl and the wheel zoom.
import {el, api, store, relabel} from "../core.js";
import {href} from "../route.js";
import {visible, step, progressText, nextFit, swipe, pansFirst, pairs, barTime, nextBarTime, barName, WAYS, wayOf, onward, zoomBy, pageAt, bright, listToRead, nextOnList} from "../reader-model.js";

const FIT_KEY = "mad.reader.fit", SPREAD_KEY = "mad.reader.spread", BAR_KEY = "mad.reader.bar", BRIGHT_KEY = "mad.reader.bright";
const ASKED = 3;  // seconds the bar stays when it was asked for: a click in the middle, or one of its own buttons
const FIT_NAMES = {screen: "Fit screen", width: "Fit width", height: "Fit height"};

export function render(root, params) {
  const key = params.key || "";
  const look = Number(params.page) || 0;  // from Damaged comics: opened at this page for a look, so your place isn't changed
  let issue = params.issue || "";  // in a bundle: which of its issues, read as its own pages
  let wide = null;  // the double pages' numbers, once asked for
  let book = null, n = 0, gone = false, saveTimer = null, hideTimer = null;
  let fit = store.get(FIT_KEY, "screen"), two = store.get(SPREAD_KEY, "0") === "1";  // two: what the button says
  let way = "ltr", zoom = 1, natural = [];  // natural: the pages' sizes before zooming
  const paired = () => way !== "scroll" && pairs(two, window.innerWidth, window.innerHeight);
  let spread = paired();  // whether pages go in pairs right now
  // opened from a reading list: its order, as it was then
  let list = null;
  if (params.list) {
    try { list = JSON.parse(sessionStorage.getItem("mad.readlist")); } catch (e) { list = null; }
    if (!list || list.id !== params.list) {
      list = null;
      api("/api/lists/" + encodeURIComponent(params.list)).then((v) => { list = listToRead(params.list, v.list.name, v.items); }).catch(() => {});
    }
  }
  const back = (comicId) => (params.list ? href("lists", {id: params.list}) : href("series", {id: comicId}));
  const pageUrl = (i) => "/api/read/page?key=" + encodeURIComponent(key) + "&n=" + i + (issue ? "&issue=" + encodeURIComponent(issue) : "");

  const title = el("a", {class: "rd-title", text: "…"});
  const count = el("span", {class: "rd-count"});
  const fitBtn = el("button", {type: "button", icon: "fit", onclick: () => { fit = nextFit(fit); store.set(FIT_KEY, fit); draw(); }});
  const spreadBtn = el("button", {type: "button", onclick: () => { two = !two; store.set(SPREAD_KEY, two ? "1" : "0"); spread = paired(); draw(); findWide(); }});
  let hold = barTime(store.get(BAR_KEY, "")), mouse = "";
  const holdBtn = el("button", {type: "button", icon: "hide", text: barName(hold), title: "How long this bar stays up while you read",
    onclick: () => { hold = nextBarTime(hold); store.set(BAR_KEY, String(hold)); relabel(holdBtn, barName(hold)); }});
  const close = el("a", {icon: "close", class: "button", text: "Close", href: "#/"});
  const waySel = el("select", {"aria-label": "Which way this series is read", onchange: () => setWay(waySel.value)},
    ...Object.entries(WAYS).map(([v, t]) => el("option", {value: v, text: t})));
  const dim = el("div", {class: "rd-dim"});
  const light = el("input", {type: "range", min: 30, max: 100, step: 5, value: bright(store.get(BRIGHT_KEY, "")), "aria-label": "Brightness",
    oninput: () => { store.set(BRIGHT_KEY, light.value); dimmed(); }});
  const dimmed = () => { dim.style.opacity = String(1 - bright(light.value) / 100); };
  dimmed();
  const view = el("div", {class: "rd-view"}, el("label", {}, "This series reads ", waySel), el("label", {}, "Brightness ", light), holdBtn);
  view.hidden = true;
  const viewBtn = el("button", {type: "button", icon: "settings", text: "View", "aria-expanded": "false", onclick: () => openView(view.hidden)});
  const openView = (open) => { view.hidden = !open; viewBtn.setAttribute("aria-expanded", String(open)); };
  const bar = el("div", {class: "rd-bar"}, title, count, el("span", {class: "rd-tools"}, fitBtn, spreadBtn, viewBtn, close), view);
  const slider = el("input", {type: "range", min: 1, max: 1, value: 1, "aria-label": "Page",
    oninput: () => { count.textContent = progressText(slider.value - 1, book ? book.pages : 1, false); showBar(ASKED); },
    onchange: () => { go(slider.value - 1); box.focus(); }});
  const foot = el("div", {class: "rd-foot"}, slider);
  const stage = el("div", {class: "rd-stage"});
  const box = el("div", {class: "reader", tabindex: "-1", role: "dialog", "aria-label": "Reader"}, bar, stage, foot, dim);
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
    for (const x of [bar, foot]) x.classList.remove("hide");
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => { if (view.hidden) for (const x of [bar, foot]) x.classList.add("hide"); }, secs * 1000);
  }
  function onMouse(e) {
    const at = e.clientX + "," + e.clientY;
    if (at === mouse) return;  // it didn't move: the browser says so whenever a new page appears under it
    mouse = at;
    if (bar.contains(e.target) || foot.contains(e.target)) return clearTimeout(hideTimer);  // stays while the mouse is on it
    if (hold || !bar.classList.contains("hide")) showBar(hold || 1);
  }

  function go(to) {
    if (!book) return;
    n = Math.max(0, Math.min(book.pages, to));
    draw();
    save();
  }
  function save() {
    if (n >= book.pages || look) return;
    clearTimeout(saveTimer);
    const at = visible(n, book.pages, spread, wide || []);
    const page = at[at.length - 1];  // a spread counts as read to its second page
    saveTimer = setTimeout(() => api("/api/read/position", {key, issue, page}).catch(() => {}), 700);
  }
  // the last page was shown, or the end reached: the issue is read
  const finished = () => { if (!look) { clearTimeout(saveTimer); api("/api/read/position", {key, issue, page: book.pages - 1}).catch(() => {}); } };

  async function setWay(to) {
    way = wayOf(to);
    waySel.value = way;
    spread = paired();
    stage.replaceChildren();
    draw();
    findWide();
    showTools();
    try { await api("/api/read/way", {comic_id: book.comic_id, way}); } catch (e) { count.textContent = e.message; }
  }

  function endPanel() {
    const next = [], after = nextOnList(list, params.list, issue);
    if (after) next.push(el("a", {class: "button primary", href: href("read", {key: after.key, issue: after.issue, list: params.list}),
      icon: "lists", text: "Next in " + after.name + ": " + after.label}));
    if (book.next_series && !(after && after.key === book.next_series.key && (!book.next_series.issue || book.next_series.issue === after.issue))) next.push(el("a", {class: "button" + (after ? "" : " primary"), href: href("read", {key: book.next_series.key, issue: book.next_series.issue}),
      icon: "read", text: "Next: " + book.next_series.label}));
    for (const l of book.next_lists) if (!after || String(l.list_id) !== params.list) next.push(el("a", {class: "button", href: href("read", {key: l.key}),
      icon: "lists", text: "Next in " + l.name + ": " + l.label}));
    if (book.next_pile && !next.some((a) => a.getAttribute("href") === href("read", {key: book.next_pile.key, issue: book.next_pile.issue_id}))) {
      next.push(el("a", {class: "button", href: href("read", {key: book.next_pile.key, issue: book.next_pile.issue_id}), icon: "pages", text: "On your pile: " + book.next_pile.label}));
    }
    return el("div", {class: "rd-end"}, el("h2", {text: "Finished " + book.label}),
      el("div", {class: "acts"}, ...next, params.list ? el("a", {icon: "left", class: "button", href: back(), text: "Back to the list"}) : null, el("a", {icon: "left", class: "button", href: href("series", {id: book.comic_id}), text: "Back to the series"}),
        el("button", {icon: "undo", type: "button", text: "Start again", onclick: () => go(0)})));
  }

  function draw() {
    if (!book) return;
    relabel(fitBtn, FIT_NAMES[fit] || FIT_NAMES.screen);
    relabel(spreadBtn, two ? "Two pages" : "One page", two ? "pages" : "page");
    where();
    if (way === "scroll") return strip();
    zoom = 1;
    if (n >= book.pages) {
      finished();
      stage.className = "rd-stage";
      return stage.replaceChildren(endPanel());
    }
    const shown = visible(n, book.pages, spread, wide || []);
    stage.className = "rd-stage fit-" + fit + (shown.length > 1 ? " two" : "");
    const right = way === "rtl";
    const pages = shown.map((i) => el("img", {src: pageUrl(i), alt: "Page " + (i + 1), decoding: "async", draggable: "false",
      onload: () => { if (right && zoom === 1) stage.scrollLeft = stage.scrollWidth; }}));
    stage.replaceChildren(...(right ? pages.reverse() : pages));
    stage.scrollTop = stage.scrollLeft = 0;
    for (const i of [shown[shown.length - 1] + 1, shown[shown.length - 1] + 2]) {  // the next two, ready
      if (i < book.pages) { const im = new Image(); im.src = pageUrl(i); }
    }
  }
  function where() {
    count.textContent = progressText(n, book.pages, spread, wide || []);
    slider.max = book.pages;
    slider.value = Math.min(n + 1, book.pages);
    slider.style.direction = way === "rtl" ? "rtl" : "ltr";
  }

  /* ---------- one long strip ---------- */
  const pagesOf = () => [...stage.querySelectorAll("img")];
  function strip() {
    if (!stage.classList.contains("strip") || !pagesOf().length) {
      zoom = 1;
      stage.className = "rd-stage strip";
      stage.style.setProperty("--z", "1");
      stage.replaceChildren(...Array.from({length: book.pages}, (_, i) => el("img", {src: pageUrl(i), alt: "Page " + (i + 1), loading: "lazy", decoding: "async",
        draggable: "false", onload: (e) => fill(e.target)})), endPanel());
    }
    const to = stage.children[n], left = stage.scrollLeft;
    stage.scrollTop = to.offsetTop;
    stage.scrollLeft = left;
  }
  // a page takes its own height once it's loaded; one above the screen mustn't push what's being read along
  function fill(im) {
    const above = im.offsetTop < stage.scrollTop, was = im.offsetHeight;
    im.classList.add("in");
    if (above) stage.scrollTop += im.offsetHeight - was;
  }
  let looking = false;
  stage.addEventListener("scroll", () => {
    if (looking || way !== "scroll" || !book) return;
    looking = true;
    requestAnimationFrame(() => {
      looking = false;
      if (gone || way !== "scroll" || !stage.children.length) return;
      const tops = [...stage.children].map((x) => x.offsetTop), end = tops[tops.length - 1];
      const at = end < stage.scrollTop + stage.clientHeight / 2 ? book.pages : Math.min(pageAt(tops, stage.scrollTop + 2), book.pages - 1);
      if (at === n) return;
      n = at;
      where();
      if (n >= book.pages) finished(); else save();
    });
  }, {passive: true});

  /* ---------- zoom ---------- */
  // to that size, with what's at (x, y) on the screen staying there
  function setZoom(to, x = window.innerWidth / 2, y = window.innerHeight / 2) {
    if (!book || (n >= book.pages && way !== "scroll") || to === zoom) return;
    const imgs = pagesOf();
    if (zoom === 1) natural = imgs.map((im) => [im.offsetWidth, im.offsetHeight]);
    const hit = imgs.find((im) => { const r = im.getBoundingClientRect(); return y <= r.bottom && (way === "scroll" || x <= r.right); }) || imgs[imgs.length - 1];
    if (!hit) return;
    const was = hit.getBoundingClientRect(), fx = (x - was.left) / was.width, fy = (y - was.top) / was.height;
    zoom = to;
    stage.classList.toggle("zoomed", zoom > 1);
    if (way === "scroll") stage.style.setProperty("--z", String(zoom));
    else {
      imgs.forEach((im, i) => {
        im.style.width = zoom > 1 ? natural[i][0] * zoom + "px" : "";
        im.style.height = zoom > 1 ? natural[i][1] * zoom + "px" : "";
      });
    }
    const now = hit.getBoundingClientRect();
    stage.scrollLeft += now.left + fx * now.width - x;
    stage.scrollTop += now.top + fy * now.height - y;
  }
  stage.addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    setZoom(zoomBy(zoom, Math.exp(-e.deltaY * 0.002)), e.clientX, e.clientY);
  }, {passive: false});
  // a zoomed page is dragged about with the mouse; a finger scrolls it by itself
  let drag = null, dragged = false;
  stage.addEventListener("mousedown", (e) => { dragged = false; if (zoom > 1 && e.button === 0) { drag = [e.clientX, e.clientY]; e.preventDefault(); } });
  const onDrag = (e) => {
    if (!drag) return;
    if (!e.buttons) { drag = null; return; }
    const dx = e.clientX - drag[0], dy = e.clientY - drag[1];
    if (!dragged && Math.abs(dx) + Math.abs(dy) < 5) return;
    dragged = true;
    drag = [e.clientX, e.clientY];
    stage.scrollLeft -= dx;
    stage.scrollTop -= dy;
  };
  const onDrop = () => { drag = null; };
  window.addEventListener("mousemove", onDrag);
  window.addEventListener("mouseup", onDrop);

  // the screen was turned, or the window resized
  function onResize() {
    showTools();
    if (zoom > 1) setZoom(1);
    if (spread === paired()) return;
    spread = !spread;
    if (!book || n >= book.pages) return;
    draw();
    findWide();
  }
  // upright there's only one page at a time, so there's nothing to pick
  const showTools = () => {
    spreadBtn.style.display = way !== "scroll" && window.innerWidth > window.innerHeight ? "" : "none";
    fitBtn.style.display = way === "scroll" ? "none" : "";
  };

  function onKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const k = e.key, on = e.target.tagName;
    if (k !== "Escape" && (on === "INPUT" || on === "SELECT")) return;
    if (!book && k !== "Escape") return;
    const down = way === "scroll" && n < book?.pages;
    if (down && (k === " " || k === "PageDown")) stage.scrollBy({top: stage.clientHeight * 0.9, behavior: "smooth"});
    else if (down && k === "PageUp") stage.scrollBy({top: -stage.clientHeight * 0.9, behavior: "smooth"});
    else if (k === "ArrowDown" || k === "ArrowUp") stage.scrollBy({top: k === "ArrowDown" ? 90 : -90});
    else if (k === "ArrowRight") turn(onward(way, 1));
    else if (k === "ArrowLeft") turn(onward(way, -1));
    else if (k === " " || k === "PageDown") turn(1);
    else if (k === "PageUp" || k === "Backspace") turn(-1);
    else if (k === "+" || k === "=") setZoom(zoomBy(zoom, 1.25));
    else if (k === "-") setZoom(zoomBy(zoom, 0.8));
    else if (k === "0") setZoom(1);
    else if (k === "Home") go(0);
    else if (k === "End") go(book.pages - 1);
    else if (k === "Escape") location.hash = close.getAttribute("href");
    else if (k === "f") fitBtn.click();
    else if (k === "d") { if (window.innerWidth > window.innerHeight) spreadBtn.click(); }
    else return;
    e.preventDefault();
  }
  let last = null;  // the last click that turned no page: a second one there zooms
  stage.addEventListener("click", (e) => {
    if (!book || dragged || e.target.closest(".rd-end")) return;
    if (!view.hidden) return openView(false);
    if (n >= book.pages && way !== "scroll") return;
    const x = e.clientX / window.innerWidth, side = x > 0.65 ? 1 : x < 0.35 ? -1 : 0;
    if (side && zoom === 1) {
      if (way !== "scroll") return turn(onward(way, side));
      return stage.scrollBy({top: side * stage.clientHeight * 0.85, behavior: "smooth"});
    }
    if (last && e.timeStamp - last[0] < 350 && Math.abs(e.clientX - last[1]) + Math.abs(e.clientY - last[2]) < 40) {
      last = null;
      return setZoom(zoom > 1 ? 1 : 2.2, e.clientX, e.clientY);
    }
    last = [e.timeStamp, e.clientX, e.clientY];
    showBar(ASKED);
  });
  let touch = null, pinch = null;
  const between = (t) => [Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY), (t[0].clientX + t[1].clientX) / 2, (t[0].clientY + t[1].clientY) / 2];
  stage.addEventListener("touchstart", (e) => {
    touch = e.touches.length === 1 && zoom === 1 ? [e.touches[0].clientX, e.touches[0].clientY, stage.scrollLeft] : null;
    pinch = e.touches.length === 2 ? [between(e.touches)[0], zoom] : null;
  }, {passive: true});
  stage.addEventListener("touchmove", (e) => {
    if (!pinch || e.touches.length !== 2) return;
    e.preventDefault();
    const [d, x, y] = between(e.touches);
    setZoom(zoomBy(pinch[1], d / pinch[0]), x, y);
  }, {passive: false});
  stage.addEventListener("touchend", (e) => {
    if (e.touches.length < 2) pinch = null;
    if (!touch || !book || way === "scroll") return;
    const t = e.changedTouches[0], side = swipe(t.clientX - touch[0], t.clientY - touch[1]);
    const pans = side && pansFirst(side, touch[2], stage.scrollWidth, stage.clientWidth);
    touch = null;
    if (side && !pans) turn(onward(way, side));
  });
  box.addEventListener("mousemove", onMouse);
  box.addEventListener("mouseleave", () => { if (!bar.classList.contains("hide")) showBar(hold || 1); });
  for (const x of [bar, foot]) x.addEventListener("click", () => showBar(ASKED));
  document.addEventListener("keydown", onKey);
  window.addEventListener("resize", onResize);
  showTools();

  api("/api/read/book?key=" + encodeURIComponent(key) + (issue ? "&issue=" + encodeURIComponent(issue) : "")).then((b) => {
    if (gone) return;
    book = b;
    issue = b.issue_id;  // so a bundle's pages and place are its issue's
    way = wayOf(b.way);
    waySel.value = way;
    spread = paired();
    showTools();
    title.textContent = b.label;
    title.href = href("series", {id: b.comic_id});
    close.setAttribute("href", back(b.comic_id));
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
    window.removeEventListener("mousemove", onDrag);
    window.removeEventListener("mouseup", onDrop);
    document.body.classList.remove("reading");
    box.remove();
  };
}

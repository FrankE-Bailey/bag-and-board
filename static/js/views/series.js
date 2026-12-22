// A series: every issue as a cover (or as a list row), with badges, Open / Download / Search, and a lightbox.
import {el, api, store, notice} from "../core.js";
import {href} from "../route.js";
import {countLine, indexNote} from "../shelf.js";
import {FIELD_NAMES, fieldValue, rawValue, badges, visible, isHad, searchable} from "../fields.js";
import {placeholder, initials} from "./home.js";

const DEFAULT_DISPLAY = {cards: ["number", "year", "group", "height"], list: ["number", "year", "cover_date", "group", "height", "size", "tags"]};

function coverUrl(i, size) {
  return "/api/cover/issue/" + encodeURIComponent(i.comic_id) + "/" + encodeURIComponent(i.issue_id) +
    "?annual=" + (i.annual ? 1 : 0) + "&size=" + size;
}

async function openFile(path) {
  try { await api("/api/open", {path}); } catch (e) { notice(e.message); }
}

export function render(root, params) {
  const id = params.id;
  const V = {view: store.get("mad.gview", "grid"), missing: store.get("mad.gmissing", "1") === "1",
             size: Number(store.get("mad.gsize", "180")) || 180, sort: "number", dir: 1,
             series: null, issues: [], display: DEFAULT_DISPLAY, variants: null, gone: false};
  const head = el("div", {class: "bar gallery-head"});
  const body = el("div", {class: "gallery-body"});
  root.append(el("section", {class: "panel"}, head, body));
  body.append(el("div", {class: "empty", text: "Loading…"}));

  /* ---------- the header ---------- */
  function drawHead() {
    const s = V.series;
    const cover = el("img", {class: "head-cover", src: "/api/cover/series/" + encodeURIComponent(id), alt: ""});
    cover.addEventListener("error", () => cover.replaceWith(placeholder(initials(s.name), "head-cover")));
    const viewBtn = (v, text) => el("button", {type: "button", class: V.view === v ? "on" : "", text,
      onclick: () => { V.view = v; store.set("mad.gview", v); drawHead(); draw(); }});
    const miss = el("input", {type: "checkbox", onchange: (e) => { V.missing = e.target.checked; store.set("mad.gmissing", V.missing ? "1" : "0"); draw(); }});
    miss.checked = V.missing;
    const slider = el("input", {type: "range", min: 120, max: 320, step: 10, value: V.size, "aria-label": "Cover size",
      oninput: (e) => { V.size = +e.target.value; store.set("mad.gsize", String(V.size)); body.style.setProperty("--cover", V.size + "px"); }});
    const wanted = V.issues.filter(searchable).length;
    head.replaceChildren(cover, el("div", {class: "head-main"},
      el("div", {class: "head-text"},
        el("div", {}, el("strong", {class: "big", text: s.name}), " ", el("span", {class: "muted", text: s.year ? "(" + s.year + ")" : ""})),
        el("div", {class: "muted small", text: [s.publisher, countLine(s), wanted ? wanted + " to search for" : ""].filter(Boolean).join(" · ")}),
        indexNote(V.library) ? el("div", {class: "small warn", text: indexNote(V.library)}) : null,
        el("div", {class: "small"}, el("a", {href: href("wanted", {series: id}), text: "Open in Wanted"}))),
      el("div", {class: "right head-tools"},
        el("div", {class: "toggle", role: "group", "aria-label": "Grid or list"}, viewBtn("grid", "Covers"), viewBtn("list", "List")),
        el("label", {class: "small"}, miss, " Show missing"),
        V.view === "grid" ? el("label", {class: "small"}, "Size ", slider) : null)));
  }

  /* ---------- buttons shared by cards, rows and the lightbox ---------- */
  function actions(i) {
    const out = [];
    if (isHad(i) && i.best) {
      out.push(el("button", {type: "button", text: "Open", title: "Open in its default program", onclick: (e) => { e.stopPropagation(); openFile(i.best.path); }}));
      out.push(el("a", {class: "button", href: "/api/file?path=" + encodeURIComponent(i.best.path), text: "Download",
                        onclick: (e) => e.stopPropagation()}));
    }
    if (searchable(i)) {
      out.push(el("a", {class: "button primary", href: href("wanted", {series: i.comic_id, issues: i.issue_id}), text: "Search",
                        onclick: (e) => e.stopPropagation()}));
    }
    return out.length ? el("div", {class: "acts"}, ...out) : null;
  }
  function badgeRow(i) {
    const row = el("div", {class: "badges"});
    for (const b of badges(i)) {
      row.append(b.variants
        ? el("button", {type: "button", class: "badge " + b.cls, text: b.text, onclick: (e) => { e.stopPropagation(); showVariants(i, e.target); }})
        : el("span", {class: "badge " + b.cls, text: b.text}));
    }
    return row;
  }

  /* ---------- grid ---------- */
  function card(i, n) {
    const img = el("img", {src: coverUrl(i, "small"), alt: "", loading: "lazy"});
    img.addEventListener("error", () => img.replaceWith(placeholder(fieldValue(i, "number"))));
    const fields = V.display.cards.map(f => fieldValue(i, f)).filter(Boolean);
    return el("div", {class: "icard" + (isHad(i) ? "" : " faded"), tabindex: 0, role: "button",
                      "aria-label": fieldValue(i, "number") + " — " + i.status,
                      onclick: () => lightbox(n), onkeydown: (e) => { if (e.key === "Enter") lightbox(n); }},
      el("div", {class: "cover"}, img),
      el("div", {class: "cap"}, el("div", {class: "small", text: fields.join(" · ")}), badgeRow(i), actions(i)));
  }

  /* ---------- list ---------- */
  function table(shown) {
    const cols = V.display.list;
    const th = (f) => el("th", {"data-sort": f, text: FIELD_NAMES[f] + (V.sort === f ? (V.dir > 0 ? " ↑" : " ↓") : ""),
      onclick: () => { if (V.sort === f) V.dir = -V.dir; else { V.sort = f; V.dir = 1; } draw(); }});
    const order = shown.map((i, n) => [i, n]);
    if (V.sort !== "number") {
      order.sort(([a, x], [b, y]) => {
        const p = rawValue(a, V.sort), q = rawValue(b, V.sort);
        const c = typeof p === "number" ? p - q : String(p).localeCompare(String(q));
        return c * V.dir || x - y;
      });
    } else if (V.dir < 0) order.reverse();
    return el("div", {class: "scroll list"}, el("table", {},
      el("thead", {}, el("tr", {}, ...cols.map(th), el("th", {text: "Status"}), el("th", {}))),
      el("tbody", {}, ...order.map(([i, n]) => el("tr", {class: isHad(i) ? "" : "faded", onclick: () => lightbox(n)},
        ...cols.map(f => el("td", {class: f === "height" || f === "size" ? "n" : null, text: fieldValue(i, f)})),
        el("td", {}, badgeRow(i)), el("td", {}, actions(i)))))));
  }

  function shownIssues() { return visible(V.issues, V.missing); }
  function draw() {
    const shown = shownIssues();
    body.style.setProperty("--cover", V.size + "px");
    if (!shown.length) {
      return body.replaceChildren(el("div", {class: "empty", text: V.issues.length ? "You have none of these yet. Tick Show missing to see the rest." : "No issues in the catalogue for this series."}));
    }
    body.replaceChildren(V.view === "list" ? table(shown) : el("div", {class: "igrid"}, ...shown.map(card)));
  }

  /* ---------- variants popover ---------- */
  async function showVariants(i, anchor) {
    if (!V.variants) {
      try { V.variants = (await api("/api/library/variants?comic_id=" + encodeURIComponent(id))).files; }
      catch (e) { return notice(e.message); }
    }
    const mine = V.variants.filter(v => v.issue_id === i.issue_id);
    const dlg = el("dialog", {class: "panel popover", "aria-label": "Variants"},
      el("div", {class: "bar"}, el("strong", {text: fieldValue(i, "number") + " variants"}),
        el("button", {type: "button", class: "right", text: "Close", onclick: () => dlg.close()})),
      el("div", {class: "pad"}, ...(mine.length ? mine.map(v => el("div", {class: "vrow"},
        el("div", {}, el("div", {text: v.label || "Variant"}), el("div", {class: "muted small path", text: v.path})),
        el("button", {type: "button", text: "Open", onclick: () => openFile(v.path)}))) : [el("div", {class: "muted", text: "None found."})])));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }

  /* ---------- lightbox ---------- */
  function lightbox(start) {
    const shown = shownIssues();
    let n = start;
    const img = el("img", {alt: ""});
    const info = el("div", {class: "lb-info"});
    const dlg = el("dialog", {class: "lightbox", "aria-label": "Cover"},
      el("button", {type: "button", class: "lb-nav lb-prev", "aria-label": "Previous", text: "‹", onclick: () => go(n - 1)}),
      el("div", {class: "lb-main"}, img, info),
      el("button", {type: "button", class: "lb-nav lb-next", "aria-label": "Next", text: "›", onclick: () => go(n + 1)}),
      el("button", {type: "button", class: "lb-close", "aria-label": "Close", text: "×", onclick: () => dlg.close()}));
    function go(k) {
      n = Math.max(0, Math.min(shown.length - 1, k));
      const i = shown[n];
      img.src = coverUrl(i, "large");
      img.onerror = () => { img.removeAttribute("src"); img.alt = fieldValue(i, "number") + " has no cover"; };
      info.replaceChildren(...[
        el("div", {}, el("strong", {text: V.series.name + " " + fieldValue(i, "number")}),
          el("span", {class: "muted", text: "  " + (n + 1) + " of " + shown.length})),
        el("div", {class: "small", text: V.display.cards.filter(f => f !== "number").map(f => fieldValue(i, f)).filter(Boolean).join(" · ")}),
        badgeRow(i), i.best ? el("div", {class: "muted small path", text: i.best.path}) : null, actions(i)].filter(Boolean));
    }
    dlg.addEventListener("keydown", (e) => {
      const k = {ArrowLeft: n - 1, ArrowRight: n + 1, Home: 0, End: shown.length - 1}[e.key];
      if (k !== undefined) { e.preventDefault(); go(k); }
    });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    go(n);
  }

  (async () => {
    let g;
    try {
      [g, V.display] = await Promise.all([api("/api/series/" + encodeURIComponent(id) + "/gallery"),
        api("/api/settings").then(s => s.display).catch(() => DEFAULT_DISPLAY)]);
    } catch (e) { return body.replaceChildren(el("div", {class: "empty", text: e.message})); }
    if (V.gone) return;
    V.series = g.series; V.issues = g.issues; V.library = g.library;
    document.title = g.series.name + " — Mylar AirDC++ Finder";
    drawHead(); draw();
  })();
  return () => { V.gone = true; document.title = "Mylar AirDC++ Finder"; document.querySelectorAll("dialog.lightbox, dialog.popover").forEach(d => d.close()); };
}

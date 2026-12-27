// Connecting covers: variants whose name says they join up, put together edge to edge. The covers are matched here, in
// the browser; only a picture arranged by hand is kept. No comic file is ever changed.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {edges, join, layout, piecesLine} from "../connecting.js";

const SAVE_PIXELS = 16e6;  // the biggest picture an iPhone's canvas holds
const idOf = (c) => [c.comic_id, c.issue_id, c.annual ? 1 : 0, (c.label || "").toLowerCase()].join("|");
const srcOf = (c) => "/api/cover/file?key=" + encodeURIComponent(c.key) + "&size=large";
const numberOf = (c) => c.number ? (c.annual ? "Annual #" : "#") + c.number : "?";
const nameOf = (c) => (c.series ? c.series + " " : "") + numberOf(c);

export function render(root, params) {
  let gone = false, queue = Promise.resolve(), dialog = null;
  const body = el("div", {class: "work"});
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Connecting covers"}),
    el("span", {class: "muted small", text: "· variants that join into one picture, matched by their edges. Your comics aren't changed."})), body));
  // a set's covers are read when it comes into view, one set after another
  const seen = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { seen.unobserve(e.target); e.target.dispatchEvent(new Event("seen")); }
  }), {rootMargin: "300px"});
  load();
  return () => { gone = true; seen.disconnect(); if (dialog) dialog.close(); };

  async function load() {
    body.replaceChildren(el("div", {class: "empty", text: "Loading…"}));
    let got;
    try { got = await api("/api/connecting"); }
    catch (e) { return body.replaceChildren(el("div", {class: "empty", text: e.message})); }
    if (gone) return;
    const sets = got.sets.map((s) => ({...s, saved: []}));
    for (const p of got.pictures) {  // a saved picture goes with the set its covers are in, or stands by itself
      const ids = new Set(p.pieces.map(idOf));
      const home = sets.find((s) => s.covers.some((c) => ids.has(idOf(c))));
      if (home) home.saved.push(p);
      else sets.push({key: "saved" + p.id, artist: "", parts: null, saved: [p], covers: p.pieces.filter((x) => x.key).map((x) => ({...x, place: null, joined: false}))});
    }
    if (!sets.length) return body.replaceChildren(el("div", {class: "empty",
      text: "No connecting covers yet. Variants named “connecting”, “interlocking”, “puzzle piece” or “triptych” show up here once you have two that go together."}));
    const cards = sets.map(card);
    body.replaceChildren(...cards.map((c) => c.box));
    const at = params.issue && cards.find((c) => c.has(params.comic, params.issue));
    if (at) { at.box.classList.add("current"); at.box.scrollIntoView({block: "start"}); }
  }

  function card(s) {
    const byId = new Map(s.covers.map((c) => [idOf(c), c]));
    const sizes = {}, edge = new Map(), failed = new Set();
    const inside = el("div", {class: "fcards"}, el("div", {class: "muted small", text: "Reading the covers…"}));
    const named = [...new Set(s.covers.map((c) => c.series).filter(Boolean))];
    const count = el("span", {class: "muted small"});
    const box = el("div", {class: "fcard cn-card"}, el("div", {class: "bar"},
      el("strong", {text: s.artist || named[0] || "Saved picture"}),
      el("span", {class: "muted small", text: named.slice(0, 4).join(", ") + (named.length > 4 ? " and " + (named.length - 4) + " more" : "")}), count), inside);
    count.textContent = piecesLine(s.covers.length, s.parts);
    box.addEventListener("seen", () => { queue = queue.then(work).catch((e) => inside.replaceChildren(el("div", {class: "err small", text: e.message}))); });
    seen.observe(box);
    return {box, has: (comic, issue) => s.covers.some((c) => c.comic_id === comic && c.issue_id === issue)};

    async function work() {
      for (const c of s.covers) {
        if (gone) return;
        const id = idOf(c);
        try {
          const img = new Image();
          img.src = srcOf(c);
          await img.decode();
          sizes[id] = {w: img.naturalWidth, h: img.naturalHeight};
          if (!c.joined) edge.set(id, edges(small(img)));
        } catch (e) { failed.add(id); }
      }
      if (!gone) draw();
    }

    function small(img) {
      const h = 600, w = Math.max(3, Math.round(img.naturalWidth * h / img.naturalHeight));
      const cv = el("canvas", {width: w, height: h}), g = cv.getContext("2d", {willReadFrequently: true});
      g.imageSmoothingQuality = "high";
      g.drawImage(img, 0, 0, w, h);
      return {w, h, data: g.getImageData(0, 0, w, h).data};
    }

    function draw() {
      const held = new Set(s.saved.flatMap((p) => p.pieces.map(idOf)));
      const free = s.covers.filter((c) => !c.joined && !held.has(idOf(c)) && edge.has(idOf(c)));
      const got = join(free.map((c) => ({id: idOf(c), edges: edge.get(idOf(c)), place: c.place})));
      const loose = [...got.loose, ...s.covers.map(idOf).filter((id) => failed.has(id) && !held.has(id))];
      const out = [];
      for (const p of s.saved) {
        const pieces = p.pieces.map((x) => { const id = idOf(x); if (!byId.has(id)) byId.set(id, x); return {id, col: x.col, row: x.row}; });
        out.push(picture(pieces, loose, p.id));
      }
      for (const p of got.pictures) out.push(picture(p, loose, null));
      for (const c of s.covers) if (c.joined && !failed.has(idOf(c))) out.push(picture([{id: idOf(c), col: 0, row: 0}], [], null, true));
      if (loose.length) {
        const rest = el("div", {}), can = loose.filter((id) => sizes[id]).length > 1;
        rest.append(el("div", {class: "muted small", text: out.length ? "Not joined:" : can ? "No edges matched. You can put these together by hand." : "Nothing to join yet."}),
          el("div", {class: "cn-loose"}, ...loose.map((id) => el("a", {class: "cn-piece", href: seriesOf(id), title: byId.get(id).label},
            thumb(id), el("span", {class: "small", text: nameOf(byId.get(id))})))));
        if (can) rest.append(el("div", {class: "acts-inline small"}, el("button", {type: "button", text: out.length ? "Arrange these" : "Arrange", onclick: () => arrange(rest, [], loose, null)})));
        out.push(rest);
      }
      inside.replaceChildren(...out);
    }

    function seriesOf(id) { return href("series", {id: byId.get(id).comic_id}); }
    function gap(id) { return el("div", {class: "cn-gone", text: nameOf(byId.get(id)) + " can't be shown"}); }
    function thumb(id) {
      if (!sizes[id]) return gap(id);
      return el("img", {src: srcOf(byId.get(id)), alt: nameOf(byId.get(id)), draggable: "false"});
    }

    function picture(pieces, loose, savedId, ready) {
      const l = layout(pieces, sizes, 1e12);
      const order = pieces.map((p) => numberOf(byId.get(p.id))).join(", ");
      const say = el("span", {class: "muted small", text: (ready ? "Already joined" : order) + (savedId ? " · arranged by you" : "")});
      const box2 = el("div", {});
      const pic = el("button", {type: "button", class: "cn-pic", "aria-label": "See " + order + " full size", onclick: () => full(pieces, l, order)});
      if (l.w) pic.style.aspectRatio = l.w + " / " + l.h;
      pic.style.maxWidth = "min(100%, " + Math.round(l.w * 460 / (l.h || 1) * (Math.max(...pieces.map((p) => p.row)) + 1)) + "px)";
      for (const b of l.boxes) {
        const img = el("img", {src: srcOf(byId.get(b.id)), alt: "", draggable: "false"});
        const pc = (v, of) => v / of * 100 + "%";  // half a pixel over, so no hairline shows between two covers
        Object.assign(img.style, {left: pc(b.x, l.w), top: pc(b.y, l.h), width: "calc(" + pc(b.w, l.w) + " + .5px)", height: "calc(" + pc(b.h, l.h) + " + .5px)"});
        pic.append(img);
      }
      const saveBtn = el("button", {type: "button", text: "Save picture", title: "Download the joined picture", onclick: () => download(pieces, saveBtn)});
      box2.append(l.w ? pic : gap(pieces[0].id), el("div", {class: "acts-inline small"}, l.w ? saveBtn : null,
        ready ? null : el("button", {type: "button", text: "Arrange", onclick: () => arrange(box2, pieces, loose, savedId)}),
        savedId ? el("button", {type: "button", text: "Let the app work it out", onclick: async (e) => {
          e.target.disabled = true;
          try { await api("/api/connecting/forget", {id: savedId}); s.saved = s.saved.filter((p) => p.id !== savedId); if (!gone) draw(); }
          catch (x) { notice(x.message); e.target.disabled = false; }
        }}) : null, say));
      return box2;
    }

    function full(pieces, l, order) {
      const inner = el("div", {class: "cn-in"});
      let zoomed = Math.max(...pieces.map((p) => p.row)) === 0;  // one row fills the height and scrolls; a grid opens whole
      for (const b of l.boxes) {
        const a = el("a", {href: seriesOf(b.id), title: "Open the series", onclick: () => dlg.close()},
          el("img", {src: srcOf(byId.get(b.id)), alt: nameOf(byId.get(b.id))}), el("span", {text: nameOf(byId.get(b.id))}));
        a.dataset.box = [b.x / l.w, b.y / l.h, b.w / l.w, b.h / l.h].join(" ");
        inner.append(a);
      }
      const fit = () => {
        const tall = Math.max(200, window.innerHeight - 90), whole = Math.min(l.h, tall, (window.innerWidth - 44) * l.h / l.w);
        const near = Math.min(l.h, Math.max(tall, whole * 2)), h = zoomed ? near : whole, w = h * l.w / l.h;
        zoom.hidden = near <= whole * 1.05;
        zoom.textContent = zoomed ? "See it all" : "Zoom in";
        Object.assign(inner.style, {width: w + "px", height: h + "px"});
        for (const a of inner.children) {
          const [x, y, bw, bh] = a.dataset.box.split(" ").map(Number);
          Object.assign(a.style, {left: x * w + "px", top: y * h + "px", width: bw * w + .5 + "px", height: bh * h + .5 + "px"});
        }
      };
      const zoom = el("button", {type: "button", class: "small", onclick: () => { zoomed = !zoomed; fit(); }});
      const dlg = el("dialog", {class: "cn-full", "aria-label": "Joined picture"}, el("div", {class: "cn-top"},
        el("strong", {text: s.artist || named[0] || ""}), el("span", {class: "small", text: order}), zoom),
        el("button", {type: "button", class: "lb-close", "aria-label": "Close", text: "×", onclick: () => dlg.close()}),
        el("div", {class: "cn-wide", tabindex: "0", "aria-label": "The picture: scroll sideways to see it all"}, inner));
      window.addEventListener("resize", fit);
      dlg.addEventListener("close", () => { window.removeEventListener("resize", fit); dlg.remove(); dialog = null; });
      document.body.append(dlg);
      dialog = dlg;
      fit();
      dlg.showModal();
    }

    async function download(pieces, btn) {
      btn.disabled = true;
      try {
        const l = layout(pieces, sizes, SAVE_PIXELS);
        const cv = el("canvas", {width: l.w, height: l.h}), g = cv.getContext("2d");
        g.imageSmoothingQuality = "high";
        g.fillRect(0, 0, l.w, l.h);  // a missing cover is black, which a JPEG would make it anyway
        for (const b of l.boxes) {
          const img = new Image();
          img.src = srcOf(byId.get(b.id));
          await img.decode();
          g.drawImage(img, b.x, b.y, b.w, b.h);
        }
        const blob = await new Promise((ok) => cv.toBlob(ok, "image/jpeg", .92));
        if (!blob) throw new Error("The browser couldn't make a picture that big");
        const first = byId.get(pieces[0].id), url = URL.createObjectURL(blob);
        const name = [first.series, ...pieces.map((p) => byId.get(p.id).number)].filter(Boolean).join(" ") + (s.artist ? " (" + s.artist + ")" : "");
        el("a", {href: url, download: name.replace(/[\\/:*?"<>|]+/g, " ").slice(0, 120).trim() + ".jpg"}).click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
      } catch (e) { notice(e.message || "Couldn't make the picture"); }
      btn.disabled = false;
    }

    /* ---------- arranging by hand: pieces on a grid, and a tray for the rest ---------- */
    function arrange(where, pieces, loose, savedId) {
      const at = new Map(pieces.map((p) => [p.id, [p.col + 1, p.row + 1]]));  // a free row and column all round
      const all = [...pieces.map((p) => p.id), ...loose.filter((id) => sizes[id])];
      let picked = null;
      const grid = el("div", {class: "cn-grid"}), tray = el("div", {class: "cn-loose cn-tray"}), said = el("span", {class: "small"});
      const holder = (x, y) => all.find((id) => at.has(id) && at.get(id)[0] === x && at.get(id)[1] === y);
      const put = (id, x, y) => {  // onto a taken place: the two swap
        const was = at.get(id), there = holder(x, y);
        if (there === id) return;
        if (there !== undefined) { if (was) at.set(there, was); else at.delete(there); }
        at.set(id, [x, y]);
        const xs = [...at.values()].map((p) => p[0]), ys = [...at.values()].map((p) => p[1]);
        const dx = 1 - Math.min(...xs), dy = 1 - Math.min(...ys);
        for (const [k, [a, b]] of at) at.set(k, [a + dx, b + dy]);
      };
      const drops = (node, fn) => {
        node.addEventListener("dragover", (e) => { e.preventDefault(); node.classList.add("over"); });
        node.addEventListener("dragleave", () => node.classList.remove("over"));
        node.addEventListener("drop", (e) => {
          e.preventDefault();
          node.classList.remove("over");
          const id = e.dataTransfer.getData("text/plain");
          if (all.includes(id)) { fn(id); picked = null; show(); }
        });
      };
      const MOVES = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
      const keys = (id) => (e) => {
        if (MOVES[e.key]) {
          e.preventDefault();
          const p = at.get(id);
          if (p) put(id, p[0] + MOVES[e.key][0], p[1] + MOVES[e.key][1]);
          else put(id, at.size ? Math.max(...[...at.values()].map((v) => v[0])) + 1 : 1, 1);
        } else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); at.delete(id); }
        else return;
        picked = null;
        show(id);
      };
      const drags = (node, id) => {
        node.draggable = true;
        node.dataset.id = id;
        node.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", id); e.dataTransfer.effectAllowed = "move"; });
        node.addEventListener("keydown", keys(id));
      };
      const pick = (id) => { picked = picked === id ? null : id; show(id); };
      const go = el("button", {type: "button", class: "primary", text: "Save", onclick: async () => {
        go.disabled = true;
        const out = [...at].map(([id, [x, y]]) => { const c = byId.get(id); return {comic_id: c.comic_id, issue_id: c.issue_id, annual: c.annual ? 1 : 0, label: c.label, col: x - 1, row: y - 1}; })
          .sort((a, b) => a.row - b.row || a.col - b.col);
        try {
          const r = await api("/api/connecting/save", {pieces: out, replaces: savedId ? [savedId] : []});
          s.saved = s.saved.filter((p) => p.id !== savedId).concat({id: r.id, pieces: out.map((p) => ({...byId.get(idOf(p)), ...p}))});
          if (!gone) draw();
        } catch (e) { said.textContent = e.message; go.disabled = false; }
      }});
      function show(focus) {
        const w = Math.max(1, ...[...at.values()].map((p) => p[0])) + 2, h = Math.max(1, ...[...at.values()].map((p) => p[1])) + 2;
        grid.style.gridTemplateColumns = "repeat(" + w + ", 96px)";
        const cells = [];
        for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
          const id = holder(x, y);
          const cell = el("button", {type: "button", class: "cn-cell" + (id !== undefined ? " full" : "") + (id !== undefined && id === picked ? " on" : ""),
            tabindex: id === undefined && picked === null ? "-1" : "0",
            "aria-label": id !== undefined ? nameOf(byId.get(id)) + ", column " + x + ", row " + y : "Empty place, column " + x + ", row " + y,
            onclick: () => { if (picked !== null && picked !== id) { const p = picked; put(p, x, y); picked = null; show(p); } else if (id !== undefined) pick(id); }});
          if (id !== undefined) { cell.append(thumb(id), el("span", {text: numberOf(byId.get(id))})); drags(cell, id); }
          drops(cell, (d) => put(d, x, y));
          cells.push(cell);
        }
        grid.replaceChildren(...cells);
        const rest = all.filter((id) => !at.has(id));
        tray.replaceChildren(...(rest.length ? rest.map((id) => {
          const b = el("button", {type: "button", class: "cn-piece" + (id === picked ? " on" : ""), title: byId.get(id).label, onclick: () => pick(id)},
            thumb(id), el("span", {class: "small", text: nameOf(byId.get(id))}));
          drags(b, id);
          return b;
        }) : [el("span", {class: "muted small", text: "Drag a piece here to take it out of the picture."})]));
        go.disabled = at.size < 2;
        if (focus !== undefined) { const f = [...grid.children, ...tray.children].find((n) => n.dataset.id === focus); if (f) f.focus(); }
      }
      drops(tray, (id) => at.delete(id));
      show();
      where.replaceChildren(el("div", {class: "muted small", text: "Drag a piece to its place, or click it and then the place. The arrow keys move a piece; Delete takes it out."}),
        el("div", {class: "cn-scroll"}, grid), tray, el("div", {class: "acts-inline small"}, go, el("button", {type: "button", text: "Cancel", onclick: draw}), said));
    }
  }
}

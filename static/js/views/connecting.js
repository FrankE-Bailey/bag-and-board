// Connecting covers: variants whose name says they join up, put together edge to edge. The covers are matched here, in
// the browser; only a picture arranged by hand is kept. No comic file is ever changed.
import {el, api, notice, leave, on} from "../core.js";
import {href} from "../route.js";
import {size} from "../format.js";
import {openAddSeries} from "../addseries.js";
import {edges, join, layout, piecesLine, tidy, foundLine} from "../connecting.js";

const SAVE_PIXELS = 16e6;  // the biggest picture an iPhone's canvas holds
const idOf = (c) => [c.comic_id, c.issue_id, c.annual ? 1 : 0, (c.label || "").toLowerCase()].join("|");
const srcOf = (c, size = "large") => "/api/cover/file?key=" + encodeURIComponent(c.key) + "&size=" + size;
const numberOf = (c) => c.number ? (c.annual ? "Annual #" : "#") + c.number : "?";
const nameOf = (c) => (c.series ? c.series + " " : "") + numberOf(c);

export function render(root, params) {
  let gone = false, queue = Promise.resolve(), dialog = null;
  const unsaved = new Set();  // the cards with an arrangement changed and not saved
  const busy = new Set();     // the cards searching, or showing what a search found
  const ask = () => unsaved.size ? "Leave without saving your arrangement?" : null;
  leave.guard = ask;
  const body = el("div", {class: "work cn-page"});
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Connecting covers"}),
    el("span", {class: "muted small", text: "· variants that join into one picture, matched by their edges. Your comics aren't changed."})), body));
  // a set's covers are read when it comes into view, one set after another
  const seen = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { seen.unobserve(e.target); e.target.dispatchEvent(new Event("seen")); }
  }), {rootMargin: "300px"});
  load();
  // a piece just filed joins its picture once the library index has seen it, unless something here would be lost
  let again = null, missed = false;  // missed: a piece was filed while something here would have been lost
  const refresh = () => { if (gone) return; if (unsaved.size || busy.size) missed = true; else load(); };
  const off = on("filed", () => { clearTimeout(again); again = setTimeout(refresh, 25000); });
  return () => { gone = true; off(); clearTimeout(again); if (leave.guard === ask) leave.guard = null; seen.disconnect(); if (dialog) dialog.close(); };

  async function load() {
    body.replaceChildren(el("div", {class: "empty", text: "Loading…"}));
    let got;
    try { got = await api("/api/connecting"); }
    catch (e) { return body.replaceChildren(el("div", {class: "empty", text: e.message})); }
    if (gone) return;
    unsaved.clear();
    busy.clear();
    missed = false;
    let sets = got.sets.map((s) => ({...s, saved: []}));
    for (const p of got.pictures) {
      // a saved picture goes with the set most of its covers are in, or stands by itself. Its other covers come along
      // from their own sets, which can happen when a cover between two sets has left the library
      const ids = new Set(p.pieces.map(idOf)), shared = (s) => s.covers.filter((c) => ids.has(idOf(c))).length;
      let home = sets.reduce((best, s) => shared(s) > (best ? shared(best) : 0) ? s : best, null);
      if (!home) sets.push(home = {key: "saved" + p.id, artist: "", parts: null, saved: [], covers: []});
      home.saved.push(p);
      const here = new Set(home.covers.map(idOf));
      const guests = p.pieces.filter((x) => x.key && !here.has(idOf(x)));
      if (guests.length) {
        home.mixed = true;
        for (const s of sets) if (s !== home) s.covers = s.covers.filter((c) => !ids.has(idOf(c)));
        home.covers = home.covers.concat(guests.map((x) => ({...x, place: null, joined: false})));
      }
    }
    sets = sets.filter((s) => s.covers.length || s.saved.length);
    if (!sets.length) return body.replaceChildren(el("div", {class: "empty",
      text: "No connecting covers yet. Variants named “connecting”, “interlocking”, “puzzle piece” or “triptych” show up here."}));
    const cards = sets.map(card);
    body.replaceChildren(...cards.map((c) => c.box));
    const at = params.issue && cards.find((c) => c.has(params.comic, params.issue));
    if (at) { at.box.classList.add("current"); at.box.scrollIntoView({block: "start"}); }
  }

  function card(s) {
    const byId = new Map(s.covers.map((c) => [idOf(c), c]));
    const sizes = {}, edge = new Map(), failed = new Set(), worked = {};
    const inside = el("div", {class: "fcards"}, el("div", {class: "muted small", text: "Reading the covers…"}));
    const named = [...new Set(s.covers.map((c) => c.series).filter(Boolean))];
    const count = el("span", {class: "muted small"});
    const box = el("div", {class: "fcard cn-card"}, el("div", {class: "bar"},
      el("strong", {text: s.artist || named[0] || "Saved picture"}),
      el("span", {class: "muted small", text: named.slice(0, 4).join(", ") + (named.length > 4 ? " and " + (named.length - 4) + " more" : "")}), count), inside);
    const hunt = el("div", {class: "cn-hunt"});
    if (!s.key.startsWith("saved") && s.covers.some((c) => !c.joined)) {
      const find = el("button", {icon: "search", type: "button", class: "small right", text: "Find missing pieces",
        title: "Search for this artist's connecting covers that you don't have", onclick: () => search(find)});
      box.firstChild.append(find);
      inside.before(hunt);
    }
    count.textContent = piecesLine(s.covers.length, s.parts);
    box.addEventListener("seen", () => { queue = queue.then(work).catch((e) => inside.replaceChildren(el("div", {class: "err small", text: e.message}))); });
    seen.observe(box);
    return {box, has: (comic, issue) => s.covers.some((c) => c.comic_id === comic && c.issue_id === issue)};

    async function search(find) {
      const said = el("span", {class: "small", role: "status", text: "Searching…"});
      const stop = el("button", {icon: "stop", type: "button", class: "small", text: "Stop"});
      find.disabled = true;
      busy.add(s);
      hunt.replaceChildren(said, " ", stop);
      const over = (text) => { said.textContent = text; stop.remove(); find.disabled = false; busy.delete(s); };
      let j;
      try {
        const {job} = await api("/api/connecting/find", {key: s.key});
        stop.onclick = async () => { stop.disabled = true; try { await api("/api/jobs/" + encodeURIComponent(job) + "/stop", {}); } catch (e) { notice(e.message); } };
        for (;;) {
          j = await api("/api/jobs/" + encodeURIComponent(job));
          if (gone) return;
          if (j.state !== "queued" && j.state !== "running") break;
          if (j.progress.held) said.textContent = "Searching… the hubs ask us to wait " + j.progress.held + " s";
          await new Promise((ok) => setTimeout(ok, 1500));
          if (gone) return;
        }
      } catch (e) { return over(e.message); }
      if (j.state === "error") return over(j.error);
      const got = j.issues.flatMap((i) => i.results.map((r) => ({...r, issue: i})));
      if (j.state === "cancelled" && !j.stopped) return over("Another search took over. Try again when it's done.");
      over(foundLine(got.length, j.others.length, j.stopped));
      if (!got.length && !j.others.length) return;
      busy.add(s);  // what was found stays until it's closed
      const get = async (picks) => {
        for (const p of picks) p.btn.disabled = true;
        const no = (p, why) => { p.btn.disabled = false; p.say.textContent = why; };
        try {
          const {results} = await api("/api/download", {job: j.id, picks: picks.map((p) => p.rid)});
          for (const p of picks) {
            const r = results.find((x) => x.rid === p.rid);
            if (r && r.ok) { p.queued = true; p.btn.replaceWith(el("span", {class: "small st-finished", text: "Queued"})); p.say.textContent = ""; }
            else no(p, r ? r.error : "Not queued");
          }
        } catch (e) { for (const p of picks) no(p, e.message); }
        if (got.every((p) => p.queued)) { all.remove(); if (!j.others.length) busy.delete(s); }  // series still to add keep the list open
      };
      const line = (p) => {
        p.say = el("span", {class: "small err"});
        p.btn = el("button", {icon: "get", type: "button", class: "small", text: "Get", "aria-label": "Get " + p.name, onclick: () => get([p])});
        return el("tr", {}, el("td", {text: p.issue.series + " " + (p.issue.annual ? "Annual #" : "#") + p.issue.number}),
          el("td", {class: "muted small path", text: p.name}), el("td", {class: "n muted small", text: size(p.size) + " · " + p.label}), el("td", {class: "n"}, p.btn, p.say));
      };
      const all = el("button", {type: "button", class: "small primary", icon: "get", text: "Get all " + got.length, onclick: () => get(got.filter((p) => !p.queued))});
      if (got.length < 2) all.hidden = true;
      // a series added here can only be got after another search: its issues weren't known to this one
      const anew = el("button", {icon: "search", type: "button", class: "small primary", text: "Search again", hidden: true, onclick: () => search(find)});
      const adder = (o) => {
        const btn = el("button", {icon: "add", type: "button", class: "small", text: "Add series", "aria-label": "Add series " + o.series, onclick: () =>
          openAddSeries(o.series, null, () => { btn.replaceWith(el("span", {class: "small st-finished", text: "Added"})); anew.hidden = false; })});
        return btn;
      };
      hunt.replaceChildren(said, " ", all, " ", anew, " ", el("button", {icon: "close", type: "button", class: "small", text: "Close", onclick: () => { busy.delete(s); hunt.replaceChildren(); if (missed) refresh(); }}),
        el("table", {}, el("tbody", {}, ...got.map(line), ...j.others.map((o) => el("tr", {},
          el("td", {text: o.series + " #" + o.number + (o.year ? " (" + o.year + ")" : "")}), el("td", {class: "muted small path", text: o.name}),
          el("td", {class: "n muted small", text: "not in your library"}),
          el("td", {class: "n"}, adder(o)))))),
        el("div", {class: "muted small", text: got.length ? "Pieces are filed in their series' Variants folder and join the picture by themselves." : ""}));
    }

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

    // after saving or forgetting: a card holding another set's covers may give them back, so everything is read again
    function changed() {
      unsaved.delete(s);
      if (gone) return;
      if (s.mixed) load(); else draw();
    }

    function draw() {
      unsaved.delete(s);
      const held = new Set(s.saved.flatMap((p) => p.pieces.map(idOf)));
      const free = s.covers.filter((c) => !c.joined && !held.has(idOf(c)) && edge.has(idOf(c)));
      const asked = free.map(idOf).join("\n");  // Cancel shouldn't match every edge again
      if (worked.asked !== asked) Object.assign(worked, {asked, got: join(free.map((c) => ({id: idOf(c), edges: edge.get(idOf(c)), place: c.place})))});
      const got = worked.got, spare = free.map(idOf);
      const loose = [...got.loose, ...s.covers.map(idOf).filter((id) => failed.has(id) && !held.has(id))];
      const out = [];
      for (const p of s.saved) {
        const pieces = p.pieces.map((x) => { const id = idOf(x); if (!byId.has(id)) byId.set(id, x); return {id, col: x.col, row: x.row}; });
        out.push(picture(pieces, spare, p.id));
      }
      for (const p of got.pictures) out.push(picture(p, spare, null));
      for (const c of s.covers) if (c.joined && !failed.has(idOf(c))) out.push(picture([{id: idOf(c), col: 0, row: 0}], [], null, true));
      if (loose.length) {
        const rest = el("div", {}), can = loose.filter((id) => sizes[id]).length > 1;
        rest.append(el("div", {class: "muted small", text: out.length ? "Not joined:" : can ? "No edges matched. You can put these together by hand." : "This piece has nothing to join yet. Its others may be out there: try Find missing pieces."}),
          el("div", {class: "cn-loose"}, ...loose.map((id) => el("a", {class: "cn-piece", href: seriesOf(id), title: byId.get(id).label},
            thumb(id), el("span", {class: "small", text: nameOf(byId.get(id))})))));
        if (can) rest.append(el("div", {class: "acts-inline small"}, el("button", {type: "button", icon: "connecting", text: out.length ? "Arrange these" : "Arrange", onclick: () => arrange(rest, [], spare, null)})));
        out.push(rest);
      }
      inside.replaceChildren(...out);
    }

    function seriesOf(id) { return href("series", {id: byId.get(id).comic_id}); }
    function gap(id) { return el("div", {class: "cn-gone", text: nameOf(byId.get(id)) + " can't be shown"}); }
    function thumb(id) {
      if (!sizes[id]) return gap(id);
      return el("img", {src: srcOf(byId.get(id), "thumb"), loading: "lazy", alt: nameOf(byId.get(id)), draggable: "false"});
    }

    function picture(pieces, spare, savedId, ready) {
      const l = layout(pieces, sizes, 1e12);
      const order = pieces.map((p) => numberOf(byId.get(p.id))).join(", ");
      const say = el("span", {class: "muted small", text: (ready ? "Already joined" : order) + (savedId ? pieces.length > 1 ? " · arranged by you" : " · kept apart by you" : "")});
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
      const saveBtn = el("button", {icon: "get", type: "button", text: "Save picture", title: "Download the joined picture", onclick: () => download(pieces, saveBtn)});
      box2.append(l.w ? pic : gap(pieces[0].id), el("div", {class: "acts-inline small"}, l.w ? saveBtn : null,
        ready ? null : el("button", {icon: "connecting", type: "button", text: "Arrange", onclick: () => arrange(box2, pieces, spare, savedId)}),
        savedId ? el("button", {icon: "bolt", type: "button", text: "Let the app work it out", onclick: async (e) => {
          e.target.disabled = true;
          try { await api("/api/connecting/forget", {id: savedId}); s.saved = s.saved.filter((p) => p.id !== savedId); changed(); }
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
      const zoom = el("button", {type: "button", icon: "fit", class: "small", onclick: () => { zoomed = !zoomed; fit(); }});
      const dlg = el("dialog", {class: "cn-full", "aria-label": "Joined picture"}, el("div", {class: "cn-top"},
        el("strong", {text: s.artist || named[0] || ""}), el("span", {class: "small", text: order}), zoom),
        el("button", {type: "button", class: "lb-close", "aria-label": "Close", icon: "close", onclick: () => dlg.close()}),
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
    // spare: the set's covers that aren't in a saved picture, so two of the app's pictures can be put together too
    function arrange(where, pieces, spare, savedId) {
      let at = new Map(pieces.map((p) => [p.id, [p.col + 1, p.row + 1]]));  // a free row and column all round
      const all = [...new Set([...pieces.map((p) => p.id), ...spare.filter((id) => sizes[id])])];
      const edited = () => { if (at.size) at = tidy(at, 1); unsaved.add(s); };
      // one arrangement at a time in a card: finishing one draws the card again
      for (const b of inside.querySelectorAll(".acts-inline button")) b.disabled = true;
      let picked = null;
      const grid = el("div", {class: "cn-grid"}), tray = el("div", {class: "cn-loose cn-tray"}), said = el("span", {class: "small", role: "status"});
      const holder = (x, y) => all.find((id) => at.has(id) && at.get(id)[0] === x && at.get(id)[1] === y);
      const put = (id, x, y) => {  // onto a taken place: the two swap
        const was = at.get(id), there = holder(x, y);
        if (there === id) return;
        if (there !== undefined) { if (was) at.set(there, was); else at.delete(there); }
        at.set(id, [x, y]);
        edited();
      };
      const take = (id) => { if (at.delete(id)) edited(); };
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
        } else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); take(id); }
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
      const go = el("button", {icon: "save", type: "button", class: "primary", text: "Save", onclick: async () => {
        go.disabled = true;
        const out = [...at].map(([id, [x, y]]) => { const c = byId.get(id); return {comic_id: c.comic_id, issue_id: c.issue_id, annual: c.annual ? 1 : 0, label: c.label, col: x - 1, row: y - 1}; })
          .sort((a, b) => a.row - b.row || a.col - b.col);
        try {
          const r = await api("/api/connecting/save", {pieces: out, replaces: savedId ? [savedId] : []});
          s.saved = s.saved.filter((p) => p.id !== savedId).concat({id: r.id, pieces: out.map((p) => ({...byId.get(idOf(p)), ...p}))});
          changed();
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
            "aria-pressed": id !== undefined ? String(id === picked) : null,
            "aria-label": id !== undefined ? nameOf(byId.get(id)) + ", column " + x + ", row " + y : "Empty place, column " + x + ", row " + y,
            onclick: () => { if (picked !== null && picked !== id) { const p = picked; put(p, x, y); picked = null; show(p); } else if (id !== undefined) pick(id); }});
          if (id !== undefined) { cell.append(thumb(id), el("span", {text: numberOf(byId.get(id))})); drags(cell, id); }
          drops(cell, (d) => put(d, x, y));
          cells.push(cell);
        }
        grid.replaceChildren(...cells);
        const rest = all.filter((id) => !at.has(id));
        tray.replaceChildren(...(rest.length ? rest.map((id) => {
          const b = el("button", {type: "button", class: "cn-piece" + (id === picked ? " on" : ""), title: byId.get(id).label, "aria-pressed": String(id === picked), onclick: () => pick(id)},
            thumb(id), el("span", {class: "small", text: nameOf(byId.get(id))}));
          drags(b, id);
          return b;
        }) : [el("span", {class: "muted small", text: "Drag or tap a piece here to take it out of the picture."})]));
        go.disabled = !at.size;
        if (focus !== undefined) { const f = [...grid.children, ...tray.children].find((n) => n.dataset.id === focus); if (f) f.focus(); }
      }
      drops(tray, take);
      tray.addEventListener("click", (e) => {  // tapping the tray with a piece picked takes it out: there's no dragging on a phone
        if (picked === null || !at.has(picked) || e.target.closest("button")) return;
        const id = picked;
        picked = null;
        take(id);
        show(id);
      });
      show();
      where.replaceChildren(el("div", {class: "muted small", text: "Drag a piece to its place, or click it and then the place. The arrow keys move a piece; Delete takes it out. A cover saved by itself is kept apart."}),
        el("div", {class: "cn-scroll"}, grid), tray, el("div", {class: "acts-inline small"}, go, el("button", {icon: "close", type: "button", text: "Cancel", onclick: draw}), said));
    }
  }
}

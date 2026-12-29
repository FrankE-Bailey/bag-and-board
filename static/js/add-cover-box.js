// The Add a cover box: a picture you found (dropped, pasted, or by its address) saved as one of an issue's variants.
import {el, api, app, notice} from "./core.js";
import {href} from "./route.js";
import {yandexUrl, sizeLine, checkLine, startName, canAdd, needs, guessLine, compareLines, checking} from "./add-cover.js";

// issue: {comic_id, issue_id, annual, title}; from: Metron's picture {n, image, src, name, called, guess, both} or null; names: covers not in the library
export function addCover(issue, from, names, onSaved) {
  let got = null, gone = false, job = null, checked = false, metron = null;
  const drop = el("div", {class: "ac-drop", tabindex: 0}, el("div", {class: "muted", text: "Drop the picture here, or paste it (Ctrl+V)"}));
  const file = el("input", {type: "file", accept: "image/jpeg,image/png,image/webp", "aria-label": "Picture file", onchange: () => take(file.files[0])});
  const address = el("input", {type: "text", "aria-label": "The picture's address", spellcheck: "false", onkeydown: (e) => { if (e.key === "Enter") fetchIt(); }});
  const get = el("button", {type: "button", icon: "get", text: "Get it", onclick: () => fetchIt()});
  const name = el("input", {type: "text", maxlength: 60, "aria-label": "Which cover it is", list: "ac-names", value: from ? startName(from) : "", oninput: () => ready()});
  const line = el("div", {class: "small", role: "status"}), err = el("div", {class: "small bad", role: "alert"});
  const told = el("div", {class: "small"}), still = el("span", {class: "small muted", role: "status"});
  const check = el("div", {class: "small"}, el("span", {class: "muted", text: checking(false)}));
  const go = el("button", {type: "button", icon: "save", class: "primary", text: "Add it", disabled: true, onclick: save});
  const dlg = el("dialog", {class: "panel popover", "aria-label": "Add a cover"},
    el("div", {class: "bar"}, el("strong", {text: "Add a cover: " + issue.title}),
      el("button", {type: "button", icon: "close", class: "right", text: "Cancel", onclick: () => dlg.close()})),
    el("div", {class: "pad form"},
      from ? el("div", {class: "acts-inline"}, el("a", {class: "button", icon: "search", href: yandexUrl(from.image), target: "_blank", rel: "noopener noreferrer",
        text: "Find a bigger copy on Yandex"}), el("span", {class: "muted small", text: "Yandex is sent only the address of Metron's picture."})) : null,
      el("div", {class: "ac-pics"}, from ? el("figure", {}, el("img", {src: from.src, alt: "Metron's picture", onload: (e) => { metron = {w: e.target.naturalWidth, h: e.target.naturalHeight}; say(); }}),
        el("figcaption", {class: "muted small", text: "Metron's"})) : null, el("figure", {}, drop, el("figcaption", {class: "muted small", text: "Yours"}))),
      from ? el("div", {class: "muted small", text: "Compare them closely: bigger copies often come from shops, with a logo or a watermark added."}) : null,
      el("div", {class: "field"}, el("span", {class: "small muted", text: "Or a file"}), file),
      el("div", {class: "field"}, el("span", {class: "small muted", text: "Or the picture's own address"}), el("div", {class: "acts-inline ac-row"}, address, get)),
      el("div", {class: "field"}, el("span", {class: "small muted", text: "Which cover it is"}), name, el("datalist", {id: "ac-names"}, ...names.map((t) => el("option", {value: t.slice(0, 60)}))),
        guessLine(from) ? el("div", {class: "small muted", text: guessLine(from)}) : null,
        names.length ? el("div", {class: "acts-inline"}, el("span", {class: "small muted", text: "Not in your library:"}),
          ...names.slice(0, 12).map((t) => el("button", {type: "button", class: "chip small", text: t, onclick: () => { name.value = t.slice(0, 60); ready(); }}))) : null),
      line, told, check, err,
      el("div", {class: "muted small", text: "Saved as a one-page .cbz in the series' Variants folder. If you share that folder on DC, others can get it too."}),
      el("div", {class: "acts-inline"}, go, still)));

  const say = () => { line.textContent = got ? sizeLine(got, metron) : ""; };
  const ready = () => { go.disabled = !canAdd(got, name.value, checked); still.textContent = needs(got, name.value, checked); };
  // the same cover as Metron's? One the library has?
  async function compare(it) {
    told.replaceChildren();
    let c;
    try { c = await api("/api/covers/compare", {comic_id: issue.comic_id, issue_id: issue.issue_id, annual: issue.annual, n: from ? from.n : null, data: it.data}); } catch (e) { return; }
    if (gone || got !== it) return;  // another picture since
    told.replaceChildren(...compareLines(c).map((l) => el("div", {class: l.warn ? "warn" : "", text: l.text})));
  }
  function show(url) {
    const img = el("img", {src: url, alt: "The picture to add"});
    img.onload = () => { got.w = img.naturalWidth; got.h = img.naturalHeight; drop.replaceChildren(img); err.textContent = ""; say(); ready(); compare(got); };
    img.onerror = () => { got = null; told.replaceChildren(); err.textContent = "That isn't a picture this can use."; say(); ready(); };
  }
  function take(f) {
    if (!f) return;
    const r = new FileReader();
    r.onload = () => { got = {data: String(r.result).split(",")[1] || ""}; show(r.result); };
    r.readAsDataURL(f);
  }
  async function fetchIt() {
    if (!address.value.trim()) return;
    get.disabled = true; err.textContent = "";
    try { const p = await api("/api/covers/fetch", {url: address.value}); got = {data: p.data}; show("data:" + p.type + ";base64," + p.data); }
    catch (e) { err.textContent = e.message; }
    get.disabled = false;
  }
  async function save() {
    go.disabled = true; err.textContent = "";
    try {
      const r = await api("/api/covers/add", {comic_id: issue.comic_id, issue_id: issue.issue_id, annual: issue.annual, name: name.value, data: got.data});
      if (!r.saved) { err.textContent = r.skipped.join(" "); return ready(); }
      dlg.close();
      notice("Added " + r.name + ". You can undo it in Filing history.");
      onSaved();
    } catch (e) { err.textContent = e.message; ready(); }
  }
  // is it already shared? The same search as Find variant covers, for this issue alone
  async function look() {
    let found = null;
    try {
      ({job} = await api("/api/series/" + encodeURIComponent(issue.comic_id) + "/search", {mode: "variants", issue_ids: [issue.issue_id], auto: false, aside: true}));
      if (gone) return stop();
      for (let n = 0; n < 60 && !gone;) {
        const j = await api("/api/jobs/" + encodeURIComponent(job));
        if (j.state === "done") { found = j.issues[0] || null; break; }
        if (j.state === "error" || j.state === "cancelled") break;
        if (j.state === "running") n++;  // time spent waiting for another search doesn't count
        check.firstChild.textContent = checking(j.state === "queued");
        await new Promise((r) => setTimeout(r, 2000));
      }
    } catch (e) { /* said below */ }
    if (gone) return;
    checked = true;
    ready();
    const c = checkLine(found, app.airdcOk);
    check.replaceChildren(el("div", {class: c.found ? "warn" : "", text: c.text}),
      c.found ? el("ul", {}, ...c.names.slice(0, 12).map((t) => el("li", {class: "path", text: t}))) : "",
      c.found ? el("a", {href: href("find-variants", {series: issue.comic_id, issues: issue.issue_id}), text: "Open them in Find variant covers", onclick: () => dlg.close()}) : "");
  }
  dlg.addEventListener("paste", (e) => { const f = [...e.clipboardData.files][0]; if (f) { e.preventDefault(); take(f); } });
  dlg.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  dlg.addEventListener("dragleave", () => drop.classList.remove("over"));
  dlg.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("over");
    const f = e.dataTransfer.files[0], u = e.dataTransfer.getData("text/uri-list").split("\n")[0];
    if (f) take(f); else if (u) { address.value = u.trim(); fetchIt(); }
  });
  const stop = () => api("/api/jobs/" + encodeURIComponent(job) + "/stop", {}).catch(() => {});
  dlg.addEventListener("close", () => { gone = true; if (job && !checked) stop(); dlg.remove(); });
  document.body.append(dlg);
  dlg.showModal();
  ready();
  look();
}

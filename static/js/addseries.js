// Add series: search ComicVine by name and add the chosen volume, with its format (added from ComicVine).
import {pictureUrl} from "./images.js";
import {FORMATS, WANTS, wantSays} from "./trades.js";
import {el, api, store, seriesButton, relabel} from "./core.js";

// volume: {volume_id, name} opens on that one series (Format + Add) without asking ComicVine; the box keeps prefill for a manual search
// onAdded: called after each series added, so the page underneath can say so
export function openAddSeries(prefill = "", volume = null, onAdded = null) {
  const box = el("input", {type: "search", placeholder: "Series name", "aria-label": "Series name", value: prefill});
  const list = el("div", {class: "cv-results"});
  const status = el("div", {class: "muted small"});
  const says = el("span", {class: "muted small"});
  const want = el("select", {"aria-label": "Which issues to want", class: "small", onchange: () => {
    store.set("mad.addwant", want.value);
    says.textContent = wantSays(want.value);
  }}, ...Object.entries(WANTS).map(([k, t]) => el("option", {value: k, text: t})));
  want.value = store.get("mad.addwant", "all") in WANTS ? store.get("mad.addwant", "all") : "all";
  says.textContent = wantSays(want.value);
  const dlg = el("dialog", {class: "panel addseries", "aria-label": "Add series"});
  async function search() {
    const q = box.value.trim();
    if (q.length < 2) { status.textContent = "Type at least 2 letters."; return; }
    status.textContent = "Searching ComicVine…"; list.replaceChildren();
    let r;
    try { r = await api("/api/cv/search?q=" + encodeURIComponent(q)); }
    catch (e) { status.textContent = e.message; return; }
    status.textContent = r.results.length ? r.results.length + " volumes" : "ComicVine found nothing by that name.";
    list.replaceChildren(...r.results.map(volumeRow));
  }
  function volumeRow(v) {
    let picked = false;  // left alone, the format is the app's to tell: it sees the issues' names when adding
    const act = v.in_catalogue ? el("span", {}, el("span", {class: "badge", text: "In library"}), " ", seriesButton(v.volume_id))
      : el("button", {icon: "add", type: "button", class: "primary", text: "Add", onclick: async (e) => {
          const b = e.target; b.disabled = true; relabel(b, "Adding…");
          try {
            const done = await api("/api/series/add", {volume_id: v.volume_id, format: picked ? fmt.value : undefined, want: want.value});
            b.replaceWith(el("span", {class: "st-finished small"}, el("span", {text: ((done && done.message) || "Added") + " "}),
              seriesButton(done && done.comic_id)));
            if (onAdded) onAdded();
          } catch (err) { b.disabled = false; relabel(b, "Add"); status.textContent = err.message; }
        }});
    const fmt = el("select", {"aria-label": "Format of " + (v.name || "this series"), class: "small", onchange: () => { picked = true; }},
      ...Object.entries(FORMATS).map(([k, t]) => el("option", {value: k, text: t})));
    fmt.value = v.format || "issues";
    const pic = pictureUrl(v.cover_url);
    const img = pic ? el("img", {src: pic, alt: "", loading: "lazy", decoding: "async"}) : el("div", {class: "noimg"});
    return el("div", {class: "cv-row"}, img,
      el("div", {class: "cv-name"}, el("strong", {text: v.name || "?"}), " ", el("span", {class: "muted", text: v.start_year ? "(" + v.start_year + ")" : ""})),
      el("div", {class: "muted small", text: [v.publisher, v.issues != null ? v.issues + " issue" + (v.issues === 1 ? "" : "s") : "", "CV " + v.volume_id].filter(Boolean).join(" · ")}),
      el("div", {class: "acts-inline"}, ...(v.in_catalogue ? [act] : [fmt, act])));
  }
  box.addEventListener("keydown", (e) => { if (e.key === "Enter") search(); });
  dlg.append(
    el("div", {class: "bar"}, el("strong", {text: "Add series"}), box,
      el("button", {icon: "search", type: "button", class: "primary", text: "Search", onclick: search}),
      el("button", {icon: "close", type: "button", class: "right", text: "Close", onclick: () => dlg.close()})),
    el("div", {class: "pad"}, el("div", {class: "add-want"}, el("label", {class: "small"}, "Want ", want), says), status, list));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  box.focus();
  if (volume) { status.textContent = "Add this series, or search ComicVine for another."; list.replaceChildren(volumeRow(volume)); }
  else if (prefill) search();
}

// Add series: search ComicVine by name and hand the chosen volume to Mylar (side by side, Mylar's catalogue rules).
import {el, api} from "./core.js";

export function openAddSeries(prefill = "") {
  const box = el("input", {type: "search", placeholder: "Series name", "aria-label": "Series name", value: prefill});
  const list = el("div", {class: "cv-results"});
  const status = el("div", {class: "muted small"});
  const dlg = el("dialog", {class: "panel addseries", "aria-label": "Add series"});
  async function search() {
    const q = box.value.trim();
    if (q.length < 2) { status.textContent = "Type at least 2 letters."; return; }
    status.textContent = "Searching ComicVine…"; list.replaceChildren();
    let r;
    try { r = await api("/api/cv/search?q=" + encodeURIComponent(q)); }
    catch (e) { status.textContent = e.message; return; }
    status.textContent = r.results.length ? r.results.length + " volumes" : "ComicVine found nothing by that name.";
    list.replaceChildren(...r.results.map(v => {
      const act = v.in_catalogue ? el("span", {class: "badge", text: "In library"})
        : el("button", {type: "button", class: "primary", text: "Add", onclick: async (e) => {
            const b = e.target; b.disabled = true; b.textContent = "Adding…";
            try {
              await api("/api/series/add", {volume_id: v.volume_id});
              b.replaceWith(el("span", {class: "st-finished small", text: "Added to Mylar — it appears here within 2 minutes"}));
            } catch (err) { b.disabled = false; b.textContent = "Add"; status.textContent = err.message; }
          }});
      const img = v.cover_url && /^https:\/\//.test(v.cover_url) ? el("img", {src: v.cover_url, alt: "", loading: "lazy"}) : el("div", {class: "noimg"});
      return el("div", {class: "cv-row"}, img,
        el("div", {}, el("div", {}, el("strong", {text: v.name || "?"}), " ", el("span", {class: "muted", text: v.start_year ? "(" + v.start_year + ")" : ""})),
          el("div", {class: "muted small", text: [v.publisher, v.issues + " issue" + (v.issues === 1 ? "" : "s"), "CV " + v.volume_id].filter(Boolean).join(" · ")})),
        act);
    }));
  }
  box.addEventListener("keydown", (e) => { if (e.key === "Enter") search(); });
  dlg.append(
    el("div", {class: "bar"}, el("strong", {text: "Add series"}), box,
      el("button", {type: "button", class: "primary", text: "Search", onclick: search}),
      el("button", {type: "button", class: "right", text: "Close", onclick: () => dlg.close()})),
    el("div", {class: "pad"}, status, list));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  box.focus();
  if (prefill) search();
}

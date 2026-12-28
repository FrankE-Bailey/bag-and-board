// Extra covers: comics that hold more than one cover, or (with a key in the address) one comic opened by hand. Tick the pages that are covers, name them if you
// like, and they're saved as variant covers; the comic itself is never changed.
import {el, api, notice, relabel} from "../core.js";
import {href} from "../route.js";
import {coversLine, lookingLine, picks, savedLine} from "../extra-covers.js";

const MORE = 6;

export function render(root, params = {}) {
  let gone = false;
  const note = el("span", {class: "muted small", text: "· tick the pages that are covers: each is copied into the series' Variants folder. The comic isn't changed."});
  const all = el("input", {type: "checkbox", onchange: load});
  const body = el("div", {class: "work"});
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Extra covers"}), note,
    params.key ? el("a", {icon: "extra", class: "button small", href: href("extra-covers"), text: "All comics with extra covers"})
      : el("label", {class: "small"}, all, " Show the ones already reviewed")), body));
  // a comic's pages are read when it comes into view: some take a few seconds to unpack
  const seen = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { seen.unobserve(e.target); e.target.dispatchEvent(new Event("seen")); }
  }), {rootMargin: "300px"});
  load();
  return () => { gone = true; seen.disconnect(); };

  async function load() {
    body.replaceChildren(el("div", {class: "empty", text: "Loading…"}));
    let files, looking;
    try { ({files, looking} = await api("/api/extra-covers" + (params.key ? "?key=" + encodeURIComponent(params.key) : all.checked ? "?reviewed=1" : ""))); }
    catch (e) { return body.replaceChildren(el("div", {class: "empty", text: e.message})); }
    if (gone) return;
    if (params.key) return body.replaceChildren(...files.map((f) => card(f, () => {})));
    const still = lookingLine(looking) ? el("div", {class: "muted small pad", text: lookingLine(looking)}) : "";
    if (!files.length) return body.replaceChildren(still, el("div", {class: "empty", text: still ? "Nothing found yet." : "No comics with extra covers to review."}));
    const left = el("div", {class: "muted small pad"});
    let n = files.filter((f) => !f.reviewed).length;
    const tally = () => { left.textContent = n + " comic" + (n === 1 ? "" : "s") + " to review"; };
    tally();
    body.replaceChildren(still, left, ...files.map((f) => card(f, () => { n--; tally(); })));
  }

  function card(f, onDone) {
    const ticks = new Map();
    const strip = el("div", {class: "xc-strip"}, el("span", {class: "muted small", text: "Reading the pages…"}));
    const said = el("span", {class: "small"});
    const acts = el("div", {class: "acts-inline small"});
    const box = el("div", {class: "fcard xc-card"},
      el("div", {class: "bar"}, el("a", {href: href("series", {id: f.comic_id}), text: f.series + (f.year ? " (" + f.year + ")" : "")}),
        el("strong", {text: (f.annual ? "Annual #" : "#") + (f.number || "?")}), el("span", {class: "muted small", text: [coversLine(f), f.reviewed ? "reviewed" : ""].filter(Boolean).join(" · ")})),
      el("div", {class: "muted small path", text: f.name}), strip, el("div", {class: "xc-foot"}, acts, said));
    let info = null, shown = 0, asked = false;
    // a page that won't open: the comic is tested there and then, to say whether it's damaged
    const blank = (n, img) => {
      img.replaceWith(el("span", {class: "xc-blank muted small", text: "This page can't be opened"}));
      if (asked) return;
      asked = true;
      api("/api/damaged/check", {key: f.key}).then((r) => {
        if (!gone && r.wrong) said.replaceChildren(el("span", {class: "bad", text: "This comic is damaged: " + r.wrong + ". "}), el("a", {href: href("damaged"), text: "Damaged comics"}));
      }).catch(() => {});  // the blank says enough
    };
    const page = (n) => {
      const name = el("input", {type: "text", placeholder: "Name (optional)", "aria-label": "Name for page " + (n + 1), maxlength: 60, disabled: true, list: info.names && info.names.length ? "xc-names-" + f.key : null,
        oninput: () => ticks.set(n, name.value)});
      const tick = el("input", {type: "checkbox", "aria-label": "Page " + (n + 1) + " is a cover"});
      const cell = el("div", {class: "xc-page"}, el("label", {},
        el("img", {src: "/api/extra-covers/page?key=" + encodeURIComponent(f.key) + "&n=" + n, alt: "Page " + (n + 1), loading: "lazy", onerror: (e) => blank(n, e.target)}),
        el("span", {class: "small"}, tick, " " + (n ? "Page " + (n + 1) : "Main cover"))), name);
      const set = () => {
        cell.classList.toggle("on", tick.checked);
        name.disabled = !tick.checked;
        if (tick.checked) ticks.set(n, name.value); else ticks.delete(n);
        relabel(go, ticks.size ? "Save " + ticks.size + " cover" + (ticks.size === 1 ? "" : "s") : "Save covers");
        go.disabled = !ticks.size;
      };
      tick.checked = !f.reviewed && info.likely.includes(n);
      if (n === 0) { tick.disabled = true; name.hidden = true; }  // it is the comic's own cover already
      tick.addEventListener("change", set);
      set();
      return cell;
    };
    const grow = (to) => {
      for (; shown < Math.min(to, info.pages); shown++) strip.append(page(shown));
      more.hidden = every.hidden = shown >= info.pages;
    };
    const go = el("button", {icon: "save", type: "button", class: "primary", text: "Save covers", disabled: true, onclick: async () => {
      go.disabled = none.disabled = true;
      try {
        const r = await api("/api/extra-covers/save", {key: f.key, picks: picks(ticks)});
        if (r.failed && !r.saved) { said.textContent = savedLine(r); go.disabled = none.disabled = false; return; }
        finish(savedLine(r), r.batch);
      } catch (e) { said.textContent = e.message; go.disabled = none.disabled = false; }
    }});
    const none = el("button", {icon: "close", type: "button", text: "No extra covers", title: "Take this comic off the list without saving anything", onclick: async () => {
      none.disabled = true;
      try { await api("/api/extra-covers/reviewed", {key: f.key, reviewed: true}); finish("Taken off the list."); }
      catch (e) { notice(e.message); none.disabled = false; }
    }});
    const more = el("button", {icon: "add", type: "button", text: "Show more pages", hidden: true, onclick: () => grow(shown + MORE)});
    const every = el("button", {icon: "add", type: "button", text: "Show every page", hidden: true, onclick: () => grow(info.pages)});
    const finish = (text, batch) => {
      strip.remove(); acts.remove();
      said.replaceChildren(el("span", {class: "st-finished", text: text + " "}),
        batch ? el("a", {href: href("history"), text: "Undo in Filing history"}) : "");
      if (!f.reviewed) onDone();
    };
    box.addEventListener("seen", async () => {
      try { info = await api("/api/extra-covers/pages?key=" + encodeURIComponent(f.key)); }
      catch (e) { return strip.replaceChildren(el("span", {class: "err small", text: e.message})); }
      if (gone) return;
      strip.replaceChildren();
      if (info.names && info.names.length) box.append(el("datalist", {id: "xc-names-" + f.key}, ...info.names.map((t) => el("option", {value: t.slice(0, 60)}))),
        el("div", {class: "muted small", text: "Click a name box for this issue's cover names, from the Grand Comics Database (comics.org), CC BY-SA 4.0."}));
      acts.append(go, ...(f.listed ? [none] : []), more, every);
      grow(info.show);
    });
    seen.observe(box);
    return box;
  }
}

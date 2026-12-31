// The reading diary (#/diary): every comic read, by day, and the year in numbers.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {byDay, tiles, issueName, readLine, bars} from "../diary-model.js";

export function render(root, {year}) {
  let gone = false;
  const years = el("div", {class: "acts-inline", role: "group", "aria-label": "Year"});
  const body = el("div", {}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {icon: "history", text: "Reading diary"}), years,
    el("a", {class: "button right", icon: "lists", href: href("lists"), text: "Reading lists"})), body));

  const cover = (r) => {
    const img = el("img", {src: "/api/cover/issue/" + encodeURIComponent(r.comic_id) + "/" + encodeURIComponent(r.issue_id) + "?annual=" + (r.annual ? 1 : 0) + "&size=thumb",
      alt: "", loading: "lazy", decoding: "async"});
    img.addEventListener("error", () => img.remove());
    return el("div", {class: "di-cover"}, r.here ? img : null);
  };

  function line(r) {
    const name = issueName(r);
    return el("li", {}, cover(r), el("div", {class: "di-what"},
      r.here ? el("a", {href: href("series", {id: r.comic_id}), text: name}) : el("span", {text: name}),
      el("span", {class: "muted small", text: readLine(r)})),
      el("button", {type: "button", class: "small right", icon: "remove", text: "Remove", "aria-label": "Remove " + name + " from the diary",
        title: "Take this out of the diary. The issue stays marked read.", onclick: async (e) => {
          e.currentTarget.disabled = true;
          try { await api("/api/read/diary/remove", {id: r.id}); } catch (err) { notice("Couldn't remove it: " + err.message); }
          if (!gone) load();
        }}));
  }

  const top = (title, rows, link) => !rows.length ? null : el("div", {class: "di-top"}, el("h3", {text: title}),
    el("ol", {}, ...rows.map((x) => el("li", {}, link(x) ? el("a", {href: link(x), text: x.name || "?"}) : el("span", {text: x.name || "?"}),
      x.year ? el("span", {class: "muted small", text: " (" + x.year + ")"}) : null, el("span", {class: "muted small", text: " · " + x.reads})))));

  async function load() {
    let v;
    try { v = await api("/api/read/diary" + (year ? "?year=" + encodeURIComponent(year) : "")); }
    catch (e) { if (!gone) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    years.replaceChildren(...v.years.map((y) => el("a", {class: "button small" + (y.year === v.year ? " primary" : ""), href: href("diary", {year: y.year}),
      "aria-current": y.year === v.year ? "page" : null, text: String(y.year)})));
    if (!v.reads.length) {
      body.replaceChildren(el("div", {class: "empty", icon: "big-read", text: v.years.length ? "Nothing read in " + v.year + "."
        : "Nothing read yet. Finish a comic in the reader and it's kept here, every time you read it."}));
      return;
    }
    const months = bars(v.months);
    body.replaceChildren(...[
      el("div", {class: "dash-tiles"}, ...tiles(v.totals).map((t) => el("div", {class: "dash-tile"}, el("span", {class: "muted small", text: t.label}), el("strong", {text: t.value})))),
      v.totals.reads ? el("div", {class: "di-year"},
        el("ul", {class: "di-months", "aria-label": "Comics read each month"}, ...months.map((m) => el("li", {title: m.says, "aria-label": m.says},
          el("span", {class: "small", text: m.n ? String(m.n) : ""}), el("i", {style: "height:" + m.high + "%"}), el("span", {class: "muted small", text: m.name})))),
        top("Most read series", v.top_series, (s) => s.here ? href("series", {id: s.comic_id}) : null),
        top("Most read writers and artists", v.top_people, (p) => href("explore", {kind: "person", id: p.id}))) : null,
      v.totals.hand ? el("div", {class: "pad muted small", text: v.totals.hand + " marked read by hand, not counted in the numbers above."}) : null,
      ...byDay(v.reads).map((g) => el("section", {class: "di-day"}, el("h3", {text: g.title}), el("ul", {}, ...g.reads.map(line))))].filter(Boolean));
  }
  load();
  return () => { gone = true; };
}

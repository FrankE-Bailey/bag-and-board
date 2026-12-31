// The dashboard (#/): what needs you, what to read next, what's new this week, what arrived lately, and the
// library in numbers. Each section loads on its own, so a slow one never holds up the rest.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {VIEW_ICONS} from "../icons.js";
import {placeholder} from "./library.js";
import {notNow, surprise} from "../pile.js";
import {needsYou, readingLine, libraryNumbers} from "../dashboard-model.js";

const cover = (comicId, issueId, annual) => "/api/cover/issue/" + encodeURIComponent(comicId) + "/" +
  encodeURIComponent(issueId) + "?annual=" + (annual ? 1 : 0) + "&size=thumb";

function card(link, src, fallback, title, sub, progress) {
  const img = el("img", {src, alt: "", loading: "lazy", decoding: "async"});
  img.addEventListener("error", () => img.replaceWith(placeholder(fallback)));
  return el("a", {class: "card", href: link},
    el("div", {class: "cover"}, img),
    progress != null ? el("div", {class: "dash-prog", title: Math.round(progress * 100) + "% read"},
      el("i", {style: "width:" + Math.round(progress * 100) + "%"})) : null,
    el("div", {class: "cap"}, el("span", {class: "title", text: title}), sub ? el("span", {class: "muted small", text: sub}) : null));
}

export function render(root) {
  let gone = false;
  const part = (title, pic, link, linkText, more = null) => {
    const body = el("div", {}, el("div", {class: "empty", text: "Loading…"}));
    root.append(el("section", {class: "panel"},
      el("div", {class: "bar"}, el("strong", {icon: pic, text: title}), link ? el("a", {class: "right small", href: link, text: linkText}) : null, more),
      body));
    return (...kids) => { if (!gone) body.replaceChildren(...kids); };
  };
  const failed = (set) => (e) => set(el("div", {class: "empty", text: e.message}));
  const shelf = (cards) => el("div", {class: "shelf dash-shelf"}, ...cards);

  const needs = part("Needs you", "held");
  const reading = part("Continue reading", "read", href("lists"), "Reading lists", el("button", {type: "button", class: "small", icon: "bolt", text: "Surprise me",
    title: "Open an unread comic picked at random", onclick: () => surprise()}));
  const next = part("Read next", "pages", href("pile"), "The whole pile");
  const nextPanel = root.lastElementChild;
  nextPanel.hidden = true;  // until there's something on it
  const week = part("New this week in your series", "releases", href("releases"), "Releases");
  const recent = part("Recently added", "bagged", href("history"), "Filing history");
  const numbers = part("Library", "library", href("library"), "Library");

  const got = (path) => api(path).catch(() => null);
  Promise.all([got("/api/queue"), got("/api/library"), got("/api/dead-ends"), got("/api/drop"), got("/api/dashboard/waiting")]).then(([q, lib, dead, drop, waiting]) => {
    const chips = needsYou({queue: q, library: lib, deadEnds: dead, drop, waiting});
    needs(chips.length
      ? el("div", {class: "dash-needs"}, ...chips.map((c) => c.view
          ? el("a", {class: "dash-chip" + (c.bad ? " bad" : ""), href: href(c.view, c.params), icon: VIEW_ICONS[c.view] || "library", text: c.text})
          : el("span", {class: "dash-chip" + (c.bad ? " bad" : ""), title: c.hint || null, icon: "held", text: c.text})))
      : el("div", {class: "empty", icon: "big-best", text: "Nothing needs you: no held filings, nothing to import or sort out."}));
  });

  api("/api/read/home").then((r) => {
    const go = (x, says, progress) => card(href("read", {key: x.key, issue: x.issue_id}), cover(x.comic_id, x.issue_id, x.annual), "?", x.label, says, progress);
    nextPanel.hidden = !r.pile.length;
    next(shelf(r.pile.slice(0, 8).map((x) => go(x, null, x.progress))));
    reading(r.continue.length
      ? shelf(r.continue.map((x) => {
          const c = el("div", {class: "dash-go"}, go(x, readingLine(x), x.kind === "progress" ? x.progress : null),
            el("button", {type: "button", class: "small", text: "Not now", "aria-label": "Not now: " + x.label, title: "Take it off this row until you open the series again", onclick: async () => {
              try { await notNow(x.comic_id); } catch (e) { return notice(e.message); }
              c.remove();
            }}));
          return c;
        }))
      : el("div", {class: "empty", icon: "big-read", text: "Nothing on the go. Open an issue with Read on a series page and it shows here."}));
    recent(r.recent.length
      ? shelf(r.recent.map((x) => card(href("series", {id: x.comic_id}), cover(x.comic_id, x.issue_id, x.annual), "?",
          x.count > 1 ? x.series : x.label, x.count > 1 ? x.count + " issues added" : null)))
      : el("div", {class: "empty", text: "No files in the library yet."}));
  }).catch((e) => { failed(reading)(e); failed(recent)(e); });

  api("/api/releases").then((r) => {
    const items = r.yours.flatMap((g) => g.items);
    week(items.length
      ? el("div", {}, shelf(items.slice(0, 12).map((i) => card(href("series", {id: i.comic_id}),
          cover(i.comic_id, i.issue_id, i.annual), "#" + (i.number || "?"), i.series + " #" + i.number, i.status))),
        items.length > 12 ? el("div", {class: "pad muted small", text: (items.length - 12) + " more on the Releases page"}) : null)
      : el("div", {class: "empty", text: r.fetching ? "Releases are being fetched from ComicVine…" : "None of your series has an issue out this week."}));
  }).catch(failed(week));

  Promise.all([got("/api/library"), got("/api/catalogue"), got("/api/series?mode=wanted"), got("/api/explore/status"), got("/api/backups")])
    .then(([lib, cat, wanted, explore, backups]) => {
      const tiles = libraryNumbers({library: lib, catalogue: cat, wanted, explore, backups, now: Date.now()});
      numbers(el("div", {},
        el("div", {class: "dash-tiles"}, ...tiles.map((t) => el(t.view ? "a" : "div", {class: "dash-tile", href: t.view ? href(t.view) : null},
          el("span", {class: "muted small", text: t.label}), el("strong", {text: t.value})))),
        el("div", {class: "pad muted small"}, "Reading on a tablet: add ",
          el("code", {text: location.origin + "/opds"}), " as an OPDS catalogue in Chunky, Panels or KyBook.")));
    });

  return () => { gone = true; };
}

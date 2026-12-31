// One issue's variant covers: its own cover first, then every variant file the library has tied to it.
import {el, api, notice, store} from "../core.js";
import {href} from "../route.js";
import {size, fromIssue, withoutLabel, coversIn} from "../format.js";
import {baseName} from "../work.js";
import {connects} from "../connecting.js";
import {missingPictures} from "../cover-pictures.js";
import {addCover} from "../add-cover-box.js";

const coverSize = () => Number(store.get("mad.vsize", "200")) || 200;
const spanWide = () => store.get("mad.vwide", "1") === "1";
const open = async (path) => { try { await api("/api/open", {path}); } catch (e) { notice(e.message); } };

export function render(root, params) {
  const id = params.id, iid = params.issue, annual = params.annual === "1";
  const head = el("div", {class: "bar"});
  const body = el("div", {class: "vgrid"}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, head, body));
  load().catch(e => body.replaceChildren(el("div", {class: "empty", text: e.message})));

  let extra = null;  // Metron's pictures, once they're here

  async function load() {
    const [g, v] = await Promise.all([api("/api/series/" + encodeURIComponent(id) + "/gallery"),
                                      api("/api/library/variants?comic_id=" + encodeURIComponent(id))]);
    const issue = g.issues.find(i => i.issue_id === iid && !!i.annual === annual);
    const mine = v.files.filter(f => f.issue_id === iid && !!f.annual === annual);
    let inside = {};  // the files holding several covers, or whose first page isn't one
    if (mine.length) try { inside = (await api("/api/library/variants/inside?comic_id=" + encodeURIComponent(id) + "&issue_id=" + encodeURIComponent(iid) + (annual ? "&annual=1" : ""))).files; } catch (e) { /* the first pages then */ }
    const held = mine.reduce((n, f) => n + (inside[f.key] || [0]).length, 0);
    const name = g.detail ? g.detail.name : "Series";
    const num = issue ? (annual ? "Annual #" : "#") + issue.number : "";
    head.replaceChildren(el("a", {href: href("series", {id}), icon: "left", text: name}),
      el("strong", {text: " " + name + " " + num}),
      el("span", {class: "muted small", text: " · " + held + " variant cover" + (held === 1 ? "" : "s")}),
      el("a", {icon: "variant", class: "button small right", href: href("find-variants", {series: id, issues: iid}), text: "Find variant covers",
        title: "Search for variant covers of this issue that aren't in the library yet"}),
      issue ? el("button", {type: "button", icon: "add", class: "small", text: "Add a cover…", title: "Save a picture you found as one of this issue's variant covers", onclick: () => add(null)}) : null,
      el("label", {class: "small"}, "Size ", el("input", {type: "range", min: 120, max: 320, step: 10, value: coverSize(),
        "aria-label": "Cover size", oninput: (e) => { store.set("mad.vsize", e.target.value); for (const b of [body, extra]) if (b) b.style.setProperty("--vcover", e.target.value + "px"); }})),
      el("label", {class: "small", title: "A cover wider than it is tall (a wraparound) takes two spaces in the grid"},
        el("input", {type: "checkbox", checked: spanWide(), onchange: (e) => {
          store.set("mad.vwide", e.target.checked ? "1" : "0"); body.classList.toggle("spanwide", e.target.checked);
        }}), " Wraparounds span two"));
    if (mine.some(f => connects(f.label) || connects(baseName(f.path)))) bigger();
    body.classList.toggle("spanwide", spanWide());
    body.style.setProperty("--vcover", coverSize() + "px");
    const cards = [];
    let gcd = null;  // what the Grand Comics Database calls this issue's covers, when a copy of it was read
    if (!annual) try { gcd = await api("/api/cover-names/issue?comic_id=" + encodeURIComponent(id) + "&issue_id=" + encodeURIComponent(iid)); } catch (e) { /* the page works without */ }
    const short = (path) => issue ? fromIssue(baseName(path), issue.number) : baseName(path);
    const issueSrc = (sz) => "/api/cover/issue/" + encodeURIComponent(id) + "/" + encodeURIComponent(iid) +
      "?annual=" + (annual ? 1 : 0) + "&size=" + sz;
    cards.push({src: issueSrc, title: "Main cover", sub: issue && issue.best ? short(issue.best.path) : "", path: issue && issue.best ? issue.best.path : null});
    for (const f of mine) {
      const label = f.label && f.label !== "variant" ? f.label : "Variant";
      const fronts = coversIn(label, inside[f.key]);
      for (const c of fronts) {
        const src = (sz) => "/api/cover/file?key=" + encodeURIComponent(f.key) + "&size=" + sz + (c.n === null ? "" : "&n=" + c.n);
        const called = gcd && gcd.named[fronts.length > 1 ? f.key + "#" + c.n : f.key];
        cards.push({src, title: c.title, sub: withoutLabel(short(f.path), label) + (f.size ? " · " + size(f.size) : "") + c.of, path: f.path,
          called: called && called.toLowerCase() !== c.title.toLowerCase() ? called : null});
      }
    }
    let listed = [];  // ComicVine's list of the covers not in the library, for when the database has none
    const names = gcd && gcd.known ? missingCovers(gcd) : null;
    if (names) body.after(names);
    function add(from) {
      addCover({comic_id: id, issue_id: iid, annual, title: name + " " + num}, from, gcd && gcd.known ? gcd.missing : listed, () => { root.replaceChildren(); render(root, params); });
    }
    pictures(names);
    if (!mine.length) {
      body.replaceChildren(card(cards[0], 0), el("div", {class: "empty", text: "No variant covers of this issue in the library."}));
      return;
    }
    body.replaceChildren(...cards.map(card));

    function missingCovers(g) {
      const n = g.missing.length;
      return el("div", {class: "vmissing"},
        el("strong", {text: n ? "Not in your library (" + n + " of " + g.known + ")" : "You have every variant cover that's listed (" + g.known + ")"}),
        n ? el("ul", {}, ...g.missing.map((t) => el("li", {text: t}))) : null,
        n && g.unnamed ? el("div", {class: "muted small", text: (g.unnamed === 1 ? "One of your covers has" : g.unnamed + " of your covers have") +
          " a name that doesn't say which it is, so it may be one of these."}) : null,
        el("div", {class: "muted small", text: g.credit}));
    }

    // the covers not in the library that Metron has a picture of: it may take some seconds the first time
    async function pictures(names) {
      let p;
      try { p = await api("/api/cover-pictures/issue?comic_id=" + encodeURIComponent(id) + "&issue_id=" + encodeURIComponent(iid) + (annual ? "&annual=1" : "")); } catch (e) { return; }
      listed = p.listed || [];
      if (!p.on || !root.isConnected || !(p.pictures.length || p.error)) return;
      const first = cards.length;
      draw({});
      if (!mine.length || !p.pictures.length) return;
      let same;  // the ones that look like a cover in the library, whatever it's called
      try { ({same} = await api("/api/cover-pictures/same?comic_id=" + encodeURIComponent(id) + "&issue_id=" + encodeURIComponent(iid) + (annual ? "&annual=1" : ""))); } catch (e) { return; }
      if (root.isConnected && Object.keys(same).length) draw(same);

      function draw(same) {
        const shown = missingPictures(p.pictures, mine.length > 0, same).map((c) => ({...c, path: null, called: null, from: p.pictures.find((x) => x.n === c.n),
          src: (sz) => "/api/cover/metron?issue_id=" + encodeURIComponent(iid) + "&n=" + c.n + "&size=" + sz}));
        cards.length = first;
        cards.push(...shown);
        if (extra) extra.remove();
        extra = null;
        if (!shown.length && !p.error) return;
        const box = el("div", {class: "vmissing"}, el("strong", {text: mine.length ? "Pictures of covers you may not have" : "Pictures of covers you don't have"}),
          p.error ? el("div", {class: "muted small", text: p.error}) : null,
          shown.length ? el("div", {class: "vgrid flush"}, ...shown.map((c, k) => card(c, first + k))) : null,
          shown.length ? el("div", {class: "muted small"}, p.credit + " ", el("a", {href: "https://metron.cloud/", target: "_blank", rel: "noopener noreferrer", text: "metron.cloud"})) : null);
        box.style.setProperty("--vcover", coverSize() + "px");
        extra = box;
        (names || body).after(box);
      }
    }

    // one of its covers joins up with others in the library: a link to the picture
    async function bigger() {
      let sets;
      try { sets = (await api("/api/connecting")).sets; } catch (e) { return; }
      if (!sets.some(s => s.covers.length > 1 && s.covers.some(c => c.comic_id === id && c.issue_id === iid))) return;
      head.append(el("a", {icon: "connecting", class: "button small", href: href("connecting", {comic: id, issue: iid}), text: "Part of a bigger picture",
        title: "One of these covers joins up with others: see them together"}));
    }

    function card(c, n) {
      const img = el("img", {src: c.src("thumb"), alt: c.title, loading: "lazy", decoding: "async"});
      img.addEventListener("error", () => img.replaceWith(el("div", {class: "vnocover", text: "No cover"})));
      // a wraparound: mark it so the grid can give it two spaces, and fetch the bigger picture so it stays sharp
      img.addEventListener("load", () => {
        if (img.naturalWidth <= img.naturalHeight || box.classList.contains("wrap")) return;
        box.classList.add("wrap");
        img.src = c.src("large");
      });
      const box = el("div", {class: "vcard"},
        el("button", {type: "button", class: "vcover", "aria-label": "Zoom " + c.title, onclick: () => zoom(n)}, img),
        el("div", {class: "vtitle", text: c.title}),
        c.called ? el("div", {class: "small", title: "Its name in the Grand Comics Database", text: c.called}) : null,
        el("div", {class: "muted small path", text: c.sub}),
        c.path ? el("button", {icon: "open", type: "button", text: "Open", onclick: () => open(c.path)}) : null,
        c.from ? el("button", {icon: "search", type: "button", text: "Find and add…", title: "Look for a bigger copy of this cover and add it to your library",
          onclick: () => add({...c.from, src: c.src("large")})}) : null);
      return box;
    }

    function zoom(start) {
      let n = start;
      const img = el("img", {alt: ""});
      const info = el("div", {class: "lb-info"});
      const dlg = el("dialog", {class: "lightbox", "aria-label": "Cover"},
        el("button", {type: "button", class: "lb-nav lb-prev", "aria-label": "Previous", icon: "left", onclick: () => go(n - 1)}),
        el("div", {class: "lb-main"}, img, info),
        el("button", {type: "button", class: "lb-nav lb-next", "aria-label": "Next", icon: "right", onclick: () => go(n + 1)}),
        el("button", {type: "button", class: "lb-close", "aria-label": "Close", icon: "close", onclick: () => dlg.close()}));
      function go(k) {
        n = Math.max(0, Math.min(cards.length - 1, k));
        const c = cards[n];
        img.src = c.src("large");
        img.alt = c.title;
        info.replaceChildren(el("div", {}, el("strong", {text: c.title}), el("span", {class: "muted", text: "  " + (n + 1) + " of " + cards.length})),
          el("div", {class: "small muted", text: c.sub}));
      }
      dlg.addEventListener("keydown", (e) => {
        if (e.key === "ArrowLeft") go(n - 1);
        if (e.key === "ArrowRight") go(n + 1);
      });
      dlg.addEventListener("close", () => dlg.remove());
      document.body.append(dlg);
      go(start);
      dlg.showModal();
    }
  }
}

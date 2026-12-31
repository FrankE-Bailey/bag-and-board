// The rules of a smart list: pick, fill in, see how many issues that is, keep.
import {el, api, notice} from "./core.js";
import {RULES, ORDERS, freshRule, filled} from "./mine-model.js";

// smart: the rules to start from, or null; keep(smart) saves them and may throw; cancel()
export function rulesEditor(smart, keep, cancel) {
  let rules = smart ? smart.rules.map((r) => ({...r})) : [freshRule("have"), freshRule("read")], asked = 0, timer = null;
  const options = (pairs, now) => pairs.map(([value, text]) => el("option", {value, text, selected: value === now}));
  const any = el("select", {"aria-label": "How the rules work together", onchange: () => look()}, ...options([["all", "All of these"], ["any", "Any of these"]], smart && smart.any ? "any" : "all"));
  const order = el("select", {"aria-label": "Order", onchange: () => look()}, ...options(Object.entries(ORDERS), smart ? smart.order : "series"));
  const box = el("div", {class: "sm-rules"}), line = el("div", {class: "muted small", role: "status"});
  const go = el("button", {type: "button", class: "primary", icon: "save", text: "Keep these rules", onclick: async () => {
    go.disabled = true;
    try { await keep(now()); } catch (e) { notice(e.message); go.disabled = false; }
  }});
  const now = () => ({rules, any: any.value === "any", order: order.value, ...(smart ? {limit: smart.limit} : {})});

  function value(r) {
    const R = RULES[r.f];
    if (R.choices) return el("select", {"aria-label": R.text, onchange: (e) => { r.v = e.target.value; look(); }}, ...options(R.choices, r.v));
    if (!R.type) return null;
    return el("input", {type: R.type, "aria-label": R.text, value: r.v, min: R.min, max: R.max, maxlength: R.type === "text" ? 100 : null, list: R.list ? "mine-tags" : null,
      oninput: (e) => { r.v = R.type === "number" ? parseInt(e.target.value, 10) : e.target.value; look(); }});
  }
  function draw() {
    box.replaceChildren(...rules.map((r, n) => el("div", {class: "sm-rule"},
      el("select", {"aria-label": "Rule", onchange: (e) => { rules[n] = freshRule(e.target.value); draw(); }}, ...options(Object.entries(RULES).map(([f, R]) => [f, R.text]), r.f)),
      el("select", {"aria-label": "Is or isn't", onchange: (e) => { if (e.target.value === "no") r.no = true; else delete r.no; look(); }}, ...options([["yes", "yes"], ["no", "not"]], r.no ? "no" : "yes")),
      value(r),
      el("button", {type: "button", class: "small", icon: "remove", text: "Remove", "aria-label": "Remove the rule " + RULES[r.f].text, disabled: rules.length === 1, onclick: () => { rules.splice(n, 1); draw(); }}))));
    look();
  }
  function look() {
    clearTimeout(timer);
    go.disabled = !filled(rules);
    if (go.disabled) { line.textContent = "Fill in every rule."; return; }
    const mine = ++asked;
    timer = setTimeout(async () => {
      try {
        const r = await api("/api/lists/look", {smart: now()});
        if (mine === asked) line.textContent = r.count ? (r.count >= 500 ? "The first " : "") + r.count + (r.count === 1 ? " issue: " : " issues: ") + r.first.join(", ") + (r.count > r.first.length ? "…" : "") : "Nothing in your library fits these rules now.";
      } catch (e) { if (mine === asked) line.textContent = e.message; }
    }, 300);
  }
  draw();
  return el("div", {class: "sm-edit"}, el("div", {class: "acts-inline"}, any, order), box,
    el("div", {class: "acts-inline"}, el("button", {type: "button", icon: "add", text: "Add a rule", onclick: () => { rules.push(freshRule("stars")); draw(); }})), line,
    el("div", {class: "acts-inline"}, go, el("button", {type: "button", text: "Cancel", icon: "close", onclick: cancel})));
}

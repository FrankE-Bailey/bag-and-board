"""Smart lists: rules that pick the library's issues each time the list is opened. A list's rules are
{rules: [{f: which rule, v: its value, no: true for "isn't"}], any: one is enough, order, limit}."""
import catalogue
import cvdb

MOST = 500  # issues on one list
RULES_MOST = 20
ORDERS = {
    "series": "lower(s.name), s.year, i.comic_id, i.annual, i.int_number",
    "date": "coalesce(nullif(nullif(i.issue_date, ''), '0000-00-00'), '9'), lower(s.name), i.annual, i.int_number",
    "stars": "coalesce(m.stars, 0) desc, lower(s.name), i.annual, i.int_number",
    "new": "(select max(f.mtime) from files f where f.comic_id = i.comic_id and f.issue_id = i.issue_id and f.annual = i.annual) desc nulls last, "
           "lower(s.name), i.int_number",
}
_HAVE = "{have}"
_YEAR = "cast(substr(i.issue_date, 1, 4) as integer)"
# value -> SQL, for the rules with a set of answers
_CHOICES = {
    "have": {"have": _HAVE, "wanted": "(i.status = 'Wanted' and not " + _HAVE + ")", "skipped": "(i.status <> 'Wanted' and not " + _HAVE + ")"},
    "read": {"unread": "r.issue_id is null", "begun": "coalesce(r.finished, 1) = 0", "read": "coalesce(r.finished, 0) = 1"},
    "key": {True: "exists (select 1 from gcd_keys k where k.comic_id = i.comic_id and k.issue_id = i.issue_id and i.annual = 0)"},
    "note": {True: "(coalesce(m.note, '') <> '')"},
}
_STARS = {"stars": "coalesce(m.stars, 0) >= ?", "series_stars": "coalesce(sm.stars, 0) >= ?"}
_YEARS = {"from": _YEAR + " >= ?", "to": "(" + _YEAR + " between 1 and ?)"}
_WORDS = {
    "series": "coalesce(s.name, '') like ? escape '!'",
    "publisher": "coalesce(s.publisher, '') like ? escape '!'",
    "who": "exists (select 1 from cv_issue_credit cr join cv_entity e on e.kind = cr.kind and e.entity_id = cr.entity_id "
           "where cr.issue_id = i.issue_id and cr.kind in ('person', 'character', 'team', 'arc') and e.name like ? escape '!')",
}
_TAG = ("exists (select 1 from mine_tags t where t.comic_id = i.comic_id and ((t.issue_id = i.issue_id and t.annual = i.annual) or t.issue_id = '') "
        "and t.tag = ? collate nocase)")


class RuleError(ValueError):
    pass


def check(smart) -> dict:
    """The rules, complete and in one shape. RuleError says what's wrong."""
    if not isinstance(smart, dict) or not isinstance(smart.get("rules"), list) or not smart["rules"]:
        raise RuleError("Give the list at least one rule")
    if len(smart["rules"]) > RULES_MOST:
        raise RuleError("That's more than %d rules" % RULES_MOST)
    out = []
    for r in smart["rules"]:
        f, v = (r.get("f"), r.get("v")) if isinstance(r, dict) else (None, None)
        if f in _CHOICES:
            ok = isinstance(v, (str, bool)) and v in _CHOICES[f]
        elif f in _STARS:
            ok = type(v) is int and 1 <= v <= 5
        elif f in _YEARS:
            ok = type(v) is int and 1800 <= v <= 2200
        elif f in _WORDS or f == "tag":
            v = v.strip() if isinstance(v, str) else ""
            ok = 0 < len(v) <= 100
        else:
            raise RuleError("There's no such rule")
        if not ok:
            raise RuleError("A rule isn't filled in")
        out.append(dict(f=f, v=v, **({"no": True} if r.get("no") is True else {})))
    order, limit = smart.get("order", "series"), smart.get("limit", MOST)
    if order not in ORDERS:
        raise RuleError("There's no such order")
    if type(limit) is not int or not 1 <= limit <= MOST:
        raise RuleError("A list holds 1 to %d issues" % MOST)
    return {"rules": out, "any": smart.get("any") is True, "order": order, "limit": limit}


def source(c, smart) -> tuple:
    """(SQL giving issue_id and position, its values) for checked rules."""
    have = (catalogue._ON_DISK if catalogue._indexed(c) else cvdb._HAVE_RECORDED).replace("issues.", "i.")
    parts, values = [], []
    for r in smart["rules"]:
        f, v = r["f"], r["v"]
        if f in _CHOICES:
            sql = _CHOICES[f][v].replace(_HAVE, "(" + have + ")")
        else:
            sql = _STARS.get(f) or _YEARS.get(f) or _WORDS.get(f) or _TAG
            if f in _WORDS:
                v = "%" + v.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
            values.append(v)
        parts.append("%s(%s)" % ("not " if r.get("no") else "", sql))
    return ("select issue_id, min(n) as position from (select i.issue_id, row_number() over (order by %s, i.issue_id) as n from issues i "
            "join series s on s.comic_id = i.comic_id "
            "left join reading r on r.comic_id = i.comic_id and r.issue_id = i.issue_id and r.annual = i.annual "
            "left join mine m on m.comic_id = i.comic_id and m.issue_id = i.issue_id and m.annual = i.annual "
            "left join mine sm on sm.comic_id = i.comic_id and sm.issue_id = '' "
            "where not (i.annual = 1 and i.deleted = 1) and (%s)) group by issue_id order by position limit %d"
            % (ORDERS[smart["order"]], (" or " if smart["any"] else " and ").join(parts), smart["limit"])), tuple(values)

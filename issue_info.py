"""What the cover lightbox's details panel shows for one issue, from ComicVine's stored details (cv_issue_details):
the title and dates, credits by role, characters, teams, arcs, places, firsts and deaths, and the summary as plain
text (ComicVine's is HTML; the page never renders markup from it)."""
import html.parser
import re

ROLE_ORDER = ("writer", "plotter", "scripter", "artist", "penciler", "breakdowns", "inker", "colorist", "letterer",
              "cover", "editor")
GROUPS = (("Characters", "character_credits", "character"), ("Teams", "team_credits", "team"),
          ("Story arcs", "story_arc_credits", "arc"), ("Places", "location_credits", None),
          ("Concepts", "concept_credits", None), ("Things", "object_credits", None),
          ("First appearances", "first_appearance_characters", "character"),
          ("First appearances of teams", "first_appearance_teams", "team"),
          ("Died", "characters_died_in", "character"), ("Teams disbanded", "teams_disbanded_in", "team"))
_BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr", "ul", "ol"}
_SKIP = {"table", "script", "style", "figure", "img", "figcaption"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paras, self.cur, self.skip = [], [], 0

    def _end(self):
        t = re.sub(r"[ \t\r\f\v]+", " ", "".join(self.cur))
        t = "\n".join(line.strip() for line in t.split("\n")).strip()
        if t and not re.match(r"list of covers", t, re.I):
            self.paras.append(t)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag == "br":
            self.cur.append("\n")
        elif tag in _BLOCK:
            self._end()
            if tag == "li":
                self.cur.append("• ")

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.cur.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK and tag != "br":
            self._end()

    def handle_data(self, data):
        if not self.skip:
            self.cur.append(data.replace("\n", " "))


def plain_text(description) -> list:
    """ComicVine's HTML summary as paragraphs of plain text (cover tables, images and scripts left out)."""
    if not description:
        return []
    p = _Text()
    p.feed(str(description))
    p.close()
    p._end()
    return p.paras


def _entity(x, kind):
    return {"id": str(x.get("id", "")), "name": x.get("name") or "", "kind": kind}


def _credits(people) -> list:
    by = {}
    for x in people or []:
        roles = [r.strip().lower() for r in (x.get("role") or "").split(",") if r.strip()] or ["other"]
        for r in roles:
            by.setdefault(r, []).append(_entity(x, "person"))
    order = sorted(by, key=lambda r: (ROLE_ORDER.index(r) if r in ROLE_ORDER else len(ROLE_ORDER) + (r == "other"), r))
    return [{"role": r.capitalize(), "people": by[r]} for r in order]


def shape(raw: dict) -> dict:
    url = raw.get("site_detail_url")
    return {"title": raw.get("name") or None, "cover_date": raw.get("cover_date"), "store_date": raw.get("store_date"),
            "url": url if isinstance(url, str) and url.startswith("https://") else None,
            "credits": _credits(raw.get("person_credits")),
            "groups": [{"label": label, "items": [_entity(x, kind) for x in raw.get(key) or []]}
                       for label, key, kind in GROUPS if raw.get(key)],
            "summary": plain_text(raw.get("description"))}

"""Who and what an issue credits, read from its cached ComicVine details (pure: no database, no network)."""

LISTS = {"person_credits": "person", "character_credits": "character", "team_credits": "team",
         "location_credits": "location", "concept_credits": "concept", "object_credits": "object",
         "story_arc_credits": "arc"}

# where an issue's details say an entity first appeared: key -> entity kind
FIRSTS = {"first_appearance_characters": "character", "first_appearance_teams": "team",
          "first_appearance_locations": "location", "first_appearance_objects": "object",
          "first_appearance_concepts": "concept", "first_appearance_storyarcs": "arc"}


def as_list(v) -> list:
    """The dict items of v: a list keeps its dicts, one dict becomes [dict], anything else is []."""
    if isinstance(v, dict):
        return [v]
    if isinstance(v, list):
        return [x for x in v if isinstance(x, dict)]
    return []


def split_roles(role) -> list:
    """'Writer, Artist' -> ['writer', 'artist']; None or '' -> ['']."""
    parts = [p.strip().lower() for p in str(role or "").split(",")]
    return [p for p in parts if p] or [""]


def _items(details, lists=LISTS):
    if not isinstance(details, dict):
        return
    for key, kind in lists.items():
        for it in as_list(details.get(key)):
            if it.get("id") not in (None, ""):
                yield kind, str(it["id"]), it


def _name(v):
    """A usable name: str stays, a number becomes its text, anything else (dict, list, bool, None) is no name."""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return None


def credit_rows(details: dict) -> list:
    """Sorted, deduplicated (kind, entity_id, role); only people carry a role."""
    out = set()
    for kind, eid, it in _items(details):
        for role in (split_roles(it.get("role")) if kind == "person" else [""]):
            out.add((kind, eid, role))
    return sorted(out)


def names(details: dict) -> list:
    """(kind, entity_id, name) for each credited entity, once each."""
    out = {}
    for kind, eid, it in _items(details):
        out.setdefault((kind, eid), _name(it.get("name")))
    return [(k, i, n) for (k, i), n in sorted(out.items())]


def first_rows(details: dict) -> list:
    """Sorted, deduplicated (kind, entity_id) this issue says it is the first appearance of. Null, [] and a single
    dict instead of a list all read as they should (none, none, one)."""
    return sorted({(kind, eid) for kind, eid, _ in _items(details, FIRSTS)})


def first_names(details: dict) -> list:
    """(kind, entity_id, name) for each entity this issue is a first appearance of, once each."""
    out = {}
    for kind, eid, it in _items(details, FIRSTS):
        out.setdefault((kind, eid), _name(it.get("name")))
    return [(k, i, n) for (k, i), n in sorted(out.items())]

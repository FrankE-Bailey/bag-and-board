"""The dashboard's reading side: what you were part-way through, what comes next, and what arrived lately.

Read-only: built from the reader's saved positions (ReadState), the library's best copies (opds.Shelf) and the
reading lists; nothing here changes any of them.
"""


def _item(f, kind, progress=None, list_name=None):
    return {"key": f["key"], "label": f["label"], "comic_id": f["comic_id"], "issue_id": f["issue_id"],
            "annual": bool(f["annual"]), "kind": kind, "progress": progress, "list": list_name}


def _finished(state, f):
    s = state.get(f["comic_id"], f["issue_id"], f["annual"])
    return bool(s and s["finished"])


def continue_reading(state, shelf, lists, limit: int = 8, hidden=None) -> list:
    """Most recent first, one entry per series: an issue left part-way ("progress", with how far as 0-1), or after
    a finished one the next unread issue of its series ("series"; a bundle's own issues first) or of a reading list it's on ("list").
    hidden: {comic_id: when it was told Not now}, out until it's opened again."""
    out, series, keys = [], set(), set()
    for r in state.recent(limit * 8):
        if len(out) >= limit:
            break
        if r["comic_id"] in series or r["updated"] <= (hidden or {}).get(r["comic_id"], 0):
            continue
        f = shelf.issue_copy(r["comic_id"], r["issue_id"], r["annual"])
        if f is None:
            continue
        pick = None
        if not r["finished"]:
            pick = _item(f, "progress", round((r["page"] + 1) / r["pages"], 2) if r["pages"] else None)
        else:
            nxt = shelf.next_read(f)
            if nxt is not None and not _finished(state, nxt):
                pick = _item(nxt, "series")
            elif lists is not None and not r["annual"]:
                for n in lists.next_after(r["issue_id"]):
                    got = shelf.keys_issues([n["next"]["issue_id"]])
                    if got and not _finished(state, got[0]):
                        pick = _item(got[0], "list", list_name=n["name"])
                        break
        series.add(r["comic_id"])
        if pick is not None and pick["key"] not in keys:
            keys.add(pick["key"])
            out.append(pick)
    return out


def recently_added(shelf, limit: int = 12) -> list:
    """The newest issues in the library, newest first, one per series (its newest, with how many of that series
    came in among the recent ones), so a whole run added at once takes one place."""
    out, at = [], {}
    for f in shelf.recent(limit * 20):
        if f["comic_id"] in at:
            at[f["comic_id"]]["count"] += 1
            continue
        if len(out) >= limit:
            continue
        at[f["comic_id"]] = {"key": f["key"], "label": f["label"], "series": f["series"], "comic_id": f["comic_id"], "issue_id": f["issue_id"],
                             "annual": bool(f["annual"]), "added": f["seen_at"], "count": 1}
        out.append(at[f["comic_id"]])
    return out

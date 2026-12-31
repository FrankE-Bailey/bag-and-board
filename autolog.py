"""The log of automatic downloads: what each automatic search (and the RSS watch) queued, by series, newest first.
Works on Catalogue.auto_log's rows; nothing here reads the database."""
import re

GAP = 1800  # seconds without a download before rows with no session of their own start a new one


def ranges(numbers) -> str:
    """["17", "18", "19", "27"] -> "#17-19, #27". Anything but whole numbers stands by itself, in its place."""
    def place(n):
        m = re.match(r"-?\d+(\.\d+)?", n)
        return (0, float(m.group()), n) if m else (1, 0.0, n)

    out = []
    for n in sorted(set(numbers), key=place):
        whole = int(n) if re.fullmatch(r"\d+", n) else None
        if whole is not None and out and out[-1][1] is not None and whole == out[-1][1] + 1:
            out[-1][1:] = [whole, n]
        else:
            out.append([n, whole, n])
    return ", ".join("#" + a if a == b else "#%s-%s" % (a, b) for a, _, b in out)


def sessions(rows) -> list:
    """[{at, kind: "auto" | "rss", issues, series: [{comic_id, series, year, how, numbers, annuals, count}]}] from rows in
    the order they were queued. A retry is another try at a download already asked for, so it isn't listed."""
    found, latest = {}, {}  # (kind, start) -> its rows; kind -> [start, last row's time] while going by gaps
    for r in rows:
        if r["how"] == "retry":
            continue
        kind = "rss" if r["how"] == "rss" else "auto"
        start = r["session"]
        if start is None:
            if kind not in latest or r["at"] - latest[kind][1] > GAP:
                latest[kind] = [r["at"], r["at"]]
            latest[kind][1] = r["at"]
            start = latest[kind][0]
        found.setdefault((kind, start), []).append(r)
    out = []
    for (kind, start), got in sorted(found.items(), key=lambda x: x[0][1], reverse=True):
        series = {}
        for r in got:
            series.setdefault((r["comic_id"], r["how"]), []).append(r)
        lines = []
        for (cid, how), rs in series.items():
            def nums(annual):
                return ranges([r["number"] for r in rs if r["number"] is not None and bool(r["annual"]) == annual])
            lines.append(dict(comic_id=cid, series=rs[-1]["series"], year=rs[-1]["year"], how=how, numbers=nums(False),
                              annuals=nums(True), count=len({(r["issue_id"], bool(r["annual"])) for r in rs})))
        lines.sort(key=lambda x: (x["series"] is None, (x["series"] or "").lower(), x["year"] or "", x["how"]))
        out.append(dict(at=start, kind=kind, issues=sum(x["count"] for x in lines), series=lines))
    return out

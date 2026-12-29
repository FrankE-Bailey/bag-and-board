"""The list of covers ComicVine's editors put in an issue's description: who drew each, and where its picture stands in the
issue's row of pictures. Metron's pictures are often called just "Variant Cover", but mostly stand in that same order (two of
eleven complete sets looked at were swapped, and the pictures' own names showed it), so it can say which each one probably is."""
import html
import re

import gcd

_TABLE = re.compile(r"list of covers.*?<table.*?</table>", re.I | re.S)
_ROW = re.compile(r"<tr.*?</tr>", re.I | re.S)
_CELL = re.compile(r"<t([dh])\b.*?</t\1>", re.I | re.S)


def _cells(row) -> list:
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<.*?>", "", m[0]))).strip() for m in _CELL.finditer(row)]


def _label(name, by) -> str:
    """What a cover is called: "Cover B Laura Braga", "Looney Tunes Spike Brandt"."""
    if re.fullmatch(r"[A-Za-z]", name):
        name = "Cover " + name.upper()
    name = re.sub(r"\s*\bvariant(?: cover)?$|^cover$", "", name, flags=re.I)
    return re.sub(r"\s+", " ", "%s %s" % (name, re.sub(r"\s*\([^)]*\)", "", by))).strip()


def read(description) -> tuple:
    """(the variants' names, whether they are in the order of their pictures). The main cover, the first picture, is left out
    when the places are all told; without them it can't be known which it is."""
    m = _TABLE.search(description or "")
    rows = [_cells(r) for r in _ROW.findall(m[0])] if m else []
    if len(rows) < 2 or len(rows[0]) < 3:
        return [], False
    rows = [r for r in rows[1:] if len(r) == len(rows[0])]
    places = [r[-1] for r in rows]
    ordered = bool(rows) and sorted(places) == sorted(str(n + 1) for n in range(len(rows)))
    if ordered:
        rows = sorted(rows, key=lambda r: int(r[-1]))[1:]
    return [n for n in (_label(r[-3], r[-2]) for r in rows) if n], ordered


def tie(pictures: list, rows: list, ordered: bool) -> dict:
    """{index in pictures: (index in rows, sure)}: by a picture's own name where it has a telling one, else by its place. Only a
    complete set is told by place, and only while no name breaks the order; one picture left over is then the one cover left."""
    named = gcd.pair(pictures, rows)
    out = {n: (m, True) for n, m in named.items()}
    left = [n for n in range(len(pictures)) if n not in named]
    if not ordered or len(pictures) != len(rows) or not all(gcd.says_nothing(pictures[n]) for n in left):
        return out
    if all(n == m for n, m in named.items()):
        out.update({n: (n, False) for n in left})
    elif len(left) == 1:
        out[left[0]] = (next(m for m in range(len(rows)) if m not in named.values()), False)
    return out

"""Which kinds of comic are searched for and downloaded: Settings, File types. A comic already in the library is shown and
opened whatever is switched off here."""
import pdf

KINDS = ("cbr", "cbz", "pdf")
SHARED = ("cbr", "cbz")  # offered to other Soulseek users: never PDFs, which could be anybody's private papers
_NAMED = {"pdf": "a PDF", "cbr": "a .cbr", "cbz": "a .cbz", "cb7": "a .cb7"}
_saved = None  # () -> the saved switches, {kind: bool}; a kind it doesn't name is on


def use(get):
    global _saved
    _saved = get


def _read():
    try:
        return _saved() if _saved else None
    except Exception:  # noqa: BLE001 - settings that can't be read never stop a search
        return None


def switches(saved) -> dict:
    """Every kind on or off, from what was saved."""
    got = saved if isinstance(saved, dict) else {}
    return {k: got.get(k) is not False for k in KINDS}


def _opens(kind) -> bool:
    return kind in ("cbr", "cbz") or kind == "pdf" and pdf.available()


def wanted() -> tuple:
    """The extensions to look for. Never none: with only PDF on and its add-on gone, the other two."""
    on = switches(_read())
    return tuple(k for k in KINDS if on[k] and _opens(k)) or SHARED


def _kind(name: str):
    kind = (name or "").rpartition(".")[2].lower()
    return kind if "." in (name or "") and kind in _NAMED else None


def cant_open(name: str):
    """Why the app can't open a comic so named ("a PDF, which ..."), or None for anything else."""
    kind = _kind(name)
    return None if kind is None or _opens(kind) else _NAMED[kind] + ", which Bag & Board can't open"


def refused(name: str):
    """Why a comic so named isn't downloaded, or None: it can't be opened, or its kind is switched off."""
    kind = _kind(name)
    return None if kind is None or kind in wanted() else \
        cant_open(name) or _NAMED[kind] + ", which is switched off in Settings, File types"


def checked(v) -> dict:
    """The switches to save; ValueError, in words, when they aren't right."""
    if not isinstance(v, dict) or any(k not in KINDS or not isinstance(x, bool) for k, x in v.items()):
        raise ValueError("File types are cbr, cbz and pdf, each on or off")
    v = {k: v.get(k, True) for k in KINDS}
    if not any(v[k] and _opens(k) for k in KINDS):
        raise ValueError("Leave at least one file type on")
    return v

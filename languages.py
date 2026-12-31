"""Which languages are searched for and downloaded: Settings, Languages, or a series' own (Edit details). ComicVine doesn't say what
language a release is in, so its file name does (matcher.language_of); one that says nothing is taken for English."""
import matcher

ENGLISH = "English"
LANGUAGES = matcher.LANGUAGES
_saved = None  # () -> the saved list, or None before one was


def use(get):
    global _saved
    _saved = get


def _good(v) -> list:
    return [x for x in LANGUAGES if x in v] if isinstance(v, (list, tuple)) else []


def chosen(saved) -> list:
    """The languages wanted, from what was saved: English until something else is."""
    return _good(saved) or [ENGLISH]


def wanted() -> tuple:
    try:
        return tuple(chosen(_saved() if _saved else None))
    except Exception:  # noqa: BLE001 - settings that can't be read never stop a search
        return (ENGLISH,)


def refused(name: str, own=None) -> bool:
    """True when a release so named is in a language that isn't wanted. own: the series' own language, which is then the only one;
    its files may well not name it."""
    said = matcher.language_of(name)
    return said not in (None, own) if own else (said or ENGLISH) not in wanted()


def second(name: str, issue: dict) -> bool:
    """True for a release that's wanted only when there's no better one: not in the series' own language as far as its name says,
    or not in English where English is wanted too."""
    said, own = matcher.language_of(name), issue.get("language")
    return said != own if own else said not in (None, ENGLISH) and ENGLISH in wanted()


def checked(v) -> list:
    """The languages to save; ValueError, in words, when they aren't right."""
    if not isinstance(v, list) or any(x not in LANGUAGES for x in v):
        raise ValueError("Languages are any of %s" % ", ".join(LANGUAGES))
    if not v:
        raise ValueError("Leave at least one language on")
    return _good(v)

"""Who may use the app from another device: one password, a key for each device that has logged in (its cookie skips the
login), and a password for each reader app, which can only browse and read. Only fingerprints of any of them are kept.

    python access.py    asks for a new password, for a computer without a screen of its own
"""
import base64
import hashlib
import hmac
import re
import secrets
import threading
import time

COOKIE = "bagboard_key"
SETTING = "access_password"
ROUNDS = 600_000  # of PBKDF2-SHA256: about a third of a second a guess
SHORTEST, LONGEST = 8, 200
KEPT = 90 * 86400      # a device's key ends when it's gone unused this long
NOT_KEPT = 12 * 3600   # "keep this device logged in" unticked: ends then, used or not
PAIR = 300             # a QR code's life, and it works once
TRIES, WAIT = 5, 300   # wrong passwords from one address, and the seconds it then waits
FRESH = 10             # seconds the keys read from the database are trusted (access.py may change them meanwhile)
TOUCH = 3600           # how often "last used" is written down


class AccessError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _print(secret: str) -> str:
    """A random key's fingerprint. Plain SHA-256 will do: unlike a password, it can't be guessed."""
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


def _typed(app_password: str) -> str:
    return re.sub(r"[\s-]", "", app_password).lower()


def _stretch(password: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), salt, rounds)


def device_name(user_agent) -> str:
    """What the list of devices calls it: "Chrome on Android"."""
    ua = user_agent or ""

    def first(pairs):
        return next((name for mark, name in pairs if mark in ua), None)
    browser = first((("Edg", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("OPR/", "Opera"), ("Firefox", "Firefox"),
                     ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari")))
    system = first((("iPad", "iPad"), ("iPhone", "iPhone"), ("Android", "Android"), ("Windows", "Windows"),
                    ("CrOS", "ChromeOS"), ("Mac OS X", "Mac"), ("Linux", "Linux")))
    return " on ".join(x for x in (browser, system) if x) or "Unknown device"


class Access:
    def __init__(self, cat, clock=time.time):
        self.cat, self.clock = cat, clock
        self._lock = threading.Lock()   # the keys read from the database
        self._keys, self._read_at = {}, None
        self._guess = threading.Lock()  # one password checked at a time, so guesses sent together all count
        self._wrong = {}                # address -> [how many, when the last]
        self._pair = None               # (fingerprint, when it ends) of the QR code on show; never written down

    # ---------- the password ----------

    def ready(self) -> bool:
        return bool(self.cat.settings_get(SETTING, None))

    def set_password(self, password):
        """Set or change it. Every device is logged out and every reader app's password ends."""
        if not isinstance(password, str) or not SHORTEST <= len(password) <= LONGEST:
            raise AccessError(400, "The password needs %d to %d characters" % (SHORTEST, LONGEST))
        salt = secrets.token_bytes(16)
        kept = {"salt": salt.hex(), "rounds": ROUNDS, "hash": _stretch(password, salt, ROUNDS).hex()}
        with self._guess:  # a login under way with the old one has its key made before this, and loses it here
            self._pair = None
            self.cat.access_password(SETTING, kept)
            self._forget_read()

    def _matches(self, password) -> bool:
        kept = self.cat.settings_get(SETTING, None)
        if not kept or not isinstance(password, str) or len(password) > LONGEST:
            return False
        return hmac.compare_digest(_stretch(password, bytes.fromhex(kept["salt"]), kept["rounds"]).hex(), kept["hash"])

    def login(self, address: str, password, keep: bool = True, name: str = "") -> str:
        """A new key for the device at this address. AccessError when the password is wrong or it has to wait."""
        with self._guess:
            now = self.clock()
            self._wrong = {a: w for a, w in self._wrong.items() if now - w[1] < WAIT}
            n = self._wrong.get(address, (0, 0))[0]
            if n >= TRIES:
                raise AccessError(429, "Too many wrong passwords. Try again in five minutes.")
            if not self.ready():
                raise AccessError(401, "No password is set yet")
            if not self._matches(password):
                self._wrong[address] = [n + 1, now]
                raise AccessError(401, "That isn't the password")
            self._wrong.pop(address, None)
            token = secrets.token_urlsafe(32)
            self._add("device", token, name or "Unknown device", None if keep else now + NOT_KEPT)
            return token

    def pair_code(self) -> str:
        """A code that logs one device in, for a QR code. It takes the place of the last one made."""
        if not self.ready():
            raise AccessError(409, "Set a password first")
        code = secrets.token_urlsafe(24)
        with self._guess:
            self._pair = (_print(code), self.clock() + PAIR)
        return code

    def pair(self, code, name: str = "") -> str:
        """A new key for the device that scanned the code, which is then used up."""
        with self._guess:
            p = self._pair
            if not isinstance(code, str) or len(code) > 200 or p is None or self.clock() >= p[1] \
                    or not hmac.compare_digest(_print(code), p[0]):
                raise AccessError(401, "That QR code has been used or has run out. Show a new one, or type the password.")
            self._pair = None
            token = secrets.token_urlsafe(32)
            self._add("device", token, name or "Unknown device", None)
            return token

    # ---------- keys ----------

    def _forget_read(self):
        with self._lock:
            self._read_at = None

    def _add(self, kind, secret, name, ends):
        self.cat.access_add(kind, _print(secret), name, self.clock(), ends)
        self._forget_read()

    def _find(self, kind, secret):
        if not isinstance(secret, str) or not 0 < len(secret) <= 200:
            return None
        now = self.clock()
        with self._lock:
            if self._read_at is None or not 0 <= now - self._read_at < FRESH:
                self._keys = {(k["kind"], k["hash"]): k for k in self.cat.access_keys()}
                self._read_at = now
            k = self._keys.get((kind, _print(secret)))
            if k is None or kind == "device" and (now >= k["ends"] if k["ends"] else now - k["used"] >= KEPT):
                return None
            touch = now - k["used"] >= TOUCH
            if touch:
                k["used"] = now
        if touch:
            self.cat.access_used(k["id"], now)
        return dict(k)

    def device(self, token):
        """The device this key belongs to, or None."""
        return self._find("device", token)

    def app(self, password) -> bool:
        return isinstance(password, str) and self._find("app", _typed(password)) is not None

    def add_app(self, name) -> tuple:
        """(id, password) for a reader app. The password is shown this once."""
        name = name.strip()[:60] if isinstance(name, str) else ""
        if not name:
            raise AccessError(400, "Give the app a name")
        raw = base64.b32encode(secrets.token_bytes(15)).decode().lower()  # 24 letters and digits
        self._add("app", raw, name, None)
        kid = next(k["id"] for k in self.cat.access_keys() if k["hash"] == _print(raw))
        return kid, "-".join(raw[i:i + 6] for i in range(0, 24, 6))

    def keys(self) -> list:
        """What's logged in, last used first; never the fingerprints."""
        now = self.clock()
        live = [k for k in self.cat.access_keys()
                if k["kind"] == "app" or (now < k["ends"] if k["ends"] else now - k["used"] < KEPT)]
        return [{f: k[f] for f in ("id", "kind", "name", "created", "used")} for k in sorted(live, key=lambda k: -k["used"])]

    def forget(self, kid: int):
        self.cat.access_forget(kid)
        self._forget_read()

    def forget_devices(self):
        with self._guess:
            self._pair = None
            self.cat.access_forget(None)
            self._forget_read()


def main():
    import getpass
    import sys

    import config
    from catalogue import Catalogue
    first = getpass.getpass("New password for Bag & Board: ")
    if first != getpass.getpass("Again: "):
        sys.exit("Those aren't the same. Nothing was changed.")
    try:
        Access(Catalogue(config.load().app_db)).set_password(first)
    except AccessError as e:
        sys.exit(str(e))
    print("Password set. Every device has to log in again.")


if __name__ == "__main__":
    main()

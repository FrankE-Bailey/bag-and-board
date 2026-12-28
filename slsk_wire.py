"""Soulseek's messages: little-endian integers and length-prefixed text, with zlib around search and folder answers.

Everything read here was written by a stranger's program, so every length is checked and nothing unpacks without a
limit. Text is kept byte for byte (surrogateescape): a file is asked for by exactly the path its owner sent, whatever
encoding their program uses. shown() makes it fit to print."""
import re
import hashlib
import ipaddress
import struct
import zlib

VERSION, MINOR = 160, 1
MAX_SERVER = 16 << 20  # longest message taken from the server
MAX_PEER = 8 << 20  # and from another user
MAX_UNPACKED = 48 << 20

# server messages
LOGIN, WAIT_PORT, PEER_ADDRESS, CONNECT_TO_PEER, MESSAGE_USER, MESSAGE_ACKED, FILE_SEARCH = 1, 2, 3, 18, 22, 23, 26
SET_STATUS, PING, SHARED_COUNTS, RELOGGED = 28, 32, 35, 41
# messages between users
SHARES_REQUEST, SHARES_REPLY, SEARCH_REPLY, INFO_REQUEST, INFO_REPLY, FOLDER_REQUEST, FOLDER_REPLY = 4, 5, 9, 15, 16, 36, 37
TRANSFER_REQUEST, TRANSFER_RESPONSE, QUEUE_UPLOAD, PLACE_REPLY, UPLOAD_FAILED, UPLOAD_DENIED, PLACE_REQUEST = 40, 41, 43, 44, 46, 50, 51


class Bad(Exception):
    """A message that doesn't read as one."""


def text(s: str) -> bytes:
    try:
        b = s.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:  # half a character in a Windows file name
        b = s.encode("utf-8", "replace")
    return struct.pack("<I", len(b)) + b


def u32(n: int) -> bytes:
    return struct.pack("<I", n & 0xFFFFFFFF)


def u64(n: int) -> bytes:
    return struct.pack("<Q", n)


def flag(v) -> bytes:
    return b"\1" if v else b"\0"


def msg(code: int, *parts) -> bytes:
    """A message to the server or a user: length, code, contents."""
    body = b"".join(parts)
    return u32(len(body) + 4) + u32(code) + body


def init(code: int, *parts) -> bytes:
    """The first message on a connection between users: its code is one byte."""
    body = b"".join(parts)
    return u32(len(body) + 1) + bytes([code]) + body


def shown(s: str) -> str:
    """Text from the network as text that prints: UTF-8, or Latin-1 when it isn't."""
    b = s.encode("utf-8", "surrogateescape")
    try:
        out = b.decode("utf-8")
    except UnicodeDecodeError:
        out = b.decode("latin-1")
    return "".join(c for c in out if c.isprintable())


class Reader:
    def __init__(self, data: bytes):
        self.d, self.p = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.d):
            raise Bad("cut short")
        out = self.d[self.p:self.p + n]
        self.p += n
        return out

    def u8(self):
        return self.take(1)[0]

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def u64(self):
        return struct.unpack("<Q", self.take(8))[0]

    def text(self):
        return self.take(self.u32()).decode("utf-8", "surrogateescape")

    def ip(self):
        return str(ipaddress.IPv4Address(self.u32()))

    def left(self):
        return len(self.d) - self.p


def unpack(data: bytes) -> bytes:
    z = zlib.decompressobj()
    try:
        out = z.decompress(data, MAX_UNPACKED)
    except zlib.error as e:
        raise Bad("not zlib: %s" % e) from None
    if z.unconsumed_tail:
        raise Bad("too big unpacked")
    return out


def login(user, password) -> bytes:
    both = (user + password).encode("utf-8")
    return msg(LOGIN, text(user), text(password), u32(VERSION), text(hashlib.md5(both).hexdigest()), u32(MINOR))


def read_search_reply(payload):
    """(user, token, [(path, size)], a slot is free, speed, queue length)"""
    r = Reader(unpack(payload))
    user, token, files = r.text(), r.u32(), []
    for _ in range(r.u32()):
        r.u8()
        path, size = r.text(), r.u64()
        r.text()
        r.take(8 * r.u32())  # bitrates and the like
        files.append((path, size))
    free = bool(r.u8()) if r.left() else True
    speed = r.u32() if r.left() >= 4 else 0
    queue = r.u32() if r.left() >= 4 else 0
    return user, token, files, free, speed, queue


def file_entry(name, size) -> bytes:
    ext = name.rpartition(".")[2] if "." in name else ""
    return b"\1" + text(name) + u64(size) + text(ext) + u32(0)


# ---------- users who want paying ----------
# Some users share files that only come once they're paid, which is against everything Soulseek is for. The rules are
# MuzikBot's: a crypto or payment-service word together with a paying word, or a wallet address. One word alone never is.
_CRYPTO = set("bitcoin btc ethereum eth usdt usdc tether monero xmr litecoin ltc crypto cryptocurrency dogecoin doge tron trx "
              "trc20 erc20 bep20 bnb solana wallet paypal cashapp venmo binance".split())
_PAY = set("pay paid payment payments send donate donation donations price buy purchase fee cost usd eur dollar dollars access "
           "unlock subscribe subscription".split())


def _words(s):
    return "".join(c if c.isalnum() else " " for c in s).split()


def _wallet(w: str) -> bool:
    if not w.isascii():
        return False
    low = w.lower()
    if len(w) == 42 and low.startswith("0x") and all(c in "0123456789abcdef" for c in low[2:]):
        return True
    if 42 <= len(w) <= 62 and low.startswith("bc1") and not any(c.isupper() for c in w[3:]):
        return True
    return (26 <= len(w) <= 35 and w[0] in "13TLM" and not any(c in "0OIl" for c in w) and any(c.isupper() for c in w)
            and any(c.islower() for c in w) and any(c.isdigit() for c in w))


def wants_paying(s: str) -> bool:
    words = _words(s)
    low = {w.lower() for w in words}
    if low & _CRYPTO and (low & _PAY or any(c in s for c in "$€£₿")):
        return True
    return any(_wallet(w) for w in words)


# what a user's program says instead of sending a file, until it's paid or "verified". Plain refusals ("Banned", "Too many
# files", "Share something first") aren't demands.
_DEMAND = re.compile(r"\b(?:verif(?:y|ied|ication)|captcha|pa(?:y|id|yment|ywall)|donat\w*|purchase|buy|subscri\w*|premium|unlock)\b", re.I)


def demands(s: str) -> bool:
    """Whether a refusal, or a message from someone asked for a file, wants payment or verification first."""
    return wants_paying(s) or bool(_DEMAND.search(s))

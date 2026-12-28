"""What the app asks of the computer it runs on: send a file to the Recycle Bin (the Trash on Linux and macOS), and
open a file in its usual app. A file is never deleted for good here: what can't go to the Trash raises OSError."""
import datetime
import os
import subprocess
import sys
import urllib.parse

TIMEOUT = 120
BIN_LONGEST = 259  # characters in a path: Windows deletes a longer one for good, without a word (measured)


def recycle(path):
    """Send a file or folder to the Recycle Bin or Trash, so a replaced scan (or SABnzbd's leftovers) can be
    restored."""
    if sys.platform == "win32":
        trash_windows(path)
    elif sys.platform == "darwin":
        trash_mac(path)
    else:
        trash_linux(path)
    if os.path.lexists(path):
        raise OSError("%s is still there" % path)


def open_file(path):
    """Open a file in the app the computer opens it with. OSError when there's none to ask."""
    if sys.platform == "win32":
        os.startfile(path)
        return
    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _longest(path) -> int:
    """The length of the longest path in what would go to the bin. OSError when a folder can't be looked through."""
    path = os.path.abspath(path)
    most = len(path)
    if most <= BIN_LONGEST and os.path.isdir(path) and not os.path.islink(path):
        with os.scandir(path) as found:
            for e in found:
                most = max(most, _longest(e.path) if e.is_dir(follow_symlinks=False) else len(e.path))
                if most > BIN_LONGEST:
                    break
    return most


def trash_windows(path):
    n = _longest(path)
    if n > BIN_LONGEST:
        raise OSError("%s %d characters long, and Windows deletes anything over %d for good instead of keeping it in the bin, "
                      "so it was left where it is" % ("something in it has a path" if os.path.isdir(path) else "its path is",
                                                     n, BIN_LONGEST))
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::%s("
          "$env:RECYCLE_PATH, 'OnlyErrorDialogs', 'SendToRecycleBin')" % ("DeleteDirectory" if os.path.isdir(path) else "DeleteFile"))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, timeout=TIMEOUT,
                   capture_output=True, env=dict(os.environ, RECYCLE_PATH=path),
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def trash_mac(path):
    """macOS's own trash command where it has one, else its Trash folder (same drive), else the Finder."""
    path = os.path.abspath(path)
    home = os.path.expanduser("~/.Trash")
    if os.path.exists("/usr/bin/trash"):
        cmd = ["/usr/bin/trash", path]
    elif os.path.isdir(home) and _same_drive(path, home):
        stem, ext = os.path.splitext(os.path.basename(path))
        target, n = os.path.join(home, stem + ext), 2
        while os.path.lexists(target):
            target, n = os.path.join(home, "%s %d%s" % (stem, n, ext)), n + 1
        os.rename(path, target)
        return
    else:
        cmd = ["osascript", "-e", "on run argv", "-e", 'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)',
               "-e", "end run", path]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT)
    if r.returncode:
        raise OSError("couldn't move %s to the Trash: %s" % (path, r.stderr.decode("utf-8", "replace").strip()[:200]))


def _same_drive(a, b) -> bool:
    return os.lstat(a).st_dev == os.stat(b).st_dev


def _top(path) -> str:
    """The folder the drive holding path is mounted at."""
    p = os.path.dirname(path)
    while not os.path.ismount(p):
        p = os.path.dirname(p)
    return p


def trash_linux(path):
    """Into the Trash file managers show (freedesktop.org's Trash specification): the home folder's for its own drive,
    else one at the top of the drive the file is on, as moving it between drives would be a copy."""
    path = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path.rstrip("/")))
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    trash, recorded = os.path.join(data, "Trash"), path
    os.makedirs(data, mode=0o700, exist_ok=True)
    if not _same_drive(path, data):
        top = _top(path)
        shared, uid = os.path.join(top, ".Trash"), os.getuid()
        if os.path.isdir(shared) and not os.path.islink(shared) and os.stat(shared).st_mode & 0o1000:
            trash = os.path.join(shared, str(uid))
        else:
            trash = os.path.join(top, ".Trash-%d" % uid)
        recorded = os.path.relpath(path, top)
    files, info = os.path.join(trash, "files"), os.path.join(trash, "info")
    for d in (trash, files, info):
        os.makedirs(d, mode=0o700, exist_ok=True)
    text = "[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (
        urllib.parse.quote(os.fsencode(recorded)), datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
    stem, ext = os.path.splitext(os.path.basename(path))
    n = 1
    while True:
        name = stem + ext if n == 1 else "%s.%d%s" % (stem, n, ext)
        note = os.path.join(info, name + ".trashinfo")
        n += 1
        if os.path.lexists(os.path.join(files, name)):
            continue
        try:
            with open(note, "x", encoding="utf-8") as f:  # making the note reserves the name
                f.write(text)
            break
        except FileExistsError:
            continue
    try:
        os.rename(path, os.path.join(files, name))
    except OSError:
        os.remove(note)
        raise

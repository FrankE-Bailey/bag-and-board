import os
import shutil
import tempfile
import unittest
import urllib.parse
from unittest import mock

import desktop
import journal

POSIX = os.name == "posix"


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = os.path.realpath(t.name)

    def write(self, *parts, data=b"x"):
        p = os.path.join(self.d, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p


@unittest.skipUnless(POSIX, "the freedesktop.org Trash")
class TestLinuxTrash(Temp):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.d, "share")})
        p.start()
        self.addCleanup(p.stop)
        self.trash = os.path.join(self.d, "share", "Trash")

    def test_goes_to_the_trash_and_can_be_restored(self):
        p = self.write("lib", "Bät man #1.cbz", data=b"comic")
        desktop.trash_linux(p)
        self.assertFalse(os.path.exists(p))
        with open(os.path.join(self.trash, "files", "Bät man #1.cbz"), "rb") as f:
            self.assertEqual(f.read(), b"comic")
        with open(os.path.join(self.trash, "info", "Bät man #1.cbz.trashinfo"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "[Trash Info]")
        self.assertEqual(urllib.parse.unquote(lines[1]), "Path=" + p)
        self.assertRegex(lines[2], r"^DeletionDate=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")

    def test_two_of_one_name_and_a_folder(self):
        for sub in ("a", "b"):
            desktop.trash_linux(self.write(sub, "x.cbz", data=sub.encode()))
        self.write("folder", "in", "y.txt")
        desktop.trash_linux(os.path.join(self.d, "folder"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.trash, "files"))), ["folder", "x.2.cbz", "x.cbz"])
        self.assertEqual(len(os.listdir(os.path.join(self.trash, "info"))), 3)

    def test_another_drive_uses_its_own_trash(self):
        p = self.write("disk", "lib", "x.cbz")
        top = os.path.join(self.d, "disk")
        with mock.patch.object(desktop, "_same_drive", lambda a, b: False), \
                mock.patch.object(desktop, "_top", lambda path: top):
            desktop.trash_linux(p)
        own = os.path.join(top, ".Trash-%d" % os.getuid())
        self.assertTrue(os.path.isfile(os.path.join(own, "files", "x.cbz")))
        with open(os.path.join(own, "info", "x.cbz.trashinfo")) as f:
            self.assertIn("Path=lib/x.cbz\n", f.read())

    def test_a_failed_move_leaves_nothing_behind(self):
        p = self.write("lib", "x.cbz")
        with mock.patch.object(os, "rename", side_effect=PermissionError(13, "no")), self.assertRaises(OSError):
            desktop.trash_linux(p)
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(os.listdir(os.path.join(self.trash, "info")), [])


class TestDispatch(Temp):
    def test_each_system_has_its_way(self):
        p = self.write("x.cbz")
        for system, name in (("win32", "trash_windows"), ("darwin", "trash_mac"), ("linux", "trash_linux"), ("freebsd14", "trash_linux")):
            with mock.patch.object(desktop.sys, "platform", system), \
                    mock.patch.object(desktop, name, side_effect=os.remove) as way:
                self.write("x.cbz")
                desktop.recycle(p)
                way.assert_called_once_with(p)

    def test_windows_picks_file_or_folder(self):
        p, calls = self.write("x.cbz"), []
        with mock.patch.object(desktop.subprocess, "run", lambda args, **kw: calls.append(args[-1])):
            desktop.trash_windows(p)
            desktop.trash_windows(self.d)
        self.assertIn("DeleteFile(", calls[0])
        self.assertIn("DeleteDirectory(", calls[1])

    @unittest.skipUnless(os.name == "nt", "Windows' Recycle Bin")
    def test_what_windows_would_delete_for_good_is_left_alone(self):
        long = lambda p: "\\\\?\\" + p  # how Windows takes a path of any length
        sub = os.path.join(self.d, "s" * 60, "t" * 60)
        self.addCleanup(shutil.rmtree, long(os.path.dirname(sub)), True)
        os.makedirs(long(sub))
        fits, over = (os.path.join(sub, c * (n - len(sub) - 5) + ".cbz") for c, n in (("a", 259), ("b", 260)))
        for p in (fits, over):
            with open(long(p), "wb") as f:
                f.write(b"x")
        with mock.patch.object(desktop.subprocess, "run") as run:
            for p in (over, sub, os.path.dirname(sub)):  # a folder goes for good with everything in it
                with self.assertRaisesRegex(OSError, "260 characters.*259.*for good"):
                    desktop.recycle(p)
            run.assert_not_called()
            desktop.trash_windows(fits)
            run.assert_called_once()
        os.remove(long(over))
        with mock.patch.object(desktop.subprocess, "run") as run:
            desktop.trash_windows(sub)
            run.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows' Recycle Bin")
    def test_a_folder_that_cant_be_looked_through_is_left_alone(self):
        with mock.patch.object(desktop.subprocess, "run") as run, \
                mock.patch.object(desktop.os, "scandir", side_effect=PermissionError(13, "no")), self.assertRaises(OSError):
            desktop.trash_windows(self.d)
        run.assert_not_called()

    def test_a_file_that_stays_is_an_error(self):
        p = self.write("x.cbz")
        with mock.patch.object(desktop.sys, "platform", "linux"), mock.patch.object(desktop, "trash_linux"), \
                self.assertRaises(OSError):
            desktop.recycle(p)

    def test_open(self):
        with mock.patch.object(desktop.subprocess, "Popen") as run:
            for system, cmd in (("darwin", "open"), ("linux", "xdg-open")):
                with mock.patch.object(desktop.sys, "platform", system):
                    desktop.open_file("/c/x.cbz")
                self.assertEqual(run.call_args[0][0], [cmd, "/c/x.cbz"])


@unittest.skipUnless(desktop.sys.platform == "darwin", "macOS")
class TestMacTrash(unittest.TestCase):
    def test_really_goes(self):
        with tempfile.NamedTemporaryFile(prefix="bagandboard-", suffix=".txt", dir=os.path.expanduser("~"), delete=False) as f:
            f.write(b"x")
        desktop.recycle(f.name)
        self.assertFalse(os.path.exists(f.name))


class TestNeverOverwrites(Temp):
    def test_a_file_that_appears_at_the_last_moment_is_kept(self):
        src, dst = self.write("a", data=b"new"), self.write("b", data=b"yours")
        for move in (journal.safe_move, journal.safe_copy):
            with mock.patch.object(journal.os.path, "exists", lambda p: False), self.assertRaises(OSError):
                move(src, dst)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), b"yours", move.__name__)
            self.assertTrue(os.path.isfile(src))
        self.assertEqual(sorted(os.listdir(self.d)), ["a", "b"])

    def test_moves(self):
        src, dst = self.write("a", data=b"new"), os.path.join(self.d, "c")
        journal.safe_move(src, dst)
        self.assertEqual(os.listdir(self.d), ["c"])

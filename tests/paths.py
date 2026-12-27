"""Made-up library paths for tests, in the form this computer uses."""
import os
import re
import unittest


def P(path: str) -> str:
    """A Windows path (q:\\L\\A) as it is on Windows; elsewhere the same folders as /q/L/A."""
    if os.name == "nt":
        return path
    return re.sub(r"^([A-Za-z]):", lambda m: "/" + m.group(1).lower(), path).replace("\\", "/")


# Linux tells folders apart by capitals, and the app compares paths the way the computer does
same_whatever_the_case = unittest.skipUnless(os.path.normcase("A") == "a", "folder names here differ by their capitals")

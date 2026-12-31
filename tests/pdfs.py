"""Small PDFs for the tests, made on the spot: one picture a page, as scanned and digital comics have them."""
import unittest

import pdf

try:
    from PIL import Image
except ImportError:
    Image = None

needs_pdf = unittest.skipUnless(pdf.available() and Image is not None, "needs pypdfium2 and Pillow")


def make(path, *sizes, colours=("red", "green", "blue", "yellow")):
    """A PDF of one plain page per (width, height)."""
    pages = [Image.new("RGB", s, colours[n % len(colours)]) for n, s in enumerate(sizes or [(100, 150)])]
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:])
    return path

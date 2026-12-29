import io
import random
import unittest

import lookalike

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


def art(seed, size=(400, 615), logo=False):
    """A picture of coloured blocks, always the same for a seed."""
    r, im = random.Random(seed), Image.new("RGB", (400, 615))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = r.randrange(400), r.randrange(615)
        d.rectangle((x, y, x + r.randrange(20, 160), y + r.randrange(20, 160)), fill=tuple(r.randrange(256) for _ in range(3)))
    if logo:
        d.rectangle((20, 10, 380, 130), fill=(255, 230, 0))
    return im.resize(size)


def data(im, kind="JPEG", **k):
    out = io.BytesIO()
    im.save(out, kind, **k)
    return out.getvalue()


@unittest.skipIf(Image is None, "Pillow isn't installed")
class TestLookalike(unittest.TestCase):
    def say(self, a, b):
        return lookalike.compare(lookalike.sign(a), lookalike.sign(b))

    def test_the_same_picture_at_another_size_and_quality(self):
        self.assertEqual(self.say(data(art(1)), data(art(1, (1171, 1800)), quality=40)), "same")
        self.assertEqual(self.say(data(art(1)), data(art(1), "PNG")), "same")

    def test_the_same_art_with_a_logo(self):
        self.assertEqual(self.say(data(art(1)), data(art(1, logo=True))), "art")

    def test_other_pictures(self):
        self.assertEqual({self.say(data(art(1)), data(art(n))) for n in range(2, 12)}, {"different"})

    def test_a_wraparound_is_judged_by_its_front(self):
        wide = Image.new("RGB", (800, 615))
        wide.paste(art(2), (0, 0))
        wide.paste(art(1), (400, 0))
        self.assertEqual(self.say(data(wide), data(art(1))), "same")

    def test_what_cant_be_read_says_nothing(self):
        blank = data(Image.new("RGB", (400, 615), "white"))
        for bad in (None, b"", b"<html>", blank):
            self.assertIsNone(lookalike.sign(bad))
            self.assertIsNone(self.say(bad, data(art(1))))

    def test_the_nearest_of_several(self):
        it = lookalike.sign(data(art(1)))
        others = [("a", lookalike.sign(data(art(1, logo=True)))), ("b", lookalike.sign(data(art(1)))), ("c", None)]
        self.assertEqual(lookalike.nearest(it, others), ("b", "same"))
        self.assertEqual(lookalike.nearest(it, others[:1]), ("a", "art"))
        self.assertIsNone(lookalike.nearest(it, [("d", lookalike.sign(data(art(5))))]))
        self.assertIsNone(lookalike.nearest(None, others))


if __name__ == "__main__":
    unittest.main()

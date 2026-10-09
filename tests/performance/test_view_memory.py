"""Map preparation must preserve screenshots without duplicating full frames."""
import tracemalloc
import unittest
from types import SimpleNamespace

import numpy as np
from PIL import Image

from module.map_detection.view import View
from module.map_detection.utils_assets import ASSETS


class FramePrepared(Exception):
    pass


class StopBeforeDetection:
    # Isolate real screenshot preparation from map recognition and grid creation.
    def load(self, image):
        raise FramePrepared


def prepare(view, source):
    try:
        view.load(source)
    except FramePrepared:
        return view.image
    raise AssertionError('Offline backend should stop before map detection')


class ViewMemoryTest(unittest.TestCase):
    def make_view(self, mode='os'):
        view = View(SimpleNamespace(DETECTION_BACKEND='homography'), mode=mode)
        view.backend = StopBeforeDetection()
        return view

    def test_masked_frame_preserves_pixels_and_does_not_alias_source(self):
        rng = np.random.RandomState(10606)
        image = rng.randint(0, 256, (720, 1280, 3), dtype=np.uint8)
        readonly = image.copy()
        readonly.flags.writeable = False
        for mode, mask in [('os', ASSETS.ui_mask_os_in_map),
                           ('main', ASSETS.ui_mask_in_map)]:
            for name, source in [('contiguous', image), ('readonly', readonly),
                                 ('strided', image[:, ::-1]),
                                 ('PIL', Image.fromarray(image))]:
                with self.subTest(mode=mode, layout=name):
                    original = np.array(source)
                    expected = original.copy()
                    expected[mask == 0] = 0
                    actual = prepare(self.make_view(mode), source)
                    np.testing.assert_array_equal(actual, expected)
                    self.assertTrue(actual.flags.writeable)
                    if isinstance(source, np.ndarray):
                        self.assertFalse(np.shares_memory(actual, source))
                    actual[:] = 0
                    np.testing.assert_array_equal(np.array(source), original)

    def test_contiguous_frame_preparation_needs_only_one_full_frame_buffer(self):
        image = np.full((720, 1280, 3), 127, dtype=np.uint8)
        view = self.make_view()
        prepare(view, image)  # Load cached masks before measuring per-frame work.
        view.image = None
        tracemalloc.start()
        try:
            result = prepare(view, image)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(result.shape, image.shape)
        self.assertLess(peak, image.nbytes * 1.5,
                        'Preparing a frame should not allocate a second full screenshot')


if __name__ == '__main__':
    unittest.main()

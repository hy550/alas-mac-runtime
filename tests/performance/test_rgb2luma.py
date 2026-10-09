import unittest

import cv2
import numpy as np

from module.base.utils import rgb2luma


class TestRgb2Luma(unittest.TestCase):
    def test_matches_yuv_luminance_for_supported_dtypes_and_layouts(self):
        rng = np.random.default_rng(10602)
        for dtype in (np.uint8, np.uint16, np.float32):
            maximum = 1.0 if dtype == np.float32 else np.iinfo(dtype).max
            image = (rng.random((64, 96, 3)) * maximum).astype(dtype)
            for layout, source in (
                ('contiguous', image),
                ('strided', image[::2, ::2]),
                ('reversed_channels', image[:, :, ::-1]),
            ):
                with self.subTest(dtype=dtype, layout=layout):
                    original = source.copy()
                    expected = cv2.split(cv2.cvtColor(source, cv2.COLOR_RGB2YUV))[0]
                    actual = rgb2luma(source)
                    np.testing.assert_array_equal(actual, expected)
                    np.testing.assert_array_equal(source, original)
                    self.assertEqual(actual.dtype, source.dtype)
                    self.assertTrue(actual.flags.c_contiguous)
                    self.assertTrue(actual.flags.writeable)
                    self.assertTrue(actual.flags.owndata)
                    self.assertFalse(np.shares_memory(actual, source))
                    actual[:] = 0
                    np.testing.assert_array_equal(source, original)

    def test_black_white_and_primary_colors(self):
        source = np.array([
            [[0, 0, 0], [255, 255, 255], [255, 0, 0]],
            [[0, 255, 0], [0, 0, 255], [127, 128, 129]],
        ], dtype=np.uint8)
        expected = cv2.split(cv2.cvtColor(source, cv2.COLOR_RGB2YUV))[0]
        np.testing.assert_array_equal(rgb2luma(source), expected)


if __name__ == '__main__':
    unittest.main()

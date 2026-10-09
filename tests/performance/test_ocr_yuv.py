"""Pixel and allocation regressions for luminance OCR preprocessing."""
import tracemalloc
import unittest

import cv2
import numpy as np

from module.ocr.ocr import OcrYuv


def reference_preprocess(image, letter, threshold):
    y = cv2.split(cv2.cvtColor(image, cv2.COLOR_RGB2YUV))[0]
    letter_image = np.array([[letter]], dtype=np.uint8)
    letter_y = cv2.split(cv2.cvtColor(letter_image, cv2.COLOR_RGB2YUV))[0][0][0]
    constant = (np.ones(y.shape) * letter_y).astype(np.uint8)
    return cv2.multiply(cv2.absdiff(y, constant), 255.0 / threshold)


class OcrYuvTest(unittest.TestCase):
    def test_pixels_and_input_are_preserved(self):
        rng = np.random.RandomState(17)
        images = [rng.randint(0, 256, shape, dtype=np.uint8)
                  for shape in ((1, 1, 3), (5, 1, 3), (20, 80, 3), (80, 240, 3))]
        images += [images[-1][::2, ::3], images[-1][:, :, ::-1]]
        for image in images:
            original = image.copy()
            for letter in ((0, 0, 0), (255, 255, 255), (50, 100, 200)):
                for threshold in (1, 64, 128, 255):
                    with self.subTest(shape=image.shape, letter=letter, threshold=threshold):
                        ocr = OcrYuv((0, 0, 1, 1), letter=letter, threshold=threshold)
                        result = ocr.pre_process(image)
                        np.testing.assert_array_equal(
                            result, reference_preprocess(image, letter, threshold))
                        np.testing.assert_array_equal(image, original)
                        self.assertEqual(result.dtype, np.uint8)
                        self.assertFalse(np.shares_memory(result, image))
                        self.assertTrue(result.flags.c_contiguous)

    def test_temporary_memory_stays_within_image_buffer_budget(self):
        # Exclude the input and cached scalar setup. Float64 constant planes
        # previously made preprocessing peak above 17 bytes per pixel.
        image = np.full((100, 240, 3), 127, dtype=np.uint8)
        ocr = OcrYuv((0, 0, 240, 100), letter=(50, 100, 200))
        ocr.pre_process(image)
        tracemalloc.start()
        try:
            result = ocr.pre_process(image)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(result.shape, (100, 240))
        self.assertLess(peak, 12 * image.shape[0] * image.shape[1])


if __name__ == '__main__':
    unittest.main()

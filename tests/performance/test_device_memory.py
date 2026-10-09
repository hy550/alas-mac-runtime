"""Device teardown must not leave image buffers waiting for cyclic GC."""
import gc
import unittest
import weakref
from collections import deque

import numpy as np

from module.device.device import Device


class DeviceMemoryTest(unittest.TestCase):
    def setUp(self):
        self.gc_enabled = gc.isenabled()
        gc.disable()

    def tearDown(self):
        gc.collect()
        if self.gc_enabled:
            gc.enable()

    def test_discarded_device_releases_image_without_cyclic_collection(self):
        # Construct the real Device without connecting to an emulator. Each
        # cached dispatcher/controller independently used to retain its owner.
        for caches in [('screenshot_methods',), ('click_methods',),
                       ('_scrcpy_control',),
                       ('screenshot_methods', 'click_methods', '_scrcpy_control')]:
            with self.subTest(caches=caches):
                device = object.__new__(Device)
                device.image = np.ones((720, 1280, 3), dtype=np.uint8)
                device.screenshot_deque = deque([{'image': device.image}], maxlen=1)
                for cache in caches:
                    getattr(device, cache)
                device_ref = weakref.ref(device)
                image_ref = weakref.ref(device.image)

                device.release_resource()
                del device

                self.assertIsNone(device_ref())
                self.assertIsNone(image_ref())

    def test_reconnect_keeps_images_and_rebuilds_working_dispatchers(self):
        class OfflineDevice(Device):
            def screenshot_adb(self):
                return self.image

            def click_adb(self, x, y):
                self.last_click = (x, y)

        device = object.__new__(OfflineDevice)
        image = np.ones((2, 3, 3), dtype=np.uint8)
        history = deque([{'image': image}], maxlen=1)
        device.image = image
        device.screenshot_deque = history
        device.screenshot_methods
        device.click_methods
        device._scrcpy_control

        device.release_resource()
        device.release_resource()

        # release_resource is also used by reconnect and must preserve error
        # diagnostics and the last frame while the Device remains in use.
        self.assertIs(device.image, image)
        self.assertIs(device.screenshot_deque, history)
        self.assertIs(device.screenshot_methods['ADB'](), image)
        device.click_methods['ADB'](12, 34)
        self.assertEqual(device.last_click, (12, 34))
        self.assertIs(device._scrcpy_control.parent, device)
        device.release_resource()

    def test_discarded_device_without_a_screenshot_releases_immediately(self):
        device = object.__new__(Device)
        device.click_methods
        device.screenshot_methods
        device._scrcpy_control
        device_ref = weakref.ref(device)
        device.release_resource()
        del device
        self.assertIsNone(device_ref())

    def test_release_uninitialized_connection_is_safe_and_repeatable(self):
        device = object.__new__(Device)
        device.release_resource()
        device.release_resource()
        self.assertEqual(device.__dict__, {})


if __name__ == '__main__':
    unittest.main()

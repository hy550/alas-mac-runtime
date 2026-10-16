import os
import plistlib
import subprocess
import unittest
from unittest.mock import Mock, patch
from module.device.platform import mumu_pro as m


class DesktopWaitTest(unittest.TestCase):
    def test_unavailable_desktop_does_not_consume_boot_timeout(self):
        now = [0.0]
        states = iter([False, False, True])
        def sleep(seconds):
            now[0] += 200
        with patch.object(m, '_desktop_available', side_effect=lambda: next(states), create=True), patch.object(m.time, 'monotonic', side_effect=lambda: now[0]), patch.object(m.time, 'sleep', side_effect=sleep), patch.object(m, '_running', return_value=False), patch.object(m, '_start_ui', return_value=0) as start, patch.object(m, 'current_mumu_serial', return_value='127.0.0.1:16384'), patch.object(m, '_ready', return_value=True):
            self.assertEqual(m.ensure_mumu_pro_running('adb', '127.0.0.1:16384', 'game', boot_timeout=10), (True, True))
            self.assertEqual(now[0], 400)
            self.assertGreater(start.call_args.args[0], 400)

    def test_cancel_while_desktop_unavailable_never_launches(self):
        import threading
        event = threading.Event()
        def wait(seconds):
            event.set()
        with patch.object(m, '_desktop_available', return_value=False, create=True), patch.object(event, 'wait', side_effect=wait), patch.object(m, '_running', return_value=False), patch.object(m, '_start_ui', return_value=0) as start, patch.object(m, '_ready', return_value=True):
            self.assertEqual(m.ensure_mumu_pro_running('adb', 'serial', 'game', stop_event=event), (False, False))
            start.assert_not_called()

    def test_console_requires_unlocked_current_user(self):
        from module.device.platform.mac_awake import desktop_available
        display = patch('module.device.platform.mac_awake._display_awake', return_value=True)
        display.start()
        self.addCleanup(display.stop)
        session = {'kCGSSessionOnConsoleKey': True, 'kCGSessionLoginDoneKey': True, 'kCGSSessionUserIDKey': os.getuid()}
        for locked, user, expected in [(False, os.getuid(), True), (True, os.getuid(), False), (False, -1, False)]:
            session['kCGSSessionUserIDKey'] = user
            data = plistlib.dumps({'IOConsoleLocked': locked, 'IOConsoleUsers': [session]})
            with patch('subprocess.check_output', return_value=data):
                self.assertEqual(desktop_available(), expected)
        for data in [b'invalid', plistlib.dumps({})]:
            with patch('subprocess.check_output', return_value=data):
                self.assertFalse(desktop_available())


class KeepAwakeTest(unittest.TestCase):
    def test_guard_releases_on_exception(self):
        from module.device.platform.mac_awake import keep_awake
        process = Mock()
        with patch('subprocess.Popen', return_value=process) as launch:
            with self.assertRaises(ValueError):
                with keep_awake():
                    raise ValueError('scheduler failed')
            self.assertIn('-i', launch.call_args.args[0])
            self.assertEqual(launch.call_args.args[0][-2:], ['-w', str(os.getpid())])
            process.terminate.assert_called_once()
            process.wait.assert_called_once()

    def test_guard_reports_launch_failure_without_breaking_scheduler(self):
        from module.device.platform.mac_awake import keep_awake
        with patch('subprocess.Popen', side_effect=OSError('unavailable')):
            with keep_awake():
                pass


class MidStartupLockTest(unittest.TestCase):
    def test_lock_during_button_search_resumes_after_long_wait(self):
        now = [0.0]
        desktop = iter([True, False, True])
        commands = []
        def run(args, deadline):
            commands.append(args[0])
            if args[0].endswith('open'):
                return ''
            return 'pending' if len(commands) == 2 else 'started'
        def sleep(seconds):
            now[0] += 300 if seconds == 2 else seconds
        with patch.object(m, '_desktop_available', side_effect=lambda: next(desktop)), patch.object(m.time, 'monotonic', side_effect=lambda: now[0]), patch.object(m.time, 'sleep', side_effect=sleep), patch.object(m, '_run', side_effect=run):
            self.assertEqual(m._start_ui(180), 300)
            self.assertEqual(len(commands), 3)

    def test_sleeping_display_is_unavailable(self):
        from module.device.platform.mac_awake import desktop_available
        data = plistlib.dumps({'IOConsoleLocked': False, 'IOConsoleUsers': [{
            'kCGSSessionOnConsoleKey': True, 'kCGSessionLoginDoneKey': True,
            'kCGSSessionUserIDKey': os.getuid()}]})
        with patch('subprocess.check_output', return_value=data), patch('module.device.platform.mac_awake._display_awake', return_value=False):
            self.assertFalse(desktop_available())

    def test_scheduler_owns_guard_lifetime(self):
        from alas import AzurLaneAutoScript
        from contextlib import contextmanager
        active = []
        @contextmanager
        def guard():
            active.append(True)
            try:
                yield
            finally:
                active.pop()
        def loop():
            self.assertEqual(active, [True])
            raise RuntimeError('exit')
        with patch('alas.IS_MACINTOSH', True), patch('module.device.platform.mac_awake.keep_awake', guard), patch.object(AzurLaneAutoScript, '_scheduler_loop', side_effect=loop):
            with self.assertRaises(RuntimeError):
                AzurLaneAutoScript().loop()
        self.assertEqual(active, [])

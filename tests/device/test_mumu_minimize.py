"""MuMu window minimizer; osascript, psutil and the desktop probe are mocked."""
import subprocess
import threading
import unittest
from unittest.mock import patch

from module.device.platform import mumu_pro as m


def _done(stdout='0'):
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr='')


class MinimizeTest(unittest.TestCase):
    def setUp(self):
        for name, value in [('_running', True), ('_desktop_available', True)]:
            p = patch.object(m, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        m._last_minimize_error = None

    def test_minimizes_only_standard_emulator_windows(self):
        with patch.object(m.subprocess, 'run', return_value=_done('1')) as run:
            self.assertEqual(m.minimize_emulator_window(), 1)
        script = run.call_args.args[0][-1]
        self.assertIn(m.EMULATOR_ID, script)
        self.assertNotIn(f'"{m.MANAGER_ID}"', script)
        self.assertIn('AXStandardWindow', script)
        self.assertIn('set value of attribute "AXMinimized" of w to true', script)

    def test_skips_when_emulator_not_running_or_desktop_unavailable(self):
        for name in ['_running', '_desktop_available']:
            with patch.object(m, name, return_value=False), patch.object(m.subprocess, 'run') as run:
                self.assertEqual(m.minimize_emulator_window(), 0)
                run.assert_not_called()

    def test_skips_while_lifecycle_runs_in_another_thread(self):
        held, release = threading.Event(), threading.Event()

        def hold():
            with m._lifecycle_lock:
                held.set()
                release.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        try:
            with patch.object(m.subprocess, 'run') as run:
                self.assertEqual(m.minimize_emulator_window(), 0)
                run.assert_not_called()
        finally:
            release.set()
            t.join()

    def test_start_and_stop_hold_lifecycle_lock(self):
        seen = []
        probe = lambda *a, **k: seen.append(m._lifecycle_lock._is_owned()) or (True, False)
        with patch.object(m, '_ensure_mumu_pro_running', side_effect=probe), \
                patch.object(m, '_stop_mumu_pro', side_effect=probe):
            m.ensure_mumu_pro_running('adb', 'serial', 'game')
            m.stop_mumu_pro()
        self.assertEqual(seen, [True, True])
        self.assertFalse(m._lifecycle_lock._is_owned())

    def test_failure_logged_once_and_never_raises(self):
        error = subprocess.CalledProcessError(1, 'osascript', stderr='not allowed assistive access')
        with patch.object(m.subprocess, 'run', side_effect=error), patch.object(m.logger, 'warning') as warn:
            self.assertEqual(m.minimize_emulator_window(), 0)
            self.assertEqual(m.minimize_emulator_window(), 0)
        warn.assert_called_once()

    def test_guard_runs_periodically_and_stops_with_scheduler(self):
        calls = threading.Semaphore(0)
        with patch.object(m, 'minimize_emulator_window', side_effect=lambda: calls.release()):
            with self.assertRaises(ValueError):
                with m.keep_emulator_minimized(interval=0.01):
                    self.assertTrue(calls.acquire(timeout=2))
                    self.assertTrue(calls.acquire(timeout=2))
                    raise ValueError('scheduler failed')
        self.assertFalse(any(t.name == 'MuMuMinimizer' for t in threading.enumerate()))

    def test_guard_survives_unexpected_errors(self):
        calls = threading.Semaphore(0)

        def boom():
            calls.release()
            raise RuntimeError('boom')
        with patch.object(m, 'minimize_emulator_window', side_effect=boom), patch.object(m.logger, 'warning'):
            with m.keep_emulator_minimized(interval=0.01):
                self.assertTrue(calls.acquire(timeout=2))
                self.assertTrue(calls.acquire(timeout=2))


if __name__ == '__main__':
    unittest.main()


class SchedulerLoopTest(unittest.TestCase):
    def _loop(self, emulator):
        import alas
        from contextlib import contextmanager
        from types import SimpleNamespace
        entered = []

        @contextmanager
        def guard(name):
            entered.append(name)
            yield
        script = object.__new__(alas.AzurLaneAutoScript)
        script.__dict__['config'] = SimpleNamespace(EmulatorInfo_Emulator=emulator)
        with patch.object(alas, 'IS_MACINTOSH', True), \
                patch('module.device.platform.mac_awake.keep_awake', lambda: guard('awake')), \
                patch.object(m, 'keep_emulator_minimized', lambda enabled: guard('minimize')), \
                patch.object(alas.AzurLaneAutoScript, '_scheduler_loop', return_value='done'):
            self.assertEqual(script.loop(), 'done')
        return entered

    def test_mumu_scheduler_keeps_window_minimized(self):
        self.assertEqual(self._loop('MuMuPlayer'), ['awake', 'minimize'])

    def test_other_emulators_are_left_alone(self):
        self.assertEqual(self._loop('BlueStacks'), ['awake'])


class SettingTest(unittest.TestCase):
    def test_guard_skips_checks_while_setting_is_off(self):
        calls = threading.Semaphore(0)
        with patch.object(m, 'minimize_emulator_window') as minimize:
            with m.keep_emulator_minimized(interval=0.01, enabled=lambda: calls.release() or False):
                self.assertTrue(calls.acquire(timeout=2))
                self.assertTrue(calls.acquire(timeout=2))
            minimize.assert_not_called()

    def test_scheduler_reads_checkbox_from_cached_config(self):
        import alas
        from types import SimpleNamespace
        script = object.__new__(alas.AzurLaneAutoScript)
        self.assertTrue(script.minimize_emulator_enabled())  # default on
        script.__dict__['config'] = SimpleNamespace(Optimization_MinimizeEmulatorWindow=False)
        self.assertFalse(script.minimize_emulator_enabled())
        del script.__dict__['config']  # Config being reloaded: keep the last value.
        self.assertFalse(script.minimize_emulator_enabled())
        script.__dict__['config'] = SimpleNamespace(Optimization_MinimizeEmulatorWindow=True)
        self.assertTrue(script.minimize_emulator_enabled())

    def test_setting_is_a_gui_checkbox_defaulting_on(self):
        import json
        args = json.load(open('module/config/argument/args.json', encoding='utf-8'))
        self.assertEqual(args['Alas']['Optimization']['MinimizeEmulatorWindow'], {'type': 'checkbox', 'value': True})
        for lang in ['en-US', 'zh-CN', 'zh-TW', 'ja-JP']:
            i18n = json.load(open(f'module/config/i18n/{lang}.json', encoding='utf-8'))
            self.assertNotIn('Optimization.', i18n['Optimization']['MinimizeEmulatorWindow']['name'])

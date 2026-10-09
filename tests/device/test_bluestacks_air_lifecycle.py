"""Lifecycle tests mock every application/ADB command; no emulator is touched."""
import importlib
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch


class BlueStacksAirLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('module.device.platform.bluestacks_air')
        self.clock = 0.0
        self.commands = []
        clock = patch.object(self.module.time, 'monotonic', side_effect=lambda: self.clock)
        sleep = patch.object(self.module.time, 'sleep', side_effect=self.sleep)
        clock.start()
        sleep.start()
        self.addCleanup(clock.stop)
        self.addCleanup(sleep.stop)

    def sleep(self, seconds):
        self.assertGreaterEqual(seconds, 0)
        self.clock += seconds

    def completed(self, args, output=''):
        return subprocess.CompletedProcess(args, 0, output, '')

    def ready(self, args, **kwargs):
        self.commands.append(args)
        self.assertGreater(kwargs['timeout'], 0)
        self.assertLessEqual(kwargs['timeout'], 10)
        self.assertTrue(kwargs['check'])
        if args[0] == '/usr/bin/osascript':
            output = 'false'
        elif 'getprop' in args:
            output = '1'
        elif 'path' in args:
            output = 'package:/data/app/game/base.apk'
        else:
            output = ''
        return self.completed(args, output)

    def test_serial_identifies_only_local_default_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'bluestacks.conf'
            config.write_text('bst.instance.Other.adb_port="5565"\n'
                              'bst.instance.Tiramisu64.adb_port="5555"\n')
            for serial, expected in (
                    ('127.0.0.1:5555', True), ('localhost:5555', True),
                    ('127.0.0.1:5565', False), ('192.168.1.2:5555', False),
                    ('auto', False), ('emulator-5554', False),
                    ('localhost:abc', False), ('localhost:', False)):
                with self.subTest(serial=serial):
                    self.assertEqual(self.module.is_bluestacks_air_serial(serial, config), expected)

    def test_missing_or_malformed_host_config_does_not_identify_air(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'bluestacks.conf'
            self.assertFalse(self.module.is_bluestacks_air_serial('localhost:5555', config))
            for text in ('', 'bst.instance.Other.adb_port="5555"',
                         'bst.instance.Tiramisu64.adb_port="invalid"'):
                config.write_text(text)
                self.assertFalse(self.module.is_bluestacks_air_serial('localhost:5555', config))

    def test_closed_app_opens_once_without_quit_and_waits_for_boot_and_package(self):
        boot = iter(['0', '1', '1'])
        packages = iter(['', 'package:/data/app/game/base.apk'])

        def run(args, **kwargs):
            result = self.ready(args, **kwargs)
            if 'getprop' in args:
                result.stdout = next(boot)
            elif 'path' in args:
                result.stdout = next(packages)
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            result = self.module.ensure_bluestacks_air_running('/fake/adb', '127.0.0.1:5555', 'game')
        self.assertEqual(result, (True, True))
        self.assertEqual(sum(c[0] == '/usr/bin/open' for c in self.commands), 1)
        self.assertFalse(any('to quit' in c[-1] for c in self.commands))
        self.assertEqual(sum('getprop' in c for c in self.commands), 3)
        self.assertEqual(self.commands[1], ['/usr/bin/open', '-b', 'com.now.gg.BlueStacks'])
        self.assertEqual(self.commands[-1],
                         ['/fake/adb', '-s', '127.0.0.1:5555', 'shell', 'pm', 'path', 'game'])

    def test_running_app_is_awaited_without_open_or_quit(self):
        def run(args, **kwargs):
            result = self.ready(args, **kwargs)
            if args[0] == '/usr/bin/osascript':
                result.stdout = 'true'
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (True, False))
        self.assertFalse(any(c[0] == '/usr/bin/open' or 'to quit' in c[-1] for c in self.commands))

    def test_auto_package_checks_android_package(self):
        with patch.object(self.module.subprocess, 'run', side_effect=self.ready):
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'auto')
        self.assertEqual(result, (True, True))
        self.assertEqual(self.commands[-1][-2:], ['path', 'android'])

    def test_transient_adb_timeout_is_retried_without_reopening(self):
        attempts = []

        def run(args, **kwargs):
            result = self.ready(args, **kwargs)
            if 'connect' in args:
                attempts.append(args)
                if len(attempts) == 1:
                    raise subprocess.TimeoutExpired(args, kwargs['timeout'])
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (True, True))
        self.assertEqual(len(attempts), 2)
        self.assertEqual(sum(c[0] == '/usr/bin/open' for c in self.commands), 1)

    def test_boot_deadline_includes_initial_commands_and_bounds_each_command(self):
        def run(args, **kwargs):
            self.assertLessEqual(kwargs['timeout'], 4 - self.clock)
            self.clock += min(1, kwargs['timeout'])
            result = self.ready(args, **kwargs)
            if 'getprop' in args:
                result.stdout = '0'
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            result = self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game', boot_timeout=4)
        self.assertEqual(result, (False, True))
        self.assertEqual(self.clock, 4)
        self.assertEqual(len(self.commands), 4)

    def test_unknown_running_state_never_opens_or_sends_adb(self):
        with patch.object(self.module.subprocess, 'run', return_value=self.completed([], 'unknown')) as run:
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (False, False))
        self.assertEqual(run.call_count, 1)

    def test_launch_failure_does_not_report_started(self):
        def run(args, **kwargs):
            if args[0] == '/usr/bin/open':
                raise subprocess.CalledProcessError(1, args)
            return self.ready(args, **kwargs)

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            self.assertEqual(self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game'), (False, False))

    def test_running_state_command_failure_is_reported_without_launch(self):
        for error in (OSError('missing'), subprocess.TimeoutExpired('osascript', 10)):
            with self.subTest(error=error), \
                    patch.object(self.module.subprocess, 'run', side_effect=error) as run:
                self.assertEqual(self.module.ensure_bluestacks_air_running(
                    '/fake/adb', 'localhost:5555', 'game'), (False, False))
                self.assertEqual(run.call_count, 1)

    def test_cancelled_start_sends_no_commands(self):
        event = threading.Event()
        event.set()
        with patch.object(self.module.subprocess, 'run', side_effect=self.ready), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game', stop_event=event)
        self.assertEqual(result, (False, False))
        self.assertEqual(self.commands, [])
        error.assert_not_called()

    def failed_lookup(self, args):
        return subprocess.CalledProcessError(
            1, args, stderr='Cannot get application id "com.now.gg.BlueStacks". (-1728)')

    def status_fallback(self, state):
        def run(args, **kwargs):
            if args[0] == '/usr/bin/osascript':
                self.commands.append(args)
                if 'NSRunningApplication' in args[-1]:
                    return self.completed(args, state)
                if 'is running' in args[-1]:
                    raise self.failed_lookup(args)
                return self.completed(args)
            return self.ready(args, **kwargs)
        return run

    def test_failed_lookup_uses_read_only_status_before_deciding_to_launch(self):
        for state, started in (('true', False), ('false', True)):
            with self.subTest(state=state):
                self.commands = []
                with patch.object(self.module.subprocess, 'run', side_effect=self.status_fallback(state)), \
                        patch.object(self.module.logger, 'warning') as warning:
                    result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
                self.assertEqual(result, (True, started))
                self.assertEqual(sum(c[0] == '/usr/bin/open' for c in self.commands), int(started))
                self.assertFalse(any('to quit' in c[-1] for c in self.commands))
                self.assertIn('(-1728)', ' '.join(str(c) for c in warning.call_args_list))

    def test_failed_fallback_reports_stderr_and_never_launches(self):
        def run(args, **kwargs):
            self.commands.append(args)
            if 'NSRunningApplication' in args[-1]:
                raise subprocess.CalledProcessError(1, args, stderr='AppKit status unavailable (-10000)')
            raise self.failed_lookup(args)

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (False, False))
        self.assertEqual(len(self.commands), 2)
        self.assertTrue(all(c[0] == '/usr/bin/osascript' for c in self.commands))
        self.assertIn('AppKit status unavailable (-10000)', ' '.join(str(c) for c in error.call_args_list))

    def test_launch_failure_reports_native_diagnostic(self):
        def run(args, **kwargs):
            if args[0] == '/usr/bin/open':
                raise subprocess.CalledProcessError(1, args, stderr='Unable to find application (-10814)')
            return self.ready(args, **kwargs)

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (False, False))
        self.assertIn('Unable to find application (-10814)', ' '.join(str(c) for c in error.call_args_list))

    def test_timeout_reports_bytes_diagnostic(self):
        with patch.object(self.module.subprocess, 'run', side_effect=subprocess.TimeoutExpired(
                'osascript', 10, stderr=b'Apple event timed out')), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running('/fake/adb', 'localhost:5555', 'game')
        self.assertEqual(result, (False, False))
        self.assertIn('Apple event timed out', ' '.join(str(c) for c in error.call_args_list))

    def test_status_fallback_shares_start_deadline(self):
        def run(args, **kwargs):
            self.commands.append(args)
            if 'NSRunningApplication' in args[-1]:
                self.assertEqual(kwargs['timeout'], 1)
                self.clock += 1
                return self.completed(args, 'false')
            self.clock += 2
            raise self.failed_lookup(args)

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            result = self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game', boot_timeout=3)
        self.assertEqual(result, (False, False))
        self.assertEqual(len(self.commands), 2)
        self.assertEqual(self.clock, 3)

    def test_cancellation_after_lookup_failure_prevents_fallback(self):
        event = threading.Event()

        def run(args, **kwargs):
            self.commands.append(args)
            event.set()
            raise self.failed_lookup(args)

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game', stop_event=event)
        self.assertEqual(result, (False, False))
        self.assertEqual(len(self.commands), 1)
        error.assert_not_called()

    def test_stop_uses_fallback_to_confirm_closed_without_quit(self):
        with patch.object(self.module.subprocess, 'run', side_effect=self.status_fallback('false')), \
                patch.object(self.module, 'stop_bluestacks_processes') as terminate:
            self.assertTrue(self.module.stop_bluestacks_air())
        self.assertFalse(any('to quit' in c[-1] for c in self.commands))
        terminate.assert_not_called()

    def test_restart_uses_fallback_to_confirm_quit_before_opening(self):
        with patch.object(self.module.subprocess, 'run', side_effect=self.status_fallback('false')), \
                patch.object(self.module, 'stop_bluestacks_processes') as terminate:
            self.assertTrue(self.module.restart_bluestacks_air('/fake/adb', 'localhost:5555', 'game'))
        terminate.assert_not_called()
        self.assertEqual(sum(c[0] == '/usr/bin/open' for c in self.commands), 1)

    def test_process_shutdown_race_uses_status_fallback(self):
        with patch.object(self.module.psutil, 'process_iter', return_value=[]), \
                patch.object(self.module.subprocess, 'run', side_effect=self.status_fallback('false')):
            self.assertTrue(self.module.stop_bluestacks_processes())

    def test_cancellation_after_each_command_prevents_further_commands_and_ready(self):
        # State, open, connect, Android boot, and package readiness respectively.
        for cancel_after in range(1, 6):
            with self.subTest(cancel_after=cancel_after):
                self.commands = []
                event = threading.Event()

                def run(args, **kwargs):
                    result = self.ready(args, **kwargs)
                    if len(self.commands) == cancel_after:
                        event.set()
                    return result

                with patch.object(self.module.subprocess, 'run', side_effect=run), \
                        patch.object(self.module.logger, 'error') as error:
                    result = self.module.ensure_bluestacks_air_running(
                        '/fake/adb', 'localhost:5555', 'game', stop_event=event)
                self.assertEqual(result, (False, cancel_after >= 2))
                self.assertEqual(len(self.commands), cancel_after)
                error.assert_not_called()

    def test_cancellation_interrupts_boot_poll_wait_without_another_command(self):
        class CancelWhileWaiting(threading.Event):
            def wait(self, timeout=None):
                self.set()
                return super().wait(timeout)

        event = CancelWhileWaiting()

        def run(args, **kwargs):
            result = self.ready(args, **kwargs)
            if 'getprop' in args:
                result.stdout = '0'
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.logger, 'error') as error:
            result = self.module.ensure_bluestacks_air_running(
                '/fake/adb', 'localhost:5555', 'game', stop_event=event)
        self.assertEqual(result, (False, True))
        self.assertEqual(len(self.commands), 4)
        self.assertEqual(self.clock, 0)
        error.assert_not_called()

    def test_stopping_closed_app_never_sends_quit_or_scans_processes(self):
        with patch.object(self.module.subprocess, 'run', side_effect=self.ready), \
                patch.object(self.module, 'stop_bluestacks_processes') as fallback:
            self.assertTrue(self.module.stop_bluestacks_air())
        self.assertEqual(len(self.commands), 1)
        self.assertIn('is running', self.commands[0][-1])
        fallback.assert_not_called()

    def test_running_app_quits_and_is_confirmed_stopped_without_fallback(self):
        states = iter(['true', 'true', 'false'])

        def run(args, **kwargs):
            result = self.ready(args, **kwargs)
            if 'is running' in args[-1]:
                result.stdout = next(states)
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module, 'stop_bluestacks_processes') as fallback:
            self.assertTrue(self.module.stop_bluestacks_air())
        self.assertIn('is running', self.commands[0][-1])
        self.assertIn('to quit', self.commands[1][-1])
        self.assertFalse(any(c[0] == '/usr/bin/open' for c in self.commands))
        fallback.assert_not_called()

    def test_confirmation_dialog_uses_verified_fallback_after_bounded_wait(self):
        def run(args, **kwargs):
            self.assertLessEqual(kwargs['timeout'], 3 - self.clock)
            result = self.ready(args, **kwargs)
            result.stdout = 'true'
            return result

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module, 'stop_bluestacks_processes', return_value=True) as fallback:
            self.assertTrue(self.module.stop_bluestacks_air(quit_timeout=3))
        self.assertEqual(self.clock, 3)
        fallback.assert_called_once_with()
        self.assertFalse(any(c[0] == '/usr/bin/open' for c in self.commands))

    def test_quit_command_timeout_uses_fallback_and_propagates_failure(self):
        def run(args, **kwargs):
            if 'to quit' in args[-1]:
                raise subprocess.TimeoutExpired(args, kwargs['timeout'])
            return self.completed(args, 'true')

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module, 'stop_bluestacks_processes', return_value=False) as fallback:
            self.assertFalse(self.module.stop_bluestacks_air())
        fallback.assert_called_once_with()

    def test_failed_initial_stop_state_check_does_not_quit(self):
        with patch.object(self.module.subprocess, 'run', side_effect=OSError('unavailable')) as run, \
                patch.object(self.module, 'stop_bluestacks_processes') as fallback:
            self.assertFalse(self.module.stop_bluestacks_air())
        self.assertEqual(run.call_count, 1)
        fallback.assert_not_called()

    def test_unknown_initial_stop_state_does_not_quit(self):
        with patch.object(self.module.subprocess, 'run', return_value=self.completed([], 'unknown')) as run, \
                patch.object(self.module, 'stop_bluestacks_processes') as fallback:
            self.assertFalse(self.module.stop_bluestacks_air())
        self.assertEqual(run.call_count, 1)
        fallback.assert_not_called()


if __name__ == '__main__':
    unittest.main()

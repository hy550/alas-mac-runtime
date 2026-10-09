"""Recovery tests never launch or quit the user's emulator."""
import importlib
import importlib.util
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alas import AzurLaneAutoScript
from module.exception import GameBugError, GameStuckError, GameTooManyClickError, MapDetectionError, RequestHumanTakeover


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.find_spec('module.device.platform.bluestacks_air')
        self.assertIsNotNone(spec, 'BlueStacks Air recovery is not implemented')
        self.module = importlib.import_module('module.device.platform.bluestacks_air')

    def test_quits_before_reopening_and_waits_for_android_and_package(self):
        commands = []
        states = iter(['true', 'false'])
        boots = iter(['0', '1', '1'])
        packages = iter(['', 'package:/data/app/game/base.apk'])

        def run(args, **kwargs):
            commands.append(args)
            self.assertGreater(kwargs['timeout'], 0)
            if args[0] == '/usr/bin/osascript':
                output = next(states) if 'is running' in args[-1] else ''
            elif 'getprop' in args:
                output = next(boots)
            elif 'path' in args:
                output = next(packages)
            else:
                output = ''
            return subprocess.CompletedProcess(args, 0, output, '')

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.time, 'sleep'):
            self.assertTrue(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game'))
        open_index = next(i for i, args in enumerate(commands) if args[0] == '/usr/bin/open')
        self.assertTrue(any('quit' in args[-1] for args in commands[:open_index]))
        self.assertEqual(sum('getprop' in args for args in commands), 3)
        self.assertEqual(commands[-1], ['/fake/adb', '-s', '127.0.0.1:5555', 'shell', 'pm', 'path', 'game'])

    def test_does_not_reopen_if_quit_fails(self):
        with patch.object(self.module.subprocess, 'run', side_effect=subprocess.TimeoutExpired('quit', 10)) as run, \
                patch.object(self.module, 'stop_bluestacks_processes', create=True, return_value=False):
            self.assertFalse(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game'))
        self.assertFalse(any(call.args[0][0] == '/usr/bin/open' for call in run.call_args_list))

    def test_boot_timeout_is_bounded(self):
        commands = []
        clock = [0]

        def run(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, 'false' if args[0] == '/usr/bin/osascript' else '', '')

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.time, 'sleep', side_effect=sleep), \
                patch.object(self.module.time, 'monotonic', side_effect=lambda: clock[0]):
            self.assertFalse(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game', boot_timeout=4))
        self.assertLessEqual(clock[0], 4)
        self.assertEqual(sum(args[0] == '/usr/bin/open' for args in commands), 1)

    def test_quit_timeout_never_launches_a_second_instance(self):
        clock = [0]

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(self.module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'true', '')) as run, \
                patch.object(self.module, 'stop_bluestacks_processes', create=True, return_value=False), \
                patch.object(self.module.time, 'sleep', side_effect=sleep), \
                patch.object(self.module.time, 'monotonic', side_effect=lambda: clock[0]):
            self.assertFalse(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game', quit_timeout=3))
        self.assertEqual(clock[0], 3)
        self.assertFalse(any(call.args[0][0] == '/usr/bin/open' for call in run.call_args_list))

    def test_temporary_adb_failure_is_retried(self):
        connections = []

        def run(args, **kwargs):
            if 'connect' in args:
                connections.append(args)
                if len(connections) == 1:
                    raise subprocess.CalledProcessError(1, args)
            output = 'false'
            if 'getprop' in args:
                output = '1'
            elif 'path' in args:
                output = 'package:/data/app/game/base.apk'
            return subprocess.CompletedProcess(args, 0, output, '')

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.time, 'sleep'):
            self.assertTrue(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game'))
        self.assertEqual(len(connections), 2)

    def test_launch_failure_is_reported(self):
        def run(args, **kwargs):
            if args[0] == '/usr/bin/open':
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 0, 'false', '')

        with patch.object(self.module.subprocess, 'run', side_effect=run):
            self.assertFalse(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game'))

    def test_confirmation_dialog_falls_back_to_process_shutdown_then_reopens(self):
        clock = [0]
        commands = []

        def run(args, **kwargs):
            commands.append(args)
            output = 'true' if args[0] == '/usr/bin/osascript' else ''
            if 'getprop' in args:
                output = '1'
            elif 'path' in args:
                output = 'package:/game.apk'
            return subprocess.CompletedProcess(args, 0, output, '')

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(self.module.subprocess, 'run', side_effect=run), \
                patch.object(self.module.time, 'sleep', side_effect=sleep), \
                patch.object(self.module.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(self.module, 'stop_bluestacks_processes', create=True, return_value=True) as stop:
            self.assertTrue(self.module.restart_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game', quit_timeout=3))
        stop.assert_called_once_with()
        self.assertEqual(sum(args[0] == '/usr/bin/open' for args in commands), 1)

    def test_process_fallback_verifies_bundle_and_kills_only_when_termination_fails(self):
        import plistlib
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            contents = Path(folder) / 'BlueStacks.app' / 'Contents'
            (contents / 'MacOS').mkdir(parents=True)
            (contents / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.now.gg.BlueStacks'}))
            process = Mock()
            process.info = {'exe': str(contents / 'MacOS' / 'BlueStacks')}
            unrelated = Mock()
            unrelated.info = {'exe': '/some/other/BlueStacks'}
            with patch.object(self.module.psutil, 'process_iter', return_value=[process, unrelated]), \
                    patch.object(self.module.psutil, 'wait_procs', side_effect=[([], [process]), ([process], [])]):
                self.assertTrue(self.module.stop_bluestacks_processes())
            process.terminate.assert_called_once_with()
            process.kill.assert_called_once_with()
            unrelated.terminate.assert_not_called()

    def test_app_exiting_before_process_scan_is_confirmed_stopped(self):
        with patch.object(self.module.psutil, 'process_iter', return_value=[]), \
                patch.object(self.module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'false\n', '')):
            self.assertTrue(self.module.stop_bluestacks_processes())

    def test_missing_process_does_not_imply_app_stopped(self):
        with patch.object(self.module.psutil, 'process_iter', return_value=[]), \
                patch.object(self.module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'true\n', '')):
            self.assertFalse(self.module.stop_bluestacks_processes())

    def make_script(self, error):
        script = AzurLaneAutoScript()
        script.config = SimpleNamespace(Error_HandleError=True, task_call=Mock())
        script.device = SimpleNamespace(
            screenshot=Mock(side_effect=error), is_bluestacks_air=True,
            adb_binary='/fake/adb', serial='127.0.0.1:5555', package='game',
            sleep=Mock(), release_resource=Mock(),
        )
        script.save_error_log = Mock()
        return script

    def test_handled_errors_restart_emulator_and_discard_old_connection(self):
        for error in (GameStuckError, GameTooManyClickError, GameBugError):
            with self.subTest(error=error):
                script = self.make_script(error())
                with patch('alas.IS_MACINTOSH', True), \
                        patch.object(self.module, 'restart_bluestacks_air', return_value=True) as restart:
                    self.assertFalse(script.run('unused'))
                restart.assert_called_once_with('/fake/adb', '127.0.0.1:5555', 'game')
                self.assertNotIn('device', script.__dict__)
                script.config.task_call.assert_called_once_with('Restart')

    def test_non_mac_other_emulators_and_disabled_handling_keep_existing_behavior(self):
        for mac, bluestacks, enabled in ((False, True, True), (True, False, True), (True, True, False)):
            script = self.make_script(GameStuckError())
            script.device.is_bluestacks_air = bluestacks
            script.config.Error_HandleError = enabled
            with patch('alas.IS_MACINTOSH', mac), \
                    patch.object(self.module, 'restart_bluestacks_air') as restart:
                self.assertFalse(script.run('unused'))
            restart.assert_not_called()
            self.assertIn('device', script.__dict__)

    def test_failed_recovery_stops_instead_of_resuming_with_a_dead_emulator(self):
        script = self.make_script(GameStuckError())
        with patch('alas.IS_MACINTOSH', True), \
                patch.object(self.module, 'restart_bluestacks_air', return_value=False):
            with self.assertRaises(SystemExit):
                script.run('unused')
        script.config.task_call.assert_not_called()

    def test_startup_connection_failure_recovers_before_retrying_device_creation(self):
        script = AzurLaneAutoScript()
        script.config = SimpleNamespace()
        connected = object()
        with patch('module.device.device.Device', side_effect=[RequestHumanTakeover(), connected]), \
                patch.object(script, 'recover_bluestacks_air_connection', create=True, return_value=True) as recover:
            self.assertIs(script.device, connected)
        recover.assert_called_once_with()

    def test_startup_recovery_is_attempted_only_once(self):
        script = AzurLaneAutoScript()
        script.config = SimpleNamespace()
        with patch('module.device.device.Device', side_effect=RequestHumanTakeover), \
                patch.object(script, 'recover_bluestacks_air_connection', create=True, return_value=True) as recover:
            with self.assertRaises(SystemExit):
                _ = script.device
        recover.assert_called_once_with()

    def test_runtime_connection_failure_schedules_restart(self):
        script = self.make_script(RequestHumanTakeover())
        with patch.object(script, 'recover_bluestacks_air_connection', create=True, return_value=True):
            self.assertFalse(script.run('unused'))
        script.config.task_call.assert_called_once_with('Restart')

    def test_map_detection_failure_in_task_recovers_and_preserves_failure_count(self):
        script = self.make_script(None)
        script.config.Error_OnePushConfig = 'provider: null'
        script.opsi_hazard1_leveling = Mock(side_effect=MapDetectionError('Unable to find OS globe zone: 补给'))
        script.failure_record = {'OpsiHazard1Leveling': 2}
        with patch('alas.IS_MACINTOSH', True), \
                patch.object(self.module, 'restart_bluestacks_air', return_value=True) as restart:
            self.assertFalse(script.run('opsi_hazard1_leveling'))
        restart.assert_called_once_with('/fake/adb', '127.0.0.1:5555', 'game')
        self.assertNotIn('device', script.__dict__)
        self.assertEqual(script.failure_record, {'OpsiHazard1Leveling': 2})
        script.config.task_call.assert_called_once_with('Restart')

    def test_map_detection_failure_with_handling_disabled_still_stops(self):
        script = self.make_script(None)
        script.config.Error_HandleError = False
        script.config.Error_OnePushConfig = 'provider: null'
        script.opsi_hazard1_leveling = Mock(side_effect=MapDetectionError('Unknown zone'))
        with patch('alas.IS_MACINTOSH', True), \
                patch.object(self.module, 'restart_bluestacks_air') as restart, \
                patch('alas.handle_notify'):
            with self.assertRaises(SystemExit):
                script.run('opsi_hazard1_leveling')
        restart.assert_not_called()

    def test_offline_detection_uses_host_configuration_without_android(self):
        with patch.object(self.module.Path, 'read_text', return_value='bst.instance.Tiramisu64.adb_port="5555"'), \
                patch.object(self.module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'device not found')), \
                patch.object(self.module, 'restart_bluestacks_air', return_value=True) as restart:
            self.assertTrue(self.module.recover_disconnected_bluestacks_air('/fake/adb', '127.0.0.1:5555', 'game'))
        restart.assert_called_once_with('/fake/adb', '127.0.0.1:5555', 'game')

    def test_online_device_or_other_serial_is_not_restarted(self):
        with patch.object(self.module.Path, 'read_text', return_value='bst.instance.Tiramisu64.adb_port="5555"'), \
                patch.object(self.module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'device\n', '')), \
                patch.object(self.module, 'restart_bluestacks_air') as restart:
            for serial in ('127.0.0.1:5555', '127.0.0.1:5565', '192.168.1.2:5555', 'auto'):
                self.assertFalse(self.module.recover_disconnected_bluestacks_air('/fake/adb', serial, 'game'))
        restart.assert_not_called()


if __name__ == '__main__':
    unittest.main()

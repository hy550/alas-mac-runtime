"""MuMu lifecycle checks; all macOS and Android commands are mocked."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from module.device.platform import mumu_pro as m


class MuMuLifecycleTest(unittest.TestCase):
    def setUp(self):
        desktop = patch.object(m, '_desktop_available', return_value=True)
        desktop.start()
        self.addCleanup(desktop.stop)
        port = patch.object(m, 'current_mumu_serial', side_effect=lambda serial: serial)
        port.start()
        self.addCleanup(port.stop)

    def test_match_requires_single_instance_and_configured_local_port(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            p = root / '0/setting/vm.json'
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'adbPort': 16384, 'usingNormalADBPort': True}))
            self.assertTrue(m.is_mumu_pro_serial('127.0.0.1:5555', root))
            self.assertTrue(m.is_mumu_pro_serial('localhost:16384', root))
            self.assertFalse(m.is_mumu_pro_serial('10.0.0.1:5555', root))
            self.assertFalse(m.is_mumu_pro_serial('127.0.0.1:5556', root))
            (root / '1').mkdir()
            self.assertFalse(m.is_mumu_pro_serial('127.0.0.1:5555', root))

    def test_running_android_is_reused_without_ui(self):
        with patch.object(m, '_running', return_value=True), patch.object(m, '_run', return_value='1'), patch.object(m, '_ready', return_value=True), patch.object(m, '_start_ui', return_value=0) as start:
            self.assertEqual(m.ensure_mumu_pro_running('adb', '127.0.0.1:5555', 'game'), (True, False))
            start.assert_not_called()

    def test_closed_instance_launches_once_and_waits_for_android(self):
        with patch.object(m, '_running', return_value=False), patch.object(m, '_start_ui', return_value=0) as start, patch.object(m, '_ready', side_effect=[False, True]), patch.object(m.time, 'sleep'):
            self.assertEqual(m.ensure_mumu_pro_running('adb', '127.0.0.1:5555', 'game'), (True, True))
            start.assert_called_once()

    def test_permission_failure_does_not_report_ready(self):
        with patch.object(m, '_running', return_value=False), patch.object(m, '_start_ui', side_effect=OSError('Accessibility denied')):
            self.assertEqual(m.ensure_mumu_pro_running('adb', 'serial', 'game'), (False, False))

    def test_cancelled_start_never_opens_ui(self):
        event = threading.Event(); event.set()
        with patch.object(m, '_start_ui', return_value=0) as start:
            self.assertEqual(m.ensure_mumu_pro_running('adb', 'serial', 'game', stop_event=event), (False, False))
            start.assert_not_called()

    def test_android_timeout_returns_failure(self):
        with patch.object(m, '_running', return_value=True), patch.object(m, '_ready', return_value=False):
            self.assertEqual(m.ensure_mumu_pro_running('adb', 'serial', 'game', boot_timeout=0), (False, False))

    def test_stop_already_closed_does_not_send_quit(self):
        with patch.object(m, '_running', return_value=False), patch.object(m, '_run') as run:
            self.assertTrue(m.stop_mumu_pro())
            run.assert_not_called()

    def test_stop_waits_for_emulator_exit(self):
        with patch.object(m, '_running', side_effect=[True, False]), patch.object(m, '_run') as run:
            self.assertTrue(m.stop_mumu_pro())
            self.assertIn(m.EMULATOR_ID, run.call_args.args[0][-1])

    def test_stop_timeout_does_not_kill_other_apps(self):
        with patch.object(m, '_running', return_value=True), patch.object(m, '_run'):
            self.assertFalse(m.stop_mumu_pro(quit_timeout=0))

    def test_scheduler_dispatches_selected_mumu(self):
        from alas import AzurLaneAutoScript
        from unittest.mock import PropertyMock
        config = SimpleNamespace(Optimization_WhenTaskQueueEmpty='close_emulator', EmulatorInfo_Emulator='MuMuPlayer', Emulator_Serial='127.0.0.1:5555')
        with patch.object(AzurLaneAutoScript, 'config', new_callable=PropertyMock, return_value=config), patch('alas.IS_MACINTOSH', True), patch.object(m, 'is_mumu_pro_serial', return_value=True), patch.object(m, 'stop_mumu_pro', return_value=True) as stop:
            script = AzurLaneAutoScript()
            self.assertTrue(script.emulator_lifecycle_enabled())
            script.close_emulator_during_wait()
            stop.assert_called_once()

    def test_cancel_during_process_check_does_not_start(self):
        event = threading.Event()
        def running():
            event.set()
            return False
        with patch.object(m, '_running', side_effect=running), patch.object(m, '_start_ui', return_value=0) as start:
            self.assertEqual(m.ensure_mumu_pro_running('adb', 'serial', 'game', stop_event=event), (False, False))
            start.assert_not_called()

    def test_cold_manager_retries_pending_ui(self):
        with patch.object(m, '_run', side_effect=['', 'pending', 'started']) as run, patch.object(m.time, 'sleep'):
            m._start_ui(m.time.monotonic() + 10)
            self.assertEqual(run.call_count, 3)

    def test_system_events_timeout_is_retried(self):
        import subprocess
        timeout = subprocess.CalledProcessError(
            1, ['osascript'], stderr='execution error: “System Events”遇到一个错误：AppleEvent已超时。 (-1712)')
        with patch.object(m, '_run', side_effect=['', timeout, subprocess.TimeoutExpired('osascript', 10), 'started']) as run, \
                patch.object(m, '_desktop_available', return_value=True), patch.object(m.time, 'sleep'):
            m._start_ui(m.time.monotonic() + 60)
            self.assertEqual(run.call_count, 4)

    def test_permission_denial_is_not_retried(self):
        import subprocess
        denied = subprocess.CalledProcessError(
            1, ['osascript'], stderr='osascript is not allowed assistive access. (-1719)')
        with patch.object(m, '_run', side_effect=['', denied]) as run, \
                patch.object(m, '_desktop_available', return_value=True), patch.object(m.time, 'sleep'):
            with self.assertRaises(subprocess.CalledProcessError):
                m._start_ui(m.time.monotonic() + 60)
            self.assertEqual(run.call_count, 2)

    def test_stop_during_ui_poll_prevents_next_press(self):
        event = threading.Event()
        def run(args, deadline):
            if args[0].endswith('osascript'):
                event.set()
                return 'pending'
            return ''
        with patch.object(m, '_run', side_effect=run) as runner:
            with self.assertRaises(m.StartCancelled):
                m._start_ui(m.time.monotonic() + 10, event)
            self.assertEqual(runner.call_count, 2)

    def test_scheduler_waits_for_mumu_and_requests_login(self):
        from alas import AzurLaneAutoScript
        from unittest.mock import PropertyMock
        config = SimpleNamespace(EmulatorInfo_Emulator='MuMuPlayer', Emulator_Serial='127.0.0.1:5555', Emulator_PackageName='game')
        with patch.object(AzurLaneAutoScript, 'config', new_callable=PropertyMock, return_value=config), patch('alas.IS_MACINTOSH', True), patch('module.device.connection_attr.ConnectionAttr.adb_binary', new_callable=PropertyMock, return_value='adb'), patch.object(m, 'ensure_mumu_pro_running', return_value=(True, True)) as start:
            script = AzurLaneAutoScript()
            self.assertTrue(script.ensure_emulator_for_task())
            start.assert_called_once_with('adb', '127.0.0.1:5555', 'game', stop_event=None)
            self.assertFalse(script.is_first_task)

    def test_stop_during_adb_connect_skips_later_commands(self):
        event = threading.Event()
        def run(args, deadline):
            event.set()
            return 'connected'
        with patch.object(m, '_run', side_effect=run) as runner:
            with self.assertRaises(m.StartCancelled):
                m._ready('adb', 'serial', 'game', m.time.monotonic() + 10, event)
            runner.assert_called_once()

    def test_quit_reports_cancelled_but_instance_exits(self):
        import subprocess
        error = subprocess.CalledProcessError(1, ['osascript'], stderr='User cancelled (-128)')
        with patch.object(m, '_running', side_effect=[True, False]), patch.object(m, '_run', side_effect=error):
            self.assertTrue(m.stop_mumu_pro())

    def test_port_is_refreshed_while_android_starts(self):
        with patch.object(m, 'current_mumu_serial', side_effect=['127.0.0.1:16384', '127.0.0.1:16385'], create=True), patch.object(m, '_running', return_value=True), patch.object(m, '_ready', side_effect=[False, True]) as ready, patch.object(m.time, 'sleep'):
            self.assertEqual(m.ensure_mumu_pro_running('adb', '127.0.0.1:5555', 'game'), (True, False))
            self.assertEqual(ready.call_args.args[1], '127.0.0.1:16385')

class MuMuPortConfigTest(unittest.TestCase):
    def test_current_port_comes_from_host_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            p = root / '0/setting/vm.json'
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({'adbPort': 16385}))
            self.assertEqual(m.current_mumu_serial('127.0.0.1:5555', root), '127.0.0.1:16385')
            with self.assertRaises(ValueError):
                m.current_mumu_serial('10.1.1.1:5555', root)
            (root / '1').mkdir()
            with self.assertRaises(ValueError):
                m.current_mumu_serial('127.0.0.1:5555', root)

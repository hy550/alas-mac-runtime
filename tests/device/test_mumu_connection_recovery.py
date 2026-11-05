"""Exercise MuMu connection loss without launching a real emulator."""
import subprocess
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from alas import AzurLaneAutoScript
from module.device.platform import mumu_pro as m
from module.exception import RequestHumanTakeover


class MuMuConnectionRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.script = AzurLaneAutoScript()
        self.script.config = SimpleNamespace(
            Error_HandleError=True, EmulatorInfo_Emulator='MuMuPlayer',
            Emulator_Serial='127.0.0.1:16384', Emulator_PackageName='game',
            Error_OnePushConfig='provider: null', task_call=Mock())
        self.device = Mock()
        self.device.screenshot.side_effect = RequestHumanTakeover()
        self.script.device = self.device
        self.script.failure_record = {'OpsiHazard1Leveling': 2}
        patches = [
            patch('alas.IS_MACINTOSH', True),
            patch('module.device.connection_attr.ConnectionAttr.adb_binary', new_callable=PropertyMock, return_value='adb'),
            patch.object(m, 'current_mumu_serial', return_value='127.0.0.1:16385'),
            patch.object(m, 'is_mumu_pro_serial', return_value=True),
            patch.object(m, '_running', return_value=False),
            patch.object(m, '_start_ui', return_value=0),
            patch.object(m, '_desktop_available', return_value=True),
            patch.object(m, '_ready', return_value=True),
            patch('subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'offline')),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_offline_mumu_resumes_scheduler_with_fresh_device_and_port(self):
        self.assertFalse(self.script.run('unused'))
        self.assertNotIn('device', self.script.__dict__)
        self.assertEqual(self.script.config.Emulator_Serial, '127.0.0.1:16385')
        self.assertFalse(self.script.is_first_task)
        self.script.config.task_call.assert_called_once_with('Restart')
        self.device.release_resource.assert_called_once()
        self.assertEqual(self.script.failure_record, {'OpsiHazard1Leveling': 2})

    def test_online_device_is_not_restarted_for_unrelated_takeover(self):
        with patch.object(m, 'current_mumu_serial', return_value='127.0.0.1:16384'), patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'device\n', '')), patch.object(m, '_start_ui') as start:
            self.assertFalse(self.script.recover_bluestacks_air_connection())
        start.assert_not_called()
        self.assertIs(self.script.device, self.device)

    def test_disabled_handling_never_starts_mumu(self):
        self.script.config.Error_HandleError = False
        with patch.object(m, '_start_ui') as start:
            self.assertFalse(self.script.recover_bluestacks_air_connection())
        start.assert_not_called()

    def test_ambiguous_instance_does_not_launch(self):
        with patch.object(m, 'current_mumu_serial', side_effect=ValueError('multiple instances')), patch.object(m, '_start_ui') as start:
            self.assertFalse(self.script.recover_bluestacks_air_connection())
        start.assert_not_called()

    def test_failed_start_preserves_device_and_does_not_schedule_restart(self):
        with patch.object(m, '_start_ui', side_effect=OSError('permission denied')):
            self.assertFalse(self.script.recover_bluestacks_air_connection())
        self.assertIs(self.script.device, self.device)
        self.script.config.task_call.assert_not_called()

    def test_stop_cancels_recovery_before_launch(self):
        self.script.stop_event = threading.Event()
        self.script.stop_event.set()
        with patch.object(m, '_start_ui') as start:
            with self.assertRaises(SystemExit):
                self.script.recover_bluestacks_air_connection()
        start.assert_not_called()

    def test_same_port_reconnect_also_discards_cached_device(self):
        with patch.object(m, 'current_mumu_serial', return_value='127.0.0.1:16384'), patch.object(m, '_running', return_value=True):
            self.assertTrue(self.script.recover_bluestacks_air_connection())
        self.assertNotIn('device', self.script.__dict__)
        self.device.release_resource.assert_called_once()

    def test_device_initialization_is_retried_after_recovery(self):
        self.script.__dict__.pop('device')
        connected = object()
        with patch('module.device.device.Device', side_effect=[RequestHumanTakeover(), connected]):
            self.assertIs(self.script.device, connected)
        self.assertEqual(self.script.config.Emulator_Serial, '127.0.0.1:16385')
        self.assertFalse(self.script.is_first_task)

    def test_non_mac_never_attempts_recovery(self):
        with patch('alas.IS_MACINTOSH', False), patch.object(m, '_start_ui') as start:
            self.assertFalse(self.script.recover_bluestacks_air_connection())
        start.assert_not_called()

    def test_online_new_port_is_adopted_after_old_port_failed(self):
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'device\n', '')), patch.object(m, '_running', return_value=True):
            self.assertTrue(self.script.recover_bluestacks_air_connection())
        self.assertEqual(self.script.config.Emulator_Serial, '127.0.0.1:16385')
        self.assertNotIn('device', self.script.__dict__)
        self.assertFalse(self.script.is_first_task)

    def test_unknown_page_after_recovery_restarts_game(self):
        # The game can still be on its splash screen when a recovered scheduler starts.
        from module.exception import GamePageUnknownError
        self.device.screenshot.side_effect = GamePageUnknownError()
        self.script.checker = Mock(is_available=Mock(return_value=True))
        with patch.object(self.script, 'save_error_log') as save:
            self.assertFalse(self.script.run('unused'))
        save.assert_called_once()
        self.script.config.task_call.assert_called_once_with('Restart')

    def test_unknown_page_without_error_handling_still_exits(self):
        from module.exception import GamePageUnknownError
        self.script.config.Error_HandleError = False
        self.device.screenshot.side_effect = GamePageUnknownError()
        self.script.checker = Mock(is_available=Mock(return_value=True))
        with patch.object(self.script, 'save_error_log'), patch('alas.handle_notify'):
            with self.assertRaises(SystemExit):
                self.script.run('unused')
        self.script.config.task_call.assert_not_called()

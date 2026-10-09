"""Scheduler lifecycle tests; emulator and filesystem boundaries are simulated."""
from datetime import datetime, timedelta
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, PropertyMock, patch

from alas import AzurLaneAutoScript
from module.config.config import AzurLaneConfig
from module.config.watcher import ConfigWatcher
from module.exception import RequestHumanTakeover


class MemoryConfig(ConfigWatcher):
    get_next_task = AzurLaneConfig.get_next_task
    get_next = AzurLaneConfig.get_next
    hoarding = AzurLaneConfig.hoarding
    SCHEDULER_PRIORITY = 'Restart > Commission'

    def __init__(self, next_run=None, mode='close_emulator'):
        self.mtime = datetime.now()
        self.Optimization_WhenTaskQueueEmpty = mode
        self.Emulator_Serial = '127.0.0.1:5555'
        self.Emulator_PackageName = 'game'
        self.Error_HandleError = False  # Planned startup must not require error recovery.
        self.data = {'Alas': {'Optimization': {'TaskHoardingDuration': 0}}}
        if next_run is not None:
            self.data['Commission'] = {'Scheduler': {
                'Enable': True, 'Command': 'Commission', 'NextRun': next_run}}
        self.pending_task, self.waiting_task = [], []
        self.called_tasks = []

    def get_mtime(self):
        return self.mtime

    def bind(self, task):
        self.task = task

    def task_call(self, name):
        self.called_tasks.append(name)
        self.data[name] = {'Scheduler': {
            'Enable': True, 'Command': name,
            'NextRun': datetime.now() - timedelta(seconds=1)}}


class EmulatorSchedulerTest(unittest.TestCase):
    def setUp(self):
        self.config = MemoryConfig(datetime.now() - timedelta(seconds=10))
        config = patch.object(AzurLaneAutoScript, 'config', new_callable=PropertyMock,
                              side_effect=lambda: self.config)
        config.start()
        self.addCleanup(config.stop)
        self.script = AzurLaneAutoScript()
        self.device = SimpleNamespace(release_resource=Mock(), release_during_wait=Mock(),
                                      app_stop=Mock())
        self.script.device = self.device
        self.mac = self.patch('alas.IS_MACINTOSH', True)
        self.valid_serial = self.patch(
            'module.device.platform.bluestacks_air.is_bluestacks_air_serial',
            return_value=True, create=True)
        self.start_emulator = self.patch(
            'module.device.platform.bluestacks_air.ensure_bluestacks_air_running',
            return_value=(True, False), create=True)
        self.stop_emulator = self.patch(
            'module.device.platform.bluestacks_air.stop_bluestacks_air',
            return_value=True, create=True)
        self.patch('module.device.connection_attr.ConnectionAttr.adb_binary',
                   new_callable=PropertyMock, return_value='/fake/adb')
        self.patch('module.base.resource.release_resources')
        self.script.wait_until = Mock()
        old_hoarding = AzurLaneConfig.is_hoarding_task
        AzurLaneConfig.is_hoarding_task = False
        self.addCleanup(setattr, AzurLaneConfig, 'is_hoarding_task', old_hoarding)

    def patch(self, *args, **kwargs):
        patcher = patch(*args, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def test_due_task_ensures_emulator_ready_without_restarting_running_app(self):
        self.assertEqual(self.script.get_next_task(), 'Commission')
        self.start_emulator.assert_called_once_with('/fake/adb', '127.0.0.1:5555', 'game', stop_event=None)
        self.stop_emulator.assert_not_called()
        self.assertEqual(self.config.called_tasks, [])

    def test_closed_emulator_starts_and_runs_login_before_due_work(self):
        self.start_emulator.side_effect = [(True, True), (True, False)]
        self.assertEqual(self.script.get_next_task(), 'Restart')
        self.assertEqual(self.config.called_tasks, ['Restart'])
        self.assertFalse(self.script.is_first_task)
        self.assertNotIn('device', self.script.__dict__)
        self.device.release_resource.assert_called_once_with()

    def test_failed_start_does_not_run_task(self):
        self.start_emulator.return_value = (False, True)
        with self.assertRaises(RequestHumanTakeover):
            self.script.get_next_task()
        self.assertEqual(self.config.called_tasks, [])

    def test_future_task_quits_without_initializing_device_then_reopens(self):
        self.config = MemoryConfig(datetime.now() + timedelta(hours=1))
        self.script.__dict__.pop('device')

        def finish_wait(_deadline, **_kwargs):
            self.stop_emulator.assert_called_once_with()
            self.start_emulator.assert_not_called()
            self.config.data['Commission']['Scheduler']['NextRun'] = datetime.now() - timedelta(seconds=1)
            return True

        self.script.wait_until.side_effect = finish_wait
        self.start_emulator.side_effect = [(True, True), (True, False)]
        with patch('module.device.device.Device', side_effect=AssertionError('idle must not create Device')):
            self.assertEqual(self.script.get_next_task(), 'Restart')
        self.script.wait_until.assert_called_once()
        self.assertEqual(self.config.called_tasks, ['Restart'])

    def test_idle_releases_cached_device_before_quitting(self):
        self.config = MemoryConfig(datetime.now() + timedelta(hours=1))
        self.script.wait_until.side_effect = InterruptedError('end test at wait')

        def quit_emulator():
            self.assertNotIn('device', self.script.__dict__)
            self.device.release_resource.assert_called_once_with()
            return True

        self.stop_emulator.side_effect = quit_emulator
        with self.assertRaises(InterruptedError):
            self.script.get_next_task()
        self.start_emulator.assert_not_called()

    def test_failed_quit_does_not_wait_as_if_shutdown_succeeded(self):
        self.config = MemoryConfig(datetime.now() + timedelta(hours=1))
        self.stop_emulator.return_value = False
        with self.assertRaises(RequestHumanTakeover):
            self.script.get_next_task()
        self.script.wait_until.assert_not_called()

    def test_all_tasks_disabled_keeps_emulator_off_until_config_changes(self):
        self.config = MemoryConfig()

        def enable_task(_deadline, **_kwargs):
            self.stop_emulator.assert_called_once_with()
            self.start_emulator.assert_not_called()
            self.config = MemoryConfig(datetime.now() - timedelta(seconds=1))
            return False

        self.script.wait_until.side_effect = enable_task
        self.assertEqual(self.script.get_next_task(), 'Restart')
        self.assertEqual(self.config.called_tasks, ['Restart'])
        self.assertFalse(self.script.is_first_task)

    def test_configuration_edit_during_shutdown_is_seen_before_long_wait(self):
        self.config = MemoryConfig(datetime.now() + timedelta(hours=6))
        del self.script.wait_until  # Exercise the real ConfigWatcher and wait loop.

        def quit_emulator():
            self.config.mtime += timedelta(seconds=1)
            self.config.data['Commission']['Scheduler']['NextRun'] = datetime.now() - timedelta(seconds=1)
            return True

        self.stop_emulator.side_effect = quit_emulator
        with patch('alas.time.sleep', side_effect=[None, AssertionError('missed edit during quit')]):
            self.assertEqual(self.script.get_next_task(), 'Restart')

    def test_stop_request_during_boot_prevents_dispatch(self):
        self.script.stop_event = threading.Event()

        def boot(*_args, **_kwargs):
            self.script.stop_event.set()
            return True, False

        self.start_emulator.side_effect = boot
        with self.assertRaises(SystemExit) as stopped:
            self.script.get_next_task()
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(self.config.called_tasks, [])

    def test_stopped_scheduler_does_not_launch_or_quit_emulator(self):
        self.script.stop_event = threading.Event()
        self.script.stop_event.set()
        with self.assertRaises(SystemExit) as stopped:
            self.script.get_next_task()
        self.assertEqual(stopped.exception.code, 0)
        self.start_emulator.assert_not_called()
        self.stop_emulator.assert_not_called()

    def test_config_change_during_idle_rechecks_queue_before_launching(self):
        self.config = MemoryConfig(datetime.now() + timedelta(hours=1))

        self.script.wait_until.side_effect = [False, InterruptedError('still idle')]
        self.config.get_next = Mock(side_effect=[
            SimpleNamespace(command='Commission', next_run=datetime.now()+timedelta(hours=1)), None])
        with self.assertRaises(InterruptedError):
            self.script.get_next_task()
        self.start_emulator.assert_not_called()

    def test_other_idle_modes_keep_existing_behavior(self):
        for mode in ('close_game', 'stay_there', 'goto_main'):
            with self.subTest(mode=mode):
                self.config = MemoryConfig(datetime.now() - timedelta(seconds=10), mode=mode)
                self.assertEqual(self.script.get_next_task(), 'Commission')
        self.start_emulator.assert_not_called()
        self.stop_emulator.assert_not_called()

    def test_unsupported_platform_or_serial_cannot_control_bluestacks(self):
        for mac, valid in ((False, True), (True, False)):
            with self.subTest(mac=mac, valid=valid), patch('alas.IS_MACINTOSH', mac):
                self.valid_serial.return_value = valid
                with self.assertRaises(RequestHumanTakeover):
                    self.script.get_next_task()
        self.start_emulator.assert_not_called()
        self.stop_emulator.assert_not_called()


class EmptyQueueConfigTest(unittest.TestCase):
    def test_explicit_empty_queue_support_returns_none(self):
        config = MemoryConfig()
        self.assertIsNone(config.get_next(allow_empty=True))

    def test_default_empty_queue_behavior_is_unchanged(self):
        with self.assertRaises(RequestHumanTakeover):
            MemoryConfig().get_next()


if __name__ == '__main__':
    unittest.main()

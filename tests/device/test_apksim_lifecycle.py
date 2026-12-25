"""Google apksim lifecycle, 15s auto-minimize, and scheduler integration tests."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from alas import AzurLaneAutoScript
from module.config.config import AzurLaneConfig
from module.config.watcher import ConfigWatcher
from module.device.platform import apksim_lifecycle as a
from module.exception import RequestHumanTakeover


class FakeProc:
    def __init__(self, pid=1234, age=20.0, name='apksim_engine'):
        self.pid = pid
        self._create_time = time.time() - age
        self._name = name

    def create_time(self):
        return self._create_time

    def name(self):
        return self._name


class ApksimLifecycleUnitTest(unittest.TestCase):
    def setUp(self):
        a._minimized_pid = None
        a._last_minimize_error = None

    def test_is_apksim_serial_requires_local_port_and_script(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'launch_azurlane.sh'
            script.write_text('#!/bin/zsh\n')
            self.assertTrue(a.is_apksim_serial('127.0.0.1:5555', str(script)))
            self.assertTrue(a.is_apksim_serial('localhost:5555', str(script)))
            self.assertFalse(a.is_apksim_serial('10.0.0.2:5555', str(script)))
            self.assertFalse(a.is_apksim_serial('127.0.0.1:abc', str(script)))
            self.assertFalse(a.is_apksim_serial('127.0.0.1:5555', str(Path(folder) / 'missing.sh')))

    def test_running_apksim_is_reused_without_spawning(self):
        with patch.object(a, 'apksim_running', return_value=True), \
                patch.object(a, '_ready', return_value=True), \
                patch.object(a, '_spawn_apksim') as spawn:
            self.assertEqual(
                a.ensure_apksim_running('adb', '127.0.0.1:5555', 'com.pkg'),
                (True, False),
            )
            spawn.assert_not_called()

    def test_closed_apksim_spawns_once_and_waits_for_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'launch_azurlane.sh'
            script.write_text('#!/bin/zsh\n')
            fake_popen = Mock()
            fake_popen.poll.return_value = None
            with patch.object(a, 'apksim_running', return_value=False), \
                    patch.object(a, '_find_launch_procs', return_value=[]), \
                    patch.object(a, '_cleanup_orphan_state'), \
                    patch.object(a, '_spawn_apksim', return_value=fake_popen) as spawn, \
                    patch.object(a, '_ready', side_effect=[False, True]), \
                    patch.object(a, '_sleep'):
                self.assertEqual(
                    a.ensure_apksim_running('adb', '127.0.0.1:5555', 'com.pkg', launch_script=str(script)),
                    (True, True),
                )
                spawn.assert_called_once()

    def test_cancelled_start_never_spawns(self):
        event = threading.Event()
        event.set()
        with patch.object(a, '_spawn_apksim') as spawn:
            self.assertEqual(
                a.ensure_apksim_running('adb', '127.0.0.1:5555', 'com.pkg', stop_event=event),
                (False, False),
            )
            spawn.assert_not_called()

    def test_premature_exit_retries_once_and_preserves_crash_log(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'launch_azurlane.sh'
            script.write_text('#!/bin/zsh\n')
            launch_log = Path(folder) / 'apksim_launch.log'
            launch_log.write_text('Fatal signal 13 (SIGPIPE)\n')

            crashed = Mock()
            crashed.poll.return_value = 1
            crashed.returncode = 1
            healthy = Mock()
            healthy.poll.return_value = None

            with patch.object(a, 'apksim_running', return_value=False), \
                    patch.object(a, '_find_launch_procs', return_value=[]), \
                    patch.object(a, '_cleanup_orphan_state') as cleanup, \
                    patch.object(a, '_resolve_launch_log_path', return_value=launch_log), \
                    patch.object(a, '_spawn_apksim', side_effect=[crashed, healthy]) as spawn, \
                    patch.object(a, '_ready', side_effect=[False, True]), \
                    patch.object(a, '_sleep'):
                self.assertEqual(
                    a.ensure_apksim_running('adb', '127.0.0.1:5555', 'com.pkg', launch_script=str(script)),
                    (True, True),
                )
                self.assertEqual(spawn.call_count, 2)
                self.assertGreaterEqual(cleanup.call_count, 2)
                crash_backup = Path(folder) / 'apksim_launch.crash.log'
                self.assertTrue(crash_backup.is_file())
                self.assertIn('SIGPIPE', crash_backup.read_text())

    def test_premature_exit_fails_after_exhausting_retries(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'launch_azurlane.sh'
            script.write_text('#!/bin/zsh\n')
            crashed = Mock()
            crashed.poll.return_value = 1
            crashed.returncode = 1

            with patch.object(a, 'apksim_running', return_value=False), \
                    patch.object(a, '_find_launch_procs', return_value=[]), \
                    patch.object(a, '_cleanup_orphan_state'), \
                    patch.object(a, '_preserve_crashed_launch_log', return_value=None), \
                    patch.object(a, '_spawn_apksim', return_value=crashed) as spawn, \
                    patch.object(a, '_ready', return_value=False), \
                    patch.object(a, '_sleep'):
                self.assertEqual(
                    a.ensure_apksim_running(
                        'adb', '127.0.0.1:5555', 'com.pkg',
                        launch_script=str(script), max_retries=1,
                    ),
                    (False, True),
                )
                self.assertEqual(spawn.call_count, 2)

    def test_stop_already_stopped_is_noop(self):
        with patch.object(a, 'apksim_running', return_value=False), \
                patch.object(a, '_find_bridge_procs', return_value=[]), \
                patch.object(a, '_ramcache_mounted', return_value=False), \
                patch.object(a, '_run') as run:
            self.assertTrue(a.stop_apksim('com.pkg'))
            run.assert_not_called()

    def test_stop_calls_ctl_quit_and_waits_for_clean_exit(self):
        running_seq = [True, True, False, False, False, False]
        with patch.object(a, 'apksim_running', side_effect=running_seq), \
                patch.object(a, '_find_engine_procs_split', return_value=([], [])), \
                patch.object(a, '_find_all_apksim_engine_procs', return_value=[]), \
                patch.object(a, '_find_launch_procs', return_value=[]), \
                patch.object(a, '_find_bridge_procs', return_value=[]), \
                patch.object(a, '_ramcache_mounted', return_value=False), \
                patch.object(a, '_run', return_value='bye') as run:
            self.assertTrue(a.stop_apksim('com.pkg'))
            args = run.call_args.args[0]
            self.assertIn('ctl', args)
            self.assertIn('quit', args)

    def test_stop_cleans_orphan_secondary_child_promptly(self):
        orphan = FakeProc(pid=9999, age=10.0)
        with patch.object(a, 'apksim_running', side_effect=[True, True, False, False]), \
                patch.object(a, '_find_engine_procs_split', return_value=([], [orphan])), \
                patch.object(a, '_find_all_apksim_engine_procs', return_value=[orphan]), \
                patch.object(a, '_terminate_procs') as term, \
                patch.object(a, '_find_launch_procs', return_value=[]), \
                patch.object(a, '_find_bridge_procs', return_value=[]), \
                patch.object(a, '_ramcache_mounted', return_value=False), \
                patch.object(a, '_run', return_value='bye'):
            t0 = time.monotonic()
            self.assertTrue(a.stop_apksim('com.pkg'))
            elapsed = time.monotonic() - t0
            term.assert_called_once()
            self.assertLess(elapsed, 4.0)

    def test_minimize_waits_for_15s_delay_then_minimizes_once_per_pid(self):
        young_proc = FakeProc(pid=4242, age=5.0)
        with patch.object(a, '_find_apksim_engine_proc', return_value=young_proc), \
                patch.object(a, 'send_apksim_cmd') as cmd:
            self.assertEqual(a.minimize_apksim_window('com.pkg', delay=15.0), 0)
            cmd.assert_not_called()

        mature_proc = FakeProc(pid=4242, age=16.0)
        responses = [
            'fps=60 max=60 min=15 idle=0 minimized=0 uframes=100 pframes=100',
            'OK',
            'fps=15 max=60 min=15 idle=0 minimized=1 uframes=110 pframes=110',
        ]
        with patch.object(a, '_find_apksim_engine_proc', return_value=mature_proc), \
                patch.object(a, 'send_apksim_cmd', side_effect=responses) as cmd, \
                patch.object(a, '_is_pid_same_engine', return_value=True):
            self.assertEqual(a.minimize_apksim_window('com.pkg', delay=15.0), 1)
            self.assertEqual(a._minimized_pid, 4242)
            # Second call for same PID must be an O(1) no-op (respects manual user restore)
            self.assertEqual(a.minimize_apksim_window('com.pkg', delay=15.0), 0)
            self.assertEqual(cmd.call_count, 3)

    def test_minimize_falls_back_to_hide_when_miniaturize_does_not_minimize(self):
        proc = FakeProc(pid=5555, age=18.0)
        with patch.object(a, '_find_apksim_engine_proc', return_value=proc), \
                patch.object(a, 'send_apksim_cmd', side_effect=[
                    'fps=60 minimized=0',  # initial STATUS
                    'OK',                  # MINIMIZE
                    'OK',                  # HIDE fallback
                ]) as cmd, \
                patch.object(a, '_wait_minimized_status', side_effect=[False, True]):
            self.assertEqual(a.minimize_apksim_window('com.pkg', delay=15.0), 1)
            self.assertEqual(cmd.call_args_list[1].args[0], 'MINIMIZE')
            self.assertEqual(cmd.call_args_list[2].args[0], 'HIDE')
            self.assertEqual(a._minimized_pid, 5555)

    def test_minimize_skips_while_lifecycle_lock_held(self):
        held, release = threading.Event(), threading.Event()

        def hold():
            with a._lifecycle_lock:
                held.set()
                release.wait(5)

        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        try:
            with patch.object(a, '_find_apksim_engine_proc') as find:
                self.assertEqual(a.minimize_apksim_window('com.pkg', delay=0), 0)
                find.assert_not_called()
        finally:
            release.set()
            t.join()

    def test_keep_apksim_minimized_thread_starts_and_stops_cleanly(self):
        calls = threading.Semaphore(0)
        with patch.object(a, 'minimize_apksim_window', side_effect=lambda **_k: calls.release()):
            with a.keep_apksim_minimized(interval=0.01):
                self.assertTrue(calls.acquire(timeout=2))
                self.assertTrue(calls.acquire(timeout=2))
        self.assertFalse(any(t.name == 'ApksimMinimizer' for t in threading.enumerate()))


class _MemoryConfig(ConfigWatcher):
    get_next_task = AzurLaneConfig.get_next_task
    get_next = AzurLaneConfig.get_next
    hoarding = AzurLaneConfig.hoarding
    SCHEDULER_PRIORITY = 'Restart > Commission'

    def __init__(self, next_run=None, mode='close_emulator'):
        self.mtime = datetime.now()
        self.Optimization_WhenTaskQueueEmpty = mode
        self.Optimization_MinimizeEmulatorWindow = True
        self.EmulatorInfo_Emulator = 'auto'
        self.EmulatorInfo_path = '/fake/launch_azurlane.sh'
        self.Emulator_Serial = '127.0.0.1:5555'
        self.Emulator_PackageName = 'com.tencent.tmgp.bilibili.blhx'
        self.Error_HandleError = True
        self.data = {'Alas': {'Optimization': {'TaskHoardingDuration': 0}}}
        if next_run is not None:
            self.data['Commission'] = {'Scheduler': {
                'Enable': True, 'Command': 'Commission', 'NextRun': next_run}}
        self.pending_task, self.waiting_task = [], []
        self.called_tasks = []
        self.delayed = []

    def get_mtime(self):
        return self.mtime

    def bind(self, task):
        self.task = task

    def task_call(self, name):
        self.called_tasks.append(name)
        self.data[name] = {'Scheduler': {
            'Enable': True, 'Command': name,
            'NextRun': datetime.now() - timedelta(seconds=1)}}

    def task_delay(self, **kwargs):
        self.delayed.append(kwargs)


class ApksimSchedulerIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.config = _MemoryConfig(datetime.now() - timedelta(seconds=10))
        cfg = patch.object(AzurLaneAutoScript, 'config', new_callable=PropertyMock,
                           side_effect=lambda: self.config)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.script = AzurLaneAutoScript()
        self.device = SimpleNamespace(release_resource=Mock(), release_during_wait=Mock())
        self.script.device = self.device
        for target, kwargs in [
            ('alas.IS_MACINTOSH', {'new': True}),
            ('module.device.platform.apksim_lifecycle.is_apksim_serial', {'return_value': True}),
            ('module.device.connection_attr.ConnectionAttr.adb_binary',
             {'new_callable': PropertyMock, 'return_value': '/fake/adb'}),
            ('module.base.resource.release_resources', {}),
        ]:
            p = patch(target, **kwargs)
            p.start()
            self.addCleanup(p.stop)
        self.script.wait_until = Mock()
        old_hoarding = AzurLaneConfig.is_hoarding_task
        AzurLaneConfig.is_hoarding_task = False
        self.addCleanup(setattr, AzurLaneConfig, 'is_hoarding_task', old_hoarding)

    def test_cold_launch_schedules_restart_and_logs_in_without_killing_apksim(self):
        with patch.object(a, 'ensure_apksim_running', side_effect=[(True, True), (True, False)]) as ensure, \
                patch.object(a, 'stop_apksim', return_value=True) as stop, \
                patch('module.handler.login.LoginHandler') as login_cls:
            self.assertEqual(self.script.get_next_task(), 'Restart')
            self.assertTrue(self.script._apksim_just_started)
            self.assertEqual(ensure.call_count, 2)
            # Reattach fake device and run restart()
            self.script.device = self.device
            self.script.restart()
            self.assertFalse(self.script._apksim_just_started)
            stop.assert_not_called()
            login_cls.return_value.handle_app_login.assert_called_once_with()
            self.assertEqual(self.config.delayed, [{'server_update': True}])

    def test_mid_session_restart_stops_and_relaunches_apksim(self):
        self.script._apksim_just_started = False
        new_device = SimpleNamespace(config=None, release_resource=Mock())
        with patch.object(a, 'stop_apksim', return_value=True) as stop, \
                patch.object(a, 'ensure_apksim_running', return_value=(True, True)) as ensure, \
                patch('module.device.device.Device', return_value=new_device), \
                patch('module.handler.login.LoginHandler') as login_cls:
            self.script.restart()
            stop.assert_called_once()
            ensure.assert_called_once()
            login_cls.return_value.handle_app_login.assert_called_once_with()
            self.assertEqual(self.config.delayed, [{'server_update': True}])

    def test_idle_quits_apksim_then_relaunches_when_task_becomes_due(self):
        self.config = _MemoryConfig(datetime.now() + timedelta(hours=1))
        self.script.__dict__.pop('device')

        with patch.object(a, 'stop_apksim', return_value=True) as stop, \
                patch.object(a, 'ensure_apksim_running', side_effect=[(True, True), (True, False)]) as ensure:
            def finish_wait(_deadline, **_kwargs):
                stop.assert_called_once()
                ensure.assert_not_called()
                self.config.data['Commission']['Scheduler']['NextRun'] = datetime.now() - timedelta(seconds=1)
                return True

            self.script.wait_until.side_effect = finish_wait
            with patch('module.device.device.Device', side_effect=AssertionError('idle must not init Device')):
                self.assertEqual(self.script.get_next_task(), 'Restart')
            self.assertTrue(self.script._apksim_just_started)

    def test_loop_enters_keep_apksim_minimized(self):
        entered = []

        @contextmanager
        def guard(name):
            entered.append(name)
            yield

        with patch('module.device.platform.mac_awake.keep_awake', lambda: guard('awake')), \
                patch.object(a, 'keep_apksim_minimized', lambda **_k: guard('apksim_minimize')), \
                patch.object(AzurLaneAutoScript, '_scheduler_loop', return_value='done'):
            self.assertEqual(self.script.loop(), 'done')
        self.assertEqual(entered, ['awake', 'apksim_minimize'])

    def test_auto_with_launch_script_detects_apksim_without_schema_change(self):
        from module.device.platform import mac_scheduler as ms
        self.assertTrue(ms.uses_apksim_lifecycle(SimpleNamespace(
            EmulatorInfo_Emulator='auto', EmulatorInfo_path='/Volumes/untitled/APK_sim/launch_azurlane.sh',
        ), is_mac=True))
        self.assertFalse(ms.uses_apksim_lifecycle(SimpleNamespace(
            EmulatorInfo_Emulator='auto', EmulatorInfo_path=None,
        ), is_mac=True))
        self.assertFalse(ms.uses_apksim_lifecycle(SimpleNamespace(
            EmulatorInfo_Emulator='MuMuPlayer', EmulatorInfo_path='/Volumes/untitled/APK_sim/launch_azurlane.sh',
        ), is_mac=True))

    def test_short_idle_keeps_apksim_warm_without_quitting(self):
        self.config = _MemoryConfig(datetime.now() + timedelta(seconds=120))
        with patch.dict('os.environ', {'APKSIM_MIN_QUIT_IDLE_SECONDS': '360'}), \
                patch.object(a, 'apksim_running', return_value=True), \
                patch.object(a, 'stop_apksim', return_value=True) as stop, \
                patch.object(a, 'ensure_apksim_running', return_value=(True, False)) as ensure:
            def finish_wait(_deadline, **kwargs):
                stop.assert_not_called()
                self.assertFalse(kwargs.get('idle_restart'))
                self.config.data['Commission']['Scheduler']['NextRun'] = datetime.now() - timedelta(seconds=1)
                return True

            self.script.wait_until.side_effect = finish_wait
            self.assertEqual(self.script.get_next_task(), 'Commission')
            stop.assert_not_called()
            ensure.assert_called_once()
            self.assertEqual(self.config.called_tasks, [])

    def test_kqueue_wait_wakes_immediately_on_config_file_change(self):
        from module.device.platform import mac_scheduler as ms
        with tempfile.TemporaryDirectory() as folder:
            cfg_file = Path(folder) / 'alas.json'
            cfg_file.write_text('{"v": 1}')

            def touch_later():
                time.sleep(0.12)
                cfg_file.write_text('{"v": 2}')

            t = threading.Thread(target=touch_later)
            t.start()
            t0 = time.monotonic()
            with patch.object(ms, '_resolve_config_filepath', return_value=str(cfg_file)):
                changed = ms.wait_idle_slice(
                    self.config, datetime.now() + timedelta(seconds=10), max_slice=10.0)
            elapsed = time.monotonic() - t0
            t.join()
            self.assertTrue(changed)
            self.assertLess(elapsed, 2.0)


if __name__ == '__main__':
    unittest.main()

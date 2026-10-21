"""Daily worker recycling and the Manager-free log queue; worker processes are simulated."""
import os
import queue
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from alas import AzurLaneAutoScript
from module.base.worker_restart import RESTART_EXIT_CODE, WorkerRestart, should_restart_worker
import sys

# process_manager installs a fake PIL for the web process, other tests need the real one
_pil_modules = {name: sys.modules[name] for name in ('PIL', 'PIL.Image') if name in sys.modules}
from module.webui import process_manager
from module.webui.process_manager import ProcessManager, RunningInstances
from module.webui.fake_pil_module import remove_fake_pil_module

remove_fake_pil_module()
sys.modules.update(_pil_modules)


class ShouldRestartTest(unittest.TestCase):
    def test_restart_once_a_day_after_0430(self):
        day = datetime(2026, 10, 21)
        started = day.replace(hour=1)
        self.assertFalse(should_restart_worker(started, day.replace(hour=4, minute=29)))
        self.assertTrue(should_restart_worker(started, day.replace(hour=4, minute=30)))
        self.assertTrue(should_restart_worker(started, day.replace(hour=23)))
        # A worker started after today's restart point waits until tomorrow
        fresh = day.replace(hour=4, minute=31)
        self.assertFalse(should_restart_worker(fresh, day.replace(hour=23)))
        self.assertTrue(should_restart_worker(fresh, day + timedelta(days=1, hours=5)))

    def test_long_idle_worker_restarts(self):
        started = datetime(2026, 10, 18, 12)
        self.assertTrue(should_restart_worker(started, datetime(2026, 10, 21, 2)))


class WaitUntilRestartTest(unittest.TestCase):
    def setUp(self):
        self.script = AzurLaneAutoScript.__new__(AzurLaneAutoScript)
        self.script.config_name = 'alas'
        self.script.stop_event = None
        config = Mock()
        config.should_reload.return_value = False
        self.script.__dict__['config'] = config
        patcher = patch('alas.time.sleep')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_idle_wait_raises_restart(self):
        self.script.worker_started = datetime.now() - timedelta(days=2)
        with self.assertRaises(WorkerRestart) as context:
            self.script.wait_until(datetime.now() + timedelta(hours=1), watch_started=True, idle_restart=True)
        self.assertEqual(context.exception.code, RESTART_EXIT_CODE)

    def test_wait_without_idle_restart_is_unchanged(self):
        self.script.worker_started = datetime.now() - timedelta(days=2)
        self.assertTrue(self.script.wait_until(datetime.now() - timedelta(seconds=5), watch_started=True))

    def test_fresh_worker_keeps_waiting(self):
        self.script.worker_started = datetime.now()
        self.assertTrue(self.script.wait_until(
            datetime.now() - timedelta(seconds=5), watch_started=True, idle_restart=True))


class FakeProcess:
    exit_codes = []
    instances = []

    def __init__(self, target=None, args=()):
        self.args = args
        self.exitcode = None
        self._alive = False
        FakeProcess.instances.append(self)

    def start(self):
        self._alive = True
        q = self.args[2]
        q.put(f'start {len(FakeProcess.instances)}')
        code = FakeProcess.exit_codes.pop(0)

        def finish():
            time.sleep(0.2)
            self.exitcode = code
            self._alive = False

        threading.Thread(target=finish, daemon=True).start()

    def is_alive(self):
        return self._alive

    def kill(self):
        self.exitcode = -9
        self._alive = False


class ProcessManagerRestartTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p1 = patch.object(process_manager, 'Process', FakeProcess)
        p2 = patch.object(RunningInstances, 'file', os.path.join(folder.name, 'runningalas'))
        for p in (p1, p2):
            p.start()
            self.addCleanup(p.stop)
        FakeProcess.instances = []

    def wait_handler(self, pm):
        pm.thd_log_queue_handler.join(timeout=10)
        self.assertFalse(pm.thd_log_queue_handler.is_alive())

    def test_restart_exit_code_starts_fresh_worker(self):
        FakeProcess.exit_codes = [RESTART_EXIT_CODE, 0]
        pm = ProcessManager('restart_test')
        pm.start('alas')
        self.assertEqual(RunningInstances.read(), ['restart_test'])
        self.wait_handler(pm)
        self.assertEqual(len(FakeProcess.instances), 2)
        # Each worker gets its own queue, no SyncManager proxy
        self.assertIsNot(FakeProcess.instances[0].args[2], FakeProcess.instances[1].args[2])
        self.assertEqual(pm.renderables, ['start 1', 'start 2'])
        # Normal exit clears the running marker
        self.assertEqual(RunningInstances.read(), [])

    def test_crash_does_not_restart(self):
        FakeProcess.exit_codes = [1]
        pm = ProcessManager('crash_test')
        pm.start('alas')
        self.wait_handler(pm)
        self.assertEqual(len(FakeProcess.instances), 1)
        self.assertEqual(RunningInstances.read(), [])

    def test_manual_stop_clears_marker(self):
        FakeProcess.exit_codes = [0]
        pm = ProcessManager('stop_test')
        pm.start('alas')
        pm.stop()
        self.assertEqual(RunningInstances.read(), [])


if __name__ == '__main__':
    unittest.main()

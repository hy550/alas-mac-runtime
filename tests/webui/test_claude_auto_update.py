import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from module.webui import claude_auto_update as cau

NOW = datetime(2026, 12, 6, 20, 0, 0)
IDLE = timedelta(minutes=45)


class SchedulerIdleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.running = os.path.join(self.dir, "runningalas")

    def tearDown(self):
        self.tmp.cleanup()

    def write_log(self, lines, date="2026-12-06", name="alas"):
        with open(os.path.join(self.dir, f"{date}_{name}.txt"), "w") as f:
            f.write("\n".join(lines) + "\n")

    def set_running(self, *names):
        with open(self.running, "w") as f:
            f.write("".join(n + "\n" for n in names))

    def idle(self):
        return cau.scheduler_idle(NOW, IDLE, running_file=self.running, log_dir=self.dir)

    def test_stopped(self):
        self.assertEqual(self.idle(), (True, "scheduler stopped"))

    def test_waiting_long(self):
        self.set_running("alas")
        self.write_log([
            "2026-12-06 18:20:00.000 | INFO | Scheduler: Start task `Commission`",
            "2026-12-06 18:22:20.289 | INFO | Wait until 2026-12-06 21:24:47 for task `Commission`",
            "2026-12-06 18:22:20.291 | INFO | Quit emulator during wait",
        ])
        idle, reason = self.idle()
        self.assertTrue(idle, reason)
        self.assertIn("21:24:47", reason)

    def test_waiting_with_microseconds(self):
        self.set_running("alas")
        self.write_log(["2026-12-06 18:22:20.289 | INFO | Wait until 2026-12-06 21:24:47.123456 for task `X`"])
        self.assertTrue(self.idle()[0])

    def test_next_task_soon(self):
        self.set_running("alas")
        self.write_log(["2026-12-06 19:50:00.000 | INFO | Wait until 2026-12-06 20:30:00 for task `Commission`"])
        self.assertFalse(self.idle()[0])

    def test_task_running(self):
        self.set_running("alas")
        self.write_log([
            "2026-12-06 18:22:20.289 | INFO | Wait until 2026-12-06 19:24:47 for task `Commission`",
            "2026-12-06 19:24:50.000 | INFO | Scheduler: Start task `Commission`",
        ])
        self.assertEqual(self.idle(), (False, "alas: task running"))

    def test_opsi_wait_inside_task_is_not_idle(self):
        self.set_running("alas")
        self.write_log([
            "2026-12-06 19:24:50.000 | INFO | Scheduler: Start task `OpsiCrossMonth`",
            "2026-12-06 19:25:00.000 | INFO | Wait until 2026-12-07 00:00:00",
        ])
        self.assertFalse(self.idle()[0])

    def test_falls_back_to_previous_day_log(self):
        self.set_running("alas")
        self.write_log(["2026-12-05 23:50:00.000 | INFO | Wait until 2026-12-06 23:00:00 for task `X`"],
                       date="2026-12-05")
        self.write_log(["2026-12-06 00:00:01.000 | INFO | MuMu Pro Android instance closed"])
        self.assertTrue(self.idle()[0])

    def test_unknown_state(self):
        self.set_running("alas")
        self.assertFalse(self.idle()[0])

    def test_any_busy_instance_blocks(self):
        self.set_running("alas", "alt")
        self.write_log(["2026-12-06 18:00:00.000 | INFO | Wait until 2026-12-06 23:00:00 for task `X`"])
        self.write_log(["2026-12-06 19:00:00.000 | INFO | Scheduler: Start task `Y`"], name="alt")
        self.assertEqual(self.idle(), (False, "alt: task running"))


class ShouldTriggerTest(unittest.TestCase):
    def test_new_upstream(self):
        self.assertTrue(cau.should_trigger({}, "a" * 40, time.time(), 12)[0])

    def test_same_upstream_recent(self):
        state = {"upstream": "a" * 40, "triggered": time.time() - 3600}
        self.assertFalse(cau.should_trigger(state, "a" * 40, time.time(), 12)[0])

    def test_same_upstream_after_retry_window(self):
        state = {"upstream": "a" * 40, "triggered": time.time() - 13 * 3600}
        self.assertTrue(cau.should_trigger(state, "a" * 40, time.time(), 12)[0])

    def test_newer_upstream(self):
        state = {"upstream": "a" * 40, "triggered": time.time()}
        self.assertTrue(cau.should_trigger(state, "b" * 40, time.time(), 12)[0])

    def test_previous_run_alive(self):
        with mock.patch.object(cau, "run_alive", return_value=True):
            self.assertFalse(cau.should_trigger({"pid": 1}, "b" * 40, time.time(), 12)[0])


class LaunchTest(unittest.TestCase):
    def test_detached_from_caller(self):
        import psutil
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "claude")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "args: $*"\nsleep 2\n')
            os.chmod(fake, 0o755)
            conf = dict(cau.DEFAULTS, claude=fake, log_dir=os.path.join(d, "logs"))
            pid, log = cau.launch("hello prompt", conf)
            self.assertEqual(os.path.dirname(log), os.path.join(d, "logs"))
            p = psutil.Process(pid)
            self.assertNotEqual(p.ppid(), os.getpid())
            self.assertNotIn(pid, [c.pid for c in psutil.Process().children(recursive=True)])
            p.wait(10)
            with open(log) as f:
                out = f.read()
            self.assertIn("-p hello prompt --permission-mode auto", out)


class LogDirTest(unittest.TestCase):
    def test_default_is_external_volume(self):
        self.assertEqual(cau.DEFAULTS["log_dir"], "/Volumes/untitled/Claude_auto_update_log")

    def test_unmounted_volume_falls_back(self):
        conf = dict(cau.DEFAULTS, log_dir="/Volumes/no-such-disk-xyz/logs")
        self.assertEqual(cau.log_dir(conf), cau.STATE_DIR)

    def test_mounted_volume_used(self):
        with mock.patch.object(cau.os.path, "ismount", return_value=True):
            self.assertEqual(cau.log_dir(cau.DEFAULTS), "/Volumes/untitled/Claude_auto_update_log")

    def test_plain_folder(self):
        conf = dict(cau.DEFAULTS, log_dir="/tmp/x")
        self.assertEqual(cau.log_dir(conf), "/tmp/x")


if __name__ == "__main__":
    unittest.main()

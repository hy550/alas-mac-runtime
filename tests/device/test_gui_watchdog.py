import os
import signal
import tempfile
import unittest
from unittest.mock import patch

import gui


class FakeEvent:
    def __init__(self, script):
        self.script = script

    def wait(self, timeout):
        action = self.script.pop(0) if self.script else None
        if callable(action):
            return action()
        return bool(action)


class Harness:
    """
    Fake Process/Event/time/signal for gui.run_with_reload().
    lifetimes[i] is how many is_alive() checks process i survives (None = forever).
    """

    def __init__(self, lifetimes, wait_script=None):
        self.lifetimes = list(lifetimes)
        self.wait_script = wait_script or []
        self.processes = []
        self.now = [1000.0]
        self.sleeps = []
        self.handler = None
        harness = self

        class FakeProcess:
            def __init__(self, target=None, args=()):
                self.life = harness.lifetimes.pop(0) if harness.lifetimes else None
                self.started = False
                self.terminated = False
                self.killed = False
                self.exitcode = None
                self.pid = 4242
                harness.processes.append(self)

            def start(self):
                self.started = True

            def is_alive(self):
                if self.terminated or self.killed:
                    return False
                if self.life is None:
                    return True
                if self.life <= 0:
                    self.exitcode = 1
                    return False
                self.life -= 1
                return True

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.killed = True

            def join(self, timeout=None):
                pass

        self.FakeProcess = FakeProcess

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now[0] += seconds

    def signal(self, signum, handler):
        if signum == signal.SIGTERM:
            self.handler = handler

    def sigterm(self):
        self.handler(signal.SIGTERM, None)
        return False

    def run(self):
        with patch.object(gui, 'Process', self.FakeProcess), \
                patch.object(gui, 'Event', lambda: FakeEvent(self.wait_script)), \
                patch.object(gui, 'get_descendants', return_value=[]), \
                patch('time.sleep', side_effect=self.sleep), \
                patch('time.time', side_effect=lambda: self.now[0]), \
                patch('signal.signal', side_effect=self.signal):
            gui.run_with_reload()
        return self.processes


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        os.mkdir('config')

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def test_unexpected_exit_restarts_after_backoff(self):
        h = Harness([0, None])
        # First process dies; second runs until SIGTERM arrives
        h.wait_script = [False, False, h.sigterm]
        processes = h.run()
        self.assertEqual(len(processes), 2)
        self.assertTrue(all(p.started for p in processes))
        self.assertAlmostEqual(sum(h.sleeps), gui.RESTART_BACKOFF[0])
        self.assertTrue(processes[1].terminated)

    def test_rate_limit_gives_up(self):
        h = Harness([0] * 20)
        processes = h.run()
        self.assertEqual(len(processes), gui.RESTART_LIMIT + 1)
        self.assertAlmostEqual(sum(h.sleeps), sum(gui.RESTART_BACKOFF[:gui.RESTART_LIMIT]))

    def test_sigterm_stops_without_restart(self):
        h = Harness([None])
        h.wait_script = [False, h.sigterm]
        processes = h.run()
        self.assertEqual(len(processes), 1)
        self.assertTrue(processes[0].terminated)
        self.assertEqual(h.sleeps, [])

    def test_keyboard_interrupt_stops_without_restart(self):
        h = Harness([None])

        def interrupt():
            raise KeyboardInterrupt

        h.wait_script = [interrupt]
        processes = h.run()
        self.assertEqual(len(processes), 1)
        self.assertTrue(processes[0].terminated)

    def test_sigterm_during_backoff_does_not_restart(self):
        h = Harness([0, None])
        sleep = h.sleep

        def sleep_then_sigterm(seconds):
            sleep(seconds)
            h.handler(signal.SIGTERM, None)

        h.sleep = sleep_then_sigterm
        processes = h.run()
        self.assertEqual(len(processes), 1)

    def test_update_event_restarts_without_backoff(self):
        h = Harness([None, None])
        h.wait_script = [True, False, h.sigterm]
        processes = h.run()
        self.assertEqual(len(processes), 2)
        self.assertTrue(processes[0].killed)
        self.assertEqual(h.sleeps, [])

    def test_running_alas_copied_to_reload_alas(self):
        with open('./config/runningalas', 'w') as f:
            f.write('stale\n')
        with open('./config/reloadalas', 'w') as f:
            f.write('existing\n')
        h = Harness([0, None])

        def first_server_writes_running():
            # Written by ProcessManager of the first web server, after fresh-launch cleanup
            with open('./config/runningalas', 'w') as f:
                f.write('alas\n\nalas2\n')
            return False

        h.wait_script = [first_server_writes_running, False, h.sigterm]
        h.run()
        with open('./config/reloadalas') as f:
            self.assertEqual(f.read().split(), ['existing', 'alas', 'alas2'])

    def test_fresh_launch_clears_stale_running_alas(self):
        with open('./config/runningalas', 'w') as f:
            f.write('stale\n')
        h = Harness([None])
        h.wait_script = [h.sigterm]
        h.run()
        self.assertFalse(os.path.exists('./config/runningalas'))
        self.assertFalse(os.path.exists('./config/reloadalas'))

    def test_no_running_alas_writes_nothing(self):
        h = Harness([0, None])
        h.wait_script = [False, False, h.sigterm]
        h.run()
        self.assertFalse(os.path.exists('./config/reloadalas'))
        with open('./config/runningalas', 'w') as f:
            f.write('\n')
        self.assertEqual(gui.resume_running_alas(), [])
        self.assertFalse(os.path.exists('./config/reloadalas'))

    def test_orphans_killed_before_resume(self):
        h = Harness([0, None])
        h.wait_script = [False, False, h.sigterm]
        with patch.object(gui, 'kill_orphans') as kill:
            h.run()
        kill.assert_called_once_with([])


if __name__ == '__main__':
    unittest.main()

"""Exercise the scheduler without importing the WebUI or starting a device.

The WebUI module imports the application's file logger and GUI dependencies at
module scope. Compile its unchanged scheduler definitions in isolation so these
tests need only the standard library and do not create application logs.
"""
import ast
import logging
import operator
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Callable, Generator, List
import unittest


def load_scheduler():
    source = Path(__file__).resolve().parents[2] / 'module/webui/utils.py'
    tree = ast.parse(source.read_text(encoding='utf-8'), filename=str(source))
    tree.body = [node for node in tree.body
                 if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                 and node.name in ('Task', 'TaskHandler', 'get_generator')]
    namespace = dict(Callable=Callable, Generator=Generator, List=List,
                     operator=operator, threading=threading, time=time,
                     logger=logging.getLogger('scheduler-test'))
    exec(compile(tree, str(source), 'exec'), namespace)
    return SimpleNamespace(**namespace)


class ObservedTasks(list):
    def __init__(self):
        super().__init__()
        self.sort_count = 0
        self.sorted = threading.Event()

    def sort(self, *args, **kwargs):
        super().sort(*args, **kwargs)
        self.sort_count += 1
        self.sorted.set()


class TaskHandlerTest(unittest.TestCase):
    def setUp(self):
        self.scheduler = load_scheduler()
        self.handler = self.scheduler.TaskHandler()
        self.handler.tasks = ObservedTasks()
        self.addCleanup(self.stop_handler)

    def stop_handler(self):
        if self.handler._thread is not None and self.handler._thread.is_alive():
            self.handler.stop()

    def future_task(self):
        task = self.scheduler.Task(self.scheduler.get_generator(lambda: None),
                                   delay=60, next_run=time.time() + 60)
        self.handler.add_task(task)
        return task

    def start_waiting(self):
        self.future_task()
        self.handler.start()
        self.assertTrue(self.handler.tasks.sorted.wait(1))

    def test_future_work_does_not_poll_twenty_times_per_second(self):
        self.start_waiting()
        threading.Event().wait(0.22)
        self.handler.stop()
        self.assertLessEqual(self.handler.tasks.sort_count, 2)

    def test_earlier_added_work_wakes_the_scheduler(self):
        self.start_waiting()
        ran = threading.Event()

        def callback():
            self.handler.remove_current_task()
            ran.set()

        self.handler.add(callback, delay=60)
        self.assertTrue(ran.wait(0.3), 'new work waited for the old deadline')

    def test_stop_wakes_a_waiting_scheduler(self):
        self.start_waiting()
        started = time.monotonic()
        self.handler.stop()
        self.assertFalse(self.handler._thread.is_alive())
        self.assertLess(time.monotonic() - started, 0.3)

    def test_short_delay_runs_again_before_the_clock_recheck_cap(self):
        calls = []
        complete = threading.Event()

        def callback():
            calls.append(time.monotonic())
            if len(calls) == 2:
                self.handler.remove_current_task()
                complete.set()

        self.handler.add(callback, delay=0.04)
        self.handler.start()
        self.assertTrue(complete.wait(0.3), 'short deadline was overslept')
        self.handler.stop()
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(calls[1] - calls[0], 0.035)

    def test_empty_scheduler_wakes_when_work_arrives(self):
        entered_wait = threading.Event()

        class ObservedEvent(threading.Event):
            def wait(self, timeout=None):
                entered_wait.set()
                return super().wait(timeout)

        self.handler._wake_event = ObservedEvent()
        self.handler.start()
        self.assertTrue(entered_wait.wait(1))
        ran = threading.Event()
        self.handler.add(ran.set, delay=60)
        self.assertTrue(ran.wait(0.3), 'empty scheduler ignored new work')

    def test_removing_earliest_work_rechecks_the_deadline(self):
        waits = []
        first_wait = threading.Event()
        second_wait = threading.Event()

        class ObservedEvent(threading.Event):
            def wait(self, timeout=None):
                waits.append(timeout)
                (first_wait if len(waits) == 1 else second_wait).set()
                return super().wait(timeout)

        self.handler._wake_event = ObservedEvent()
        task = self.future_task()
        self.handler.start()
        self.assertTrue(first_wait.wait(1))
        self.handler.remove_task(task, nowait=True)
        self.assertTrue(second_wait.wait(0.3), 'removed deadline was still awaited')
        self.assertEqual(self.handler.tasks, [])

    def test_add_between_deadline_selection_and_wait_is_not_lost(self):
        entered_wait = threading.Event()
        continue_wait = threading.Event()

        class PausedEvent(threading.Event):
            def wait(self, timeout=None):
                entered_wait.set()
                continue_wait.wait(1)
                return super().wait(timeout)

        self.handler._wake_event = PausedEvent()
        self.addCleanup(continue_wait.set)
        self.start_waiting()
        self.assertTrue(entered_wait.wait(1))
        ran = threading.Event()
        self.handler.add(ran.set, delay=60)
        continue_wait.set()
        self.assertTrue(ran.wait(0.3), 'notification was cleared before waiting')

    def test_callback_can_remove_itself_and_other_work_still_runs(self):
        calls = []
        complete = threading.Event()

        def first():
            calls.append('first')
            self.handler.remove_current_task()

        def second():
            calls.append('second')
            self.handler.remove_current_task()
            complete.set()

        self.handler.add(first, delay=60)
        self.handler.add(second, delay=60)
        self.handler.start()
        self.assertTrue(complete.wait(0.3), 'callback removal deadlocked')
        self.handler.stop()
        self.assertEqual(calls, ['first', 'second'])
        self.assertEqual(self.handler.tasks, [])

    def test_execution_time_and_task_delay_keep_existing_rescheduling(self):
        now = [100.0]
        waits = []

        def wait(timeout):
            waits.append(timeout)
            self.handler._alive = False

        clock = SimpleNamespace(time=lambda: now[0], sleep=wait)
        self.scheduler.TaskHandler.loop.__globals__['time'] = clock
        self.handler._wake_event = SimpleNamespace(
            clear=lambda: None, set=lambda: None, wait=wait)

        def callback():
            now[0] += 2

        task = self.scheduler.Task(self.scheduler.get_generator(callback),
                                   delay=5, next_run=99)
        other = self.scheduler.Task(self.scheduler.get_generator(lambda: None),
                                    delay=60, next_run=150)
        self.handler.add_task(task)
        self.handler.add_task(other)
        self.handler.loop()
        self.assertEqual(task.next_run, 106)
        self.assertEqual(other.next_run, 152)
        self.assertTrue(waits)
        self.assertGreater(waits[0], 0)
        self.assertLessEqual(waits[0], 1)


if __name__ == '__main__':
    unittest.main()

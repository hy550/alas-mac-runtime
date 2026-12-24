"""Exercise overview rendering with a real PyWebIO callback registry.

Load the method without app.py's startup imports, so no application logger,
config files, background scheduler, or emulator is started by these tests.
"""
import ast
import gc
from functools import partial
from pathlib import Path
import threading
from types import SimpleNamespace
from typing import Any
import unittest
import weakref

from pywebio.output import clear, put_button, put_column, put_text, use_scope
import pywebio.session as session_api
from pywebio.session import register_session_implement
from pywebio.session.threadbased import ThreadBasedSession


SOURCE = Path(__file__).resolve().parents[2] / 'module/webui/app.py'
BASE_SOURCE = SOURCE.with_name('base.py')


def load_scope_cache(source=BASE_SOURCE):
    """The redraw guard (scope_* methods) of module/webui/base.py, on its own."""
    tree = ast.parse(source.read_text(encoding='utf-8'))
    base = next(node for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == 'Base')
    base.body = [node for node in base.body
                 if isinstance(node, ast.FunctionDef) and node.name.startswith('scope_')]
    namespace = dict(Any=Any)
    exec(compile(ast.Module(body=[base], type_ignores=[]), str(source), 'exec'), namespace)
    return namespace['Base']


def load_overview(source=SOURCE):
    tree = ast.parse(Path(source).read_text(encoding='utf-8'))
    gui = next(node for node in tree.body
               if isinstance(node, ast.ClassDef) and node.name == 'AlasGUI')
    method = next(node for node in gui.body
                  if isinstance(node, ast.FunctionDef)
                  and node.name == 'alas_update_overview_task')
    namespace = dict(Function=SimpleNamespace, clear=clear, put_button=put_button,
                     put_column=put_column, put_text=put_text, use_scope=use_scope,
                     partial=partial, t=lambda text: text)
    module = ast.Module(body=[method], type_ignores=[])
    exec(compile(module, str(source), 'exec'), namespace)
    return namespace


class OverviewSession:
    def __init__(self, source=SOURCE):
        self.commands = []
        self.previous_implementations = list(session_api._active_session_cls)
        register_session_implement(ThreadBasedSession)
        self.session = ThreadBasedSession(None, {}, on_task_command=self.receive)
        self.session.register_thread(threading.current_thread())
        self.namespace = load_overview(source)
        self.config = SimpleNamespace(load=lambda: None, get_next_task=lambda: None,
                                      pending_task=[], waiting_task=[])
        self.selections = []
        self.gui = load_scope_cache()()
        self.gui.scope_clear()
        self.gui.visible = True
        self.gui.alas_config = self.config
        self.gui.alas = SimpleNamespace(alive=False)
        self.gui.alas_name = 'alas'
        self.gui._overview_task_buttons = {}
        self.gui.alas_set_group = lambda command: self.selections.append(
            (self.gui.alas_name, command))

    def receive(self, session):
        self.commands.extend(session.get_task_commands())

    def render(self):
        self.commands.clear()
        self.namespace['alas_update_overview_task'](self.gui)

    def buttons(self):
        return [message['spec'] for message in self.commands
                if message.get('command') == 'output'
                and message['spec'].get('type') == 'buttons']

    def click(self, button):
        callback, _ = self.session.callbacks[button['callback_id']]
        callback(0)

    def close(self):
        if self.session.closed():
            return
        self.session.close(nonblock=True)
        if self.session.callback_thread is not None:
            self.session.callback_thread.join(timeout=1)
        session_api._active_session_cls[:] = self.previous_implementations


class TaskFixture:
    def __init__(self, command, next_run='2026-10-05 00:00:00'):
        self.command = command
        self.next_run = next_run


class OverviewMemoryTest(unittest.TestCase):
    def setUp(self):
        self.view = OverviewSession()
        self.addCleanup(self.view.close)

    def test_refreshes_do_not_register_more_callbacks_for_existing_tasks(self):
        view = self.view
        for _ in range(30):
            view.config.waiting_task = [TaskFixture('Commission'), TaskFixture('Research')]
            view.render()
        self.assertEqual(len(view.session.callbacks), 2)
        self.assertEqual(len(view.buttons()), 2)

    def test_unchanged_tasks_are_redrawn_only_after_a_page_change(self):
        view = self.view
        view.config.waiting_task = [TaskFixture('Commission')]
        view.render()
        view.render()
        self.assertEqual(view.buttons(), [])
        view.gui.scope_clear()  # init_menu and init_aside do this
        view.render()
        self.assertEqual(len(view.buttons()), 1)
        view.click(view.buttons()[0])
        self.assertEqual(view.selections, [('alas', 'Commission')])
        self.assertEqual(len(view.session.callbacks), 1)

    def test_callbacks_do_not_retain_old_task_snapshots(self):
        view = self.view
        task = TaskFixture('Commission')
        old_task = weakref.ref(task)
        view.config.waiting_task = [task]
        view.render()
        del task
        view.config.waiting_task = [TaskFixture('Commission', '2026-10-06 00:00:00')]
        view.render()
        gc.collect()
        self.assertIsNone(old_task())
        self.assertIn('2026-10-06 00:00:00', str(view.commands))

    def test_task_movement_and_profile_switch_keep_the_correct_click_target(self):
        view = self.view
        view.config.waiting_task = [TaskFixture('Commission'), TaskFixture('Research')]
        view.render()
        original_ids = {button['scope']: button['callback_id'] for button in view.buttons()}
        view.gui.alas_name = 'alas2'
        view.gui.alas.alive = True
        view.config.waiting_task = []
        view.config.pending_task = [TaskFixture('Research'), TaskFixture('Commission')]
        view.render()
        self.assertEqual([button['scope'] for button in view.buttons()],
                         ['#pywebio-scope-overview-task_Research',
                          '#pywebio-scope-overview-task_Commission'])
        for button in view.buttons():
            self.assertEqual(button['callback_id'], original_ids[button['scope']])
            view.click(button)
        self.assertEqual(view.selections, [('alas2', 'Research'), ('alas2', 'Commission')])

    def test_language_change_updates_label_without_per_refresh_callbacks(self):
        view = self.view
        view.config.waiting_task = [TaskFixture('Commission')]
        for label in ('Settings', 'Settings', '设置', '设置', 'Settings'):
            view.namespace['t'] = lambda text, label=label: label if text == 'Gui.Button.Setting' else text
            view.gui.scope_clear()  # changing language reloads the page
            view.render()
            self.assertEqual(view.buttons()[0]['buttons'][0]['label'], label)
            view.click(view.buttons()[0])
        self.assertEqual(len(view.session.callbacks), 2)
        self.assertEqual(view.selections, [('alas', 'Commission')] * 5)

    def test_sessions_have_separate_buttons_and_click_targets(self):
        view = self.view
        view.config.waiting_task = [TaskFixture('Commission')]
        view.render()
        first_id = view.buttons()[0]['callback_id']
        view.close()
        second = OverviewSession()
        self.addCleanup(second.close)
        second.gui.alas_name = 'another-session'
        second.config.waiting_task = [TaskFixture('Commission')]
        second.render()
        self.assertNotEqual(second.buttons()[0]['callback_id'], first_id)
        second.click(second.buttons()[0])
        self.assertEqual(second.selections, [('another-session', 'Commission')])
        self.assertEqual(view.selections, [])


if __name__ == '__main__':
    unittest.main()

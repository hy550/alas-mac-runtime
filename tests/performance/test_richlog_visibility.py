"""RichLog.put_log pauses while the browser tab is hidden.

module/webui/widgets.py imports the application's file logger and PyWebIO GUI
code at module scope, so compile only the unchanged definitions under test
(RichLog.put_log and log_tab_hidden) against stubs, like test_task_handler.py.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest


class FakeSessionException(Exception):
    pass


class FakeLocal:
    """Stand-in for pywebio.session.local: missing attributes read as None."""

    def __getattr__(self, name):
        return None


class FakeSession:
    def __init__(self, register_fails=False):
        self.local = FakeLocal()
        self.callbacks = {}
        self.js = []
        self.register_fails = register_fails

    def output_register_callback(self, callback, **options):
        if self.register_fails:
            raise RuntimeError('no callback support')
        cid = 'CB-%d' % len(self.callbacks)
        self.callbacks[cid] = callback
        return cid

    def run_js(self, code, **args):
        self.js.append((code, args))

    def push(self, state):
        for callback in self.callbacks.values():
            callback(state)


def load(session):
    source = Path(__file__).resolve().parents[2] / 'module/webui/widgets.py'
    tree = ast.parse(source.read_text(encoding='utf-8'), filename=str(source))
    body = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == 'RichLog':
            node.body = [n for n in node.body
                         if isinstance(n, ast.FunctionDef) and n.name == 'put_log']
            node.decorator_list = []
            body.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == 'log_tab_hidden':
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
                getattr(t, 'id', None) == '_LOG_VISIBILITY_KEY' for t in node.targets):
            body.append(node)
    tree.body = body
    namespace = dict(
        ProcessManager=object, Generator=object,
        SessionException=FakeSessionException,
        local=session.local, run_js=session.run_js,
        output_register_callback=session.output_register_callback,
    )
    exec(compile(tree, str(source), 'exec'), namespace)
    return SimpleNamespace(**namespace)


class FakePM:
    def __init__(self):
        self.renderables = []
        self.renderables_max_length = 400
        self.renderables_reduce_length = 80

    def log(self, *lines):
        self.renderables.extend(lines)
        if len(self.renderables) > self.renderables_max_length:
            self.renderables = self.renderables[self.renderables_reduce_length:]


class RecordingLog:
    """put_log bound to a log that records reset()/extend() instead of JS."""

    def __init__(self, ns):
        self.calls = []
        self.put_log = ns.RichLog.put_log.__get__(self)

    def render(self, renderable):
        return '<%s>' % renderable

    def reset(self):
        self.calls.append(('reset',))

    def extend(self, html):
        self.calls.append(('extend', html))

    def take(self):
        calls, self.calls = self.calls, []
        return calls


def start(log, pm):
    g = log.put_log(pm)
    next(g)  # initial bare yield
    next(g)  # first full draw
    return g


class RichLogVisibilityTest(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        self.ns = load(self.session)
        self.log = RecordingLog(self.ns)
        self.pm = FakePM()

    def test_no_extend_while_hidden_and_full_redraw_on_return(self):
        self.pm.log('a', 'b')
        g = start(self.log, self.pm)
        self.assertEqual(self.log.take(), [('reset',), ('extend', '<a><b>')])

        self.session.push('hidden')
        for i in range(50):
            self.pm.log('h%d' % i)
            next(g)
        self.assertEqual(self.log.take(), [])

        self.session.push('visible')
        next(g)
        expected = ''.join('<%s>' % r for r in self.pm.renderables)
        self.assertEqual(self.log.take(), [('reset',), ('extend', expected)])

        # Incremental updates resume after the catch-up redraw.
        self.pm.log('c')
        next(g)
        self.assertEqual(self.log.take(), [('extend', '<c>')])

    def test_redraw_after_trim_while_hidden(self):
        g = start(self.log, self.pm)
        self.log.take()
        self.session.push('hidden')
        for i in range(450):  # crosses renderables_max_length, list is trimmed
            self.pm.log(i)
            next(g)
        self.assertEqual(self.log.take(), [])
        self.session.push('visible')
        next(g)
        self.assertEqual(self.log.take(), [
            ('reset',), ('extend', ''.join('<%s>' % r for r in self.pm.renderables))])
        self.pm.log('next')
        next(g)
        self.assertEqual(self.log.take(), [('extend', '<next>')])

    def test_registers_listener_once_per_session(self):
        g = start(self.log, self.pm)
        for _ in range(100):
            next(g)
        other = RecordingLog(self.ns)  # a later page visit in the same session
        g2 = start(other, self.pm)
        for _ in range(10):
            next(g2)
        self.assertEqual(len(self.session.callbacks), 1)
        self.assertEqual(len(self.session.js), 1)
        self.assertIn('visibilitychange', self.session.js[0][0])

    def test_unknown_visibility_behaves_as_before(self):
        session = FakeSession(register_fails=True)
        log = RecordingLog(load(session))
        self.pm.log('a')
        g = start(log, self.pm)
        self.pm.log('b')
        next(g)
        self.assertEqual(log.take(), [('reset',), ('extend', '<a>'), ('extend', '<b>')])

    def test_session_exception_ends_generator(self):
        g = start(self.log, self.pm)

        def closed(*args, **kwargs):
            raise FakeSessionException()

        self.log.extend = closed
        self.pm.log('x')
        with self.assertRaises(StopIteration):
            next(g)


if __name__ == '__main__':
    unittest.main()

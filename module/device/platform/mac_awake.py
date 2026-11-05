"""macOS scheduler power assertion and conservative desktop availability probe."""
import os
import plistlib
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from module.logger import logger


_DISPLAY_PROBE = """
import ctypes
cg = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
cg.CGMainDisplayID.restype = ctypes.c_uint32
cg.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
cg.CGDisplayIsAsleep.restype = ctypes.c_bool
cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
login = ctypes.CDLL('/System/Library/PrivateFrameworks/login.framework/login')
login.SACScreenSaverIsRunning.restype = ctypes.c_bool
if not cg.CGSessionCopyCurrentDictionary():
    print('nosession')
elif cg.CGDisplayIsAsleep(cg.CGMainDisplayID()):
    print('asleep')
elif login.SACScreenSaverIsRunning():
    # The screen saver covers MuMu before the console reports locked.
    print('screensaver')
else:
    print('awake')
"""
_warned_no_session = False


def _display_awake():
    # Probe in a child: a long-lived worker's CoreGraphics connection goes stale
    # after WindowServer restarts and keeps reporting the display as asleep.
    output = subprocess.check_output(
        [sys.executable, '-I', '-c', _DISPLAY_PROBE],
        stderr=subprocess.DEVNULL, timeout=5)
    global _warned_no_session
    if output.strip() == b'nosession' and not _warned_no_session:
        # Children inherit our session, so this cannot heal without a relaunch.
        logger.warning('ALAS is running in a macOS login session that has ended '
                       '(WindowServer restart or logout); restart ALAS from the live desktop')
        _warned_no_session = True
    return output.strip() == b'awake'


def desktop_available():
    """Fail closed on a locked, switched, sleeping, or unreadable desktop."""
    try:
        data = subprocess.check_output(
            ['/usr/sbin/ioreg', '-n', 'Root', '-d', '1', '-a'],
            stderr=subprocess.DEVNULL, timeout=3)
        root = plistlib.loads(data)
        # ioreg versions may wrap the root registry entry in an array.
        if isinstance(root, list):
            root = root[0]
        return (root.get('IOConsoleLocked') is False
                and any(session.get('kCGSSessionOnConsoleKey') is True
                        and session.get('kCGSessionLoginDoneKey') is True
                        and session.get('kCGSSessionUserIDKey') == os.getuid()
                        for session in root.get('IOConsoleUsers', []))
                and _display_awake())
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            subprocess.SubprocessError, plistlib.InvalidFileException):
        return False


_recover_requested = False


def _login_session_ended():
    """ALAS (oldest ancestor below launchd and the kernel) started before this user's current login."""
    import psutil
    try:
        me = psutil.Process()
        started = min(p.create_time() for p in [me] + me.parents() if p.pid > 1)
        logins = [p.info['create_time'] for p in psutil.process_iter(['name', 'uids', 'create_time'])
                  if p.info['name'] == 'loginwindow' and p.info['uids']
                  and p.info['uids'].effective == os.getuid()]
    except psutil.Error:
        return False
    return bool(logins) and started < max(logins)


def recover_if_session_ended():
    """
    Once per process, open Recover ALAS.command if a WindowServer crash ended our
    login session. It runs from Terminal in the live session, stops ALAS and
    starts it there; nothing spawned from this process could do that.
    """
    global _recover_requested
    if _recover_requested or not _login_session_ended():
        return False
    _recover_requested = True
    script = str(Path(__file__).resolve().parents[3] / 'Recover ALAS.command')
    logger.warning(f'macOS login session has ended; opening {script} to restart ALAS')
    try:
        subprocess.run(['/usr/bin/open', script], capture_output=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        logger.error(f'Could not open Recover ALAS.command: {getattr(error, "stderr", None) or error}')
    return True


@contextmanager
def keep_awake():
    """Release on scheduler exit; -w also releases after a killed worker exits."""
    process = None
    try:
        try:
            process = subprocess.Popen(
                ['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            logger.info('Keeping Mac awake while the ALAS scheduler is running')
        except OSError as error:
            logger.warning(f'Could not prevent Mac idle sleep: {error}')
        yield
    finally:
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            except ProcessLookupError:
                pass

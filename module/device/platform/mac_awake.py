"""macOS scheduler power assertion and conservative desktop availability probe."""
import ctypes
import os
import plistlib
import subprocess
from contextlib import contextmanager

from module.logger import logger


def _display_awake():
    cg = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    cg.CGMainDisplayID.restype = ctypes.c_uint32
    cg.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
    cg.CGDisplayIsAsleep.restype = ctypes.c_bool
    return not cg.CGDisplayIsAsleep(cg.CGMainDisplayID())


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

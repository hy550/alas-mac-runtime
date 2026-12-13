"""Experimental single-instance MuMu Pro 1.4 UI lifecycle on macOS."""
import json
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psutil
from module.logger import logger
from module.device.platform.mac_awake import desktop_available as _desktop_available, recover_if_session_ended

MANAGER_ID = 'com.netease.mumu.nemux'
EMULATOR_ID = MANAGER_ID + '.emulator'
EMULATOR_EXE = Path('/Applications/MuMuPlayer.app/Contents/MacOS/MuMuEmulator.app/Contents/MacOS/MuMuEmulator')
VM_ROOT = Path.home() / 'Library/Application Support/com.netease.mumu.nemux/vms'


# Held while ALAS starts or quits MuMu, so the window minimizer stays out of the way.
_lifecycle_lock = threading.RLock()


def is_mumu_pro_serial(serial, root=VM_ROOT):
    """Refuse ambiguous instances and remote devices before operating the UI."""
    try:
        host, port = serial.rsplit(':', 1)
        root = Path(root)
        if host not in ('localhost', '127.0.0.1') or not port.isdigit():
            return False
        if sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.isdigit()) != ['0']:
            return False
        config = json.loads((root / '0/setting/vm.json').read_text())
        ports = [int(config['adbPort'])]
        if config.get('usingNormalADBPort') is True:
            ports.append(5555)
        return int(port) in ports
    except (OSError, ValueError, KeyError, TypeError):
        return False


def current_mumu_serial(serial, root=VM_ROOT):
    host, _, port = serial.rpartition(':')
    if host not in ('localhost', '127.0.0.1') or not port.isdigit():
        raise ValueError('MuMu lifecycle requires a local Android address')
    root = Path(root)
    if sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.isdigit()) != ['0']:
        raise ValueError('MuMu lifecycle requires exactly the default instance')
    port = int(json.loads((root / '0/setting/vm.json').read_text())['adbPort'])
    if not 1 <= port <= 65535:
        raise ValueError('Invalid MuMu ADB port')
    return f'127.0.0.1:{port}'


def _run(args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    return subprocess.run(args, capture_output=True, text=True, check=True,
                          timeout=min(20, remaining)).stdout.strip()


def _running():
    for process in psutil.process_iter(['exe', 'status']):
        if process.info.get('exe') == str(EMULATOR_EXE) and process.info.get('status') != psutil.STATUS_ZOMBIE:
            return True
    return False


class StartCancelled(Exception):
    pass


def _check_cancelled(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise StartCancelled


def _wait_for_desktop(stop_event=None):
    """Pause without a boot deadline; Stop remains responsive while locked."""
    start = time.monotonic()
    waiting = False
    while True:
        _check_cancelled(stop_event)
        if _desktop_available():
            if waiting:
                logger.info('Desktop available; resuming MuMu startup')
            return time.monotonic() - start
        if not waiting:
            logger.info('Waiting for an awake, unlocked desktop before starting MuMu; Stop cancels this wait')
            waiting = True
        recover_if_session_ended()
        if stop_event is None:
            time.sleep(2)
        else:
            stop_event.wait(2)


# AppleEvent timed out, connection invalid, app not running yet, UI element not
# there yet, or osascript itself hit our timeout: all clear up on a retry.
# A permission denial (-1719, -1743, -25211) is not retried.
_TRANSIENT_UI_CODES = ('(-1712)', '(-609)', '(-600)', '(-1728)')


def _error_detail(error):
    detail = getattr(error, 'stderr', None) or str(error)
    if isinstance(detail, bytes):
        detail = detail.decode('utf-8', 'replace')
    return detail.strip()


def _transient_ui_error(error):
    if isinstance(error, subprocess.TimeoutExpired):
        return True
    return any(code in _error_detail(error) for code in _TRANSIENT_UI_CODES)


def _start_ui(deadline, stop_event=None):
    _check_cancelled(stop_event)
    _run(['/usr/bin/open', '-b', MANAGER_ID], deadline)
    script = '''with timeout of 6 seconds
    tell application "System Events"
        if not (exists (first application process whose bundle identifier is "com.netease.mumu.nemux")) then return "pending: manager not running"
        tell (first application process whose bundle identifier is "com.netease.mumu.nemux")
            set frontmost to true
            set deviceTable to missing value
            repeat with candidate in windows
                if exists table 1 of scroll area 1 of candidate then
                    set deviceTable to table 1 of scroll area 1 of candidate
                    exit repeat
                end if
            end repeat
            if deviceTable is missing value then return "pending: device list not visible"
            if (count of rows of deviceTable) is not 1 then error "Expected exactly one MuMu Android instance"
            set launchButtons to buttons of UI element 1 of row 1 of deviceTable
            repeat with b in launchButtons
                if help of b is "启动安卓设备" or help of b is "Start Android Device" then
                    perform action "AXPress" of b
                    return "started"
                end if
            end repeat
            return "pending: start button not visible"
        end tell
    end tell
    end timeout'''
    paused = 0.0
    result = 'pending: no UI check ran'
    ui_deadline = min(deadline, time.monotonic() + 45)
    while time.monotonic() < ui_deadline:
        _check_cancelled(stop_event)
        delay = _wait_for_desktop(stop_event)
        paused += delay
        ui_deadline += delay
        try:
            result = _run(['/usr/bin/osascript', '-e', script], min(ui_deadline, time.monotonic() + 10))
        except subprocess.SubprocessError as error:
            if not _desktop_available():
                continue
            if not _transient_ui_error(error):
                raise
            # System Events is often slow right after MuMu or the desktop wakes up.
            result = f'pending: {_error_detail(error)}'
            logger.warning(f'MuMu UI check did not answer in time, retrying: {result}')
        if result == 'started':
            return paused
        _check_cancelled(stop_event)
        if stop_event is None:
            time.sleep(0.5)
        else:
            stop_event.wait(0.5)
    raise RuntimeError(f'MuMu start button not found ({result}); unlock the Mac and dismiss MuMu dialogs')


def _ready(adb, serial, package, deadline, stop_event=None):
    try:
        _check_cancelled(stop_event)
        _run([adb, 'connect', serial], deadline)
        _check_cancelled(stop_event)
        if _run([adb, '-s', serial, 'shell', 'getprop', 'sys.boot_completed'], deadline) != '1':
            return False
        _check_cancelled(stop_event)
        return _run([adb, '-s', serial, 'shell', 'pm', 'path',
                     'android' if package == 'auto' else package], deadline).startswith('package:')
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_mumu_pro_running(adb_binary, serial, package, boot_timeout=180, stop_event=None):
    with _lifecycle_lock:
        return _ensure_mumu_pro_running(adb_binary, serial, package, boot_timeout, stop_event)


def _ensure_mumu_pro_running(adb_binary, serial, package, boot_timeout=180, stop_event=None):
    started = False
    deadline = time.monotonic() + boot_timeout
    def cancelled():
        return stop_event is not None and stop_event.is_set()
    try:
        if cancelled() or time.monotonic() >= deadline:
            return False, False
        if not _running():
            _check_cancelled(stop_event)
            deadline += _wait_for_desktop(stop_event)
            _check_cancelled(stop_event)
            logger.info('Starting MuMu Pro through its experimental UI control')
            deadline += _start_ui(deadline, stop_event) or 0
            started = True
        while not cancelled() and time.monotonic() < deadline:
            serial = current_mumu_serial(serial)
            if _ready(adb_binary, serial, package, deadline, stop_event):
                if not cancelled():
                    logger.info('MuMu Pro Android and game package are ready')
                    return True, started
                break
            delay = min(2, max(0, deadline - time.monotonic()))
            if stop_event is None:
                time.sleep(delay)
            else:
                stop_event.wait(delay)
    except StartCancelled:
        pass
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, psutil.Error) as error:
        detail = getattr(error, 'stderr', None) or str(error)
        logger.error(f'MuMu UI startup failed: {detail}. Check macOS Accessibility/Automation permissions for the ALAS launcher; keep the session unlocked.')
        if any(code in str(detail) for code in ('(-25211)', '(-1719)', '(-1743)')):
            # macOS checks the app that launched ALAS, not Python. If that app was
            # updated or deleted since (e.g. a Claude Code version), the grant no longer applies.
            logger.error('macOS denied UI control to the app that started ALAS. '
                         'Quit ALAS and start it again with "Start ALAS.command" (Terminal has the permission).')
    return False, started


def stop_mumu_pro(quit_timeout=30):
    """Quit the Android instance; keep the lightweight manager for next launch."""
    with _lifecycle_lock:
        return _stop_mumu_pro(quit_timeout)


def _stop_mumu_pro(quit_timeout=30):
    deadline = time.monotonic() + quit_timeout
    try:
        if not _running():
            return True
        try:
            _run(['/usr/bin/osascript', '-e', f'tell application id "{EMULATOR_ID}" to quit'], deadline)
        except subprocess.CalledProcessError as error:
            # MuMu 1.4 may return "user cancelled" even while it exits.
            # Process state, not the Apple event return code, proves shutdown.
            logger.warning(f'MuMu Quit response: {error.stderr}; checking process exit')
        while time.monotonic() < deadline:
            if not _running():
                logger.info('MuMu Pro Android instance closed for idle wait')
                return True
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    except (OSError, subprocess.SubprocessError, psutil.Error) as error:
        logger.error(f'MuMu quit failed: {getattr(error, "stderr", None) or error}')
    logger.error('MuMu did not close; dismiss any exit confirmation. No process was force-killed.')
    return False


# Only standard windows: a dialog (e.g. an exit confirmation) must stay visible.
_MINIMIZE_SCRIPT = f'''with timeout of 3 seconds
tell application "System Events"
    set found to (application processes whose bundle identifier is "{EMULATOR_ID}")
    if found is {{}} then return 0
    set n to 0
    repeat with w in windows of (item 1 of found)
        try
            if subrole of w is "AXStandardWindow" and value of attribute "AXMinimized" of w is false then
                set value of attribute "AXMinimized" of w to true
                set n to n + 1
            end if
        end try
    end repeat
    return n
end tell
end timeout'''
_last_minimize_error = None


def minimize_emulator_window():
    """
    Minimize the MuMu Android window if it is showing. Screenshots and input go
    through ADB, not the macOS window. Skipped while ALAS starts or quits MuMu
    and on a locked or sleeping desktop, where System Events cannot act.

    Returns:
        int: Number of windows minimized.
    """
    global _last_minimize_error
    if not _lifecycle_lock.acquire(blocking=False):
        return 0
    try:
        if not _running() or not _desktop_available():
            return 0
        output = subprocess.run(['/usr/bin/osascript', '-e', _MINIMIZE_SCRIPT],
                                capture_output=True, text=True, check=True, timeout=6).stdout.strip()
        _last_minimize_error = None
        count = int(output or 0)
        if count:
            logger.info('Minimized MuMu Pro window')
        return count
    except (OSError, ValueError, subprocess.SubprocessError, psutil.Error) as error:
        detail = (getattr(error, 'stderr', None) or str(error)).strip()
        if detail != _last_minimize_error:
            # Log once per distinct failure, not every interval.
            logger.warning(f'Could not minimize MuMu window: {detail}')
            _last_minimize_error = detail
        return 0
    finally:
        _lifecycle_lock.release()


@contextmanager
def keep_emulator_minimized(interval=30, enabled=lambda: True):
    """
    Periodically minimize the MuMu window while the scheduler runs.

    Args:
        interval (float): Seconds between checks.
        enabled (callable): Asked before each check, so the setting applies live.
    """
    stop = threading.Event()

    def worker():
        while True:
            try:
                if enabled():
                    minimize_emulator_window()
            except Exception as error:  # A helper thread must never kill the scheduler.
                logger.warning(f'MuMu window minimizer error: {error}')
            if stop.wait(interval):
                return

    thread = threading.Thread(target=worker, name='MuMuMinimizer', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=10)

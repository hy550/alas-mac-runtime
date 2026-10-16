"""Experimental single-instance MuMu Pro 1.4 UI lifecycle on macOS."""
import json
import subprocess
import time
from pathlib import Path

import psutil
from module.logger import logger
from module.device.platform.mac_awake import desktop_available as _desktop_available

MANAGER_ID = 'com.netease.mumu.nemux'
EMULATOR_ID = MANAGER_ID + '.emulator'
EMULATOR_EXE = Path('/Applications/MuMuPlayer.app/Contents/MacOS/MuMuEmulator.app/Contents/MacOS/MuMuEmulator')
VM_ROOT = Path.home() / 'Library/Application Support/com.netease.mumu.nemux/vms'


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
        if stop_event is None:
            time.sleep(2)
        else:
            stop_event.wait(2)


def _start_ui(deadline, stop_event=None):
    _check_cancelled(stop_event)
    _run(['/usr/bin/open', '-b', MANAGER_ID], deadline)
    script = '''with timeout of 2 seconds
    tell application "System Events"
        if not (exists (first application process whose bundle identifier is "com.netease.mumu.nemux")) then return "pending"
        tell (first application process whose bundle identifier is "com.netease.mumu.nemux")
            set frontmost to true
            set deviceTable to missing value
            repeat with candidate in windows
                if exists table 1 of scroll area 1 of candidate then
                    set deviceTable to table 1 of scroll area 1 of candidate
                    exit repeat
                end if
            end repeat
            if deviceTable is missing value then return "pending"
            if (count of rows of deviceTable) is not 1 then error "Expected exactly one MuMu Android instance"
            set launchButtons to buttons of UI element 1 of row 1 of deviceTable
            repeat with b in launchButtons
                if help of b is "启动安卓设备" or help of b is "Start Android Device" then
                    perform action "AXPress" of b
                    return "started"
                end if
            end repeat
            return "pending"
        end tell
    end tell
    end timeout'''
    paused = 0.0
    ui_deadline = min(deadline, time.monotonic() + 20)
    while time.monotonic() < ui_deadline:
        _check_cancelled(stop_event)
        delay = _wait_for_desktop(stop_event)
        paused += delay
        ui_deadline += delay
        try:
            result = _run(['/usr/bin/osascript', '-e', script], min(ui_deadline, time.monotonic() + 4))
        except subprocess.SubprocessError:
            if not _desktop_available():
                continue
            raise
        if result == 'started':
            return paused
        _check_cancelled(stop_event)
        if stop_event is None:
            time.sleep(0.5)
        else:
            stop_event.wait(0.5)
    raise RuntimeError('MuMu start button not found; unlock the Mac and dismiss MuMu dialogs')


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
    return False, started


def stop_mumu_pro(quit_timeout=30):
    """Quit the Android instance; keep the lightweight manager for next launch."""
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

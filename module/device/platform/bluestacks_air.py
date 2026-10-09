"""Bounded lifecycle control and recovery of macOS BlueStacks Air."""
import subprocess
import time
import re
import plistlib
from pathlib import Path
from typing import Tuple

import psutil

from module.logger import logger


BUNDLE_ID = 'com.now.gg.BlueStacks'


def _command_error(error):
    """Keep captured macOS/ADB diagnostics, which subprocess.__str__ omits."""
    detail = getattr(error, 'stderr', None) or getattr(error, 'stdout', None)
    if isinstance(detail, bytes):
        detail = detail.decode('utf-8', errors='replace')
    detail = detail.strip() if detail else ''
    return f'{error}: {detail}' if detail else str(error)


def _bluestacks_air_state(run):
    """Read status without launching Air; both probes use the caller's bounds."""
    try:
        return run(['/usr/bin/osascript', '-e', f'application id "{BUNDLE_ID}" is running'])
    except subprocess.CalledProcessError as e:
        logger.warning(f'BlueStacks Air status lookup failed: {_command_error(e)}; checking AppKit')
    # Application-ID lookup can fail before AppleScript evaluates "is running".
    # AppKit inspects running applications directly, without resolving or sending
    # Apple events to the target app. An empty list means Air is closed.
    script = ('use framework "AppKit"\n'
              "(current application's NSRunningApplication's "
              f'runningApplicationsWithBundleIdentifier:"{BUNDLE_ID}")\'s |count|() > 0')
    return run(['/usr/bin/osascript', '-e', script])


def stop_bluestacks_processes():
    """Bypass the exit dialog, targeting only verified BlueStacks app processes."""
    processes = []
    try:
        for process in psutil.process_iter(['exe']):
            executable = Path(process.info.get('exe') or '')
            if executable.name != 'BlueStacks' or executable.parent.name != 'MacOS':
                continue
            try:
                with (executable.parent.parent / 'Info.plist').open('rb') as stream:
                    if plistlib.load(stream).get('CFBundleIdentifier') != BUNDLE_ID:
                        continue
                logger.warning(f'Terminating BlueStacks Air process {process.pid}')
                process.terminate()
                processes.append(process)
            except psutil.NoSuchProcess:
                continue
            except (OSError, ValueError, plistlib.InvalidFileException) as e:
                logger.warning(f'Cannot verify BlueStacks process: {e}')
        if not processes:
            # The original quit can complete between polling and process discovery.
            try:
                deadline = time.monotonic() + 10
                state = _bluestacks_air_state(lambda args: _run_before_deadline(args, deadline))
                if state == 'false':
                    return True
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning(f'Could not confirm BlueStacks Air stopped: {_command_error(e)}')
            logger.error('No verified BlueStacks Air process could be stopped')
            return False
        _, alive = psutil.wait_procs(processes, timeout=5)
        for process in alive:
            try:
                logger.warning(f'Force quitting unresponsive BlueStacks Air process {process.pid}')
                process.kill()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(alive, timeout=5)
        return not alive
    except psutil.Error as e:
        logger.error(f'Could not stop BlueStacks Air: {e}')
        return False


def is_bluestacks_air_serial(serial,
                            config_path='/Users/Shared/Library/Application Support/BlueStacks/bluestacks.conf') -> bool:
    """Match a local serial to the default Air instance using host configuration."""
    if not isinstance(serial, str):
        return False
    host, separator, port = serial.rpartition(':')
    if not separator or host not in ('127.0.0.1', 'localhost') or not port.isdigit():
        return False
    try:
        config = Path(config_path).read_text()
    except (OSError, UnicodeError):
        return False
    # open -b launches the default instance, so do not control other instances.
    match = re.search(r'^bst\.instance\.Tiramisu64\.adb_port="(\d+)"', config, re.MULTILINE)
    return bool(match and int(match.group(1)) == int(port))


def _run_before_deadline(args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    return subprocess.run(args, capture_output=True, text=True,
                          timeout=min(10, remaining), check=True).stdout.strip()


def ensure_bluestacks_air_running(adb_binary, serial, package, boot_timeout=180,
                                 stop_event=None) -> Tuple[bool, bool]:
    """Await a ready Air instance, opening it only when the application is closed.

    The caller identifies the default Air instance with is_bluestacks_air_serial.
    Return (ready, started), where started records a successful launch command
    even if Android readiness subsequently times out. Never quit a running app.
    Cancellation returns (False, started) without restarting or stopping Air.
    """
    class StartCancelled(Exception):
        pass

    def check_cancelled():
        if stop_event is not None and stop_event.is_set():
            raise StartCancelled

    started = False
    deadline = time.monotonic() + boot_timeout

    def run(args):
        check_cancelled()
        return _run_before_deadline(args, deadline)

    try:
        state = _bluestacks_air_state(run)
        check_cancelled()
        if state == 'false':
            logger.info('Starting BlueStacks Air for scheduled work')
            run(['/usr/bin/open', '-b', BUNDLE_ID])
            started = True
        elif state != 'true':
            logger.error(f'Could not determine BlueStacks Air state: {state}')
            return False, started

        while time.monotonic() < deadline:
            try:
                run([adb_binary, 'connect', serial])
                booted = run([adb_binary, '-s', serial, 'shell', 'getprop', 'sys.boot_completed'])
                if booted == '1':
                    installed = run(
                        [adb_binary, '-s', serial, 'shell', 'pm', 'path',
                         'android' if package == 'auto' else package])
                    check_cancelled()
                    if installed.startswith('package:'):
                        logger.info('BlueStacks Air is ready')
                        return True, started
            except (subprocess.SubprocessError, OSError) as e:
                check_cancelled()
                logger.info(f'Waiting for BlueStacks Air: {_command_error(e)}')
            delay = min(2, max(0, deadline - time.monotonic()))
            if stop_event is None:
                time.sleep(delay)
            elif stop_event.wait(delay):
                raise StartCancelled
        check_cancelled()
        logger.error('BlueStacks Air did not become ready before the timeout')
    except StartCancelled:
        pass
    except (subprocess.SubprocessError, OSError) as e:
        if stop_event is None or not stop_event.is_set():
            logger.error(f'Could not start BlueStacks Air: {_command_error(e)}')
    return False, started


def stop_bluestacks_air(quit_timeout=30) -> bool:
    """Quit Air for an idle queue; never send Quit to an already closed app.

    The graceful phase shares quit_timeout across all commands and polling.
    An exit dialog or failed Quit uses the existing bounded, verified-process
    fallback after that phase.
    """
    deadline = time.monotonic() + quit_timeout
    try:
        state = _bluestacks_air_state(lambda args: _run_before_deadline(args, deadline))
    except (subprocess.SubprocessError, OSError) as e:
        logger.error(f'Could not inspect BlueStacks Air before stopping: {_command_error(e)}')
        return False
    if state == 'false':
        return True
    if state != 'true':
        logger.error(f'Could not determine BlueStacks Air state: {state}')
        return False

    logger.info('Quitting BlueStacks Air while the task queue is idle')
    try:
        _run_before_deadline(
            ['/usr/bin/osascript', '-e', f'tell application id "{BUNDLE_ID}" to quit'], deadline)
        while time.monotonic() < deadline:
            state = _bluestacks_air_state(lambda args: _run_before_deadline(args, deadline))
            if state == 'false':
                return True
            if state != 'true':
                logger.warning(f'Could not determine BlueStacks Air state: {state}')
                break
            time.sleep(min(1, max(0, deadline - time.monotonic())))
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning(f'BlueStacks Air did not finish quitting: {_command_error(e)}')
    logger.warning('BlueStacks Air is still open; bypassing the exit confirmation')
    return stop_bluestacks_processes()


def recover_disconnected_bluestacks_air(adb_binary, serial, package,
                                      config_path='/Users/Shared/Library/Application Support/BlueStacks/bluestacks.conf'):
    """Identify an offline Air instance from host configuration, not ADB."""
    if not is_bluestacks_air_serial(serial, config_path):
        return False
    try:
        state = subprocess.run([adb_binary, '-s', serial, 'get-state'],
                               capture_output=True, text=True, timeout=10)
        if state.returncode == 0 and state.stdout.strip() == 'device':
            return False
    except (subprocess.SubprocessError, OSError):
        pass
    logger.warning('BlueStacks Air is disconnected; attempting emulator recovery')
    return restart_bluestacks_air(adb_binary, serial, package)


def restart_bluestacks_air(adb_binary, serial, package, quit_timeout=30, boot_timeout=180):
    """Quit Air, reopen it, and wait for Android and the game package.

    Return False on failure. Commands have individual timeouts so an
    unresponsive emulator cannot block the scheduler indefinitely.
    Launch Services resolves the bundle even when installed on another volume.
    """
    def run(args, timeout=10):
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True).stdout.strip()

    try:
        logger.warning('Quitting BlueStacks Air for error recovery')
        quit_sent = True
        try:
            run(['/usr/bin/osascript', '-e', f'tell application id "{BUNDLE_ID}" to quit'])
        except subprocess.SubprocessError as e:
            logger.warning(f'BlueStacks Air did not accept Quit: {_command_error(e)}')
            quit_sent = False
        stopped = False
        deadline = time.monotonic() + quit_timeout
        while quit_sent and time.monotonic() < deadline:
            try:
                state = _bluestacks_air_state(lambda args: _run_before_deadline(args, deadline))
            except subprocess.SubprocessError as e:
                logger.warning(f'Could not confirm BlueStacks Air quit: {_command_error(e)}')
                break
            if state == 'false':
                stopped = True
                break
            if state != 'true':
                logger.error(f'Could not determine BlueStacks Air state: {state}')
                return False
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        if not stopped:
            logger.warning('BlueStacks Air is still open; bypassing the exit confirmation')
            if not stop_bluestacks_processes():
                return False

        logger.info('Reopening BlueStacks Air')
        run(['/usr/bin/open', '-b', BUNDLE_ID])
        deadline = time.monotonic() + boot_timeout
        while time.monotonic() < deadline:
            def adb(args):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, boot_timeout)
                return run([adb_binary] + args, timeout=min(10, remaining))

            try:
                adb(['connect', serial])
                booted = adb(['-s', serial, 'shell', 'getprop', 'sys.boot_completed'])
                if booted == '1':
                    installed = adb(['-s', serial, 'shell', 'pm', 'path',
                                     'android' if package == 'auto' else package])
                    if installed.startswith('package:'):
                        logger.info('BlueStacks Air recovery completed')
                        return True
            except (subprocess.SubprocessError, OSError) as e:
                logger.info(f'Waiting for BlueStacks Air: {_command_error(e)}')
            time.sleep(min(2, max(0, deadline - time.monotonic())))
        logger.error('BlueStacks Air did not become ready before the timeout')
    except (subprocess.SubprocessError, OSError) as e:
        logger.error(f'BlueStacks Air recovery failed: {_command_error(e)}')
    return False

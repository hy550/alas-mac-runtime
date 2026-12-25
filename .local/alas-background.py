"""Run this Mac installation independently of its launcher and terminal."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import psutil

import alas_env  # .local/alas_env.py, next to this file


ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".local"
PIDFILE = LOCAL / "alas-background.json"
LOG = LOCAL / "alas-background.log"


def _configured_port():
    try:
        for line in (ROOT / "config" / "deploy.yaml").read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("WebuiPort:"):
                return int(s.split(":", 1)[1].strip())
    except Exception:
        pass
    return 22267


PORT = _configured_port()
URL = f"http://127.0.0.1:{PORT}/"


def running_process():
    try:
        saved = json.loads(PIDFILE.read_text())
        process = psutil.Process(saved["pid"])
        # Check identity before sending any signal: PIDs can be reused.
        if (process.create_time() == saved["created"]
                and str(ROOT / "gui.py") in process.cmdline()
                and process.status() != psutil.STATUS_ZOMBIE):
            return process
    except (FileNotFoundError, ValueError, KeyError, psutil.NoSuchProcess):
        pass
    return None


def port_in_use():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1):
            return True
    except OSError:
        return False


def spawn_server():
    # Variables (PATH, CPU thread limits, ...) come from .local/alas-env.json,
    # shared with run-tests.sh; alas_env.py falls back to the same values built in.
    def warn(message):
        with LOG.open("a") as log:
            log.write(message + "\n")
    environment = alas_env.child_environment(warn)
    # New session plus closed/redirected streams detach from Terminal and Codex.
    # Normal ALAS output already goes to log/; only stderr needs another file.
    with LOG.open("ab") as errors:
        child = subprocess.Popen(
            [str(LOCAL / "env/bin/python"), "-u", str(ROOT / "gui.py"),
             "--host", "127.0.0.1", "--port", str(PORT)],
            cwd=str(ROOT), env=environment, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=errors,
            start_new_session=True, close_fds=True,
        )
    process = psutil.Process(child.pid)
    PIDFILE.write_text(json.dumps({"pid": child.pid, "created": process.create_time()}))
    return process


def start(open_browser):
    process = running_process()
    if process is None:
        if port_in_use():
            raise RuntimeError(
                f"Port {PORT} is already in use outside this background launcher. "
                "Stop the old ALAS Terminal session, then run Start ALAS again."
            )
        process = spawn_server()

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
            try:
                with opener.open(URL, timeout=1) as response:
                    if response.status == 200:
                        print("ALAS is running in the background (PID %s)." % process.pid)
                        print("You can close Terminal, Codex, and the browser.")
                        print("Open %s to control it; use Stop ALAS.command to stop it." % URL)
                        if open_browser:
                            subprocess.run(["/usr/bin/open", URL], check=False)
                        return
            except (OSError, urllib.error.URLError):
                pass
        else:
            break
        time.sleep(0.5)
    raise RuntimeError("ALAS did not become ready. Check %s and log/." % LOG)


def stop():
    process = running_process()
    if process is None:
        if port_in_use():
            raise RuntimeError("ALAS is running outside this launcher; stop its original Terminal session.")
        print("ALAS is already stopped.")
        return
    processes = [process] + process.children(recursive=True)
    process.terminate()  # Uvicorn's shutdown hook stops the scheduler and workers.
    _, alive = psutil.wait_procs(processes, timeout=30)
    for remaining in alive:
        try:
            remaining.kill()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(alive, timeout=5)
    if alive:
        raise RuntimeError("ALAS has not finished stopping. Check %s." % LOG)
    PIDFILE.unlink(missing_ok=True)
    print("ALAS stopped.")


def login_time():
    """Start time of this user's current loginwindow, i.e. the live GUI session."""
    times = [p.info["create_time"] for p in psutil.process_iter(["name", "uids", "create_time"])
             if p.info["name"] == "loginwindow" and p.info["uids"].effective == os.getuid()]
    return max(times) if times else None


def stale():
    """
    A WindowServer crash ends the login session, but this detached server
    survives in the dead one, where nothing it spawns can see the display or
    start MuMu. Exit 0 if ALAS predates the current login and needs a restart.
    """
    process = running_process()
    login = login_time()
    if process is None or login is None or process.create_time() >= login:
        sys.exit(1)
    print("ALAS PID %s predates this login session" % process.pid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "stale"))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    # Serialize simultaneous double-clicks so they cannot spawn duplicate servers.
    with (LOCAL / "alas-background.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "start":
            start(not args.no_browser)
        elif args.action == "stale":
            stale()
        else:
            stop()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, psutil.Error) as error:
        print("ALAS: %s" % error, file=sys.stderr)
        sys.exit(1)

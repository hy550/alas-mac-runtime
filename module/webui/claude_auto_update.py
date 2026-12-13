"""
Automatic "Update by Claude" (macOS only).

Every few minutes the web server checks, in this order:
  1. the scheduler is idle: stopped, or waiting with the next task far enough away;
  2. official upstream (origin/<Branch>) has commits that HEAD does not;
  3. no earlier automatic run is still going, and this upstream commit was not
     already handed to Claude recently.
If all hold, it starts a headless Claude Code run of the `alas-upstream-update`
skill (~/.claude/skills/alas-upstream-update/SKILL.md), which tests, backs up,
installs and restarts ALAS on its own, or stages the update if it is no longer idle.

The Claude process is double-forked so it is not a child of this server:
`.local/alas-background.py stop` kills the server's whole process tree, and the
skill stops and starts ALAS itself.

Settings: optional `.local/claude-auto-update.json`, keys as in DEFAULTS.
Run logs: `log_dir` (default /Volumes/untitled/Claude_auto_update_log; falls back
to `.local/claude-auto-update/` when that volume is not mounted).
Run state: `.local/claude-auto-update/state.json`.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from glob import glob
from typing import List, Optional, Tuple

from module.logger import logger

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
SETTINGS_FILE = os.path.join(ROOT, ".local", "claude-auto-update.json")
STATE_DIR = os.path.join(ROOT, ".local", "claude-auto-update")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
RUNNING_FILE = os.path.join(ROOT, "config", "runningalas")
LOG_DIR = os.path.join(ROOT, "log")
GIT = "/usr/bin/git"
SKILL = os.path.expanduser("~/.claude/skills/alas-upstream-update/SKILL.md")

DEFAULTS = {
    "enabled": True,
    # How often to check, in minutes.
    "check_interval_minutes": 30,
    # Only start when the next task is at least this far away.
    # Task hoarding (15 min) can start work early, and the skill's tests take a while.
    "min_idle_minutes": 45,
    # Do not hand the same upstream commit to Claude again within this time,
    # e.g. after a run that staged the update because a task started.
    "retry_hours": 12,
    "permission_mode": "auto",
    # Where each run's Claude output goes.
    "log_dir": "/Volumes/untitled/Claude_auto_update_log",
    "claude": "",
}

PROMPT = (
    "Run the alas-upstream-update skill for this ALAS checkout "
    "(/Users/yuhua/Downloads/alas2/alas). This run was started automatically by "
    "ALAS: official upstream has new commits (origin/master {upstream}) and the "
    "scheduler was idle at {now} ({reason}). Nobody is watching, so do not wait "
    "for answers: follow the skill, install only if it is still idle, otherwise "
    "leave the update staged, and end with the skill's final report."
)

# alas.py's scheduler line. OpSi cross-month also logs a bare `Wait until <time>` mid-task.
WAIT_RE = re.compile(r"\| Wait until (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.\d+)? for task `")
START_RE = re.compile(r"\| Scheduler: Start task `")


def settings() -> dict:
    data = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data.update(json.load(f))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        logger.warning(f"Claude auto update: cannot read {SETTINGS_FILE}: {e}")
    return data


def claude_binary(conf: Optional[dict] = None) -> Optional[str]:
    conf = conf or settings()
    for path in (conf.get("claude"), shutil.which("claude"),
                 os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude"):
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def is_available() -> bool:
    if sys.platform != "darwin":
        return False
    conf = settings()
    return bool(conf.get("enabled")) and claude_binary(conf) is not None and os.path.isfile(SKILL)


def interval() -> int:
    return max(5, int(settings()["check_interval_minutes"])) * 60


# ---------------------------------------------------------------- idle check

def _read_tail(path: str, size: int = 512 * 1024) -> List[str]:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        f.seek(max(0, end - size))
        return f.read().decode("utf-8", errors="replace").splitlines()


def _last_scheduler_event(name: str, log_dir: str = LOG_DIR):
    """
    Returns:
        ("wait", datetime) if the newest scheduler event is `Wait until ...`,
        ("task", None) if it is `Scheduler: Start task`,
        (None, None) if no event was found in the two newest log files.
    """
    files = sorted(glob(os.path.join(log_dir, f"????-??-??_{name}.txt")))[-2:]
    for path in reversed(files):
        try:
            lines = _read_tail(path)
        except OSError:
            continue
        for line in reversed(lines):
            m = WAIT_RE.search(line)
            if m:
                return "wait", datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
            if START_RE.search(line):
                return "task", None
    return None, None


def scheduler_idle(now: datetime, min_idle: timedelta, running_file: str = RUNNING_FILE,
                   log_dir: str = LOG_DIR) -> Tuple[bool, str]:
    try:
        with open(running_file, "r", encoding="utf-8") as f:
            names = [line.strip() for line in f if line.strip()]
    except FileNotFoundError:
        names = []
    if not names:
        return True, "scheduler stopped"

    reasons = []
    for name in names:
        event, until = _last_scheduler_event(name, log_dir)
        if event == "task":
            return False, f"{name}: task running"
        if event is None:
            return False, f"{name}: scheduler state unknown"
        if until - now < min_idle:
            return False, f"{name}: next task at {until}"
        reasons.append(f"{name} waiting until {until}")
    return True, ", ".join(reasons)


# ---------------------------------------------------------------- upstream

def _git(*args, timeout=120) -> str:
    return subprocess.run([GIT, "-C", ROOT, *args], capture_output=True, text=True,
                          timeout=timeout, check=True).stdout.strip()


def upstream_update(branch: str = "master") -> Optional[str]:
    """
    Returns:
        The upstream sha if origin/<branch> has commits HEAD lacks, else None.
    """
    _git("fetch", "-q", "origin", branch, timeout=300)
    ahead = int(_git("rev-list", "--count", f"HEAD..origin/{branch}") or 0)
    if not ahead:
        return None
    return _git("rev-parse", f"origin/{branch}")


# ---------------------------------------------------------------- run state

def _load_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def run_alive(state: dict) -> bool:
    pid = state.get("pid")
    if not pid:
        return False
    try:
        import psutil
        p = psutil.Process(pid)
        return abs(p.create_time() - float(state.get("create_time", 0))) < 1 and p.is_running()
    except Exception:
        return False


def should_trigger(state: dict, upstream: str, now: float, retry_hours: float) -> Tuple[bool, str]:
    if run_alive(state):
        return False, f"previous run (pid {state.get('pid')}) still running"
    if state.get("upstream") == upstream and now - float(state.get("triggered", 0)) < retry_hours * 3600:
        return False, f"{upstream[:8]} already handed to Claude at {state.get('triggered_at')}"
    return True, ""


def log_dir(conf: dict) -> str:
    """
    The configured log folder, or STATE_DIR if it sits on a volume that is not mounted
    (writing there would silently fill a plain folder under /Volumes on the boot disk).
    """
    path = os.path.abspath(os.path.expanduser(str(conf.get("log_dir") or STATE_DIR)))
    parts = path.split(os.sep)
    if len(parts) > 2 and parts[1] == "Volumes" and not os.path.ismount(os.sep.join(parts[:3])):
        logger.warning(f"Claude auto update: {os.sep.join(parts[:3])} not mounted, logging to {STATE_DIR}")
        return STATE_DIR
    return path


def launch(prompt: str, conf: dict) -> Tuple[int, str]:
    """
    Start Claude detached from this process tree.

    Returns:
        (pid, log path)
    """
    folder = log_dir(conf)
    os.makedirs(folder, exist_ok=True)
    log_path = os.path.join(folder, datetime.now().strftime("%Y%m%d-%H%M%S") + ".log")
    cmd = [claude_binary(conf), "-p", prompt,
           "--permission-mode", str(conf["permission_mode"]),
           "--output-format", "stream-json", "--verbose"]
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([os.path.dirname(cmd[0]), "/usr/bin", "/bin", "/usr/sbin", "/sbin",
                                   env.get("PATH", "")])
    # The intermediate shell exits at once, so Claude is reparented to launchd.
    out = subprocess.run(
        ["/bin/sh", "-c", 'log="$1"; shift; "$@" </dev/null >>"$log" 2>&1 & echo $!',
         "sh", log_path, *cmd],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        check=True, start_new_session=True,
    ).stdout.strip()
    return int(out), log_path


# ---------------------------------------------------------------- entry

_lock = threading.Lock()


def check() -> None:
    """
    Periodic task, registered in module.webui.app.startup().
    Runs in its own thread so a slow `git fetch` does not hold up the shared task handler.
    """
    if _lock.locked():
        return
    threading.Thread(target=_check_locked, name="claude_auto_update", daemon=True).start()


def _check_locked() -> None:
    if not _lock.acquire(blocking=False):
        return
    try:
        _check()
    except Exception as e:
        logger.warning(f"Claude auto update check failed: {e}")
    finally:
        _lock.release()


def _check() -> None:
    conf = settings()
    if not conf.get("enabled"):
        return
    now = datetime.now()
    idle, reason = scheduler_idle(now, timedelta(minutes=float(conf["min_idle_minutes"])))
    if not idle:
        return

    from module.webui.setting import State
    branch = getattr(State.deploy_config, "Branch", None) or "master"
    upstream = upstream_update(branch)
    if not upstream:
        return

    state = _load_state()
    ok, why = should_trigger(state, upstream, time.time(), float(conf["retry_hours"]))
    if not ok:
        logger.info(f"Claude auto update: upstream {upstream[:8]} available, skip: {why}")
        return
    # Re-check right before launching: the fetch can take a while.
    idle, reason = scheduler_idle(datetime.now(), timedelta(minutes=float(conf["min_idle_minutes"])))
    if not idle:
        return

    prompt = PROMPT.format(upstream=upstream[:8], now=now.strftime("%Y-%m-%d %H:%M"), reason=reason)
    pid, log_path = launch(prompt, conf)
    try:
        import psutil
        create_time = psutil.Process(pid).create_time()
    except Exception:
        create_time = 0
    _save_state({
        "upstream": upstream,
        "triggered": time.time(),
        "triggered_at": now.isoformat(timespec="seconds"),
        "reason": reason,
        "pid": pid,
        "create_time": create_time,
        "log": log_path,
    })
    logger.info(f"Claude auto update: upstream {upstream[:8]}, {reason}; "
                f"started Claude (pid {pid}), log {log_path}")

"""Shared launcher environment for this Mac (see .local/alas-env.json).

Usage as a module:  from alas_env import child_environment
Usage as a script:  python .local/alas_env.py --print
                    python .local/alas_env.py --exec [--set KEY=VALUE ...] -- -m pytest tests

PYTHONPATH from the file is put in front of any PYTHONPATH already set.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".local"
CONFIG = LOCAL / "alas-env.json"

# Used when alas-env.json is missing or invalid; identical to the file's shipped values.
DEFAULTS = {
    "PATH": "{LOCAL}/env/bin:{LOCAL}/platform-tools:/usr/bin:/bin:/usr/sbin:/sbin",
    "HOME": "{HOME}",
    "MPLCONFIGDIR": "{LOCAL}/matplotlib",
    "PYTHONNOUSERSITE": "1",
    "OMP_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": "2",
    "MXNET_CPU_WORKER_NTHREADS": "1",
    "PYTHONPATH": "{LOCAL}/ocr_hook",
}


def _expand(value):
    return (value.replace("{ROOT}", str(ROOT))
                 .replace("{LOCAL}", str(LOCAL))
                 .replace("{HOME}", str(Path.home())))


def load(warn=None):
    """Return the configured variables, falling back to DEFAULTS with a warning."""
    try:
        data = json.loads(CONFIG.read_text())["env"]
        if not isinstance(data, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise ValueError("'env' must map names to strings")
    except (OSError, ValueError, KeyError, TypeError) as error:
        if warn is not None:
            warn("ALAS: %s unusable (%s); using built-in defaults" % (CONFIG, error))
        data = DEFAULTS
    return {key: _expand(value) for key, value in data.items()}


def child_environment(warn=None, overrides=None):
    environment = os.environ.copy()
    loaded = load(warn)
    if loaded.get("PYTHONPATH") and environment.get("PYTHONPATH"):
        loaded["PYTHONPATH"] = loaded["PYTHONPATH"] + os.pathsep + environment["PYTHONPATH"]
    environment.update(loaded)
    environment.update(overrides or {})
    return environment


def _warn_stderr(message):
    print(message, file=sys.stderr)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--print"]:
        for key, value in load(_warn_stderr).items():
            print("%s=%s" % (key, value))
    elif args[:1] == ["--exec"]:
        rest, overrides = args[1:], {}
        while rest[:1] == ["--set"] and len(rest) > 1 and "=" in rest[1]:
            key, value = rest[1].split("=", 1)
            overrides[key] = value
            rest = rest[2:]
        if rest[:1] == ["--"]:
            rest = rest[1:]
        environment = child_environment(_warn_stderr, overrides)
        python = str(LOCAL / "env/bin/python")
        os.chdir(str(ROOT))
        os.execve(python, [python] + rest, environment)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

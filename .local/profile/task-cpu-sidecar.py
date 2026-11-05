"""Record CPU and memory of a running ALAS on this Mac, without touching ALAS.

Writes two CSV files under .local/profile/out/:
  samples-<start>.csv  every --interval seconds: CPU% and RSS of the ALAS
                       scheduler worker, the whole ALAS process tree, and MuMu.
  tasks-<start>.csv    one row per scheduler task (from log/<date>_alas.txt):
                       worker CPU-seconds, wall seconds and RSS at start/end.

Run with .local/env/bin/python (needs psutil). Stops after --hours.
Start it detached with .local/profile/start-baseline.command.
"""
import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
OUT = LOCAL / "profile" / "out"
PIDFILE = LOCAL / "alas-background.json"
TASK_LINE = re.compile(r"^(\S+ \S+) \| INFO \| Scheduler: (Start|End) task `([^`]+)`")


def gui_process(psutil):
    try:
        saved = json.loads(PIDFILE.read_text())
        process = psutil.Process(saved["pid"])
        if process.create_time() == saved["created"]:
            return process
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def is_spawn_child(process):
    try:
        cmdline = " ".join(process.cmdline())
    except Exception:
        return False
    return "spawn_main" in cmdline and "resource_tracker" not in cmdline


def find_worker(gui, psutil):
    """gui.py -> web server (spawn) -> scheduler worker (spawn); pick the second level."""
    if gui is None:
        return None
    try:
        for child in gui.children(recursive=True):
            parent = child.parent()
            if is_spawn_child(child) and parent is not None and is_spawn_child(parent):
                return child
    except psutil.Error:
        pass
    return None


def tree(gui, psutil):
    if gui is None:
        return []
    try:
        return [gui] + gui.children(recursive=True)
    except psutil.Error:
        return [gui]


def mumu_processes(psutil):
    found = []
    for process in psutil.process_iter(["name"]):
        if "MuMu" in (process.info["name"] or ""):
            found.append(process)
    return found


def cpu_seconds(process):
    times = process.cpu_times()
    return times.user + times.system


class CpuMeter:
    """CPU% between two calls for a changing set of processes."""

    def __init__(self):
        self.last = {}

    def percent(self, processes, elapsed, psutil):
        total, seen = 0.0, {}
        for process in processes:
            try:
                key = (process.pid, process.create_time())
                now = cpu_seconds(process)
            except psutil.Error:
                continue
            seen[key] = now
            if key in self.last:
                total += now - self.last[key]
        self.last.update(seen)
        return 100.0 * total / elapsed if elapsed > 0 else 0.0


def rss_mb(processes, psutil):
    total = 0
    for process in processes:
        try:
            total += process.memory_info().rss
        except psutil.Error:
            pass
    return round(total / 2**20, 1)


def parse_task_lines(lines):
    """Yield (timestamp, 'Start'|'End', task) from ALAS log lines."""
    for line in lines:
        match = TASK_LINE.match(line)
        if match:
            yield match.group(1), match.group(2), match.group(3)


class LogFollower:
    """Follow today's log/<date>_alas.txt, switching files at midnight."""

    def __init__(self, config):
        self.config = config
        self.path, self.offset, self.first = None, 0, True

    def read_new(self):
        path = ROOT / "log" / ("%s_%s.txt" % (datetime.now().strftime("%Y-%m-%d"), self.config))
        if path != self.path:
            # Skip what was logged before the recorder started; read a new day's file from its start.
            self.path = path
            self.offset = path.stat().st_size if (self.first and path.exists()) else 0
            self.first = False
        if not path.exists():
            return []
        with path.open("r", errors="replace") as handle:
            handle.seek(self.offset)
            data = handle.read()
            self.offset = handle.tell()
        return data.splitlines()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--interval", type=float, default=60, help="seconds between samples")
    parser.add_argument("--config", default="alas", help="ALAS config name (log file suffix)")
    args = parser.parse_args()

    import psutil
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    samples_path, tasks_path = OUT / ("samples-%s.csv" % stamp), OUT / ("tasks-%s.csv" % stamp)
    print("Writing %s and %s for %.1f h" % (samples_path, tasks_path, args.hours), flush=True)

    follower = LogFollower(args.config)
    follower.read_new()  # skip what is already in today's log
    meters = {"worker": CpuMeter(), "tree": CpuMeter(), "mumu": CpuMeter()}
    open_tasks = {}
    end = time.monotonic() + args.hours * 3600
    last_sample, last_sample_time = 0.0, time.monotonic()

    with samples_path.open("w", newline="") as sf, tasks_path.open("w", newline="") as tf:
        samples, tasks = csv.writer(sf), csv.writer(tf)
        samples.writerow(["time", "worker_pid", "worker_cpu_pct", "worker_rss_mb",
                          "alas_tree_cpu_pct", "alas_tree_rss_mb", "mumu_cpu_pct", "mumu_rss_mb"])
        tasks.writerow(["task", "start", "end", "wall_s", "worker_pid", "worker_cpu_s",
                        "worker_rss_start_mb", "worker_rss_end_mb"])
        while time.monotonic() < end:
            gui = gui_process(psutil)
            worker = find_worker(gui, psutil)

            for timestamp, kind, task in parse_task_lines(follower.read_new()):
                if worker is None:
                    continue
                try:
                    cpu, rss = cpu_seconds(worker), rss_mb([worker], psutil)
                except psutil.Error:
                    continue
                if kind == "Start":
                    open_tasks[task] = (timestamp, worker.pid, cpu, rss, time.monotonic())
                elif task in open_tasks:
                    started, pid, cpu0, rss0, mono0 = open_tasks.pop(task)
                    if pid == worker.pid:
                        tasks.writerow([task, started, timestamp, round(time.monotonic() - mono0, 1),
                                        pid, round(cpu - cpu0, 2), rss0, rss])
                        tf.flush()

            now = time.monotonic()
            if now - last_sample >= args.interval:
                elapsed = now - last_sample_time
                last_sample, last_sample_time = now, now
                alas, mumu = tree(gui, psutil), mumu_processes(psutil)
                workers = [worker] if worker is not None else []
                samples.writerow([
                    datetime.now().isoformat(timespec="seconds"),
                    worker.pid if worker is not None else "",
                    round(meters["worker"].percent(workers, elapsed, psutil), 1), rss_mb(workers, psutil),
                    round(meters["tree"].percent(alas, elapsed, psutil), 1), rss_mb(alas, psutil),
                    round(meters["mumu"].percent(mumu, elapsed, psutil), 1), rss_mb(mumu, psutil),
                ])
                sf.flush()
            time.sleep(2)
    print("Done.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)

import os
import threading
from multiprocessing import Event, Process

from module.logger import logger
from module.webui.setting import State


def func(ev: threading.Event):
    import argparse
    import asyncio
    import sys

    import uvicorn

    if sys.platform.startswith("win"):
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    State.restart_event = ev

    parser = argparse.ArgumentParser(description="Alas web service")
    parser.add_argument(
        "--host",
        type=str,
        help="Host to listen. Default to WebuiHost in deploy setting",
    )
    parser.add_argument(
        "-p",
        "--port",
        type=int,
        help="Port to listen. Default to WebuiPort in deploy setting",
    )
    parser.add_argument(
        "-k", "--key", type=str, help="Password of alas. No password by default"
    )
    parser.add_argument(
        "--cdn",
        action="store_true",
        help="Use jsdelivr cdn for pywebio static files (css, js). Self host cdn by default.",
    )
    parser.add_argument(
        "--electron", action="store_true", help="Runs by electron client."
    )
    parser.add_argument(
        "--ssl-key", dest="ssl_key", type=str, help="SSL key file path for HTTPS support"
    )
    parser.add_argument(
        "--ssl-cert", type=str, help="SSL certificate file path for HTTPS support"
    )
    parser.add_argument(
        "--run",
        nargs="+",
        type=str,
        help="Run alas by config names on startup",
    )
    args, _ = parser.parse_known_args()

    host = args.host or State.deploy_config.WebuiHost or "0.0.0.0"
    port = args.port or int(State.deploy_config.WebuiPort) or 22267
    ssl_key = args.ssl_key or State.deploy_config.WebuiSSLKey
    ssl_cert = args.ssl_cert or State.deploy_config.WebuiSSLCert
    ssl = ssl_key is not None and ssl_cert is not None
    State.electron = args.electron

    logger.hr("Launcher config")
    logger.attr("Host", host)
    logger.attr("Port", port)
    logger.attr("SSL", ssl)
    logger.attr("Electron", args.electron)
    logger.attr("Reload", ev is not None)

    if State.electron:
        # https://github.com/LmeSzinc/AzurLaneAutoScript/issues/2051
        logger.info("Electron detected, remove log output to stdout")
        from module.logger import console_hdlr
        logger.removeHandler(console_hdlr)

    if ssl_cert is None and ssl_key is not None:
        logger.error("SSL key provided without certificate. Please provide both SSL key and certificate.")
    elif ssl_key is None and ssl_cert is not None:
        logger.error("SSL certificate provided without key. Please provide both SSL key and certificate.")

    if ssl:
        uvicorn.run("module.webui.app:app", host=host, port=port, factory=True, ssl_keyfile=ssl_key, ssl_certfile=ssl_cert)
    else:
        uvicorn.run("module.webui.app:app", host=host, port=port, factory=True)


RESTART_BACKOFF = (10, 30, 60, 120, 300)
RESTART_LIMIT = 5
RESTART_WINDOW = 3600
STOP_TIMEOUT = 20
# Seconds between scans for the web server's descendants. A scan walks every
# process on the machine (about 14 ms on this Mac), so it is not done each second.
DESCENDANT_SCAN_INTERVAL = 30


def resume_running_alas(running="./config/runningalas", reload="./config/reloadalas"):
    """
    Copy config names whose scheduler was running into reloadalas,
    so ProcessManager.restart_processes() resumes them after a restart.
    """
    try:
        with open(running, mode="r") as f:
            names = [line.strip() for line in f.readlines() if line.strip()]
    except FileNotFoundError:
        return []
    if not names:
        return []
    with open(reload, mode="a") as f:
        for name in names:
            f.write(name + "\n")
    logger.info(f"Resume alas after restart: {names}")
    return names


def clear_running_alas(running="./config/runningalas"):
    """
    runningalas may be stale after a normal stop (web server killed without cleanup),
    so it's removed on a fresh launch and only trusted on a watchdog restart.
    """
    try:
        os.remove(running)
    except FileNotFoundError:
        pass


def get_descendants(pid):
    """
    Returns:
        list[psutil.Process]: Alive descendants of pid, empty if unavailable.
    """
    try:
        import psutil
        return psutil.Process(pid).children(recursive=True)
    except Exception:
        return []


def get_group_orphans(since):
    """
    Find what a dead web server left behind without having watched it closely:
    processes in our process group that are neither below nor above us and
    started at or after `since`. A scheduler worker started after the last
    get_descendants() scan is found this way.

    Args:
        since (float): Unix time the web server was started.

    Returns:
        list[psutil.Process]: Empty if unavailable, e.g. no process groups on Windows.
    """
    try:
        import psutil
        me = psutil.Process()
        # Never our own children, ourselves, or whatever launched us
        mine = {proc.pid for proc in me.children(recursive=True) + me.parents()}
        mine.add(me.pid)
        group = os.getpgrp()
        orphans = []
        for proc in psutil.process_iter(["create_time"]):
            created = proc.info["create_time"]
            if proc.pid in mine or created is None or created < since:
                continue
            try:
                if os.getpgid(proc.pid) != group:
                    continue
            except OSError:
                continue
            orphans.append(proc)
        return orphans
    except Exception:
        return []


def kill_orphans(processes):
    """
    Scheduler workers of a dead web server are orphaned and still hold the emulator,
    stop them before resuming, or the same config would run twice.
    """
    try:
        import psutil
    except ImportError:
        return
    alive = []
    for proc in processes:
        try:
            if proc.is_running():
                logger.warning(f"Stop orphan process {proc.pid}")
                proc.terminate()
                alive.append(proc)
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(alive, timeout=STOP_TIMEOUT)
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass


def run_with_reload():
    import signal
    import time

    state = {"should_exit": False}
    restarts = []

    def stop_process(process):
        if process is None or not process.is_alive():
            return
        process.terminate()
        process.join(STOP_TIMEOUT)
        if process.is_alive():
            process.kill()
            process.join(5)

    def on_sigterm(signum, frame):
        logger.info("Received SIGTERM, stopping web server")
        state["should_exit"] = True

    signal.signal(signal.SIGTERM, on_sigterm)
    clear_running_alas()

    while not state["should_exit"]:
        event = Event()
        process = Process(target=func, args=(event,))
        process.start()
        unexpected = False
        descendants = []
        # 1s of slack for clock granularity
        started = time.time() - 1
        ticks = 0
        while not state["should_exit"]:
            try:
                b = event.wait(1)
            except KeyboardInterrupt:
                state["should_exit"] = True
                break
            if b:
                process.kill()
                break
            elif process.is_alive():
                # About one loop per second. Anything started between two scans
                # is picked up by get_group_orphans() if the web server dies.
                if ticks % DESCENDANT_SCAN_INTERVAL == 0:
                    descendants = get_descendants(process.pid) or descendants
                ticks += 1
                continue
            else:
                unexpected = True
                break

        if state["should_exit"]:
            stop_process(process)
            break
        if not unexpected:
            continue

        # Web server exited without a restart request and without being asked to stop
        logger.warning(f"Web server exited unexpectedly, exitcode={process.exitcode}")
        known = {proc.pid for proc in descendants}
        kill_orphans(descendants + [proc for proc in get_group_orphans(started) if proc.pid not in known])
        now = time.time()
        restarts = [t for t in restarts if now - t < RESTART_WINDOW]
        if len(restarts) >= RESTART_LIMIT:
            logger.critical(
                f"Web server restarted {len(restarts)} times within {RESTART_WINDOW}s, give up")
            break
        backoff = RESTART_BACKOFF[min(len(restarts), len(RESTART_BACKOFF) - 1)]
        logger.info(f"Restart web server in {backoff}s")
        deadline = time.time() + backoff
        try:
            while not state["should_exit"] and time.time() < deadline:
                time.sleep(min(1, max(deadline - time.time(), 0)))
        except KeyboardInterrupt:
            state["should_exit"] = True
        if state["should_exit"]:
            break
        restarts.append(time.time())
        resume_running_alas()


if __name__ == "__main__":
    if State.deploy_config.EnableReload:
        run_with_reload()
    else:
        func(None)

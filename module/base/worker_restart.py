from datetime import datetime, time, timedelta

# Exit code of a scheduler worker that asks the web process to start a fresh one.
# A long-lived worker keeps the allocator high-water mark and native memory of
# MXNet/OpenCV, a fresh process returns all of it to the system.
RESTART_EXIT_CODE = 75
RESTART_AFTER = time(4, 30)


def last_restart_point(now: datetime) -> datetime:
    """
    Returns:
        datetime: The latest RESTART_AFTER that is not later than now.
    """
    point = datetime.combine(now.date(), RESTART_AFTER)
    if point > now:
        point -= timedelta(days=1)
    return point


def should_restart_worker(started: datetime, now: datetime = None) -> bool:
    """
    Restart once a day: the worker has lived across a RESTART_AFTER point.

    Args:
        started: When this worker process started.
        now:
    """
    if now is None:
        now = datetime.now()
    return started < last_restart_point(now) <= now


class WorkerRestart(SystemExit):
    def __init__(self):
        super().__init__(RESTART_EXIT_CODE)

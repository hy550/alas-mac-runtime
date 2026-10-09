"""Measure retained overview allocations without launching the ALAS application."""
import argparse
import gc
import json
import time
import tracemalloc

from test_overview_memory import OverviewSession, SOURCE, TaskFixture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', default=str(SOURCE))
    parser.add_argument('--refreshes', type=int, default=500)
    parser.add_argument('--tasks', type=int, default=37)
    parser.add_argument('--no-tracemalloc', action='store_true',
                        help='Measure CPU latency without allocation tracing overhead')
    args = parser.parse_args()
    view = OverviewSession(args.source)
    try:
        def refresh():
            view.config.waiting_task = [TaskFixture('Task' + str(i)) for i in range(args.tasks)]
            view.render()

        refresh()
        gc.collect()
        if not args.no_tracemalloc:
            tracemalloc.start()
        started = time.process_time()
        for _ in range(args.refreshes):
            refresh()
        gc.collect()
        elapsed = time.process_time() - started
        current, peak = (None, None) if args.no_tracemalloc else tracemalloc.get_traced_memory()
        print(json.dumps(dict(refreshes=args.refreshes, tasks=args.tasks,
                              tracing_allocations=not args.no_tracemalloc,
                              callbacks=len(view.session.callbacks),
                              retained_bytes=current, peak_bytes=peak,
                              cpu_seconds=elapsed,
                              cpu_ms_per_refresh=elapsed * 1000 / args.refreshes)))
    finally:
        view.close()


if __name__ == '__main__':
    main()

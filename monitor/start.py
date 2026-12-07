#!/usr/bin/env python3
"""Run monitor.py, api.py and bot.py; exit as soon as any of them exits.

The container's restart policy then brings all three back, so a crashed
API (or bot/monitor) can't die silently while the others keep it "running".
"""

import signal
import subprocess
import sys
import time

SCRIPTS = ("monitor.py", "api.py", "bot.py")


def main(scripts=SCRIPTS, poll=1.0):
    procs = [subprocess.Popen([sys.executable, "-u", s]) for s in scripts]

    def stop(*_):
        for p in procs:
            if p.poll() is None:
                p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while True:
        for script, p in zip(scripts, procs):
            rc = p.poll()
            if rc is not None:
                print(f"start.py: {script} exited with {rc}; stopping container", flush=True)
                for other in procs:
                    if other.poll() is None:
                        other.terminate()
                return 1
        time.sleep(poll)


if __name__ == "__main__":
    sys.exit(main())

"""Run a named unittest group under an external time and RSS watchdog on POSIX."""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mib", type=int, default=1024, help="worker resident memory limit in MiB")
    parser.add_argument("--seconds", type=int, default=300, help="wall clock limit for the group")
    parser.add_argument("--discover", action="store_true", help="discover the full tests directory")
    parser.add_argument("tests", nargs="*", help="test module or dotted test name")
    args = parser.parse_args()
    if args.discover == bool(args.tests):
        parser.error("choose --discover or named tests")
    if os.name != "posix" or min(args.mib, args.seconds) <= 0:
        parser.error("requires POSIX and positive limits")

    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root / "tests"), env.get("PYTHONPATH"))))
    # Verbose unittest prints the test name before it enters a possible hang.
    selection = ["discover", "-v", "-s", "tests"] if args.discover else ["-v", *args.tests]
    cmd = [sys.executable, "-B", "-m", "unittest", *selection]
    deadline = time.monotonic() + args.seconds
    worker = subprocess.Popen(cmd, cwd=root, env=env, start_new_session=True)
    try:
        while worker.poll() is None:
            sample = subprocess.run(["ps", "-o", "rss=", "-p", str(worker.pid)],
                                    capture_output=True, timeout=2)
            if worker.poll() is not None:
                break
            if not sample.stdout.strip().isdigit():
                raise RuntimeError("Cannot measure the test worker's resident memory")
            if int(sample.stdout) >= args.mib * 1024:
                print(f"Stopping test group at --mib {args.mib}", file=sys.stderr)
                return 124
            if time.monotonic() >= deadline:
                print(f"Stopping test group at --seconds {args.seconds}", file=sys.stderr)
                return 124
            time.sleep(0.1)
        return worker.returncode
    finally:
        if worker.poll() is None:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()


if __name__ == "__main__":
    sys.exit(main())

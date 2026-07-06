import subprocess
import sys
import os
import time
from pathlib import Path
from watchfiles import watch


WATCH_DIR = Path(__file__).parent
LOCK_FILE = WATCH_DIR / ".bot.lock"


def acquire_lock():
    if LOCK_FILE.exists():
        old_pid = LOCK_FILE.read_text().strip()
        try:
            # Check if that process is still alive
            os.kill(int(old_pid), 0)
            print(f"[watcher] Already running (PID {old_pid}). Stop it first.")
            sys.exit(1)
        except (ProcessLookupError, ValueError, SystemError, OSError):
            pass  # Process is gone, stale lock
    LOCK_FILE.write_text(str(os.getpid()))


def release_lock():
    LOCK_FILE.unlink(missing_ok=True)


def start():
    return subprocess.Popen([sys.executable, "bot.py"])


def main():
    acquire_lock()
    print(f"[watcher] Starting bot (PID {os.getpid()})...")
    proc = start()
    try:
        for changes in watch(WATCH_DIR, watch_filter=lambda _, p: p.endswith(".py")):
            print(f"\n[watcher] Changed: {[str(c[1]) for c in changes]}")
            print("[watcher] Restarting bot...")
            proc.terminate()
            proc.wait()
            time.sleep(7)
            proc = start()
    except KeyboardInterrupt:
        print("\n[watcher] Stopping...")
        proc.terminate()
        proc.wait()
    finally:
        release_lock()


if __name__ == "__main__":
    main()

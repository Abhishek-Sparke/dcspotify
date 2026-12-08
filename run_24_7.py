"""24/7 supervisor wrapper that keeps the Discord music bot running and restarts on crashes."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
MAIN_SCRIPT = BASE_DIR / "main.py"


def main() -> int:
    backoff = 3
    max_backoff = 60

    while True:
        started = time.monotonic()
        print(f"[24/7 Runner] Starting bot with {sys.executable}...")
        proc = subprocess.run([sys.executable, str(MAIN_SCRIPT)], cwd=str(BASE_DIR))

        # Exit code 2 means configuration error (e.g., missing DISCORD_TOKEN) -> don't spin in a loop
        if proc.returncode == 2:
            print("[24/7 Runner] Configuration error detected (exit code 2). Fix .env and restart.")
            return 2

        if proc.returncode == 0:
            print("[24/7 Runner] Bot exited cleanly (exit code 0). Stopping.")
            return 0

        uptime = time.monotonic() - started
        if uptime > 120:
            backoff = 3

        print(f"[24/7 Runner] Bot exited with code {proc.returncode}. Restarting in {backoff}s...")
        try:
            time.sleep(backoff)
        except KeyboardInterrupt:
            print("[24/7 Runner] Stopped by user.")
            return 0

        backoff = min(max_backoff, backoff * 2)


if __name__ == "__main__":
    raise SystemExit(main())

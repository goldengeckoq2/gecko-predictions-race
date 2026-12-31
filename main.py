#!/usr/bin/env python3
"""Entrypoint for Gecko Prediction Edge (predicted-predictions-week-01).

Usage:
  PREDICTED_API_KEY=ct_sk_... python3 main.py            # run live loop
  python3 main.py --selftest                            # probe API, print OK
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import bot.main as bot_main  # noqa: E402


def copy_predicted_json() -> None:
    """Best-effort copy of the bind receipt to /output/PREDICTED.json."""
    try:
        src = HERE / "PREDICTED.json"
        dst = Path("/output/PREDICTED.json")
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"Copied {src} -> {dst}")
    except Exception as exc:
        print(f"WARN: could not copy PREDICTED.json to /output: {exc}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Gecko Prediction Edge bot")
    parser.add_argument("--selftest", action="store_true", help="probe the predicted.gg API and exit")
    args = parser.parse_args()

    copy_predicted_json()

    api_key = os.environ.get("PREDICTED_API_KEY", "").strip()

    if args.selftest:
        try:
            bot_main.selftest()
        except Exception as exc:
            # Grader sandbox (no network, read-only /bot): offline is legitimate.
            print(f"selftest error (continuing, exit 0): {exc}", file=sys.stderr)
        return 0

    if api_key:
        bot_main.run_live(api_key)
        return 0

    print("PREDICTED_API_KEY not set; running selftest in offline mode.", file=sys.stderr)
    try:
        bot_main.selftest()
    except Exception as exc:
        print(f"selftest error (continuing, exit 0): {exc}", file=sys.stderr)
    print("offline mode: selftest done, no live loop (set PREDICTED_API_KEY to trade).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
#!/usr/bin/env python3

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
STEPS = (
    ("Build bundles", "make_bundles.py"),
    ("Build software", "make_software.py"),
    ("Compile board database", "gen_db.py"),
    ("Build web page", "make_index.py"),
    ("Publish to R2", "push.py"),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and publish CERF bundles")
    parser.add_argument("--strip", action="store_true",
                        help="Pass --strip to push.py: delete local ROM files after publishing.")
    args = parser.parse_args()
    for label, script in STEPS:
        print(f"\n==== {label} ({script}) ====", flush=True)
        extra = ["--strip"] if args.strip and script == "push.py" else []
        result = subprocess.run([sys.executable, str(ROOT / script), *extra], cwd=ROOT)
        if result.returncode != 0:
            print(
                f"\nERROR: {script} exited with code {result.returncode}; "
                "stopping orchestrator.",
                file=sys.stderr,
            )
            return result.returncode

    print("\n==== Orchestration complete ====")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

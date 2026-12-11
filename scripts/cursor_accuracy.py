"""Measure how accurately DeskAgent's cursor lands on this PC (every monitor, real display scaling).

Run from the project folder, with the virtual environment active:
    python scripts\\cursor_accuracy.py

It MOVES THE REAL MOUSE (it never clicks or types). Don't touch the mouse while it runs (about a minute);
press Ctrl+C to stop. It prints the error in pixels for each point and a summary per monitor.
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deskagent.computer.windows import create_desktop  # noqa: E402
from deskagent.core.cancellation import CancellationToken  # noqa: E402
from deskagent.humanspeed.motion import CursorMissed, HumanInput  # noqa: E402
from deskagent.humanspeed.params import SpeedParams  # noqa: E402


def points_for(rect, per_side: int, margin: int = 40):
    left, top, right, bottom = rect
    xs = [left + margin + i * (right - left - 2 * margin) // (per_side - 1) for i in range(per_side)]
    ys = [top + margin + i * (bottom - top - 2 * margin) // (per_side - 1) for i in range(per_side)]
    return [(x, y) for y in ys for x in xs]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--grid", type=int, default=4, help="points per side on each monitor (default 4 → 16)")
    parser.add_argument("--yes", action="store_true", help="start without the confirmation question")
    args = parser.parse_args()
    desktop = create_desktop()
    if desktop is None:
        print("Desktop control is not available here (this must run on Windows).")
        return 2
    monitors = desktop.monitors()
    print("Monitors found:")
    for m in monitors:
        left, top, right, bottom = m.rect
        print(f"  #{m.index}{' (main)' if m.primary else ''}: {right - left}×{bottom - top} at ({left}, {top})")
    if not args.yes and input("\nThis will move your mouse for about a minute. Start? [y/N] ").strip().lower() != "y":
        return 1
    start = desktop.cursor()
    human = HumanInput(desktop, SpeedParams(30, 20, 20), CancellationToken(), rng=random.Random(7))
    worst_overall, failures = 0.0, 0
    try:
        for m in monitors:
            errors = []
            print(f"\nMonitor #{m.index}:")
            for x, y in points_for(m.rect, max(2, args.grid)):
                try:
                    human.move(x, y)
                    error = human.last_error or 0.0
                except CursorMissed as exc:
                    error = human.last_error or float("nan")
                    failures += 1
                    print(f"  ({x:>6}, {y:>6})  MISSED  {exc}")
                    continue
                errors.append(error)
                print(f"  ({x:>6}, {y:>6})  error {error:.1f} px")
            if errors:
                worst = max(errors)
                worst_overall = max(worst_overall, worst)
                print(f"  → average {statistics.mean(errors):.1f} px, worst {worst:.1f} px, "
                      f"{len(errors)} point(s) reached")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        desktop.move_to(*start)
    print(f"\nRESULT: worst error {worst_overall:.1f} px, {failures} point(s) missed.")
    print("PASS" if failures == 0 and worst_overall <= 2 else "PROBLEM: send this whole output to Claude.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Summarise how fast Nebula responds, from %LOCALAPPDATA%\\Proton\\logs\\timings.jsonl.

    python scripts\\timing_report.py            # everything
    python scripts\\timing_report.py --days 1   # just the last day

"first word" is the delay you feel: from when you stop talking to when Nebula starts speaking.
"""
import argparse
import json
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from proton.config import load_settings  # noqa: E402


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=None)
    args = ap.parse_args()
    path = load_settings().logs_dir / "timings.jsonl"
    if not path.exists():
        print(f"No timings yet ({path}). Talk to Nebula first.")
        return 0
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.days:
        since = datetime.now() - timedelta(days=args.days)
        rows = [r for r in rows if datetime.fromisoformat(r["at"]) >= since]
    if not rows:
        print("No timings in that period.")
        return 0
    print(f"{len(rows)} requests\n")
    print(f"{'kind':10} {'count':>5}  {'first word median':>17}  {'p90':>6}  {'stt median':>10}  {'understand median':>17}")
    for kind in sorted({r["kind"] for r in rows}) + ["ALL"]:
        group = rows if kind == "ALL" else [r for r in rows if r["kind"] == kind]
        fw = [r["first_word"] for r in group if r.get("first_word") is not None]
        stt = [r["stt"] for r in group if r.get("stt")]
        und = [r["understand"] for r in group if r.get("understand") is not None]
        med = lambda v: f"{statistics.median(v):.2f}s" if v else "-"  # noqa: E731
        print(f"{kind:10} {len(group):5}  {med(fw):>17}  {(f'{pct(fw, 90):.2f}s' if fw else '-'):>6}  "
              f"{med(stt):>10}  {med(und):>17}")
    slow = sorted((r for r in rows if r.get("first_word") is not None), key=lambda r: -r["first_word"])[:5]
    if slow:
        print("\nslowest:")
        for r in slow:
            print(f"  {r['first_word']:5.2f}s  [{r['kind']}] {r['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
mlb_tonight.py — CLI entry point.

Pulls tonight's MLB slate from all configured sources and writes:
  mlb_tonight_<YYYY-MM-DD>.csv      one wide row per game (~70 columns)
  mlb_tonight_<YYYY-MM-DD>.json     same data as JSON (nested), for tooling
  mlb_tonight_<YYYY-MM-DD>_xref.log only if there were any source warnings

Run:  python mlb_tonight.py [YYYY-MM-DD]
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import date

from sources import mlb_statsapi as mlb
from slate import SlateOptions, all_columns, build_slate


def _parse_target(argv: list[str]) -> date:
    if len(argv) > 1 and argv[1]:
        return date.fromisoformat(argv[1])
    return mlb.eastern_today()


def main() -> int:
    target = _parse_target(sys.argv)
    print(f"Pulling MLB slate for {target} (ET)...")

    opts = SlateOptions(target=target)
    try:
        records, log, slate_meta = build_slate(opts, progress=lambda msg: print(f"  {msg}"))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not records:
        print("No games scheduled.")
        return 0

    cols = all_columns()

    csv_path = f"mlb_tonight_{target.isoformat()}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(cols)
        for r in records:
            writer.writerow([_csv_cell(r.get(c)) for c in cols])
    print(f"Wrote {csv_path}")

    json_path = f"mlb_tonight_{target.isoformat()}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"games": records, "slate_meta": slate_meta}, f, indent=2, default=str)
    print(f"Wrote {json_path}")

    if log:
        log_path = f"mlb_tonight_{target.isoformat()}_xref.log"
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
        print(f"Wrote {log_path}  ({len(log)} note(s))")

    return 0


def _csv_cell(v):
    if v is None:
        return ""
    return v


if __name__ == "__main__":
    sys.exit(main())

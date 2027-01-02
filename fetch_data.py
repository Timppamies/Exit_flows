"""Fetch all ENTSOG series of this app and store them in data/entsog_daily.csv.

Run every evening by GitHub Actions (.github/workflows/update-data.yml), so the
app can read the data from the repository instead of waiting for the API.
The whole period is fetched every time, so ENTSOG's revisions are picked up too.

Usage:  python fetch_data.py
"""
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from entsog import fetch_series, fetch_start, series_keys

DATA_DIR = Path(__file__).parent / "data"
OUT = DATA_DIR / "entsog_daily.csv"
META = DATA_DIR / "entsog_meta.json"
# Refuse to overwrite if the new file is much shorter than the old one
# (a sign of an incomplete API response).
MIN_SHARE_OF_OLD = 0.95
RETRY_ROUNDS = 4      # first try + 3 retries
RETRY_PAUSE_S = 120   # pause between rounds


def main():
    today = date.today()
    start = fetch_start(today)
    rows, dupes = [], 0
    # ENTSOG sometimes answers with short server errors (HTTP 502/504), so
    # series that fail are retried in later rounds after a pause.
    pending, errors = series_keys(), {}
    for round_no in range(1, RETRY_ROUNDS + 1):
        if round_no > 1:
            print(f"Retrying {len(pending)} series in {RETRY_PAUSE_S} s "
                  f"(round {round_no}/{RETRY_ROUNDS})", flush=True)
            time.sleep(RETRY_PAUSE_S)
        still = []
        for op, pt, d in pending:
            try:
                r = fetch_series(op, pt, d, start.isoformat(), today.isoformat())
            except Exception as e:
                errors[(op, pt, d)] = str(e)
                still.append((op, pt, d))
                continue
            if not r["days"]:
                # A whole series without data is an error (for example a
                # changed point key), not just a day that is not published yet.
                errors[(op, pt, d)] = "no data at all"
                still.append((op, pt, d))
                continue
            dupes += r["dupes"]
            rows += [(day, op, pt, d, v) for day, v in r["days"].items()]
            print(f"{op} {pt} {d}: {len(r['days'])} days", flush=True)
        pending = still
        if not pending:
            break
    cols = ["day", "operator", "point", "direction", "kwh"]
    if not rows:
        sys.exit("ENTSOG returned no data; keeping the old file.")
    old = pd.read_csv(OUT, dtype={"day": str}) if OUT.exists() else None

    # A series that still fails after the retries keeps its stored rows, so
    # one bad series does not stop the others from updating. A series with
    # nothing stored (for example a new one) still fails the run.
    df = pd.DataFrame(rows, columns=cols)
    kept, failed = [], []
    for op, pt, d in pending:
        stored = None
        if old is not None:
            stored = old[(old["operator"] == op) & (old["point"] == pt)
                         & (old["direction"] == d)]
        if stored is not None and not stored.empty:
            df = pd.concat([df, stored[cols]], ignore_index=True)
            kept.append(f"{op} {pt} {d} ({errors[(op, pt, d)]})")
        else:
            failed.append(f"{op} {pt} {d}: {errors[(op, pt, d)]}")
    if failed:
        sys.exit("Failed series with no stored data, keeping the old file:\n"
                 + "\n".join(failed))
    if kept:
        # Shown as a warning on the run, which still succeeds.
        print("::warning::Kept the stored data for series that failed: "
              + "; ".join(kept))

    df = df.sort_values(["operator", "point", "direction", "day"])
    if old is not None:
        # Compare only the period fetched now: at the turn of the year the
        # start moves forward and the oldest year is dropped on purpose.
        old_same = old[old["day"] >= start.isoformat()]
        if len(df) < MIN_SHARE_OF_OLD * len(old_same):
            sys.exit(f"Only {len(df)} rows fetched vs {len(old_same)} stored "
                     f"from {start}; keeping the old file.")

    DATA_DIR.mkdir(exist_ok=True)
    df.to_csv(OUT, index=False)
    META.write_text(json.dumps({
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "start": start.isoformat(),
        "dupes": dupes,
    }, indent=2) + "\n")
    print(f"Wrote {len(df)} rows ({df['day'].min()} - {df['day'].max()}) to {OUT}")


if __name__ == "__main__":
    main()

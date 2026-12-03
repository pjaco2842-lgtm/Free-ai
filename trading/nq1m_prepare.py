#!/usr/bin/env python3
"""Rebuild data/nq1m/*.csv from the MIT-licensed 1-minute NQ dataset.

`nq_lab.py` reads plain CSVs so that the research stays stdlib-only, but the source
files are parquet. This is the one step that needs a third-party library, and it is
kept out of the analysis on purpose:

    python3 -m venv /tmp/pq && /tmp/pq/bin/pip install pyarrow
    /tmp/pq/bin/python nq1m_prepare.py          # downloads + converts 2015-2025

Set NQ1M_VENV to that interpreter if it lives somewhere else. Roughly 45 MB
downloaded and 300 MB written; both are gitignored (see trading/.gitignore).

Source: https://huggingface.co/datasets/mdelcristo/NQ-F_1min_OHLCV_Parquet
Timestamps in the source are UTC and stay UTC here; nq_lab.py converts to New York.
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "nq1m"
BASE = ("https://huggingface.co/datasets/mdelcristo/NQ-F_1min_OHLCV_Parquet"
        "/resolve/main/NQ_1min_{year}.parquet")
YEARS = range(2015, 2026)


def convert(year: int) -> None:
    import pyarrow.parquet as pq

    src = OUT / f"NQ_1min_{year}.parquet"
    dst = OUT / f"NQ_1min_{year}.csv"
    table = pq.read_table(src)
    stamps = table.column("timestamp").to_pylist()
    cols = {name: table.column(name).to_pylist()
            for name in ("open", "high", "low", "close", "volume")}
    with open(dst, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["date", "open", "high", "low", "close", "volume"])
        for i, stamp in enumerate(stamps):
            writer.writerow([stamp.strftime("%Y-%m-%d %H:%M")]
                            + [cols[name][i] for name in
                               ("open", "high", "low", "close", "volume")])
    print(f"{year}: {len(stamps):>7} bars -> {dst.name}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for year in YEARS:
        dst = OUT / f"NQ_1min_{year}.csv"
        if dst.exists():
            print(f"{year}: already converted")
            continue
        src = OUT / f"NQ_1min_{year}.parquet"
        if not src.exists():
            url = BASE.format(year=year)
            print(f"{year}: downloading {url}")
            subprocess.run(["curl", "-sL", "-o", str(src), url], check=True)
        try:
            convert(year)
        except ImportError:
            venv = os.environ.get("NQ1M_VENV")
            if venv and Path(venv).exists() and sys.executable != venv:
                print(f"re-running with {venv}")
                subprocess.run([venv, str(Path(__file__).resolve())], check=True)
                return
            print("pyarrow is missing. Run: python3 -m venv /tmp/pq && "
                  "/tmp/pq/bin/pip install pyarrow, then "
                  "/tmp/pq/bin/python nq1m_prepare.py")
            return


if __name__ == "__main__":
    main()

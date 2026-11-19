"""Fetch only the predeclared development months of public HistData tick history."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fx_talanta.research.acquisition import download


def main(root):
    months = [
        f"{year}{month:02}"
        for year in (2024, 2025)
        for month in range(1, 13)
        if (year, month) <= (2025, 9)
    ]

    def fetch(item):
        symbol, month = item
        destination = root / "cache" / f"{symbol}-{month}.zip"
        for attempt in range(3):
            try:
                receipt = download(symbol, month, destination, max_archive=64 * 1024 * 1024)
                print(json.dumps(receipt), flush=True)
                return
            except Exception as exc:
                print(f"{symbol} {month}: {type(exc).__name__}: {exc}", flush=True)
                if attempt == 2:
                    raise
                time.sleep(3 + 2 * attempt)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fetch, [(s, m) for m in months for s in ("EURUSD", "USDJPY")]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    main(parser.parse_args().root)

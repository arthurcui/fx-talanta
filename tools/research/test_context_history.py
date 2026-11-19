import csv
import gzip
import json
from zipfile import ZipFile

import pytest

from fx_talanta.research.acquisition import download
from tools.research.discovery_extract import sha
from tools.research.prepare_context_history import prepare_symbol


def archive_tick_rows(cache, month, rows):
    archive = cache / f"EURUSD-{month}.zip"
    with ZipFile(archive, "w") as target:
        target.writestr(f"DAT_ASCII_EURUSD_T_{month}.csv", "\n".join(rows) + "\n")
    receipt = dict(
        month=month,
        symbol="EURUSD",
        sha256=sha(archive),
        bytes=archive.stat().st_size,
        source_url="fixture",
    )
    archive.with_suffix(".json").write_text(json.dumps(receipt))


def test_download_cache_respects_request_limit(tmp_path):
    archive_tick_rows(tmp_path, "202401", ["20240102 000000000,1.20,1.21,0"])
    source = tmp_path / "EURUSD-202401.zip"
    with pytest.raises(ValueError, match="cached archive exceeds"):
        download("EURUSD", "202401", source, max_archive=1)
    with pytest.raises(ValueError, match="invalid historical archive byte bound"):
        download("EURUSD", "202401", source, max_archive=2**30)


def test_cut_before_price_parsing_and_stable_ties(tmp_path):
    rows = [
        "20250930 183000000,1.20,1.21,0",
        "20250930 184501000,1.21,1.22,0",
        "20250930 184500000,1.22,1.23,0",
        "20250930 184501000,1.23,1.24,0",
        "20250930 185959749,1.21,1.22,0",
        "20250930 190000000,WITHHELD,WITHHELD,WITHHELD",
    ]
    archive_tick_rows(tmp_path, "202509", rows)
    out = prepare_symbol(tmp_path, tmp_path, "EURUSD", ["202509"])
    assert out["ticks"] == 5 and out["boundary_rows_skipped_before_prices"] == 1
    assert out["timestamp_reversals_stably_sorted"] == 1
    with gzip.open(tmp_path / "EURUSD-minutes.csv.gz", "rt") as f:
        minute = next(r for r in csv.DictReader(f) if r["rows"] == "3")
    assert float(minute["bid"]) == 1.23 and float(minute["ask"]) == 1.24
    assert float(minute["mid_low"]) == pytest.approx(1.215)


def test_source_month_join_stitches_path_and_exit(tmp_path):
    # Quarter-hour ending 05:00 UTC uses previous local month until 04:59:59.749.
    old = [f"20240131 2345{i:02}000,1.20,1.21,0" for i in (0, 5)]
    old += [
        f"20240131 23{m:02}01000,{1.20 if m % 2 == 0 else 1.21:.2f},1.22,0" for m in range(46, 60)
    ]
    old += ["20240131 235959749,1.21,1.22,0", "20240131 235959750,1.23,1.24,0"]
    new = ["20240201 000000000,1.24,1.25,0", "20240201 001501000,1.24,1.25,0"]
    archive_tick_rows(tmp_path, "202401", old)
    archive_tick_rows(tmp_path, "202402", new)
    prepare_symbol(tmp_path, tmp_path, "EURUSD", ["202401", "202402"])
    with gzip.open(tmp_path / "EURUSD-path.csv.gz", "rt") as stream:
        valid = next(r for r in csv.DictReader(stream) if r["state"] == "valid")
    assert int(valid["quotes"]) == 17
    with gzip.open(tmp_path / "EURUSD-minutes.csv.gz", "rt") as stream:
        boundary = next(r for r in csv.DictReader(stream) if r["at_ms"] == valid["at_ms"])
    assert int(boundary["exit_first_ms"]) == int(boundary["at_ms"])
    assert float(boundary["exit_bid"]) == 1.24

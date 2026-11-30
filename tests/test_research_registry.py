"""Registration, verification and holdout sealing for M1 research datasets."""

import json
from datetime import UTC, date, datetime

import pytest

from fx_talanta.research import m1, registry
from tools.research import synthetic_history

BOUNDS = {"start": "2024-01-01", "development_end": "2024-02-01", "validation_end": "2024-02-15"}


@pytest.fixture(scope="module")
def data_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("history")
    synthetic_history.write(root, date(2024, 1, 1), date(2024, 2, 29))
    return root


def test_registration_is_deterministic_and_idempotent(data_root, tmp_path):
    body, folder = registry.register(data_root, tmp_path, BOUNDS)
    again, same = registry.register(data_root, tmp_path, BOUNDS)
    assert body == again and folder == same
    assert body["periods"]["holdout"] == ["2024-02-15", "2024-03-01"]
    assert set(body["symbols"]) == {"EURUSD", "USDJPY"}
    other, _ = registry.register(data_root, tmp_path, {**BOUNDS, "validation_end": "2024-02-20"})
    assert other["dataset_id"] != body["dataset_id"]


def test_rejects_uncovered_or_unordered_windows(data_root):
    with pytest.raises(ValueError, match="does not cover"):
        registry.build(data_root, {**BOUNDS, "start": "2023-12-01"})
    with pytest.raises(ValueError, match="strictly increasing"):
        registry.build(data_root, {**BOUNDS, "validation_end": "2024-01-15"})


def test_periods_load_without_holdout_rows(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    series, start, end = reg.series("EURUSD", "development")
    assert series.minute[0] >= start and series.minute[-1] < end
    validation, vstart, vend = reg.series("EURUSD", "validation", warmup_days=5)
    assert validation.minute[0] < vstart <= validation.minute[-1] < vend
    holdout_start = registry.epoch("2024-02-15")
    assert all(m < holdout_start for m in validation.minute)
    assert list((folder / "cache").iterdir())  # binary cache written
    cached, _, _ = reg.series("EURUSD", "development")
    assert cached.minute == series.minute and cached.ask_close == series.ask_close


def test_holdout_is_sealed_and_single_use_per_candidate(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    with pytest.raises(registry.HoldoutSealed):
        reg.series("USDJPY", "holdout")
    access = registry.HoldoutAccess("a" * 64, "final assessment")
    series, start, _ = reg.series("USDJPY", "holdout", holdout_access=access)
    assert series.minute[0] >= start
    with pytest.raises(registry.HoldoutSealed, match="already used"):
        reg.series("USDJPY", "holdout", holdout_access=access)
    log = [json.loads(x) for x in (folder / "holdout-access.jsonl").read_text().splitlines()]
    assert [e["candidate_sha256"] for e in log] == ["a" * 64]
    with pytest.raises(ValueError):
        registry.HoldoutAccess("short", "x")


def test_tampering_is_detected(data_root, tmp_path):
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(data_root, copy)
    _, folder = registry.register(copy, tmp_path / "reg", BOUNDS)
    target = copy / "synthetic/EURUSD/2024-01.csv.gz"
    raw = bytearray(target.read_bytes())
    raw[-1] ^= 0xFF
    target.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="hash mismatch"):
        registry.Registered(folder, copy).series("EURUSD", "development")
    edited = json.loads((folder / "registration.json").read_text())
    edited["boundaries"]["start"] = "2024-01-02"
    (folder / "registration.json").write_text(json.dumps(edited))
    with pytest.raises(ValueError, match="dataset id"):
        registry.Registered(folder, copy)


def test_resample_buckets_are_causal_bid_bars(data_root):
    manifest = m1.read_manifest(data_root)
    files = {k: v for k, v in manifest["files"].items() if v["symbol"] == "EURUSD"}
    series = m1.load(data_root, "EURUSD", files)
    bars = m1.resample(series, 15)
    first_close = bars.close_at[0]
    rows = [i for i in range(len(series)) if series.minute[i] < first_close]
    assert bars.open[0] == series.bid_open[rows[0]]
    assert bars.close[0] == series.bid_close[rows[-1]]
    assert bars.high[0] == max(series.bid_high[i] for i in rows)
    assert all(c % 900 == 0 for c in bars.close_at)
    sunday_open = datetime.fromtimestamp(series.minute[0], UTC)
    assert sunday_open.weekday() in {0, 6}


def test_quality_report_counts_without_listing_holdout_prices(data_root, tmp_path):
    from fx_talanta.research import quality

    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    report = quality.build(reg)
    dev = report["symbols"]["EURUSD"]["development"]
    assert dev["minutes"] > 20_000
    assert dev["gaps"]["weekend"] >= 3
    assert dev["spreads"]["by_utc_hour"][21]["p50"] > dev["spreads"]["by_utc_hour"][12]["p50"]
    assert dev["spreads"]["non_positive"] == 0
    assert "largest" in dev["jumps"]
    assert "largest" not in report["symbols"]["EURUSD"]["holdout"]["jumps"]
    assert not (folder / "holdout-access.jsonl").exists()
    assert "EURUSD | holdout" in quality.markdown(report)


def test_load_orders_mixed_source_files_by_date(data_root, tmp_path):
    """A gap filled from a second source must load in time order, not key order."""
    import shutil

    copy = tmp_path / "mixed"
    shutil.copytree(data_root, copy)
    manifest = json.loads((copy / "manifest.json").read_text())
    old, new = "synthetic/EURUSD/2024-02.csv.gz", "a-fill/EURUSD/2024-02.csv.gz"
    (copy / new).parent.mkdir(parents=True)
    (copy / old).rename(copy / new)
    manifest["files"][new] = {**manifest["files"].pop(old), "source": "a-fill"}
    (copy / "manifest.json").write_text(json.dumps(manifest))
    files = json.loads((data_root / "manifest.json").read_text())["files"]
    original = m1.load(data_root, "EURUSD", files)
    mixed = m1.load(copy, "EURUSD", manifest["files"])
    assert mixed.minute == original.minute

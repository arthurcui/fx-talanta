import csv
import gzip

import pytest

from tools.research.context_walk_forward import (
    assign_partition,
    feature_names,
    matched_features,
    validate_segment,
    validate_timestamps,
)


def test_chop_reverses_its_adjustment_with_the_return_and_missing_context_excludes_both():
    def build(raw):
        return matched_features(
            {"x": [1, 0.5, raw, *([0] * 16)]}, [0.1, 0.9], {"holiday": 1}, ["holiday"]
        )[0]

    assert build(2)[21:] == pytest.approx([0.8, 1, 2])
    assert build(-2)[21:] == pytest.approx([-0.8, 1, -2])
    assert len(build(2)) == len(feature_names(["holiday"]))
    assert matched_features({"x": []}, [0.1, 0.9], None, ["holiday"]) == (None, "missing_context")


def test_endpoint_allowance_strictly_purged_even_on_exact_boundary():
    bounds = [0, 100, 150, 250]
    assert assign_partition({"at": 98, "end": 99}, bounds) == "fit"
    assert assign_partition({"at": 98, "end": 100}, bounds) is None
    assert assign_partition({"at": 100, "end": 103}, bounds) == "selection"
    assert assign_partition({"at": 150, "end": 250}, bounds) is None


def test_protected_endpoint_rejected_before_price_decode(tmp_path):
    f = tmp_path / "minute.gz"
    with gzip.open(f, "wt", newline="") as out:
        w = csv.writer(out)
        w.writerow(["at_ms", "last_ms", "exit_first_ms", "bid"])
        w.writerow([60000, 59000, 60001, "never-decode-this-quote"])
    with pytest.raises(ValueError, match="observed quote outside"):
        validate_timestamps(f, "minute", 0, 60000)


@pytest.mark.parametrize("key", ["historical_holdout", "holdout"])
def test_reservations_protected_by_interval_intersection(key):
    p = {
        "segments": {
            "development": {"start": "2025-01-01T00:00:00Z", "end": "2025-03-01T00:00:00Z"}
        },
        "holdout": {"start": "2027-01-01T00:00:00Z", "end": "2027-04-01T00:00:00Z"},
        "historical_holdout": {"start": "2025-10-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"},
    }
    validate_segment(p, "development")
    p[key]["start"] = "2025-02-01T00:00:00Z"
    with pytest.raises(ValueError, match="overlaps"):
        validate_segment(p, "development")

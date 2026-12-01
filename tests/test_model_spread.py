"""Modeled spreads for history whose broker stored spread=0."""

import hashlib
import json
from datetime import UTC, date, datetime

import pytest

from fx_talanta.research import m1
from tools.research import fetch_history as fh
from tools.research import model_spread as ms
from tools.research import synthetic_history


@pytest.fixture()
def zeroed(tmp_path):
    """Synthetic Jan-Feb 2024 where January's ask equals bid (spread lost)."""
    root = tmp_path / "src"
    synthetic_history.write(root, date(2024, 1, 1), date(2024, 2, 29))
    manifest = json.loads((root / "manifest.json").read_text())
    for key, entry in manifest["files"].items():
        if entry["first_day"].startswith("2024-01"):
            rows = [(*map(int, r[:5]), *map(int, r[1:5]), *r[9:]) for r in ms.read_rows(root / key)]
            payload = fh.encode(rows)
            (root / key).write_bytes(payload)
            entry["sha256"] = hashlib.sha256(payload).hexdigest()
    (root / "manifest.json").write_text(json.dumps(manifest))
    return root, manifest


def test_models_only_lost_spreads_from_the_profile_window(zeroed, tmp_path):
    src, manifest = zeroed
    out = tmp_path / "out"
    derived = ms.derive(src, out, "synthetic", "2024-02-01", "2024-02-01", "2024-03-01")
    m1.verify_files(out, derived)  # every hash in the new manifest matches
    points = derived["derived_from"]["profile_points"]
    for key, entry in derived["files"].items():
        if entry["first_day"].startswith("2024-01"):
            assert entry["ask_basis"] == ms.MODELED_ASK and entry["modeled_rows"] == entry["rows"]
            for row in ms.read_rows(out / key):
                hour = datetime.fromtimestamp(int(row[0]), UTC).hour
                spread = points[entry["symbol"]][hour]
                ask, bid = row[5:9], row[1:5]
                assert [int(a) - int(b) for a, b in zip(ask, bid, strict=True)] == [spread] * 4
        else:
            assert (out / key).read_bytes() == (src / key).read_bytes()
            assert entry == manifest["files"][key]
    # Rollover hours are wider in the synthetic data, and the profile keeps that shape.
    assert points["EURUSD"][22] > points["EURUSD"][12]


def test_refuses_profile_without_spreads_and_non_empty_output(zeroed, tmp_path):
    src, _ = zeroed
    with pytest.raises(ValueError, match="no positive spreads"):
        ms.derive(src, tmp_path / "a", "synthetic", "2024-02-01", "2024-01-01", "2024-02-01")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "x").write_text("x")
    with pytest.raises(SystemExit, match="not empty"):
        ms.derive(src, tmp_path / "b", "synthetic", "2024-02-01", "2024-02-01", "2024-03-01")


def test_profile_can_come_from_another_folder(zeroed, tmp_path):
    """History with no usable spreads borrows the profile of a later folder."""
    src, _ = zeroed
    later = tmp_path / "later"
    synthetic_history.write(later, date(2024, 3, 1), date(2024, 3, 31))
    window = ("2024-02-01", "2024-03-01", "2024-04-01")
    with pytest.raises(ValueError, match="no positive spreads"):
        ms.derive(src, tmp_path / "a", "synthetic", *window)
    derived = ms.derive(src, tmp_path / "b", "synthetic", *window, later)
    assert (
        derived["derived_from"]["profile_manifest_sha256"]
        == hashlib.sha256((later / "manifest.json").read_bytes()).hexdigest()
    )
    modeled = [e for e in derived["files"].values() if e.get("ask_basis") == ms.MODELED_ASK]
    assert modeled and all(e["first_day"].startswith("2024-01") for e in modeled)

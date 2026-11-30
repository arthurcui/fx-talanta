"""Batch R-01 candidates and the preregistered research loop (synthetic data only)."""

import json
from datetime import date

import pytest

from fx_talanta.research import candidates as cand
from fx_talanta.research import loop, m1, registry
from tools.research import synthetic_history

BOUNDS = {"start": "2024-02-01", "development_end": "2024-04-01", "validation_end": "2024-05-01"}


@pytest.fixture(scope="module")
def data_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("history")
    synthetic_history.write(root, date(2023, 12, 1), date(2024, 5, 31))
    return root


@pytest.fixture(scope="module")
def eurusd(data_root):
    manifest = json.loads((data_root / "manifest.json").read_text())
    return m1.load(data_root, "EURUSD", manifest["files"])


@pytest.mark.parametrize("candidate", cand.BATCH_R01, ids=lambda c: c.id)
def test_signals_use_only_closed_bars(candidate, eurusd):
    """Signals known by a cut-off must not change when later data is added."""
    full = candidate.signals(eurusd)
    cut = eurusd.minute[len(eurusd) * 2 // 3]
    prefix = candidate.signals(eurusd.slice(eurusd.minute[0], cut))
    # A bucket that straddles the cut is incomplete in the prefix, so compare only
    # signals whose bar closed a full day before the cut.
    early = [s for s in full if s.available_at <= cut - 86_400]
    assert [s for s in prefix if s.available_at <= cut - 86_400] == early
    for s in full:
        assert s.stop_points > 0 and s.side in (1, -1)
        assert s.exit_at > s.available_at and s.expires_at > s.available_at
        assert s.target_points is None or s.target_points > 0


def test_freeze_changes_with_parameters():
    a = cand.Candidate("C01", "h")
    b = cand.Candidate("C01", "h", {"lookback": 30})
    assert a.freeze() == cand.Candidate("C01", "h").freeze()
    assert a.freeze() != b.freeze()


def test_loop_preregisters_and_allows_one_validation_look(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    items = cand.BATCH_R01[:2]
    body, target = loop.run(reg, "T", "development", items)
    prereg = json.loads((folder / "batches/T/preregistration.json").read_text())
    assert prereg["tests"] == 4 and prereg["dataset_id"] == reg.dataset_id
    assert {r["candidate"] for r in body["results"]} == {"C01", "C02"}
    assert target.name == "development.json"
    # Changing a frozen candidate under the same batch name is refused.
    changed = (cand.Candidate("C01", "h", {"lookback": 30}),)
    with pytest.raises(SystemExit, match="new batch name"):
        loop.run(reg, "T", "development", changed)
    loop.run(reg, "T", "validation", items)
    with pytest.raises(SystemExit, match="once per batch"):
        loop.run(reg, "T", "validation", items)


def test_validation_verdict_rule():
    ok = {"trades": 40, "mean_net_r": 0.1}
    assert loop.validation_verdict(ok, ok) == "REPLICATED"
    assert loop.validation_verdict({**ok, "trades": 10}, ok) == "INSUFFICIENT_TRADES"
    assert loop.validation_verdict(ok, {**ok, "mean_net_r": -0.1}) == "NOT_REPLICATED"

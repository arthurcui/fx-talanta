import json
from hashlib import sha256

import pytest

from tools.research.stable_retest_admission import admission, report


def gate(intervals, cutoffs):
    return {
        "evaluated_cutoffs": 4,
        "eligible_cutoffs": cutoffs,
        "eligible_intervals_utc": intervals,
    }


ONE_GRANT = [["2024-01-02T10:00:00Z", "2024-01-02T10:04:31Z"]]


def test_pair_decisions_hash_the_plan_and_do_not_invent_returns():
    plan = b'{"frozen":true}'
    ledger = {
        "plan_sha256": sha256(plan).hexdigest(),
        "pairs": {"EURUSD": gate([], 0), "USDJPY": gate(ONE_GRANT, 1)},
    }
    registered = json.dumps(ledger).encode()
    result = report(plan, registered)
    assert result["eligibility_sha256"] == sha256(registered).hexdigest()
    assert result["pairs"]["EURUSD"]["admitted_opportunities"] == 0
    for arm in result["pairs"]["EURUSD"]["arms"].values():
        assert arm["simulated_entries"] == arm["closed_trades"] == 0
        assert arm["base_net_per_opportunity"] is arm["doubled_cost_net_per_opportunity"] is None
    assert result["pairs"]["USDJPY"]["admitted_opportunities"] is None
    assert result["pairs"]["USDJPY"]["status"] == "AWAITING_MATCHED_REPLAY"
    assert result["pairs"]["USDJPY"]["paired_confirmation_minus_first_touch"] == {
        "base": None,
        "doubled_cost": None,
    }
    with pytest.raises(ValueError, match="different frozen plan"):
        report(b"revised", registered)


@pytest.mark.parametrize(
    ("intervals", "cutoffs"),
    [
        (ONE_GRANT, 0),
        ([], 1),
        (ONE_GRANT, 5),
        (ONE_GRANT, True),
        (ONE_GRANT * 2, 2),
        ([["2024-01-31T23:58:00Z", "2024-02-01T00:01:00Z"]], 1),
        ([["2024-01-02T10:00:00", "2024-01-02T10:04:31Z"]], 1),
    ],
)
def test_rejects_inconsistent_or_unverifiable_grants(intervals, cutoffs):
    with pytest.raises(ValueError):
        admission(gate(intervals, cutoffs))

"""Report which January 2024 session intervals admit the frozen offline comparison."""

import argparse
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "docs/evidence/stable-session-plan-20261119.json"
ELIGIBILITY = ROOT / "docs/evidence/stable-session-eligibility.json"
PAIRS = ("EURUSD", "USDJPY")
START = datetime(2024, 1, 1, tzinfo=UTC)
END = datetime(2024, 2, 1, tzinfo=UTC)


def utc_time(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("decision interval needs an explicit timezone")
    return at.astimezone(UTC)


def admission(pair):
    evaluated = pair["evaluated_cutoffs"]
    eligible = pair["eligible_cutoffs"]
    if not (type(evaluated) is int and type(eligible) is int and 0 <= eligible <= evaluated):
        raise ValueError("invalid decision cutoff counts")
    grants = pair["eligible_intervals_utc"]
    if not isinstance(grants, list) or bool(grants) != bool(eligible):
        raise ValueError("decision intervals and eligible cutoff count disagree")
    previous = START
    for start, end in grants:
        start, end = utc_time(start), utc_time(end)
        if not previous <= start < end <= END:
            raise ValueError("interval outside January or overlapping an earlier grant")
        previous = end
    return {
        "evaluated_cutoffs": evaluated,
        "eligible_cutoffs": eligible,
        "eligible_intervals": len(grants),
        "status": "AWAITING_MATCHED_REPLAY" if grants else "INSUFFICIENT_ELIGIBLE_INPUTS",
        "admitted_opportunities": None if grants else 0,
        "admitted_by_regime": {
            state: None if grants else 0 for state in ("BOX", "UPTREND", "DOWNTREND")
        },
        "arms": {
            arm: {
                "simulated_entries": 0,
                "closed_trades": 0,
                "base_net_per_opportunity": None,
                "doubled_cost_net_per_opportunity": None,
            }
            for arm in ("FIRST_TOUCH", "CONFIRMED_RETEST")
        },
        "trading_days_with_simulated_fills": 0,
        "governed_replay_started": False,
        "paired_confirmation_minus_first_touch": {"base": None, "doubled_cost": None},
    }


def report(plan, eligibility):
    plan_sha = sha256(plan).hexdigest()
    ledger = json.loads(eligibility)
    if ledger["plan_sha256"] != plan_sha:
        raise ValueError("eligibility receipt references a different frozen plan")
    if set(ledger["pairs"]) != set(PAIRS):
        raise ValueError("expected separate eligibility decisions for both requested pairs")
    return {
        "schema": "stable-session-comparison-admission/1",
        "plan_sha256": plan_sha,
        "eligibility_sha256": sha256(eligibility).hexdigest(),
        "scope": "January 2024 development",
        "pairs": {symbol: admission(ledger["pairs"][symbol]) for symbol in PAIRS},
        "interpretation": (
            "With no eligible interval the observed opportunity sample is empty. Both arms "
            "have undefined after-cost expectancy and neither can be ranked. A positive "
            "interval count only admits a governed replay, without scoring either method."
        ),
        "execution_enabled": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="save the comparison admission receipt")
    args = parser.parse_args()
    receipt = report(PLAN.read_bytes(), ELIGIBILITY.read_bytes())
    content = json.dumps(receipt, indent=2) + "\n"
    if args.output:
        args.output.write_bytes(content.encode("utf-8"))
    else:
        print(content, end="")


if __name__ == "__main__":
    main()

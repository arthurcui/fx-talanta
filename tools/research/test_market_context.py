import json
from collections import Counter
from datetime import datetime

from tools.research.market_context import CONTEXT_FIELDS, RELEASES, MarketContext


def epoch(value):
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def test_release_coverage_and_availability_boundaries():
    context = MarketContext.load()
    evidence = json.loads(RELEASES.read_text())
    periods = [(epoch(a + "T00:00Z"), epoch(b + "T00:00Z")) for a, b in evidence["coverage_utc"]]
    anchors = 0
    counts = Counter()
    for event in evidence["events"]:
        stamp = epoch(event["release_utc"])
        assert stamp == epoch(event["local_timestamp"])
        if not any(start <= stamp < end for start, end in periods):
            anchors += 1
            continue
        family = event["family"]
        counts[family] += 1
        pair = "USDJPY" if family == "BOJ" else "EURUSD"
        flag = "us_release_last_2h" if family in ("FED", "US_CPI") else "local_release_last_2h"
        first = stamp + 60_250
        assert context.at(pair, first - 1)[flag] == 0
        assert context.at(pair, first)[flag] == 1
        assert context.at(pair, first + 7_200_000 - 1)[flag] == 1
        assert context.at(pair, first + 7_200_000)[flag] == 0
    assert anchors == 6
    assert counts == {"FED": 16, "ECB": 16, "BOJ": 16, "US_CPI": 24}


def test_announcement_rate_steps_use_published_decision_and_mixed_regime():
    ctx = MarketContext.load()
    before = epoch("2024-03-19T03:35:00Z") + 60_249
    assert ctx.at("USDJPY", before)["us_minus_local_policy_rate_pp"] == 5.375 + 0.1
    assert ctx.at("USDJPY", before + 1)["us_minus_local_policy_rate_pp"] == 5.375 - 0.05
    before = epoch("2024-06-06T12:15:00Z") + 60_249
    assert ctx.at("EURUSD", before)["us_minus_local_policy_rate_pp"] == 5.375 - 4
    assert ctx.at("EURUSD", before + 1)["us_minus_local_policy_rate_pp"] == 5.375 - 3.75
    assert tuple(ctx.at("EURUSD", before)) == CONTEXT_FIELDS
    assert ctx.at("EURUSD", epoch("2025-10-01T00:00Z")) is None
    assert ctx.at("USDJPY", epoch("2026-11-23T00:00Z")) is None


def test_cpi_values_trace_to_first_release_clocks():
    rows = json.loads(RELEASES.with_name("context-cpi-first-release.json").read_text())["rows"]
    clocks = [r for r in json.loads(RELEASES.read_text())["events"] if r["family"] == "US_CPI"]
    assert {r["source"] for r in rows} == {r["source"] for r in clocks}
    assert len(rows) == len({r["release_id"] for r in clocks}) == 24

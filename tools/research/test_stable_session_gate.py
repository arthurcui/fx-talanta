from tools.research.stable_session_gate import (
    DAY,
    FIVE,
    START,
    Intervals,
    evaluate,
    iso,
    session_grid,
)


def grid(prior_days, bars=6):
    rows, metrics = {}, {}
    for i in range(-prior_days, 1):
        start = START + i * DAY
        for j in range(bars):
            t = start + j * FIVE
            rows[t] = ("TOKYO", (("TOKYO", j * 5),), iso(t)[:10], False)
            metrics[t] = (1.0, 2.0)
    return rows, metrics


def receipts(prior_days):
    dates = [[iso(START - prior_days * DAY), iso(START + DAY)]]
    return {"verified_utc": dates}, {"covered_utc": dates, "excluded_utc": []}


def test_intervals_keep_unknown_gaps_and_half_open_edges():
    available = Intervals([(1, 10), (11, 40), (39, 61)])
    filtered = available.subtract(Intervals([(8, 14), (25, 30)]))
    assert filtered.spans == [(1, 8), (14, 25), (30, 61)]
    assert filtered.end_at(8) == 8
    assert filtered.end_at(14) == 25


def test_calendar_incomplete_does_not_read_or_score_prices():
    rows, _ = grid(22)
    clock, cal = receipts(22)
    cal["covered_utc"] = [[iso(START), iso(START + DAY)]]

    def unexpected(_):
        raise AssertionError("price observations cannot affect a missing baseline")

    r = evaluate("EURUSD", clock, cal, rows, Intervals.utc(clock["verified_utc"]), FIVE, unexpected)
    assert r["jointly_covered_cutoffs"] == 6
    assert r["max_prior_comparable_dates_upper_bound_at_calendar_clock_covered_bars"] == 0
    assert r["eligible_cutoffs"] == 0


def test_no_future_baseline_no_instant_recovery_and_native_bar_available_time():
    rows, metrics = grid(20)
    args = receipts(20)
    hours = Intervals.utc(args[0]["verified_utc"])
    r = evaluate("USDJPY", *args, rows, hours, FIVE, lambda _: metrics)
    assert r["eligible_cutoffs"] == 3
    assert r["eligible_intervals_utc"] == [
        [iso(START + 3 * FIVE + 250), iso(START + 6 * FIVE + 250)]
    ]
    metrics[START + 2 * FIVE] = (999, 2)
    r = evaluate("USDJPY", *args, rows, hours, FIVE, lambda _: metrics)
    assert r["eligible_cutoffs"] == 0


def test_known_upcoming_blackout_truncates_grant_before_max_holding_window():
    rows, metrics = grid(20, 8)
    clock, cal = receipts(20)
    cal["excluded_utc"] = [[iso(START + FIVE * 5 + 1000), iso(START + DAY)]]
    r = evaluate(
        "EURUSD", clock, cal, rows, Intervals.utc(clock["verified_utc"]), FIVE, lambda _: metrics
    )
    assert r["eligible_intervals_utc"] == [
        [iso(START + 3 * FIVE + 250), iso(START + FIVE * 4 + 1000)]
    ]


def test_study_evaluates_union_of_sessions_and_overlap_once():
    slots, _ = session_grid()
    assert sum(t >= START for t in slots) == 23 * 22 * 12

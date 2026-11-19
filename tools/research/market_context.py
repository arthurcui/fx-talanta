"""Decision-time context from the dated official releases used in this study."""

import json
from bisect import bisect_right
from datetime import UTC, datetime
from pathlib import Path

from tools.research.context_holidays import open_center_holiday

CONTEXT_FIELDS = (
    "us_release_last_2h",
    "local_release_last_2h",
    "open_center_holiday",
    "us_minus_local_policy_rate_pp",
)
RELEASES = Path(__file__).resolve().parents[2] / "docs/evidence/data-driven-context-releases.json"


def _ms(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return int(stamp.timestamp() * 1000)


class MarketContext:
    def __init__(self, snapshot):
        self.periods = [(_ms(a), _ms(b)) for a, b in snapshot["coverage_utc"]]
        self.delay = snapshot["quote_decision_lag_ms"]
        self.window = snapshot["release_window_seconds"] * 1000
        publication_delay = snapshot["availability_lag_seconds"] * 1000
        self.events = {region: [] for region in ("US", "ECB", "BOJ")}
        self.rate_times = {bank: [] for bank in ("FED", "ECB", "BOJ")}
        self.rates = {bank: [] for bank in self.rate_times}
        for row in sorted(snapshot["events"], key=lambda ev: ev["release_utc"]):
            bank = row["family"]
            release_ms = _ms(row["release_utc"])
            available_ms = release_ms + publication_delay
            region = "US" if bank in ("FED", "US_CPI") else bank
            self.events[region].append(available_ms)
            if bank in self.rates:
                self.rate_times[bank].append(available_ms)
                self.rates[bank].append(row["announced_percent"])

    @classmethod
    def load(cls):
        return cls(json.loads(RELEASES.read_text(encoding="utf-8")))

    def at(self, symbol, at_ms):
        """Return the four pinned numeric features, or None outside verified coverage."""
        at_ms = int(at_ms)
        if not any(start <= at_ms < end for start, end in self.periods):
            return None
        bank = {"EURUSD": "ECB", "USDJPY": "BOJ"}[symbol]
        cutoff = at_ms - self.delay
        rate_values = []
        for key in ("FED", bank):
            index = bisect_right(self.rate_times[key], cutoff) - 1
            if index < 0:
                return None
            rate_values.append(self.rates[key][index])
        recent = []
        for region in ("US", bank):
            events = self.events[region]
            index = bisect_right(events, cutoff) - 1
            recent.append(float(index >= 0 and cutoff - events[index] < self.window))
        holiday = open_center_holiday(at_ms)
        if holiday is None:
            return None
        return dict(
            zip(
                CONTEXT_FIELDS,
                (*recent, float(holiday), rate_values[0] - rate_values[1]),
                strict=True,
            )
        )

"""Trade journal: one CSV row per trade, written by hand-entered fills.

Results are kept in R, the loss the trade would have taken at its stop. Enter the
broker's net profit when closing (it includes the real spread, swap and any slippage);
otherwise the profit is estimated from the prices and excludes swap.
"""

import csv
import os
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path

from fx_talanta.toolkit.market import pair

DEFAULT_PATH = Path(".local") / "toolkit" / "journal.csv"


@dataclass
class Trade:
    id: int
    opened_at: str  # ISO 8601 UTC
    pair: str
    side: str
    lots: float
    entry: float
    stop: float
    target: str  # empty when none
    risk: float  # loss at the stop in account currency, spread included
    pip_value: float  # account currency per pip per lot at entry
    account_currency: str
    setup: str = ""
    note: str = ""
    closed_at: str = ""
    exit: str = ""
    pnl: str = ""
    pnl_source: str = ""  # "broker" or "prices"
    r: str = ""

    @property
    def is_open(self):
        return not self.closed_at

    @property
    def opened(self):
        return datetime.fromisoformat(self.opened_at)

    @property
    def closed(self):
        return datetime.fromisoformat(self.closed_at) if self.closed_at else None


NAMES = [f.name for f in fields(Trade)]
NUMBERS = {
    "id": int,
    "lots": float,
    "entry": float,
    "stop": float,
    "risk": float,
    "pip_value": float,
}


class Journal:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("FX_TALANTA_JOURNAL") or DEFAULT_PATH)

    def load(self):
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != NAMES:
                raise ValueError(f"{self.path} is not a toolkit journal (unexpected columns)")
            return [
                Trade(**{k: NUMBERS[k](v) if k in NUMBERS else v for k, v in row.items()})
                for row in reader
            ]

    def save(self, trades):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=NAMES, lineterminator="\n")
            writer.writeheader()
            for t in trades:
                writer.writerow(asdict(t))
        temporary.replace(self.path)

    def open_trade(self, sizing, *, lots=None, setup="", note="", at=None):
        """Record a trade as taken. `lots` overrides the suggested size (risk scales)."""
        trades = self.load()
        taken = sizing.lots if lots is None else lots
        if taken <= 0:
            raise ValueError("lots must be positive")
        per_lot = (
            sizing.risk / sizing.lots
            if sizing.lots
            else ((sizing.stop_pips + sizing.spread_pips) * sizing.pip_value)
        )
        trade = Trade(
            id=max((t.id for t in trades), default=0) + 1,
            opened_at=(at or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds"),
            pair=sizing.symbol,
            side=sizing.side,
            lots=taken,
            entry=sizing.entry,
            stop=sizing.stop,
            target="" if sizing.target is None else repr(sizing.target),
            risk=round(per_lot * taken, 2),
            pip_value=sizing.pip_value,
            account_currency=sizing.account_currency,
            setup=setup.strip(),
            note=note.strip(),
        )
        self.save([*trades, trade])
        return trade

    def close_trade(self, trade_id, *, exit_price, pnl=None, at=None):
        trades = self.load()
        matches = [t for t in trades if t.id == trade_id]
        if not matches:
            raise ValueError(f"no trade {trade_id} in {self.path}")
        t = matches[0]
        if not t.is_open:
            raise ValueError(f"trade {trade_id} is already closed")
        moment = (at or datetime.now(UTC)).astimezone(UTC)
        if moment < t.opened:
            raise ValueError("close time is before the open time")
        if pnl is None:
            direction = 1 if t.side == "long" else -1
            pips = (exit_price - t.entry) * direction / pair(t.pair).pip
            pnl, source = pips * t.pip_value * t.lots, "prices"
        else:
            source = "broker"
        t.closed_at = moment.isoformat(timespec="seconds")
        t.exit = repr(exit_price)
        t.pnl = f"{pnl:.2f}"
        t.pnl_source = source
        t.r = f"{pnl / t.risk:.3f}"
        self.save(trades)
        return t

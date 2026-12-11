"""Personal trading limits, checked against the journal before a new trade.

The day is the FX trading day, which starts at 17:00 New York. Limits warn; they do not
block anything, because the toolkit never touches the broker. Defaults are set in a
JSON file next to the journal, for example
{"max_risk_pct": 0.5, "max_daily_loss_pct": 1.5}.
"""

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from fx_talanta.toolkit.market import trading_day


@dataclass(frozen=True)
class Limits:
    max_risk_pct: float = 1.0  # per trade, loss at the stop
    max_daily_loss_pct: float = 2.0  # realized loss in one trading day
    max_trades_per_day: int = 3
    max_open: int = 2
    max_losses_in_row: int = 3  # in one trading day


def load(path):
    path = Path(path)
    if not path.exists():
        return Limits()
    values = json.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Limits)}
    unknown = set(values) - known
    if unknown:
        raise ValueError(f"unknown limit(s) in {path}: {', '.join(sorted(unknown))}")
    return Limits(**values)


def describe(limits):
    return ", ".join(f"{k} {v:g}" for k, v in asdict(limits).items())


def check(limits, trades, *, balance, at, risk_pct=None):
    """Breaches for a new trade now; an empty list means within every limit."""
    today = trading_day(at)
    out = []
    if risk_pct is not None and risk_pct > limits.max_risk_pct:
        out.append(f"risk {risk_pct:g}% is above your {limits.max_risk_pct:g}% per-trade limit")
    still_open = [t for t in trades if t.is_open]
    if len(still_open) >= limits.max_open:
        out.append(f"{len(still_open)} trades already open (limit {limits.max_open})")
    opened_today = [t for t in trades if trading_day(t.opened) == today]
    if len(opened_today) >= limits.max_trades_per_day:
        out.append(f"{len(opened_today)} trades already today (limit {limits.max_trades_per_day})")
    closed_today = sorted(
        (t for t in trades if t.closed and trading_day(t.closed) == today),
        key=lambda t: t.closed,
    )
    pnl_today = sum(float(t.pnl) for t in closed_today)
    loss_limit = balance * limits.max_daily_loss_pct / 100
    if -pnl_today >= loss_limit:
        out.append(
            f"down {-pnl_today:,.2f} today, at or past your {limits.max_daily_loss_pct:g}% "
            "daily loss limit: stop for today"
        )
    elif risk_pct is not None and -pnl_today + balance * risk_pct / 100 > loss_limit:
        out.append(
            f"a stop-out on this trade would take today's loss past your "
            f"{limits.max_daily_loss_pct:g}% daily limit"
        )
    streak = 0
    for t in reversed(closed_today):
        if float(t.pnl) >= 0:
            break
        streak += 1
    if streak >= limits.max_losses_in_row:
        out.append(f"{streak} losses in a row today (limit {limits.max_losses_in_row})")
    return out

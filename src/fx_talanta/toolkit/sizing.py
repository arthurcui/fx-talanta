"""Position size from account risk, with the spread counted in the loss at the stop.

Prices are chart (bid) prices. A long buys at the ask, about one spread above the chart,
so a stop hit loses the stop distance plus the spread; a short pays the spread when it
buys back. Either way the round trip costs one spread, so the size is set so that
(stop distance + spread) x pip value x lots stays within the risk budget. Slippage
beyond the typical spread is not included.
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fx_talanta.toolkit.market import SWAP_AS_OF, near_rollover, pair

MIN_LOT = 0.01
LOT_STEP = 0.01


@dataclass
class Sizing:
    symbol: str
    side: str
    account_currency: str
    balance: float
    risk_pct: float
    entry: float
    stop: float
    target: float | None
    stop_pips: float
    spread_pips: float
    pip_value: float  # account currency per pip per lot
    lots: float
    risk: float  # loss at the stop, spread included, account currency
    risk_pct_actual: float
    spread_cost: float
    spread_r: float  # spread as a fraction of the loss at the stop
    swap_per_night: float  # account currency, negative = charge
    reward_r: float | None = None  # net of spread, in units of the loss at the stop
    breakeven_win_rate: float | None = None
    warnings: list = field(default_factory=list)

    @property
    def per_lot(self):
        """Loss at the stop for one lot, spread included, in account currency."""
        return (self.stop_pips + self.spread_pips) * self.pip_value


def size(
    symbol,
    *,
    balance,
    risk_pct,
    entry,
    stop,
    target=None,
    account_currency="USD",
    usd_to_account=1.0,
    spread_pips=None,
    at=None,
):
    """Largest lot size, in 0.01 steps, whose loss at the stop stays within risk_pct."""
    p = pair(symbol)
    if balance <= 0 or risk_pct <= 0:
        raise ValueError("balance and risk_pct must be positive")
    if usd_to_account <= 0:
        raise ValueError("usd_to_account must be positive")
    if entry <= 0 or stop <= 0 or entry == stop:
        raise ValueError("entry and stop must be positive and different")
    side = "long" if stop < entry else "short"
    if target is not None and (target - entry) * (1 if side == "long" else -1) <= 0:
        raise ValueError(f"target must be on the profit side of entry for a {side}")
    at = at or datetime.now(UTC)
    spread = p.spread_at(at) if spread_pips is None else spread_pips
    stop_pips = p.pips(entry, stop)
    pip_value = p.pip_value_usd(entry) * usd_to_account
    budget = balance * risk_pct / 100
    per_lot = (stop_pips + spread) * pip_value
    lots = math.floor(budget / per_lot / LOT_STEP + 1e-9) * LOT_STEP
    lots = round(lots, 2)
    warnings = []
    if lots < MIN_LOT:
        lots = 0.0
        floor_pct = MIN_LOT * per_lot / balance * 100
        warnings.append(
            f"stop too wide for this risk: the minimum {MIN_LOT} lot would risk "
            f"{floor_pct:.2f}% of the account"
        )
    risk = lots * per_lot
    if spread > 0.10 * stop_pips:
        warnings.append(
            f"spread is {spread / stop_pips:.0%} of the stop distance: costs take a "
            "large share of every trade"
        )
    if near_rollover(at):
        warnings.append(
            "within an hour of the 17:00 New York rollover: spreads are usually 2-3x "
            "wider and can spike much further"
        )
    out = Sizing(
        symbol=p.symbol,
        side=side,
        account_currency=account_currency,
        balance=balance,
        risk_pct=risk_pct,
        entry=entry,
        stop=stop,
        target=target,
        stop_pips=stop_pips,
        spread_pips=spread,
        pip_value=pip_value,
        lots=lots,
        risk=risk,
        risk_pct_actual=risk / balance * 100,
        spread_cost=lots * spread * pip_value,
        spread_r=spread / (stop_pips + spread),
        swap_per_night=p.swap_usd(side) * lots * usd_to_account,
        warnings=warnings,
    )
    if target is not None:
        reward = p.pips(target, entry) - spread
        out.reward_r = reward / (stop_pips + spread)
        out.breakeven_win_rate = 1 / (1 + out.reward_r) if out.reward_r > 0 else None
        if out.reward_r <= 0:
            warnings.append("target is inside the spread: the trade cannot make money")
    return out


def lines(s: Sizing):
    ccy = s.account_currency
    p = pair(s.symbol)
    fmt = f"{{:.{p.digits}f}}"
    out = [
        f"{s.symbol} {s.side}: entry {fmt.format(s.entry)}, stop {fmt.format(s.stop)}"
        + (f", target {fmt.format(s.target)}" if s.target is not None else ""),
        f"  stop {s.stop_pips:.1f} pips + spread {s.spread_pips:.1f} pips; "
        f"pip value {s.pip_value:.2f} {ccy} per lot",
        f"  SIZE: {s.lots:.2f} lots  (loss at stop {s.risk:,.2f} {ccy} = "
        f"{s.risk_pct_actual:.2f}% of {s.balance:,.2f}; budget {s.risk_pct:g}%)",
        f"  spread cost {s.spread_cost:,.2f} {ccy} = {s.spread_r:.2f}R of the loss at the stop",
        f"  swap per night held {s.swap_per_night:+,.2f} {ccy} "
        f"(Wednesday counts 3; FOREX.com table of {SWAP_AS_OF})",
    ]
    if s.reward_r is not None:
        line = f"  reward {s.reward_r:.2f}R after spread"
        if s.breakeven_win_rate is not None:
            line += f"; you need to win more than {s.breakeven_win_rate:.0%} of these to profit"
        out.append(line)
    out += [f"  WARNING: {w}" for w in s.warnings]
    return out

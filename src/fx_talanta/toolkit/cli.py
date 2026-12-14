"""Command line for the manual trading toolkit.

    python -m fx_talanta.toolkit plan EURUSD --balance 20000 --risk 0.5 --entry 1.0850 --stop 1.0825
    python -m fx_talanta.toolkit open EURUSD ... --setup "london breakout"
    python -m fx_talanta.toolkit close 3 --exit 1.0880 --pnl 61.20
    python -m fx_talanta.toolkit news USDJPY --days 7
    python -m fx_talanta.toolkit list
    python -m fx_talanta.toolkit stats

Nothing here connects to a broker or places an order.
"""

import argparse
import sys
from datetime import UTC, datetime

from fx_talanta.toolkit import events, limits, sizing, stats
from fx_talanta.toolkit.journal import Journal
from fx_talanta.toolkit.market import NEW_YORK


def _when(text):
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("give a timezone, for example 2027-01-08T13:00+00:00")
    return moment


def _local(moment):
    return moment.astimezone(NEW_YORK).strftime("%a %Y-%m-%d %H:%M New York")


def _window(event):
    """New York start time, plus the event's own local time where that differs."""
    text = _local(event.start)
    zone = event.start.tzinfo
    if zone != NEW_YORK:
        place = str(zone).split("/")[-1].replace("Berlin", "Frankfurt")
        span = event.start.strftime("%a %H:%M")
        if event.end != event.start:
            span += event.end.strftime("-%H:%M")
        text += f" ({span} {place})"
    return text


def _trade_args(p):
    p.add_argument("pair", help="EURUSD or USDJPY")
    p.add_argument("--balance", type=float, required=True, help="account balance")
    p.add_argument("--risk", type=float, required=True, help="percent of balance to risk")
    p.add_argument("--entry", type=float, required=True, help="entry price (chart/bid)")
    p.add_argument("--stop", type=float, required=True, help="stop-loss price")
    p.add_argument("--target", type=float, help="take-profit price")
    p.add_argument("--account", choices=("USD", "CAD"), default="USD", help="account currency")
    p.add_argument("--usdcad", type=float, help="USD/CAD rate, required for a CAD account")
    p.add_argument("--spread", type=float, help="spread in pips (default: typical)")


def _parser():
    root = argparse.ArgumentParser(prog="python -m fx_talanta.toolkit", description=__doc__)
    root.add_argument("--journal", help="journal CSV (default .local/toolkit/journal.csv)")
    root.add_argument("--at", type=_when, help=argparse.SUPPRESS)  # fixed clock for tests
    sub = root.add_subparsers(dest="command", required=True)
    _trade_args(sub.add_parser("plan", help="size a trade and run every check"))
    opener = sub.add_parser("open", help="run the checks and log the trade as taken")
    _trade_args(opener)
    opener.add_argument("--lots", type=float, help="lots actually traded (default: suggested)")
    opener.add_argument("--setup", default="", help="short setup name, used to group stats")
    opener.add_argument("--note", default="", help="why you took it")
    closer = sub.add_parser("close", help="log the exit of an open trade")
    closer.add_argument("id", type=int)
    closer.add_argument("--exit", type=float, required=True, help="exit price")
    closer.add_argument("--pnl", type=float, help="broker's net profit (recommended)")
    news = sub.add_parser("news", help="scheduled events for a pair")
    news.add_argument("pair")
    news.add_argument("--days", type=int, default=7)
    lister = sub.add_parser("list", help="show the journal")
    lister.add_argument("--open", action="store_true", help="only open trades")
    sub.add_parser("stats", help="is the trading working?")
    sub.add_parser("limits", help="show your limits and where they are set")
    return root


def _files(journal):
    folder = journal.path.parent
    return folder / "limits.json", folder / "events.csv"


def _checks(args, journal, now, out):
    if args.account == "CAD" and not args.usdcad:
        raise ValueError("a CAD account needs --usdcad (how many CAD one USD buys)")
    rate = args.usdcad if args.account == "CAD" else 1.0
    s = sizing.size(
        args.pair,
        balance=args.balance,
        risk_pct=args.risk,
        entry=args.entry,
        stop=args.stop,
        target=args.target,
        account_currency=args.account,
        usd_to_account=rate,
        spread_pips=args.spread,
        at=now,
    )
    out += sizing.lines(s)
    limit_file, event_file = _files(journal)
    extra = events.load_extra(event_file)
    cautions = list(s.warnings)
    hits = events.check(args.pair, now, extra=extra)
    if events.expired(now):
        cautions.append(
            f"event calendar ends {events.CALENDAR_THROUGH}: refresh it before trusting the check"
        )
    out.append("Scheduled events (30 minutes either side):")
    if not hits:
        out.append("  none")
    for h in hits:
        if h.status == "upcoming":
            text = f"in {-h.minutes:.0f} min"
        elif h.status == "now":
            text = "under way"
        else:
            text = f"ended {h.minutes:.0f} min ago"
        out.append(f"  {h.event.name} ({h.event.currency}) {text}")
        cautions.append(f"{h.event.name} {text}")
    later = [e for e in events.upcoming(args.pair, now, days=1, extra=extra) if e.start > now]
    for e in later:
        if all(e is not h.event for h in hits):
            out.append(f"  later today/tomorrow: {e.name}, {_window(e)}")
    rules = limits.load(limit_file)
    breaches = limits.check(rules, journal.load(), balance=args.balance, at=now, risk_pct=args.risk)
    out.append("Your limits:")
    out += [f"  BREACH: {b}" for b in breaches] or ["  within all limits"]
    if breaches:
        out.append("RESULT: STOP - a personal limit is breached")
    elif cautions:
        out.append(f"RESULT: CAUTION - {len(cautions)} warning(s) above")
    else:
        out.append("RESULT: OK - no warnings")
    return s


def main(argv=None):
    args = _parser().parse_args(argv)
    now = args.at or datetime.now(UTC)
    journal = Journal(args.journal)
    out = []
    try:
        if args.command in ("plan", "open"):
            s = _checks(args, journal, now, out)
            if args.command == "open":
                t = journal.open_trade(s, lots=args.lots, setup=args.setup, note=args.note, at=now)
                out.append(
                    f"Logged trade {t.id}: {t.pair} {t.side} {t.lots:.2f} lots, "
                    f"risk {t.risk:,.2f} {t.account_currency} -> {journal.path}"
                )
        elif args.command == "close":
            t = journal.close_trade(args.id, exit_price=args.exit, pnl=args.pnl, at=now)
            out.append(
                f"Closed trade {t.id}: {float(t.pnl):+,.2f} {t.account_currency} = "
                f"{float(t.r):+.2f}R ({'broker' if t.pnl_source == 'broker' else 'estimated'})"
            )
        elif args.command == "news":
            _, event_file = _files(journal)
            found = events.upcoming(
                args.pair, now, days=args.days, extra=events.load_extra(event_file)
            )
            out += [f"{_window(e)}  {e.currency}  {e.name}" for e in found] or [
                f"no scheduled events in the next {args.days} days"
            ]
            if events.expired(now):
                out.append(f"WARNING: event calendar ends {events.CALENDAR_THROUGH}; refresh it")
        elif args.command == "list":
            trades = [t for t in journal.load() if t.is_open or not args.open]
            for t in trades:
                state = "open" if t.is_open else f"{float(t.r):+.2f}R"
                out.append(
                    f"{t.id:>4}  {t.opened_at}  {t.pair} {t.side:<5} {t.lots:.2f} lots  "
                    f"entry {t.entry:g} stop {t.stop:g}  {state}  {t.setup}"
                )
            out = out or ["journal is empty"]
        elif args.command == "stats":
            out += stats.lines(stats.report(journal.load()))
        elif args.command == "limits":
            limit_file, event_file = _files(journal)
            out.append(limits.describe(limits.load(limit_file)))
            out.append(f"set them in {limit_file}; extra events go in {event_file}")
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

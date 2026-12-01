"""Fixed-exit control for batch R-03 (diagnostic, development only).

    python -m tools.research.controls_r03 --registration <dir> --data <folder>

Each R-03 candidate's own entries are replayed with the ratchet and trailing stop
removed and a fixed 2R target, same stop and same maximum hold. The difference to
the preregistered result measures what the ratcheting exit adds. These runs are
not candidates and cannot be promoted. They read development only, never
validation or the holdout.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from fx_talanta.research import candidates as cand
from fx_talanta.research import loop, macro, registry, screener


def fixed_exit(signals, target_r=2):
    return [
        replace(
            s,
            target_points=target_r * s.stop_points,
            trail_points=None,
            ratchet_points=None,
            tag=s.tag + "-fixed",
        )
        for s in signals
    ]


def run(reg):
    warmup = loop.WARMUP_BY_BATCH["R-03"]
    rows = []
    for candidate in cand.BATCH_R03:
        for symbol in sorted(reg.body["symbols"]):
            series, start, _ = reg.series(symbol, "development", warmup_days=warmup)
            own = candidate.signals(series)
            row = {"candidate": candidate.id, "symbol": symbol}
            for label, signals in (("ratchet", own), ("fixed_2r", fixed_exit(own))):
                result = screener.simulate(
                    series,
                    signals,
                    screener.BASE[symbol],
                    trade_from=start,
                    financing=macro.FINANCING["base"],
                )
                m = screener.metrics(result.trades)
                row[label] = {
                    "trades": m["trades"],
                    "mean_net_r": round(m.get("mean_net_r", 0.0), 4),
                    "ci95": [round(x, 4) for x in m.get("mean_net_r_ci95", (0.0, 0.0))],
                    "mean_gross_r": round(
                        sum(t.gross_r for t in result.trades) / max(len(result.trades), 1), 4
                    ),
                    "mean_financing_r": round(
                        sum(t.financing_r for t in result.trades) / max(len(result.trades), 1), 4
                    ),
                    "mean_hold_days": round(
                        sum(t.exit_at - t.entry_at for t in result.trades)
                        / max(len(result.trades), 1)
                        / 86_400,
                        2,
                    ),
                }
            rows.append(row)
    return {
        "note": "diagnostic; development only; base costs and dated financing; not candidates",
        "rows": rows,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    report = run(reg)
    target = Path(args.registration) / "batches" / "R-03" / "control-fixed-exit.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n")
    for row in report["rows"]:
        print(row["candidate"], row["symbol"])
        for label in ("ratchet", "fixed_2r"):
            print(f"  {label:9} {json.dumps(row[label])}")
    print(f"Written {target}")


if __name__ == "__main__":
    main()

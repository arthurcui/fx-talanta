"""Join as-published BLS releases and dated surveys without using prices or realized surprises."""

import argparse
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tools.research.discovery_extract import save, sha

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"


def timestamp(value):
    clock = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if clock.tzinfo is None:
        raise ValueError("missing time zone")
    return clock.astimezone(UTC)


def utc(clock):
    return clock.isoformat().replace("+00:00", "Z")


def official(panel):
    if panel == "earlier_replication":
        path = EVIDENCE / "data-driven-cpi-bls-older-20261119.json"
        return json.loads(path.read_bytes())["events"]
    releases = json.loads((EVIDENCE / "data-driven-context-releases.json").read_bytes())
    values = json.loads((EVIDENCE / "context-cpi-first-release.json").read_bytes())
    actual = {r["source"]: r["initial_cpi_u_all_items_yoy_percent"] for r in values["rows"]}
    return [
        dict(
            release_date=e["release_utc"][:10],
            release_utc=utc(timestamp(e["release_utc"])),
            actual_url=e["source"],
            actual_pct=actual[e["source"]],
        )
        for e in releases["events"]
        if e["family"] == "US_CPI" and "2024-01-01" <= e["release_utc"][:10] < "2025-10-01"
    ]


def reconcile(panel, archives, output):
    plan_file = EVIDENCE / "data-driven-cpi-surprise-plan-20261119.json"
    plan = json.loads(plan_file.read_bytes())
    start, stop = plan["panels"][panel]
    surveys = {}
    for source, path in archives:
        if path is None:
            continue
        records = json.loads(path.read_bytes())["rows"]
        for r in records:
            day = r["release_date"]
            if not start <= day < stop:
                continue
            recorded = surveys.setdefault(day, {})
            if source in recorded:
                raise ValueError(f"duplicate {source} vintage for {day}")
            recorded[source] = r

    rows, missing = [], []
    releases = sorted(official(panel), key=lambda v: v["release_date"])
    if len(releases) != len(set(r["release_date"] for r in releases)):
        raise ValueError("duplicate official release")
    if set(surveys) - {r["release_date"] for r in releases}:
        raise ValueError("survey date has no official release")
    for e in releases:
        day = e["release_date"]
        if not start <= day < stop:
            raise ValueError("official release outside requested development panel")
        ref = (date.fromisoformat(day).replace(day=1) - timedelta(days=1)).isoformat()[:7]
        alternatives = []
        for source, _ in archives:
            r = surveys.get(day, {}).get(source)
            if not r:
                continue
            release = timestamp(e["release_utc"])
            published = date.fromisoformat(r["publication_date"])
            age_days = (release.date() - published).days
            same_day_timed = source == "Scotiabank daily" and r.get("printed_clock")
            if (
                timestamp(r["release_utc"]) != release
                or r.get("reference_period", ref) != ref
                or not 0 <= age_days <= 14
                or (age_days == 0 and not same_day_timed)
                or not Decimal(str(r["consensus_percent"])).is_finite()
            ):
                raise ValueError(f"mismatched forecast for {day} from {source}")
            bounds = [
                timestamp(r[k])
                for k in ("latest_possible_publication_utc", "pdf_created_utc", "pdf_modified_utc")
                if r.get(k)
            ]
            bound = max(bounds)
            if bound >= release:
                raise ValueError(f"forecast vintage reaches release for {day} from {source}")
            alternatives.append(
                dict(
                    source=source,
                    consensus_pct=r["consensus_percent"],
                    vintage_utc=utc(bound),
                    source_url=r["url"],
                    evidence={
                        k: r[k]
                        for k in (
                            "publication_date",
                            "printed_clock",
                            "page",
                            "pdf_created_utc",
                            "pdf_modified_utc",
                            "source_sha256",
                            "normalized_source_excerpt_sha256",
                            "header",
                            "row",
                        )
                        if k in r
                    },
                )
            )
        if not alternatives:
            missing.append(day)
            continue
        selected, *cross_checks = alternatives
        rows.append(dict(**e, reference_period=ref, **selected, alternative_vintages=cross_checks))
    save(
        output,
        dict(
            schema="point-in-time-cpi-surveys/1",
            panel=panel,
            plan_sha256=sha(plan_file),
            official_release_dates=[r["release_date"] for r in releases],
            unavailable=missing,
            source_policy=plan["source_policy"],
            availability=(
                "Publisher-dated archival evidence. Conservative issue-day bound and PDF "
                "metadata, where available. No contemporaneous HTTP receipt is claimed."
            ),
            events=rows,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", choices=("primary", "earlier_replication"), required=True)
    for option in ("scotia-weekly", "alm-daily", "scotia-daily", "wells-weekly"):
        parser.add_argument("--" + option, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reconcile(
        args.panel,
        [
            ("Scotiabank weekly", args.scotia_weekly),
            ("ALM First daily", args.alm_daily),
            ("Scotiabank daily", args.scotia_daily),
            ("Wells Fargo weekly", args.wells_weekly),
        ],
        args.output,
    )

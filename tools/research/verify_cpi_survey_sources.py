"""Verify dates, survey columns and original source fingerprints in the two CPI catalogs."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tools.research.cpi_surprise_catalog import EVIDENCE, official, timestamp
from tools.research.discovery_extract import save, sha


def verify(catalogs, pdf_dir, output):
    pdf_files = {sha(p) for p in pdf_dir.glob("*.pdf")}
    reports = []
    for path in catalogs:
        catalog = json.loads(path.read_bytes())
        actuals = {e["release_date"]: e for e in official(catalog["panel"])}
        seen, counts, differences = set(), Counter(), []
        for event in catalog["events"]:
            day = event["release_date"]
            if day in seen or day not in actuals:
                raise ValueError("unmatched or duplicate date")
            seen.add(day)
            if any(
                event[k] != actuals[day][k] for k in ("actual_pct", "actual_url", "release_utc")
            ):
                raise ValueError("official actual or embargo mismatch")
            prior_month = date.fromisoformat(day).replace(day=1) - timedelta(days=1)
            if prior_month.strftime("%Y-%m") != event["reference_period"]:
                raise ValueError("reference month mismatch")
            release = timestamp(event["release_utc"])
            for row in [event, *event["alternative_vintages"]]:
                v = row["evidence"]
                if timestamp(row["vintage_utc"]) >= release:
                    raise ValueError("survey availability reaches release")
                if row["source"] == "ALM First daily":
                    # Cells follow the dated publisher table, including its empty Actual column.
                    cells = v["row"].split(" | ")
                    if (
                        datetime.strptime(
                            cells[0],
                            "%m/%d/%y" if len(cells[0].split("/")[-1]) == 2 else "%m/%d/%Y",
                        )
                        .date()
                        .isoformat()
                        != day
                        or cells[1] != "CPI YoY"
                        or cells[3].strip() not in ("--", "—", "–", "-")
                        or v["header"].split(" | ")[2] not in ("Survey", "Surv(M)")
                    ):
                        raise ValueError("ALM First date, series or unreleased-actual column")
                    pub = date.fromisoformat(v["publication_date"])
                    dateline = f"Published {pub:%B} {pub.day}, {pub.year}"
                    text = "\n".join([dateline, v["header"], v["row"], ""])
                    if (
                        hashlib.sha256(text.encode()).hexdigest()
                        != v["normalized_source_excerpt_sha256"]
                    ):
                        raise ValueError("dated table text fingerprint mismatch")
                    expected = Decimal(cells[2].removesuffix("%"))
                else:
                    if v["source_sha256"] not in pdf_files:
                        raise ValueError("archived PDF bytes missing or changed")
                    cells = v["row"].split()
                    if (
                        cells[0] != "US"
                        or cells[1].replace("-", "/") != release.strftime("%m/%d")
                        or cells[2:5] != ["08:30", "CPI", "(y/y)"]
                        or cells[5] != prior_month.strftime("%b")
                        or v["header"].split()[-3:] != ["BNS", "Consensus", "Latest"]
                    ):
                        raise ValueError("PDF survey row identity or column mismatch")
                    if any(
                        timestamp(v[k]) > timestamp(row["vintage_utc"])
                        for k in ("pdf_created_utc", "pdf_modified_utc")
                    ):
                        raise ValueError("survey timestamp predates the PDF vintage")
                    expected = Decimal(cells[-2])
                if expected != Decimal(str(row["consensus_pct"])):
                    raise ValueError("selected feature differs from the archived survey column")
                if expected != Decimal(str(event["consensus_pct"])):
                    differences.append(day)
                counts[row["source"]] += 1
        if seen.intersection(catalog["unavailable"]) or seen | set(catalog["unavailable"]) != set(
            actuals
        ):
            raise ValueError("incomplete release-date accounting")
        reports.append(
            dict(
                panel=catalog["panel"],
                source_catalog_sha256=sha(path),
                surveyed_dates=len(seen),
                missing=catalog["unavailable"],
                rows_verified=dict(counts),
                cross_source_value_disagreements=differences,
            )
        )
    save(
        output,
        dict(schema="cpi-survey-source-validation/1", checker_sha256=sha(__file__), panels=reports),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verify(
        [EVIDENCE / f"data-driven-cpi-surveys-{p}-20261119.json" for p in ("primary", "earlier")],
        args.pdf_dir,
        args.output,
    )

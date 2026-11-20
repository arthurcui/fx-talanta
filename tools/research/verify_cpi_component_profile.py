"""Verify the four-component CPI comparison against the two frozen development panels."""

import hashlib
import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"
KEYS = {"headline_yoy", "headline_mom", "core_mom", "core_yoy"}
FOCAL_DATES = {"2022-08-10", "2022-09-13", "2025-06-11"}


def verify(profile_path):
    profile = json.loads(profile_path.read_bytes())
    candidates = {r["date"]: r for r in profile["observations"]}
    seen = set()
    counts = Counter()
    other = []
    for panel, source in profile["original_sources"].items():
        if panel not in ("earlier", "primary"):
            raise ValueError("unexpected panel")
        result = (EVIDENCE / f"data-driven-cpi-results-{panel}-20261119.json").read_bytes()
        survey = (EVIDENCE / f"data-driven-cpi-surveys-{panel}-20261119.json").read_bytes()
        assert hashlib.sha256(result).hexdigest() == source["results_sha256"]
        assert hashlib.sha256(survey).hexdigest() == source["survey_catalog_sha256"]
        catalogs = {r["release_date"]: r for r in json.loads(survey)["events"]}
        eur = next(p for p in json.loads(result)["pair_results"] if p["symbol"] == "EURUSD")
        for forecast in eur["forecasts"]:
            day = forecast["release_utc"][:10]
            assert "2020-01-01" <= day < "2025-10-01" and day not in seen
            seen.add(day)
            doc, old = candidates[day], catalogs[day]
            assert doc["panel"] == panel and doc["reference_period"] == old["reference_period"]
            assert (doc["bls_url"], doc["survey_url"]) == (old["actual_url"], old["source_url"])
            assert doc["survey_available_by_utc"] == old["vintage_utc"]
            assert datetime.fromisoformat(old["vintage_utc"]) < datetime.fromisoformat(
                old["release_utc"]
            )
            stamp = old["evidence"]
            identity = doc["survey_identity"]
            if "source_sha256" in stamp:
                assert (identity["pdf_sha256"], identity["page"]) == (
                    stamp["source_sha256"],
                    stamp["page"],
                )
            actual = {key: Decimal(s) for key, s in doc["actuals"].items()}
            expected = {key: Decimal(s) for key, s in doc["survey"].items()}
            assert actual.keys() == expected.keys() == KEYS
            assert actual["headline_yoy"] == Decimal(str(old["actual_pct"]))
            assert expected["headline_yoy"] == Decimal(str(old["consensus_pct"]))
            delta = {key: actual[key] - expected[key] for key in KEYS}
            assert delta == {key: Decimal(s) for key, s in doc["surprise_pp"].items()}
            if all(v < 0 for v in delta.values()):
                category = "all_cooler"
            elif all(v > 0 for v in delta.values()):
                category = "all_hotter"
            elif not any(delta.values()):
                category = "all_in_line"
            elif min(delta.values()) < 0 < max(delta.values()):
                category = "mixed"
            else:
                category = "one_direction_with_in_line"
            assert doc["classification"] == category
            counts[category] += 1
            base, challenger = forecast["reaction"], forecast["reaction_plus_surprise"]
            assert doc["original_recorded_actions"] == [base["action"], challenger["action"]]
            assert (
                abs(
                    doc["original_incremental_net_pips"]
                    - (challenger["net_pips"] - base["net_pips"])
                )
                < 1e-8
            )
            if category in ("all_cooler", "all_hotter") and day not in FOCAL_DATES:
                other.append(doc)
    assert len(seen) == len(candidates) == len(profile["observations"]) == 38
    assert FOCAL_DATES == set(profile["comparison"]["focal_dates"])
    assert all(candidates[d]["classification"] in ("all_cooler", "all_hotter") for d in FOCAL_DATES)
    assert counts == profile["comparison"]["classification_counts"]
    assert (
        counts["all_cooler"] + counts["all_hotter"]
        == profile["comparison"]["all_four_same_nonzero"]
    )
    assert len(other) == profile["comparison"]["other_strict_dates"]
    changed = sum(len(set(r["original_recorded_actions"])) > 1 for r in other)
    assert changed == profile["comparison"]["other_strict_changed_actions"]
    increment = sum(Decimal(str(r["original_incremental_net_pips"])) for r in other)
    assert increment == Decimal(str(profile["comparison"]["other_strict_incremental_net_pips"]))
    return dict(scored_dates=len(seen), strict_other_dates=len(other), changed_other_dates=changed)


if __name__ == "__main__":
    print(json.dumps(verify(EVIDENCE / "data-driven-cpi-four-component-profile-20261119.json")))

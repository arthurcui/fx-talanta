"""Hash-bound research dataset registrations with a sealed holdout.

A registration freezes exact file hashes and period boundaries *before* any
strategy result is computed. Development and validation periods may be read
freely. The holdout may be opened once per frozen candidate, and each opening is
appended to an access log, so repeated peeking is visible and refused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

from fx_talanta.research import m1

SCHEMA = "fx-talanta-dataset-registration/1"
PERIODS = ("development", "validation", "holdout")
DEFAULT_BOUNDARIES = {
    "start": "2018-01-01",
    "development_end": "2024-01-01",
    "validation_end": "2025-07-01",
}


class HoldoutSealed(PermissionError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def epoch(day):
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp())


def coverage(manifest):
    out = {}
    for entry in manifest["files"].values():
        item = out.setdefault(
            entry["symbol"],
            {"first_day": entry["first_day"], "last_day": entry["last_day"], "minutes": 0},
        )
        item["first_day"] = min(item["first_day"], entry["first_day"])
        item["last_day"] = max(item["last_day"], entry["last_day"])
        item["minutes"] += entry["rows"]
        item.setdefault("ask_basis", set()).add(entry["ask_basis"])
        item.setdefault("sources", set()).add(entry["source"])
    for item in out.values():
        item["ask_basis"] = sorted(item["ask_basis"])
        item["sources"] = sorted(item["sources"])
    return dict(sorted(out.items()))


def build(data_root, boundaries=None, *, end=None):
    """Verify the data and return an unsaved registration document."""
    manifest = m1.read_manifest(data_root)
    hashes = m1.verify_files(data_root, manifest)
    if not hashes:
        raise ValueError("history manifest lists no files")
    cover = coverage(manifest)
    bounds = dict(DEFAULT_BOUNDARIES if boundaries is None else boundaries)
    if end is None:
        last = min(item["last_day"] for item in cover.values())
        end = date.fromisoformat(last).toordinal() + 1
        end = date.fromordinal(end).isoformat()
    bounds["end"] = end
    order = [bounds[k] for k in ("start", "development_end", "validation_end", "end")]
    if [date.fromisoformat(v) for v in order] != sorted({date.fromisoformat(v) for v in order}):
        raise ValueError("boundaries must be strictly increasing dates")
    for symbol, item in cover.items():
        if (
            item["first_day"] > bounds["start"]
            or item["last_day"]
            < date.fromordinal(date.fromisoformat(bounds["end"]).toordinal() - 1).isoformat()
        ):
            raise ValueError(f"{symbol} history does not cover the registered window")
    files = {
        key: {
            k: manifest["files"][key][k]
            for k in ("symbol", "source", "first_day", "last_day", "rows", "sha256", "ask_basis")
        }
        for key in hashes
    }
    body = {
        "schema": SCHEMA,
        "boundaries": bounds,
        "periods": {
            "development": [bounds["start"], bounds["development_end"]],
            "validation": [bounds["development_end"], bounds["validation_end"]],
            "holdout": [bounds["validation_end"], bounds["end"]],
        },
        "symbols": cover,
        "files": files,
        "fetcher_sha256": manifest.get("fetcher_sha256"),
        "provenance": "HISTORICAL_UNQUALIFIED",
        "holdout_policy": "one access per frozen candidate hash; every access is logged",
        "limitations": [
            "Vendor M1 candles; no FX-Talanta receipt times or revision history.",
            "Spreads are vendor quotes, not the execution broker's.",
            "Not M1/M3 qualification evidence; research screening only.",
        ],
    }
    body["dataset_id"] = hashlib.sha256(canonical(body).encode()).hexdigest()
    return body


def register(data_root, registry_root, boundaries=None, *, end=None):
    """Write an immutable registration; re-registering identical content is idempotent."""
    body = build(data_root, boundaries, end=end)
    folder = Path(registry_root) / body["dataset_id"][:16]
    target = folder / "registration.json"
    text = json.dumps(body, indent=2, sort_keys=True) + "\n"
    if target.exists():
        if target.read_text() != text:
            raise ValueError(f"conflicting registration already exists at {target}")
        return body, folder
    folder.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    tmp.write_text(text)
    tmp.replace(target)
    return body, folder


class Registered:
    """Read access to one registration's periods."""

    def __init__(self, folder, data_root):
        self.folder = Path(folder)
        self.data_root = Path(data_root)
        self.body = json.loads((self.folder / "registration.json").read_text())
        if self.body.get("schema") != SCHEMA:
            raise ValueError("unsupported registration schema")
        expected = dict(self.body)
        dataset_id = expected.pop("dataset_id")
        if hashlib.sha256(canonical(expected).encode()).hexdigest() != dataset_id:
            raise ValueError("registration content does not match its dataset id")
        self.dataset_id = dataset_id
        self._verified = False

    def verify(self):
        manifest = m1.read_manifest(self.data_root)
        hashes = m1.verify_files(self.data_root, manifest)
        for key, entry in self.body["files"].items():
            if hashes.get(key) != entry["sha256"]:
                raise ValueError(f"data no longer matches registration: {key}")
        self._verified = True

    def window(self, period):
        start, end = self.body["periods"][period]
        return epoch(start), epoch(end)

    def series(self, symbol, period, *, warmup_days=0, holdout_access=None):
        """Load one period (plus optional preceding warm-up history).

        Warm-up rows are for indicator state only; callers must not trade them.
        The holdout requires ``holdout_access(candidate_sha256, purpose)``.
        """
        if period not in PERIODS:
            raise ValueError(f"unknown period {period}")
        if period == "holdout":
            if holdout_access is None:
                raise HoldoutSealed("holdout is sealed; pass an explicit HoldoutAccess")
            self._record_holdout(holdout_access)
        full = self.full_series(symbol)
        start, end = self.window(period)
        return full.slice(start - warmup_days * 86_400, end), start, end

    def full_series(self, symbol):
        """All registered rows, including the holdout.

        Only for integrity counts that never compute strategy results or list holdout
        prices (see ``quality``). Strategy evaluation must use ``series``.
        """
        if not self._verified:
            self.verify()
        files = {k: v for k, v in self.body["files"].items() if v["symbol"] == symbol}
        return m1.load(self.data_root, symbol, files, cache_dir=self.folder / "cache")

    def _record_holdout(self, access):
        log = self.folder / "holdout-access.jsonl"
        entries = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        if any(e["candidate_sha256"] == access.candidate_sha256 for e in entries):
            raise HoldoutSealed(
                f"candidate {access.candidate_sha256[:12]} already used its holdout access"
            )
        entry = {
            "candidate_sha256": access.candidate_sha256,
            "purpose": access.purpose,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "prior_accesses": len(entries),
        }
        with log.open("a") as stream:
            stream.write(canonical(entry) + "\n")


class HoldoutAccess:
    def __init__(self, candidate_sha256, purpose):
        if len(candidate_sha256) != 64 or not purpose.strip():
            raise ValueError("holdout access needs a frozen candidate hash and a stated purpose")
        self.candidate_sha256 = candidate_sha256
        self.purpose = purpose


def main(argv=None):
    p = argparse.ArgumentParser(description="Register M1 history for research")
    p.add_argument("--data", required=True, help="folder containing manifest.json")
    p.add_argument("--registry", default=".local/research/datasets")
    p.add_argument("--start", default=DEFAULT_BOUNDARIES["start"])
    p.add_argument("--development-end", default=DEFAULT_BOUNDARIES["development_end"])
    p.add_argument("--validation-end", default=DEFAULT_BOUNDARIES["validation_end"])
    p.add_argument("--end", help="exclusive end date; default: day after the shortest coverage")
    args = p.parse_args(argv)
    body, folder = register(
        args.data,
        args.registry,
        {
            "start": args.start,
            "development_end": args.development_end,
            "validation_end": args.validation_end,
        },
        end=args.end,
    )
    print(json.dumps({"dataset_id": body["dataset_id"], "folder": str(folder)}, indent=2))
    print(json.dumps(body["periods"], indent=2))


if __name__ == "__main__":
    main()

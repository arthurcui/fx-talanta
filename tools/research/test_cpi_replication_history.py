import csv
import gzip
import json

from tools.research.cpi_replication_history import STOP, prepare_symbol, source_arrays
from tools.research.test_context_history import archive_tick_rows


def test_panel_boundary_precedes_price_parsing_and_preserves_stable_ties(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    archive_tick_rows(
        cache,
        "202312",
        [
            "20231231 183000000,1.20,1.21,0",
            "20231231 184501000,1.21,1.22,0",
            "20231231 184500000,1.22,1.23,0",
            "20231231 184501000,1.23,1.24,0",
            "20231231 185959749,1.21,1.22,0",
            "20231231 190000000,NEVER_PARSE,NEVER_PARSE,NEVER_PARSE",
        ],
    )
    archive = cache / "EURUSD-202312.zip"
    (at, bid, _), cuts, backwards = source_arrays(
        archive, "EURUSD", "202312", json.loads(archive.with_suffix(".json").read_text())
    )
    assert max(at) < STOP
    assert (cuts, backwards) == (1, 1)
    assert bid[2:4].tolist() == [1.21, 1.23]
    result = prepare_symbol(tmp_path, tmp_path, "EURUSD", months=["202312"])
    assert result["ticks"] == 5 and result["archives"][0]["excluded_before_price_parse"] == 1
    for key in ("minutes", "path"):
        with gzip.open(tmp_path / f"EURUSD-{key}.csv.gz", "rt") as stream:
            assert all(int(row["at_ms"]) < STOP for row in csv.DictReader(stream))

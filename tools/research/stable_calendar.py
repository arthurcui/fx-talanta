"""Reconstruct the event-calendar portion of the January 2024 historical study.

From the research checkout run `python -m tools.research.stable_calendar`
with pypdf and IANA time-zone data installed. Pass `--fetch` to restore missing
public inputs to .local/stable-session-calendar by the receipt's URL and SHA-256.
Reproduction fails if the publisher serves different bytes. Wayback payloads
must additionally match their CDX digests. No broker data is required.
"""

import argparse
import base64
import gzip
import hashlib
import html
import io
import json
import re
import urllib.request
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from tools.research.stable_calendar_vintages import parsed_snapshot

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".local/stable-session-calendar"
OUTPUT = ROOT / "docs/evidence/stable-calendar-january-2024.json"
SCOTIA = (
    "https://www.scotiabank.com/content/dam/scotiabank/sub-brands/"
    "scotiabank-economics/english/documents/the-global-week-ahead/globalweekahead"
)
ISSUES = (
    "20231117 20231124 20231201 20231208 20231215 20231221 20240105 20240112 20240119 20240126"
).split()
NY = ZoneInfo("America/New_York")
CET = ZoneInfo("Europe/Berlin")
HALF = timedelta(minutes=30)
DAY = timedelta(days=1)
PAIR = {"USD": ("EURUSD", "USDJPY"), "EUR": ("EURUSD",), "JPY": ("USDJPY",)}
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
ECB = "https://www.ecb.europa.eu/press/calendars/weekly/html/index.en.html"
BOJ = "https://www.boj.or.jp/en/about/calendar/index.htm"
FED = "https://www.federalreserve.gov/newsevents/2024-january.htm"
WAYBACK = {
    "ecb-cdx-20231203090913": (ECB, "BUDQKHAFOISXOW2XJ5LAEV5Z7O3WPZ57"),
    "ecb-cdx-20231211155149": (ECB, "RKMTT3P2AHUUO6AT6XPZHRTBGOXIUQ7R"),
    "ecb-cdx-20240119122344": (ECB, "46L5WQWJUDM6BFVBIPQI32JDHBER6PP7"),
    "fed-jan-cdx-20240105153937": (FED, "BP6DYIDC64NCQFDQSIQQU4RZTQ3MN6VM"),
    "boj-cdx-20240119152021": (BOJ, "RSQK2VNJHCAK663W4JSX654OISP74BK5"),
}
REFERENCE = {
    "mufg0119.html": "https://www.mufgresearch.com/fx/fx-weekly-19-january-2024/",
    "omb-2024.pdf": "https://bidenwhitehouse.archives.gov/wp-content/uploads/2023/09/pfei_schedule_release_dates_2024.pdf",
    "boj-announced.pdf": "https://www.boj.or.jp/en/mopo/mpmsche_minu/m_ref/mref230728a.pdf",
    "boj-silence.pdf": "https://www.boj.or.jp/about/release_2011/rel110422a.pdf",
    "fed-dates.html": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20230623a.htm",
}
POLICY = {
    "Fed external communications, prior 2023 rules": "https://www.federalreserve.gov/monetarypolicy/files/FOMC_RulesAuthPamphlet_202301.pdf",
    "ECB quiet period, 2019 text": "https://www.ecb.europa.eu/ecb-and-you/explainers/tell-me/html/what-is-the_quiet_period.en.html",
    "ECB meeting schedule, published September 2023": "https://www.ecb.europa.eu/press/pr/date/2023/html/ecb.pr230915~1f29267423.en.html",
    "BLS January selected releases, last modified November 17 2023": "https://www.bls.gov/schedule/2024/01_sched.htm",
    "Fed speech released January 8, 16:30 EST, retrospective omission audit only": "https://www.federalreserve.gov/newsevents/speech/files/bowman20240108a.pdf",
    "Eurostat schedule confirmation convention": "https://ec.europa.eu/eurostat/web/products-eurostat-news/w/wdn-20240102-1",
    "AIB primary Jan22-26 economic diary, cross-check": "https://www.aibni.co.uk/content/dam/aib/fxcentre/docs/weekly-brief/weekly-market-brief-january-22-26-2024.pdf",
    "Bundesbank January report and separately dated articles, audit only": "https://www.bundesbank.de/en/publications/reports/monthly-reports/monthly-report-january-2024-773864",
    "Japanese official labour, price and employment release audit, January": "https://www.jil.go.jp/english/estatis/esaikin/2024/e202401.html",
}


def stamp(value):
    return value.astimezone(UTC).strftime(TIME_FORMAT)


def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def plain(content):
    content = re.sub(r"<(script|style)\b.*?</\1>", "", content, flags=re.S | re.I)
    return html.unescape(re.sub("<[^>]+>", " ", content))


def load_sources():
    sources = {}
    data = {}
    for key, url in REFERENCE.items():
        body = (CACHE / key).read_bytes()
        sources[key] = {"url": url, "sha256": hashlib.sha256(body).hexdigest()}
        data[key] = body
    for key, (url, expected) in WAYBACK.items():
        body = (CACHE / (key + ".html")).read_bytes()
        capture = key.rsplit("-", 1)[1]
        calculated = base64.b32encode(hashlib.sha1(body).digest()).decode()
        if expected != calculated:
            raise ValueError("CDX hash mismatch: " + key)
        sources[key] = {
            "url": f"https://web.archive.org/web/{capture}id_/{url}",
            "available_by_utc": stamp(
                datetime.strptime(capture, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
            ),
            "cdx_sha1_base32": calculated,
            "sha256": hashlib.sha256(body).hexdigest(),
        }
        data[key] = gzip.decompress(body) if body.startswith(b"\x1f\x8b") else body
    return sources, data


def reviewed_bounds():
    # Coverage is a positive attestation for the named categories; each interval
    # also needs the exclusions below and each other independent research gate.
    return {
        "EURUSD": [
            ["2023-12-07T00:00:00Z", "2023-12-09T00:00:00Z", "ecb-cdx-20231203090913", "20231201"],
            ["2023-12-11T15:51:49Z", "2023-12-13T18:30:00Z", "ecb-cdx-20231211155149", "20231208"],
            [
                "2024-01-22T00:00:00Z",
                "2024-01-25T00:00:00Z",
                "ecb-cdx-20240119122344",
                "mufg0119.html",
            ],
        ],
        "USDJPY": [
            [
                "2024-01-22T00:00:00Z",
                "2024-01-22T14:30:00Z",
                "boj-cdx-20240119152021",
                "mufg0119.html",
            ],
        ],
    }


def merge(windows):
    merged = []
    for start, stop in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    return merged


def build():
    sources, data = load_sources()
    omb = " ".join(
        page.extract_text() for page in PdfReader(io.BytesIO(data["omb-2024.pdf"])).pages
    )
    for anchor in (
        "The Employment Situation 5",
        "Consumer Price Index 11",
        "Producer Price Indexes 12",
        "Personal Income and Outlays5 26",
    ):
        if anchor not in omb:
            raise ValueError("Missing dated OMB release-calendar control " + anchor)
    bounds = reviewed_bounds()
    evidence = []
    counts = {}
    categories = {"US": "USD", "EC": "EUR", "JN": "JPY"}

    # Broad named categories need an advance calendar and a policy-communications
    # source. Extra timestamped macro rows in these currencies also create vetoes.
    def veto(currency, instant, key, family, known, *, session_end=None):
        for pair in PAIR[currency]:
            start = max(instant - HALF, known)
            end = (session_end or instant) + HALF
            if start >= end:
                continue
            for left, right, *_ in bounds[pair]:
                if start < utc(right) and end > utc(left):
                    evidence.append((pair, stamp(start), stamp(end), key, family, stamp(known)))

    for issue in ISSUES:
        blob = (CACHE / (issue + ".pdf")).read_bytes()
        reader = PdfReader(io.BytesIO(blob))
        printed = datetime.strptime(issue, "%Y%m%d").date()
        mod = reader.metadata.modification_date
        vintage = datetime.combine(printed + DAY, time.min, NY)
        revised = mod.astimezone(NY).date() > printed
        sources[issue] = {
            "url": SCOTIA + issue + ".pdf",
            "sha256": hashlib.sha256(blob).hexdigest(),
            "printed_date": str(printed),
            "modified_utc": stamp(mod),
            "available_by_utc": None if revised else stamp(vintage),
            "vintage_basis": "Later-edited surviving PDF withheld"
            if revised
            else (
                "Publisher issue date, adopted after local day end; corroborated in covered "
                "intervals."
            ),
        }
        all_rows = Counter()
        for page in reader.pages:
            text = page.extract_text()
            if not ("Key Indicators for the week" in text or "Events for the week" in text):
                continue
            for country, md, hm, description in re.findall(
                r"^(US|EC|JN|FR|GE|IT|SP) (\d\d-\d\d) (?:(\d\d:\d\d) )?(.+)$", text, re.M
            ):
                currency = categories.get(country, "EUR")
                if country not in categories and not re.search(
                    r"ECB|CPI|PMI|[Ii]nflation|[Uu]nemploy", description
                ):
                    continue
                d = date.fromisoformat(f"{printed.year}-{md}")
                if d < printed - timedelta(days=25):
                    d = d.replace(year=d.year + 1)
                all_rows[currency] += 1
                if revised:
                    continue
                if hm:
                    when = datetime.combine(d, time.fromisoformat(hm), NY)
                else:
                    when = datetime.combine(d, time.min, NY)
                multi = not hm or bool(
                    re.search(r"speak|speech|conference|panel|discussion|testif", description, re.I)
                )
                end = datetime.combine(d + DAY, time.min, NY) if multi else None
                veto(
                    currency,
                    when,
                    issue,
                    "desk communication / uncertain endpoint" if multi else "desk macro",
                    vintage,
                    session_end=end,
                )
        counts[issue] = dict(sorted(all_rows.items()))
    # This independent January 19 edition supplies the week for which the
    # Scotiabank bytes are postdated. Its weekday table says BST in January;
    # the actual clock matches GMT on the ECB, US and Japan control rows.
    mufg = data["mufg0119.html"].decode()
    assert "Jan 19, 2024" in mufg
    mrows = []
    known = utc("2024-01-20T05:00:00Z")
    for row in re.findall(r"<tr\b.*?</tr>", mufg, re.S | re.I):
        cells = [
            plain(cell).strip()
            for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S | re.I)
        ]
        if len(cells) >= 4 and cells[0] in PAIR:
            ccy, day, hm, title = cells[:4]
            mrows.append((ccy, day, hm, title))
            if re.fullmatch(r"\d\d:\d\d", hm):
                when = datetime.strptime(day + hm, "%m/%d/%Y%H:%M").replace(tzinfo=UTC)
                # These primary windows end before any indicated policy presser.
                veto(ccy, when, "mufg0119.html", "MUFG weekly macro", known)
    assert ("EUR", "01/25/2024", "13:15", "ECB Deposit Facility Rate") in mrows
    assert any(x[:3] == ("JPY", "01/23/2024", "Tbc") for x in mrows)
    assert any(x[:3] == ("USD", "01/25/2024", "13:30") for x in mrows)
    assert any(x[:3] == ("JPY", "01/25/2024", "23:30") for x in mrows)
    # BoJ has an undecided release on Jan23 JST. Reject even a holding interval
    # reaching the start of its local day. Verified independently in two originals.
    boj = plain(data["boj-cdx-20240119152021"].decode())
    assert "undecided" in boj and "January 2024, full text" in boj
    for key in ("ecb-cdx-20231203090913", "ecb-cdx-20231211155149", "ecb-cdx-20240119122344"):
        text = plain(data[key].decode())
        pattern = (
            r"(?m)^\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday),\s+"
            r"(\d+ \w+ 20\d\d)\s*\n([\s\S]+?)Last modified:"
        )
        slot = utc(sources[key]["available_by_utc"])
        for days, block in re.findall(pattern, text):
            d = datetime.strptime(days, "%d %B %Y").date()
            hm = re.search(r"Time:\s*(\d\d:\d\d)\s*CET", block)
            when = datetime.combine(d, time.fromisoformat(hm[1]) if hm else time.min, CET)
            appearance = re.search(
                r"participation|speech|remarks|conference|panel|Q&A|meeting",
                block.split("Venue:")[0],
                re.I,
            )
            if "Event:" not in block:
                continue
            end = datetime.combine(d + DAY, time.min, CET) if appearance or not hm else None
            veto(
                "EUR",
                when,
                key,
                "ECB appearance or day-only" if end else "ECB release",
                slot,
                session_end=end,
            )
    # Inclusion comes from the prior forecast, not the later Bundesbank articles.
    buba = "20240121073242"
    sha1 = "FWND32MWM7TRWFT6BA3IUU7VQ7F7VRLK"
    path = CACHE / "ff-vintages" / (buba + ".html")
    days = parsed_snapshot(path, sha1)
    appearances = [e for d in days for e in d["events"] if e["id"] == 135338]
    if (
        len(appearances) != 1
        or appearances[0]["timeLabel"] != "Tentative"
        or appearances[0]["date"] != "Jan 24, 2024"
    ):
        raise ValueError("Unable to verify the tentative Bundesbank release date")
    buba_key = "ff-vintages/" + buba + ".html"
    sources[buba_key] = {
        "url": f"https://web.archive.org/web/{buba}id_/https://www.forexfactory.com/calendar/",
        "available_by_utc": "2024-01-21T07:32:42Z",
        "cdx_sha1_base32": sha1,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    # AIB independently lists both macro times. The capture establishes when
    # these forward entries were observable.
    for title, clock in [
        ("Consumer Confidence", "2024-01-23T15:00:00Z"),
        ("French Flash Manufacturing PMI", "2024-01-24T08:15:00Z"),
    ]:
        matching = [
            e
            for d in days
            for e in d["events"]
            if e["currency"] == "EUR"
            and e["name"] == title
            and e["dateline"] == int(utc(clock).timestamp())
        ]
        if len(matching) != 1:
            raise ValueError("Missing pre-release macro schedule: " + title)
        veto("EUR", utc(clock), buba_key, title, utc("2024-01-21T07:32:42Z"))
    veto(
        "EUR",
        datetime(2024, 1, 24, tzinfo=CET),
        buba_key,
        "Bundesbank monthly report, published date only",
        utc("2024-01-21T07:32:42Z"),
        session_end=datetime(2024, 1, 25, tzinfo=CET),
    )
    grouped = {}
    for pair in bounds:
        windows = [s[:2] for s in bounds[pair]]
        excluded = [[s, t] for sym, s, t, *_ in evidence if sym == pair]
        grouped[pair] = {
            "covered_utc": windows,
            "excluded_utc": merge(excluded),
            "witnesses": [{"span": s[:2], "official": s[2], "macro": s[3]} for s in bounds[pair]],
        }
    return {
        "schema": "stable-session-calendar/1",
        "coverage_basis": (
            "Bounded named-category retrospective qualification. Use only covered_utc minus "
            "excluded_utc."
            "Half-open UTC intervals; entire decision and holding window must fit. Absence "
            "elsewhere is UNKNOWN."
            "Static official policies are cross-checked with dated agendas; blackouts alone "
            "do not prove silence."
            "No market outcomes, holdout files or surprise values read."
        ),
        "required": {
            "USD": (
                "CPI/PPI/PCE, payrolls/unemployment/wages, JOLTS/claims/ECI; FOMC, minutes, "
                "press and material public monetary communications including regional "
                "policymakers."
            ),
            "EUR": (
                "Euro-area HICP/unemployment; ECB decisions, accounts, press, material "
                "Governing Council communications."
            ),
            "JPY": (
                "National/Tokyo CPI, labour force/jobs/wages; BoJ decision, Outlook, "
                "opinions/minutes, governor press and material Policy Board communications."
            ),
        },
        "bounds_reason": [
            "Closed coverage outside witnessed combinations. Fed Board calendars do not cover "
            "all district presidents. The Jan5 weekly PDF omitted Governor Bowman's Jan8 "
            "appearance. Her actual topics are retrospective; the conservative rule blocks "
            "scheduled policymaker appearances regardless of topic. The Dec15 weekly issue "
            "anticipates three regional Fed Goolsbee appearances in prose, without timestamps "
            "in its event table. The surviving January 19 Scotiabank file was modified "
            "January 23; it supplies no inputs for this week's mask.",
            "EUR windows require overlapping Fed/ECB market-sensitive communication "
            "restraints, contemporaneous official ECB weekly agenda, global macro week-ahead "
            "and dates in official releases/calendars. The official ECB weekly calendar "
            "covers the Executive Board; national Governors can also speak. Across the "
            "remaining weeks the two central-bank sites and third-party calendars do not "
            "establish the combined regional coverage. December 11 interval begins only at "
            "verified archive capture. December 13 terminates before the FOMC decision and "
            "press event; January 25 decision day is outside coverage.",
            "JPY January 22 before 14:30Z uses the January 19 BoJ official forward schedule, "
            "the July 2023 BoJ calendar, the simultaneous US and Japan policy quiet periods, "
            "and a dated global macro week-ahead. The January 23 JST untimed announcement "
            "begins its day at Jan 22 15:00Z. Japan's quiet rules allow parliamentary "
            "appearances; no such appearance is identified in the advance agenda for this "
            "interval. Other JPY weeks lack a complete, contemporaneously reconciled "
            "policy-communications source. No blanket clock-time exemption.",
            "Timed speeches with unresolved end times block the remainder of the local day "
            "plus the post-event buffer. A day-only Bundesbank outlook was already listed for "
            "Jan24; its release hour was unknown, so the full German day is excluded. Ledgers "
            "certify scheduled families only. Surprises, unwarned communications, emergency "
            "announcements and measured feed latency remain outside this retrospective "
            "calendar check.",
        ],
        "source_controls": POLICY,
        "sources": sources,
        "weekly_extracted_rows": counts,
        "pairs": grouped,
        "excluded_evidence": [list(row) for row in sorted(set(evidence))],
        "excluded_columns": [
            "pair",
            "start_utc",
            "end_utc",
            "source",
            "reason",
            "available_by_utc",
        ],
    }


def pinned_inputs(fetch):
    pinned = json.loads(OUTPUT.read_text(encoding="utf-8"))["sources"]
    for key, entry in pinned.items():
        if key in ISSUES:
            name = key + ".pdf"
        elif key in WAYBACK:
            name = key + ".html"
        elif key in REFERENCE or key == "ff-vintages/20240121073242.html":
            name = key
        else:
            raise ValueError("Unexpected input " + key)
        path = CACHE / name
        if fetch and not path.exists():
            request = urllib.request.Request(entry["url"], headers={"User-Agent": "FX research"})
            with urllib.request.urlopen(request, timeout=40) as response:
                body = response.read(8_000_000)
            if hashlib.sha256(body).hexdigest() != entry["sha256"]:
                raise ValueError("Retrieved bytes differ from the registered source: " + name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("Cached input changed: " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Restore absent pinned public inputs")
    parser.add_argument("--write", action="store_true", help="Regenerate the receipt")
    flags = parser.parse_args()
    pinned_inputs(flags.fetch)
    result = build()
    if flags.write:
        OUTPUT.write_bytes((json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode())
    elif result != json.loads(OUTPUT.read_text(encoding="utf-8")):
        raise ValueError("Calendar rebuild differs from the registered receipt")
    else:
        print("Calendar source fingerprints, coverage intervals and exclusions match.")

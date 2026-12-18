# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx>=0.27",
# ]
# ///
"""Fetch Kids Over Profits open data, geocode US facilities, and write data/facilities.json."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
OUT_FILE = ROOT / "data" / "facilities.json"
CENSUS_CACHE = RAW_DIR / "census_geocode_cache.json"

KOP_BASE = "https://kidsoverprofits.org/wp-content/uploads/kop-open-data"
UNSILENCED_DEATHS_URL = "https://www.unsilenced.org/facility-deaths/"
GEONAMES_US_ZIP = "https://download.geonames.org/export/zip/US.zip"
CENSUS_BATCH_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"

US_STATES = {
    "AL": (32.7794, -86.8287),
    "AK": (64.0685, -152.2782),
    "AZ": (34.2744, -111.6602),
    "AR": (34.8938, -92.4426),
    "CA": (37.1841, -119.4696),
    "CO": (38.9972, -105.5478),
    "CT": (41.6219, -72.7273),
    "DE": (38.9896, -75.5050),
    "DC": (38.9101, -77.0147),
    "FL": (28.6305, -82.4497),
    "GA": (32.6415, -83.4426),
    "HI": (20.2927, -156.3737),
    "ID": (44.3509, -114.6130),
    "IL": (40.0417, -89.1965),
    "IN": (39.8942, -86.2816),
    "IA": (42.0751, -93.4960),
    "KS": (38.4937, -98.3804),
    "KY": (37.5347, -85.3021),
    "LA": (31.0689, -91.9968),
    "ME": (45.3695, -69.2428),
    "MD": (39.0550, -76.7909),
    "MA": (42.2596, -71.8083),
    "MI": (44.3467, -85.4102),
    "MN": (46.2807, -94.3053),
    "MS": (32.7364, -89.6678),
    "MO": (38.3566, -92.4580),
    "MT": (47.0527, -109.6333),
    "NE": (41.5378, -99.7951),
    "NV": (39.3289, -116.6312),
    "NH": (43.6805, -71.5811),
    "NJ": (40.1907, -74.6728),
    "NM": (34.4071, -106.1126),
    "NY": (42.9538, -75.5268),
    "NC": (35.5557, -79.3877),
    "ND": (47.4501, -100.4659),
    "OH": (40.2862, -82.7937),
    "OK": (35.5889, -97.4943),
    "OR": (43.9336, -120.5583),
    "PA": (40.8781, -77.7996),
    "PR": (18.2208, -66.5901),
    "RI": (41.6762, -71.5562),
    "SC": (33.9169, -80.8964),
    "SD": (44.4443, -100.2263),
    "TN": (35.8580, -86.3505),
    "TX": (31.4757, -99.3312),
    "UT": (39.3055, -111.6703),
    "VT": (44.0687, -72.6658),
    "VA": (37.5215, -78.8537),
    "VI": (18.3358, -64.8963),
    "WA": (47.3826, -120.4472),
    "WV": (38.6409, -80.6227),
    "WI": (44.6243, -89.9941),
    "WY": (42.9957, -107.5512),
}

STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "puerto rico": "PR", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}

ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
CORP_SUFFIX_RE = re.compile(
    r"\b(inc|llc|corp|ltd|rtc|strtp|prtf|residential treatment center|treatment center|residential treatment|center|program|services|facility)\b"
)


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_table = False
        self.in_row = False
        self.in_cell = False
        self.rows: list[list[str]] = []
        self.cur_row: list[str] = []
        self.cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.in_table = True
        elif self.in_table and tag == "tr":
            self.in_row = True
            self.cur_row = []
        elif self.in_row and tag in ("td", "th"):
            self.in_cell = True
            self.cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self.in_table = False
        elif tag == "tr" and self.in_row:
            self.in_row = False
            if self.cur_row:
                self.rows.append(self.cur_row)
        elif tag in ("td", "th") and self.in_cell:
            self.in_cell = False
            self.cur_row.append(re.sub(r"\s+", " ", "".join(self.cur_cell)).strip())

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.cur_cell.append(data)


def norm_fac_name(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def core_fac_name(s: str) -> str:
    n = norm_fac_name(s)
    c = re.sub(r"\s+", " ", CORP_SUFFIX_RE.sub(" ", n)).strip()
    return c if len(c) >= 10 else ""


def collect_student_deaths(us_facs: list[dict], raw_dir: Path) -> dict[int, dict]:
    """Cross-match documented student deaths across KOP datasets and Unsilenced."""
    fac_by_id = {f["id"]: f for f in us_facs}

    primary_by_name: dict[str, set[int]] = defaultdict(set)
    primary_by_name_st: dict[tuple[str, str], set[int]] = defaultdict(set)
    primary_compact: dict[str, set[int]] = defaultdict(set)
    alias_by_name: dict[str, set[int]] = defaultdict(set)
    alias_by_name_st: dict[tuple[str, str], set[int]] = defaultdict(set)
    core_by_name: dict[str, set[int]] = defaultdict(set)
    core_by_name_st: dict[tuple[str, str], set[int]] = defaultdict(set)

    for f in us_facs:
        fid = f["id"]
        st = norm_state(f.get("state") or "")
        pn = norm_fac_name(f.get("name") or "")
        if pn:
            primary_by_name[pn].add(fid)
            if len(pn.replace(" ", "")) >= 6:
                primary_compact[pn.replace(" ", "")].add(fid)
            if st:
                primary_by_name_st[(pn, st)].add(fid)
        pc = core_fac_name(f.get("name") or "")
        if pc:
            core_by_name[pc].add(fid)
            if st:
                core_by_name_st[(pc, st)].add(fid)
        for alt in [f.get("legal_name")] + (f.get("other_names") or []) + (f.get("dba_names") or []):
            an = norm_fac_name(alt or "")
            if an:
                alias_by_name[an].add(fid)
                if st:
                    alias_by_name_st[(an, st)].add(fid)

    def match_facility(raw_name: str, state: str = "") -> list[int]:
        n = norm_fac_name(raw_name)
        st = norm_state(state)
        if not n or len(n) < 4:
            return []
        if st and (n, st) in primary_by_name_st:
            return sorted(primary_by_name_st[(n, st)])
        if n in primary_by_name and len(primary_by_name[n]) <= 2:
            return sorted(primary_by_name[n])
        nc = n.replace(" ", "")
        if nc in primary_compact and len(primary_compact[nc]) <= 2:
            return sorted(primary_compact[nc])
        if st and (n, st) in alias_by_name_st and len(alias_by_name_st[(n, st)]) <= 2:
            return sorted(alias_by_name_st[(n, st)])
        if not st and n in alias_by_name and len(alias_by_name[n]) <= 2:
            return sorted(alias_by_name[n])
        c = core_fac_name(raw_name)
        if c:
            if st and (c, st) in core_by_name_st and len(core_by_name_st[(c, st)]) == 1:
                return sorted(core_by_name_st[(c, st)])
            if not st and c in core_by_name and len(core_by_name[c]) == 1:
                return sorted(core_by_name[c])
        return []

    records: dict[int, dict] = defaultdict(lambda: {"sources": set(), "notes": [], "unsilenced": []})

    # 1. Kids Over Profits facility criticalIncidents
    for f in us_facs:
        ci = (f.get("record") or {}).get("criticalIncidents") or {}
        if not isinstance(ci, dict):
            continue
        if ci.get("hasDeaths"):
            records[f["id"]]["sources"].add("Kids Over Profits")
        for item in ci.get("customIncidents") or []:
            if not isinstance(item, str):
                continue
            if not re.match(r"^[^:]{0,25}:\s*(Death|Deaths|Fatality|Student Death)\s*:", item, re.I):
                continue
            low = item.lower()
            if re.search(r"\b(founder|director|staff member|employee|counselor)\b.{0,30}\bdied\b", low) and not re.search(
                r"\b(student|resident|youth|teen|boy|girl|child|camper|patient|year-old)\b", low
            ):
                continue
            records[f["id"]]["sources"].add("Kids Over Profits")
            cleaned = re.sub(r"\s*\((?:r/troubledteens|HEAL|Fornits|archived|https?://)[^)]*\)\s*$", "", item).strip()
            cleaned = re.sub(r"\s*\([^)]*(?:wiki|archived|https?://)[^)]*\)\s*$", "", cleaned).strip()
            cleaned = re.sub(r"^([^:]{0,25}):\s*Death:\s*", r"\1: ", cleaned, flags=re.I)
            if len(cleaned) > 160:
                cleaned = cleaned[:157].rsplit(" ", 1)[0].rstrip(".,;:( ") + "..."
            if cleaned and cleaned not in records[f["id"]]["notes"]:
                records[f["id"]]["notes"].append(cleaned)

    # 2. Kids Over Profits severe inspection findings tagged "Death"
    sf_path = raw_dir / "severe-findings.json"
    if sf_path.exists():
        for row in json.loads(sf_path.read_text()):
            if not any(str(k).strip().lower() == "death" for k in (row.get("kinds_of_harm") or [])):
                continue
            raw_name = row.get("facility_name") or ""
            st = row.get("state") or ""
            fids = match_facility(raw_name, st)
            if not fids and "/" in raw_name:
                for part in raw_name.split("/"):
                    fids = match_facility(part.split(" dba ")[0], st)
                    if fids:
                        break
            for fid in fids:
                records[fid]["sources"].add("State inspection")
                dt = (row.get("finding_date") or "").strip()
                note = f"State inspection report ({dt}) cites a client death" if dt else "State inspection report cites a client death"
                if note not in records[fid]["notes"]:
                    records[fid]["notes"].append(note)

    # 3. Kids Over Profits wrongful death lawsuits
    lw_path = raw_dir / "lawsuits.json"
    lwf_path = raw_dir / "lawsuit-facilities.json"
    if lw_path.exists() and lwf_path.exists():
        lw_by_id = {r["id"]: r for r in json.loads(lw_path.read_text())}
        for link in json.loads(lwf_path.read_text()):
            fid = link.get("facility_id")
            if fid not in fac_by_id:
                continue
            lw = lw_by_id.get(link.get("lawsuit_id"))
            if not lw:
                continue
            claims_tags = " ".join((lw.get("claims") or []) + (lw.get("tags") or []))
            if re.search(r"wrongful[_ ]death|\bdeath\b", claims_tags, re.I):
                records[fid]["sources"].add("Wrongful death lawsuit")
                cname = (lw.get("case_name") or "").strip()
                note = f"Wrongful death lawsuit ({cname})" if cname else "Wrongful death lawsuit"
                if note not in records[fid]["notes"]:
                    records[fid]["notes"].append(note[:170])

    # 4. Kids Over Profits single-facility news articles tagged "Child Death"
    nw_path = raw_dir / "news.json"
    nwf_path = raw_dir / "news-facilities.json"
    if nw_path.exists() and nwf_path.exists():
        nw_by_id = {r["id"]: r for r in json.loads(nw_path.read_text())}
        for link in json.loads(nwf_path.read_text()):
            fid = link.get("facility_id")
            if fid not in fac_by_id:
                continue
            nw = nw_by_id.get(link.get("news_id"))
            if not nw or len(nw.get("facilities_mentioned") or []) != 1:
                continue
            cws = [c.strip().lower() for c in (nw.get("content_warnings") or [])]
            if "child death" not in cws:
                continue
            txt = f"{nw.get('article_title') or ''} {nw.get('summary') or ''}".lower()
            if "death row" in txt:
                continue
            if re.search(r"\b(died|death|dead|killed|suicide|drowned|remains|fatal|homicide|asphyx|manslaughter)\b", txt):
                records[fid]["sources"].add("News archive")
                yr = (nw.get("publication_date") or "")[:4]
                title = (nw.get("article_title") or "").strip()
                note = f"News ({yr}): {title}" if yr else f"News: {title}"
                if note not in records[fid]["notes"]:
                    records[fid]["notes"].append(note[:170])

    # 5. Unsilenced Facility Deaths registry
    unsilenced_path = raw_dir / "unsilenced_facility_deaths.html"
    if unsilenced_path.exists():
        parser = _TableParser()
        parser.feed(unsilenced_path.read_text(errors="replace"))
        for row in parser.rows[1:]:
            if len(row) < 5:
                continue
            yr, victim, fac_name, cause, age = row[0], row[1], row[2], row[3], row[4]
            for fid in match_facility(fac_name):
                records[fid]["sources"].add("Unsilenced")
                entry = (yr.strip(), victim.strip(), cause.strip(), age.strip())
                if entry not in records[fid]["unsilenced"]:
                    records[fid]["unsilenced"].append(entry)

    out: dict[int, dict] = {}
    for fid, info in records.items():
        notes: list[str] = []
        for yr, victim, cause, age in info["unsilenced"]:
            parts = [p for p in (yr, victim) if p and p.lower() != "unknown"]
            meta = []
            if age and age.lower() != "unknown":
                meta.append(f"age {age}")
            if cause and cause.lower() != "unknown":
                meta.append(cause)
            line = " ".join(parts) if parts else "Documented fatality"
            if meta:
                line = f"{line} ({', '.join(meta)})"
            notes.append(line)
        for n in info["notes"]:
            if len(notes) >= 4:
                break
            notes.append(n)
        out[fid] = {
            "count": max(len(info["unsilenced"]), 1),
            "sources": sorted(info["sources"]),
            "notes": notes[:4],
        }
    return out


def download_file(client: httpx.Client, url: str, dest: Path, refresh: bool) -> None:
    if dest.exists() and not refresh:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {url} -> {dest}")
    resp = client.get(url, follow_redirects=True)
    resp.raise_for_status()
    dest.write_bytes(resp.content)


def norm_city(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"^st\.?\s+", "saint ", s)
    s = re.sub(r"^mt\.?\s+", "mount ", s)
    s = re.sub(r"^ft\.?\s+", "fort ", s)
    s = re.sub(r"[^a-z0-9\s]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def load_geonames_us(
    zip_path: Path,
) -> tuple[
    dict[str, tuple[float, float]],
    dict[tuple[str, str], tuple[float, float]],
    dict[tuple[str, str], tuple[float, float]],
]:
    zip_coords: dict[str, tuple[float, float]] = {}
    city_buckets: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    county_buckets: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)

    with zipfile.ZipFile(zip_path) as zf:
        raw = zf.read("US.txt").decode("utf-8", errors="replace")

    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 11:
            continue
        postal = parts[1].strip()
        place = parts[2].strip()
        state = parts[4].strip().upper()
        county = parts[5].strip()
        try:
            lat = float(parts[9])
            lng = float(parts[10])
        except ValueError:
            continue
        if postal and len(postal) == 5:
            zip_coords[postal] = (lat, lng)
        if place and state in US_STATES:
            norm = norm_city(place)
            city_buckets[(norm, state)].append((lat, lng))
            compact = norm.replace(" ", "")
            if compact != norm:
                city_buckets[(compact, state)].append((lat, lng))
        if county and state in US_STATES:
            cnorm = norm_city(re.sub(r"\s+county$", "", county, flags=re.I))
            county_buckets[(cnorm, state)].append((lat, lng))

    def average_buckets(buckets: dict[tuple[str, str], list[tuple[float, float]]]) -> dict[tuple[str, str], tuple[float, float]]:
        return {
            key: (
                sum(p[0] for p in pts) / len(pts),
                sum(p[1] for p in pts) / len(pts),
            )
            for key, pts in buckets.items()
        }

    return zip_coords, average_buckets(city_buckets), average_buckets(county_buckets)


def norm_state(s: str) -> str:
    s = (s or "").strip()
    if len(s) == 2 and s.upper() in US_STATES:
        return s.upper()
    return STATE_NAMES.get(s.lower(), "")


def clean_zip(z: str) -> str:
    m = ZIP_RE.search(z or "")
    return m.group(1) if m else ""


def extract_location(fac: dict, addr_by_name: dict[str, list[dict]]) -> dict[str, str]:
    loc = (fac.get("record") or {}).get("location") or {}
    street = (fac.get("street") or loc.get("street") or "").strip()
    city = (fac.get("city") or loc.get("city") or "").strip()
    state = norm_state(fac.get("state") or loc.get("state") or "")
    zcode = clean_zip(fac.get("zip") or loc.get("zip") or "")
    raw = (loc.get("raw") or "").strip()
    text = (loc.get("text") or "").strip()

    # Check auxiliary addresses file if missing city/zip
    if not city or not zcode:
        for extra in addr_by_name.get((fac.get("name") or "").strip().lower(), []):
            ex_state = norm_state(extra.get("state") or "")
            if state and ex_state and ex_state != state:
                continue
            if not street and (extra.get("street") or "").strip():
                street = extra["street"].strip()
            if not city and (extra.get("city") or "").strip():
                city = extra["city"].strip()
            if not state and ex_state:
                state = ex_state
            if not zcode:
                zcode = clean_zip(extra.get("zip") or "")

    # Recover ZIP from raw/street/text
    if not zcode:
        for candidate in (raw, street, text):
            z = clean_zip(candidate)
            if z:
                zcode = z
                break

    # Recover "City, ST" from text, raw, or facility name
    if not city:
        for candidate in (text, raw, fac.get("name") or ""):
            m = re.search(r"(?:^|[–\-,(]\s*)([A-Za-z][A-Za-z.\s]{1,30}),\s*([A-Z]{2})\b", candidate)
            if m and m.group(2) in US_STATES:
                cand_city = m.group(1).strip()
                if not any(ch.isdigit() for ch in cand_city):
                    city = cand_city
                    if not state:
                        state = m.group(2)
                    break

    # Recover state from raw/text if still missing
    if not state:
        for candidate in (text, raw):
            m = re.search(r",\s*([A-Z]{2})\b", candidate)
            if m and m.group(1) in US_STATES:
                state = m.group(1)
                break

    return {
        "street": street,
        "city": city,
        "state": state,
        "zip": zcode,
        "raw": raw,
    }


def is_geocodable_street(street: str) -> bool:
    s = street.strip()
    if not s or len(s) < 4 or len(s) > 100:
        return False
    low = s.lower()
    if low.startswith(("po box", "p.o. box", "p. o. box", "p o box")):
        return False
    return any(ch.isdigit() for ch in s)


def geocode_census_batch(batch: list[tuple[str, str, str, str, str]], batch_idx: int) -> dict[str, tuple[float, float]]:
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in batch:
        writer.writerow(row)
    payload = buf.getvalue().encode("utf-8")

    for attempt in range(3):
        try:
            with httpx.Client(timeout=90.0) as client:
                resp = client.post(
                    CENSUS_BATCH_URL,
                    data={"benchmark": "Public_AR_Current"},
                    files={"addressFile": ("addresses.csv", payload, "text/csv")},
                )
                resp.raise_for_status()
            results: dict[str, tuple[float, float]] = {}
            reader = csv.reader(io.StringIO(resp.text))
            for cols in reader:
                if len(cols) >= 6 and cols[2].strip() == "Match":
                    fid = cols[0].strip()
                    coords = cols[5].strip()
                    if "," in coords:
                        lon_s, lat_s = coords.split(",", 1)
                        try:
                            lat, lng = float(lat_s), float(lon_s)
                            if 15.0 <= lat <= 72.0 and -180.0 <= lng <= -64.0:
                                results[fid] = (lat, lng)
                        except ValueError:
                            pass
            print(f"  Census batch {batch_idx}: matched {len(results)}/{len(batch)}")
            return results
        except Exception as exc:
            wait = 2 * (attempt + 1)
            print(f"  Census batch {batch_idx} attempt {attempt + 1} failed ({exc}); retrying in {wait}s...", file=sys.stderr)
            time.sleep(wait)
    return {}


def run_census_geocoding(
    candidates: list[tuple[str, str, str, str, str]],
    cache_path: Path,
    refresh_cache: bool,
) -> dict[str, tuple[float, float]]:
    cache: dict[str, list[float] | None] = {}
    if cache_path.exists() and not refresh_cache:
        cache = json.loads(cache_path.read_text())

    todo = [row for row in candidates if row[0] not in cache]
    print(f"Census geocoder: {len(candidates)} street candidates ({len(candidates) - len(todo)} cached, {len(todo)} to query)")

    if todo:
        batch_size = 500
        batches = [todo[i : i + batch_size] for i in range(0, len(todo), batch_size)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(geocode_census_batch, batch, idx + 1): batch
                for idx, batch in enumerate(batches)
            }
            for fut in as_completed(futs):
                batch = futs[fut]
                matched = fut.result()
                for row in batch:
                    fid = row[0]
                    if fid in matched:
                        cache[fid] = [matched[fid][0], matched[fid][1]]
                    else:
                        cache[fid] = None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache))

    return {k: (v[0], v[1]) for k, v in cache.items() if v is not None}


def spread_overlaps(items: list[dict]) -> None:
    """Apply tiny deterministic golden-angle offsets when markers share exact coordinates."""
    buckets: dict[tuple[float, float, str], list[dict]] = defaultdict(list)
    for item in items:
        key = (round(item["lat"], 4), round(item["lng"], 4), item["p"])
        buckets[key].append(item)

    step_by_precision = {
        "address": 0.00018,
        "zip": 0.0028,
        "city": 0.0042,
        "county": 0.012,
        "state": 0.055,
    }
    golden = 2.399963229728653

    for (_, _, prec), group in buckets.items():
        if len(group) <= 1:
            continue
        group.sort(key=lambda x: x["id"])
        step = step_by_precision.get(prec, 0.003)
        lat0 = group[0]["lat"]
        cos_lat = max(math.cos(math.radians(lat0)), 0.25)
        for i, item in enumerate(group):
            if i == 0 and prec != "state":
                continue
            r = step * math.sqrt(i + (1 if prec == "state" else 0))
            theta = i * golden
            item["lat"] = round(item["lat"] + r * math.sin(theta), 5)
            item["lng"] = round(item["lng"] + (r * math.cos(theta)) / cos_lat, 5)


def format_address(loc: dict[str, str]) -> str:
    parts = []
    if loc["street"] and loc["street"].strip().lower() != loc["city"].strip().lower():
        parts.append(loc["street"])
    city_state = ", ".join(p for p in (loc["city"], loc["state"]) if p)
    if city_state:
        parts.append(f"{city_state} {loc['zip']}".strip())
    elif loc["zip"]:
        parts.append(loc["zip"])
    return ", ".join(parts) if parts else loc["raw"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Re-download all files and clear Census geocode cache")
    parser.add_argument("--refresh-sources", action="store_true", help="Re-download KOP and Unsilenced data while keeping geocode cache")
    parser.add_argument("--skip-census", action="store_true", help="Use ZIP/city/state centroids only (no Census API)")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR, help="Directory for downloaded source files and geocode cache")
    parser.add_argument("--out", type=Path, default=OUT_FILE, help="Output JSON path")
    parser.add_argument("--min-mapped", type=int, default=4000, help="Fail if fewer facilities than this are mapped")
    parser.add_argument("--min-deaths", type=int, default=100, help="Fail if fewer facilities with deaths than this are matched")
    args = parser.parse_args()

    raw_dir: Path = args.raw_dir
    out_file: Path = args.out
    census_cache = raw_dir / "census_geocode_cache.json"
    refresh_sources = args.refresh or args.refresh_sources

    with httpx.Client(timeout=60.0, headers={"User-Agent": "troubled-teens-map-updater/1.0"}) as client:
        download_file(client, f"{KOP_BASE}/manifest.json", raw_dir / "manifest.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/facilities.json", raw_dir / "facilities.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/facility-addresses.json", raw_dir / "facility-addresses.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/severe-findings.json", raw_dir / "severe-findings.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/lawsuits.json", raw_dir / "lawsuits.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/lawsuit-facilities.json", raw_dir / "lawsuit-facilities.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/news.json", raw_dir / "news.json", refresh_sources)
        download_file(client, f"{KOP_BASE}/news-facilities.json", raw_dir / "news-facilities.json", refresh_sources)
        download_file(client, UNSILENCED_DEATHS_URL, raw_dir / "unsilenced_facility_deaths.html", refresh_sources)
        download_file(client, GEONAMES_US_ZIP, raw_dir / "geonames_US.zip", args.refresh)

    manifest = json.loads((raw_dir / "manifest.json").read_text())
    facilities = json.loads((raw_dir / "facilities.json").read_text())
    addresses = json.loads((raw_dir / "facility-addresses.json").read_text())

    addr_by_name: dict[str, list[dict]] = defaultdict(list)
    for a in addresses:
        name = (a.get("facility") or "").strip().lower()
        if name:
            addr_by_name[name].append(a)

    zip_coords, city_coords, county_coords = load_geonames_us(raw_dir / "geonames_US.zip")
    print(f"Loaded GeoNames US: {len(zip_coords)} ZIPs, {len(city_coords)} city keys, {len(county_coords)} counties")

    us_facs = [
        f for f in facilities
        if (f.get("country") or "").strip() in ("United States", "USA", "US")
    ]
    print(f"US facilities in dataset: {len(us_facs)}")

    death_records = collect_student_deaths(us_facs, raw_dir)
    print(f"US facilities with documented student deaths: {len(death_records)}")

    extracted: dict[int, dict[str, str]] = {}
    census_rows: list[tuple[str, str, str, str, str]] = []
    for f in us_facs:
        fid = f["id"]
        loc = extract_location(f, addr_by_name)
        extracted[fid] = loc
        if is_geocodable_street(loc["street"]) and (loc["zip"] or (loc["city"] and loc["state"])):
            census_rows.append((str(fid), loc["street"], loc["city"], loc["state"], loc["zip"]))

    census_hits: dict[str, tuple[float, float]] = {}
    if not args.skip_census:
        census_hits = run_census_geocoding(census_rows, census_cache, args.refresh)

    mapped: list[dict] = []
    unmapped = 0
    prec_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()

    for f in us_facs:
        fid = f["id"]
        loc = extracted[fid]
        lat = lng = None
        prec = ""

        city_norm = norm_city(loc["city"]) if loc["city"] else ""
        city_compact = city_norm.replace(" ", "")
        county_norm = norm_city(re.sub(r"\s+county$", "", loc["city"], flags=re.I)) if loc["city"] else ""

        if str(fid) in census_hits:
            lat, lng = census_hits[str(fid)]
            prec = "address"
        elif loc["zip"] and loc["zip"] in zip_coords:
            lat, lng = zip_coords[loc["zip"]]
            prec = "zip"
        elif city_norm and loc["state"] and (city_norm, loc["state"]) in city_coords:
            lat, lng = city_coords[(city_norm, loc["state"])]
            prec = "city"
        elif city_compact and loc["state"] and (city_compact, loc["state"]) in city_coords:
            lat, lng = city_coords[(city_compact, loc["state"])]
            prec = "city"
        elif county_norm and loc["state"] and (county_norm, loc["state"]) in county_coords:
            lat, lng = county_coords[(county_norm, loc["state"])]
            prec = "county"
        elif loc["state"] and loc["state"] in US_STATES:
            lat, lng = US_STATES[loc["state"]]
            prec = "state"
        else:
            unmapped += 1
            continue

        status = (f.get("status") or "Unknown").strip() or "Unknown"
        prec_counts[prec] += 1
        status_counts[status] += 1

        entry: dict = {
            "id": fid,
            "n": (f.get("name") or "").strip(),
            "s": status,
            "st": loc["state"],
            "lat": round(lat, 5),
            "lng": round(lng, 5),
            "p": prec,
        }
        if loc["city"]:
            entry["c"] = loc["city"]
        addr_str = format_address(loc)
        if addr_str:
            entry["a"] = addr_str
        ftype = (f.get("facility_type") or "").strip()
        if ftype:
            entry["t"] = ftype
        if f.get("start_year"):
            entry["y1"] = str(f["start_year"]).strip()
        if f.get("end_year"):
            entry["y2"] = str(f["end_year"]).strip()
        ops = [o.strip() for o in (f.get("operators") or []) if o and o.strip()]
        if ops:
            entry["op"] = ops
        aka = [x.strip() for x in (f.get("other_names") or []) if x and x.strip()]
        if aka:
            entry["aka"] = aka[:5]
        funding = [x.strip() for x in (f.get("funding") or []) if x and x.strip()]
        if funding:
            entry["fn"] = funding
        if f.get("page_url"):
            entry["u"] = f["page_url"].strip()
        if fid in death_records:
            dinfo = death_records[fid]
            entry["d"] = dinfo["count"]
            entry["ds"] = dinfo["sources"]
            if dinfo["notes"]:
                entry["dn"] = dinfo["notes"]

        mapped.append(entry)

    spread_overlaps(mapped)

    mapped_deaths = sum(1 for item in mapped if item.get("d"))

    if len(mapped) < args.min_mapped:
        raise SystemExit(f"Aborting: only {len(mapped)} mapped facilities (min {args.min_mapped})")
    if mapped_deaths < args.min_deaths:
        raise SystemExit(f"Aborting: only {mapped_deaths} death-flagged facilities (min {args.min_deaths})")

    output = {
        "meta": {
            "source": "Kids Over Profits Open Data",
            "source_url": "https://kidsoverprofits.org/open-data/",
            "deaths_source": "Kids Over Profits & Unsilenced Facility Deaths",
            "deaths_source_url": UNSILENCED_DEATHS_URL,
            "license": manifest.get("license", "CC BY-SA 4.0"),
            "generated_at": manifest.get("generated_at", ""),
            "total_us": len(us_facs),
            "mapped": len(mapped),
            "mapped_with_deaths": mapped_deaths,
            "unmapped": unmapped,
            "precision_counts": dict(prec_counts),
            "status_counts": dict(status_counts),
        },
        "facilities": mapped,
    }

    # Skip writing if existing facilities array is identical (avoids timestamp-only churn)
    if out_file.exists():
        try:
            existing = json.loads(out_file.read_text())
            if existing.get("facilities") == mapped:
                print("No changes in facility records; keeping existing output file.")
                return
        except Exception:
            pass

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(output, separators=(",", ":")))
    size_kb = out_file.stat().st_size / 1024
    print(f"\nWrote {out_file} ({size_kb:.1f} KB)")
    print(f"Mapped: {len(mapped)} / {len(us_facs)} (unmapped: {unmapped}, with deaths: {mapped_deaths})")
    print(f"Precision: {dict(prec_counts)}")
    print(f"Status: {dict(status_counts)}")


if __name__ == "__main__":
    main()

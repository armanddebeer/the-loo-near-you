"""Cleanse + geocode the multi-city Sneaky Mode hotels/hostels CSV for Poopal.

    python cleanse_hotels.py                 # cleanse, geocode (Photon/OSM), write outputs
    python cleanse_hotels.py --no-geocode    # cleanse only, re-use data/raw/hotel_geocode_cache.json

Input : data/raw/germany_hotels_hostels_v2.csv  (id,city,name,street,postal_code,type,toilet_access,source_url)
        data/berlin_hotels.csv                  (5 hand-verified Berlin luxury hotels: rich tips + exact coords)
Output: data/germany_hotels.csv                 (cleansed, merged, geocoded)
        data/germany_hotels_cleansing_report.md (audit report)
        data/raw/hotel_geocode_cache.json       (Photon answers, so a re-run is reproducible offline)

Steps (each one is counted and written to the report):
  1. Parse with csv.DictReader; drop footer/malformed lines (e.g. "... 83 lines not shown ...").
  2. Text fields: strip tags/newlines/tabs, collapse repeated spaces, trim (same helper as cleanse_dataset.py).
  3. City names -> spelling of the city picker / toilets data (München -> Munich, Köln -> Cologne,
     Frankfurt am Main -> Frankfurt) using cleanse_dataset.CITY_CANONICAL.
  4. type -> hotel | hostel; toilet_access -> yes | no | customers | unknown.
  5. postal_code kept as a 5-digit TEXT value (leading zeros kept: 04109); anything else -> blank.
  6. source_url: trimmed; non-URL text ("Business search listing") moves to source_name.
  7. Merge the 5 curated Berlin hotels (their descriptions and exact coordinates win) and de-duplicate by
     normalised (city, name), so "The Ritz-Carlton Berlin" exists once.
  8. Geocode every hotel without coordinates with Photon (OSM data): "<name>, <street>, <city>, Germany",
     one retry on "<street>, <postal> <city>, Germany". A hit is kept only if it is inside Germany's bounding
     box, within 25 km of the city centre AND really matches the hotel (similar name, or same street and
     house number). Anything else is left EMPTY: no fabricated pins.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from cleanse_dataset import BBOX, CITY_CANONICAL, clean_text, in_box

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_DEFAULT = os.path.join(BASE_DIR, "data", "raw", "germany_hotels_hostels_v2.csv")
CURATED_DEFAULT = os.path.join(BASE_DIR, "data", "berlin_hotels.csv")
OUT_DEFAULT = os.path.join(BASE_DIR, "data", "germany_hotels.csv")
REPORT_DEFAULT = os.path.join(BASE_DIR, "data", "germany_hotels_cleansing_report.md")
CACHE_DEFAULT = os.path.join(BASE_DIR, "data", "raw", "hotel_geocode_cache.json")

PHOTON_URL = "https://photon.komoot.io/api/"
MAX_CITY_DISTANCE_KM = 25.0
TIMEOUT_S = 5
THREADS = 6

# City centres (lat, lon) used ONLY to sanity-check geocoder answers (never as hotel coordinates).
CITY_CENTERS = {
    "Berlin": (52.5200, 13.4050), "Hamburg": (53.5511, 9.9937), "Munich": (48.1351, 11.5820),
    "Cologne": (50.9375, 6.9603), "Frankfurt": (50.1109, 8.6821), "Stuttgart": (48.7758, 9.1829),
    "Dortmund": (51.5136, 7.4653), "Düsseldorf": (51.2277, 6.7735), "Leipzig": (51.3397, 12.3731),
    "Essen": (51.4556, 7.0116), "Ahrensburg": (53.6740, 10.2396), "Großhansdorf": (53.6684, 10.2828),
}

OUT_COLUMNS = [
    "id", "city", "district", "name", "street", "postal_code", "type", "toilet_access",
    "latitude", "longitude", "geocode_method", "opening_hours", "lobby_tip",
    "source_url", "source_name", "curated",
]
RAW_COLUMNS = ["id", "city", "name", "street", "postal_code", "type", "toilet_access", "source_url"]

YES = {"yes", "ja", "true", "1", "y", "j"}
NO = {"no", "nein", "false", "0", "n"}
UNKNOWN = {"", "unknown", "nan", "none", "null", "n/a", "na", "?", "unbekannt", "-"}
HOSTEL_WORDS = ("hostel", "jugendherberge", "backpacker")


# ---------------------------------------------------------------- helpers
def ascii_key(text: str) -> str:
    """Lower-case, umlauts/accents folded, letters+digits only (for matching)."""
    text = (text or "").lower().replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", text)


def name_key(name: str) -> str:
    """Name key for duplicate detection: 'The Ritz-Carlton Berlin' == 'Ritz Carlton Berlin'."""
    key = re.sub(r"^\s*the\s+", "", (name or "").lower())
    return ascii_key(key)


def street_key(street: str) -> str:
    s = (street or "").lower().replace("ß", "ss")
    s = re.sub(r"str\b\.?", "strasse", s)
    s = re.sub(r"\(.*?\)", " ", s)
    return ascii_key(s)


def house_number(street: str) -> str:
    m = re.search(r"(\d+)\s*[a-z]?\b", re.sub(r"\(.*?\)", " ", street or ""))
    return m.group(1) if m else ""


def canon_city(city: str, stats: Counter) -> str:
    canon = CITY_CANONICAL.get((city or "").strip().lower(), (city or "").strip())
    if canon != city:
        stats["city_renamed"] += 1
    return canon


def norm_type(value: str, name: str, stats: Counter) -> str:
    low = (value or "").strip().lower()
    new = "hostel" if low in ("hostel", "jugendherberge") or (
        low not in ("hotel",) and any(w in f"{low} {name.lower()}" for w in HOSTEL_WORDS)
    ) else "hotel"
    if new != value:
        stats["type_normalized"] += 1
    return new


def norm_access(value: str, stats: Counter) -> str:
    low = (value or "").strip().lower()
    if low in YES:
        new = "yes"
    elif low in NO:
        new = "no"
    elif "kunden" in low or "customer" in low or "guest" in low or "gäste" in low:
        new = "customers"
    else:
        new = "unknown"
    if new != value:
        stats["access_normalized"] += 1
    return new


def norm_postal(value: str, stats: Counter) -> str:
    pc = (value or "").strip()
    if re.fullmatch(r"\d{4}", pc):  # a spreadsheet ate the leading zero: 4109 -> 04109
        stats["postal_zero_restored"] += 1
        return pc.zfill(5)
    if re.fullmatch(r"\d{5}\.0", pc):
        stats["postal_fixed"] += 1
        return pc[:5]
    if re.fullmatch(r"\d{5}", pc):
        return pc
    if pc:
        stats["postal_invalid_blanked"] += 1
    else:
        stats["postal_missing"] += 1
    return ""


def split_url(value: str, stats: Counter) -> tuple[str, str]:
    """-> (source_url, source_name). Non-URL text becomes the source name."""
    text = (value or "").strip().strip("\"'<>").rstrip(".,;")
    if re.match(r"^https?://\S+$", text, re.IGNORECASE):
        host = urllib.parse.urlsplit(text).netloc.lower().removeprefix("www.")
        return text, host
    if text:
        stats["source_not_url"] += 1
    return "", text


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6371.0088
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def fmt_coord(value: float) -> str:
    return f"{value:.7f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- load + clean
def read_raw(path: str, stats: Counter) -> list[dict[str, str]]:
    """Read the raw CSV, dropping footer/malformed lines instead of crashing on them."""
    with open(path, encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    kept = []
    for line in text.splitlines():
        if re.match(r"^\s*\.\.\.\s.*not shown", line):  # e.g. "... 83 lines not shown ..."
            stats["footer_lines_removed"] += 1
            continue
        kept.append(line)
    rows = []
    for row in csv.DictReader(kept):
        if None in row or any(c not in row for c in RAW_COLUMNS) or not (row.get("id") or "").strip():
            stats["malformed_rows_dropped"] += 1
            continue
        rows.append(row)
    return rows


def clean_raw_row(raw: dict[str, str], stats: Counter) -> dict[str, str] | None:
    row = {c: clean_text(raw.get(c) or "", stats) for c in RAW_COLUMNS if c != "source_url"}
    row["source_url"] = (raw.get("source_url") or "").strip()
    row["city"] = canon_city(row["city"], stats)
    if not row["city"] or not row["name"]:
        stats["dropped_unusable"] += 1
        return None
    out = {c: "" for c in OUT_COLUMNS}
    out.update(id=row["id"], city=row["city"], name=row["name"], street=row["street"])
    out["postal_code"] = norm_postal(row["postal_code"], stats)
    out["type"] = norm_type(row["type"], row["name"], stats)
    out["toilet_access"] = norm_access(row["toilet_access"], stats)
    out["source_url"], out["source_name"] = split_url(row["source_url"], stats)
    out["opening_hours"] = "Hotel lobby"
    out["curated"] = "no"
    return out


def read_curated(path: str, stats: Counter) -> list[dict[str, str]]:
    """The 5 verified Berlin hotels (old schema) -> new schema; text and coordinates are kept as they are."""
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            standort = clean_text(raw.get("standort", ""), stats)
            m = re.match(r"^(.*?),\s*(\d{5})\s+(.+)$", standort)
            street, postal, city = (m.group(1), m.group(2), m.group(3)) if m else (standort, "", "Berlin")
            row = {c: "" for c in OUT_COLUMNS}
            row.update(
                id=raw.get("id", ""), city=canon_city(city, stats), district=clean_text(raw.get("bezirk", ""), stats),
                name=clean_text(raw.get("name", ""), stats), street=street, postal_code=postal, type="hotel",
                toilet_access="unknown",  # the curated file never verified toilet access
                latitude=(raw.get("lat") or "").strip(), longitude=(raw.get("lon") or "").strip(),
                geocode_method="curated" if raw.get("lat") else "",
                opening_hours=clean_text(raw.get("oeffnungszeiten", ""), stats) or "Hotel lobby",
                lobby_tip=clean_text(raw.get("lobby_tip", ""), stats), curated="yes",
            )
            row["source_url"], row["source_name"] = split_url(raw.get("source", ""), stats)
            out.append(row)
    return out


def merge(raw_rows: list[dict[str, str]], curated: list[dict[str, str]], stats: Counter) -> list[dict[str, str]]:
    """De-duplicate by id and by normalised (city, name); curated rows win, filling gaps from the raw twin."""
    merged: dict[tuple[str, str], dict[str, str]] = {}
    seen_ids: set[str] = set()
    for row in curated + raw_rows:  # curated first so they win
        key = (row["city"].lower(), name_key(row["name"]))
        if row["id"] in seen_ids:
            stats["dup_id_removed"] += 1
            continue
        seen_ids.add(row["id"])
        if key in merged:
            keep = merged[key]
            stats["dup_name_removed"] += 1
            stats.setdefault("dup_examples", [])
            stats["dup_examples"].append(f"{row['name']} ({row['id']}) merged into {keep['name']} ({keep['id']})")
            for col in ("district", "street", "postal_code", "source_url", "source_name"):
                if not keep[col] and row[col]:
                    keep[col] = row[col]
            continue
        merged[key] = row
    return sorted(merged.values(), key=lambda r: (r["city"], r["name"].lower()))


# ---------------------------------------------------------------- geocoding (Photon / OSM)
def photon(query: str) -> dict | None:
    url = PHOTON_URL + "?" + urllib.parse.urlencode({"q": query, "limit": 1})
    req = urllib.request.Request(url, headers={"User-Agent": "poopal-hotel-cleanser/1.0 (Ironhack student project)"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.load(resp)
    feats = data.get("features") or []
    return feats[0] if feats else None


def photon_retry(query: str) -> tuple[dict | None, str]:
    """-> (feature, status); one quick retry on network errors; status 'ok' | 'empty' | 'error'."""
    for attempt in range(2):
        try:
            feat = photon(query)
            return feat, "ok" if feat else "empty"
        except Exception:  # timeout, 429, 5xx, bad JSON
            time.sleep(1.0 + attempt)
    return None, "error"


def judge(row: dict[str, str], feat: dict) -> tuple[float, float, str] | None:
    """Accept a Photon feature only if it is in Germany, near the city and really this hotel."""
    props = feat.get("properties") or {}
    lon, lat = feat["geometry"]["coordinates"][:2]
    if props.get("countrycode", "DE") != "DE" or not in_box(lat, lon):
        return None
    center = CITY_CENTERS.get(row["city"])
    if center and haversine_km(center, (lat, lon)) > MAX_CITY_DISTANCE_KM:
        return None
    ratio = SequenceMatcher(None, name_key(row["name"]), name_key(props.get("name", ""))).ratio()
    want_street = street_key(row["street"])
    got_street = street_key(props.get("street", ""))
    same_street = bool(want_street) and bool(got_street) and (
        re.sub(r"\d+[a-z]?$", "", want_street) == got_street or want_street.startswith(got_street)
    )
    want_no = house_number(row["street"])
    same_no = bool(want_no) and want_no == (re.match(r"\d+", props.get("housenumber", "") or "") or [""])[0]
    if row["postal_code"] and props.get("postcode") and props["postcode"] != row["postal_code"] and not same_street:
        return None
    same_postal = bool(row["postal_code"]) and props.get("postcode") == row["postal_code"]
    # A name hit counts when the name is similar AND the address agrees (street or postcode); with no
    # postcode in the source, only a near-identical tourism object is trusted.
    if ratio >= 0.75 and (same_street or same_postal or (not row["postal_code"] and ratio >= 0.9
                                                         and props.get("osm_key") == "tourism")):
        return lat, lon, "photon_name"
    if same_street and same_no:
        return lat, lon, "photon_address"
    return None


def geocode_one(row: dict[str, str]) -> dict[str, str]:
    """Return {'latitude','longitude','geocode_method','query'} (blank when nothing trustworthy was found)."""
    q1 = f"{row['name']}, {row['street']}, {row['city']}, Germany".replace(" ,", ",")
    q2 = f"{row['street']}, {row['postal_code']} {row['city']}, Germany".replace(" ,", ",")
    errors = 0
    for query in (q1, q2) if row["street"] else (q1,):
        feat, status = photon_retry(query)
        errors += status == "error"
        if feat:
            verdict = judge(row, feat)
            if verdict:
                return {"latitude": fmt_coord(verdict[0]), "longitude": fmt_coord(verdict[1]),
                        "geocode_method": verdict[2], "query": query}
    return {"latitude": "", "longitude": "", "geocode_method": "network_error" if errors >= 2 else "not_found", "query": q1}


def geocode_all(rows: list[dict[str, str]], cache_path: str, stats: Counter, live: bool) -> None:
    cache: dict[str, dict[str, str]] = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as handle:
            cache = json.load(handle)
    todo = []
    for row in rows:
        if row["latitude"] and row["longitude"]:
            continue  # curated coordinates are kept as they are
        key = f"{row['city']}|{row['name']}|{row['street']}"
        hit = cache.get(key)
        if hit and hit.get("geocode_method") not in ("network_error",):
            row.update({k: hit[k] for k in ("latitude", "longitude", "geocode_method")})
            stats["geocode_from_cache"] += 1
        else:
            todo.append((key, row))
    if todo and live:
        with ThreadPoolExecutor(max_workers=THREADS) as pool:
            for (key, row), res in zip(todo, pool.map(lambda kr: geocode_one(kr[1]), todo)):
                row.update({k: res[k] for k in ("latitude", "longitude", "geocode_method")})
                cache[key] = {k: res[k] for k in ("latitude", "longitude", "geocode_method", "query")}
                stats["geocode_live"] += 1
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, ensure_ascii=False, indent=1, sort_keys=True)
    for _, row in todo:
        if not row["geocode_method"]:
            row["geocode_method"] = "not_geocoded"


# ---------------------------------------------------------------- main pipeline
def cleanse(raw_path: str, curated_path: str, out_path: str, report_path: str, cache_path: str, live: bool) -> dict:
    if not os.path.exists(raw_path):
        sys.exit(f"[Error] Raw file not found: {raw_path}")
    stats: Counter = Counter()
    raw_rows = read_raw(raw_path, stats)
    raw_city_counts = Counter((r.get("city") or "").strip() for r in raw_rows)
    cleaned = [r for r in (clean_raw_row(x, stats) for x in raw_rows) if r]
    curated = read_curated(curated_path, stats)
    before = len(cleaned) + len(curated)
    rows = merge(cleaned, curated, stats)
    geocode_all(rows, cache_path, stats, live)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    res = {
        "raw_rows": len(raw_rows), "curated_rows": len(curated), "before": before, "after": len(rows),
        "stats": stats, "cities": Counter(r["city"] for r in rows), "raw_cities": raw_city_counts,
        "types": Counter(r["type"] for r in rows),
        "methods": Counter(r["geocode_method"] for r in rows),
        "with_coords": sum(1 for r in rows if r["latitude"]),
        "coords_by_city": Counter(r["city"] for r in rows if r["latitude"]),
        "blank": [r for r in rows if not r["latitude"]],
    }
    write_report(res, raw_path, out_path, report_path)
    return res


def write_report(res: dict, raw_path: str, out_path: str, report_path: str) -> None:
    s = res["stats"]
    rel = lambda p: os.path.relpath(p, BASE_DIR)  # noqa: E731
    lines = [
        "# Germany Sneaky Mode hotels: cleansing report", "",
        f"Raw: `{rel(raw_path)}` + curated `data/berlin_hotels.csv`  ->  Clean: `{rel(out_path)}` "
        "(generated by `cleanse_hotels.py`)", "",
        "| Metric | Count |", "|---|---:|",
        f"| Raw hotel/hostel rows | {res['raw_rows']} |",
        f"| Curated Berlin hotels (data/berlin_hotels.csv) | {res['curated_rows']} |",
        f"| Footer / malformed lines removed | {s.get('footer_lines_removed', 0) + s.get('malformed_rows_dropped', 0)} |",
        f"| Rows before merge (raw + curated) | {res['before']} |",
        f"| Duplicates removed by id | {s.get('dup_id_removed', 0)} |",
        f"| Duplicates removed by normalised (city, name) | {s.get('dup_name_removed', 0)} |",
        f"| **Final hotels** | **{res['after']}** |",
        f"| Fields with newlines/tabs collapsed | {s.get('newlines_fixed', 0)} |",
        f"| Fields with repeated whitespace collapsed | {s.get('whitespace_collapsed', 0)} |",
        f"| City names renamed (München -> Munich, Köln -> Cologne, Frankfurt am Main -> Frankfurt) | {s.get('city_renamed', 0)} |",
        f"| `type` values normalised (hotel / hostel) | {s.get('type_normalized', 0)} |",
        f"| `toilet_access` values normalised | {s.get('access_normalized', 0)} |",
        f"| Postal codes missing in the source (left blank, never guessed) | {s.get('postal_missing', 0)} |",
        f"| Postal codes with leading zero restored / `.0` removed | {s.get('postal_zero_restored', 0) + s.get('postal_fixed', 0)} |",
        f"| `source_url` values that were not URLs (moved to `source_name`) | {s.get('source_not_url', 0)} |",
        f"| Hotels with verified OSM / curated coordinates | {res['with_coords']} |",
        f"| Hotels left without coordinates (still work in chat/search) | {len(res['blank'])} |",
        "", "## Geocoding", "",
        f"Photon (OSM) with {THREADS} threads, {TIMEOUT_S}s timeout, one retry on `street + postal + city`. "
        f"Kept only if inside Germany's bounding box {BBOX}, within {MAX_CITY_DISTANCE_KM:.0f} km of the city centre "
        "and the result matches the hotel (similar name, or same street + house number).", "",
        "| Method | Hotels |", "|---|---:|",
    ]
    for method, n in sorted(res["methods"].items(), key=lambda kv: -kv[1]):
        lines.append(f"| {method or 'n/a'} | {n} |")
    lines += ["", "## Cities", "", "| City | Hotels | With coordinates | Raw rows |", "|---|---:|---:|---:|"]
    raw_by_canon: Counter = Counter()
    for city, n in res["raw_cities"].items():
        raw_by_canon[CITY_CANONICAL.get(city.lower(), city)] += n
    for city, n in sorted(res["cities"].items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {city} | {n} | {res['coords_by_city'].get(city, 0)} | {raw_by_canon.get(city, 0)} |")
    lines += ["", f"Total: {res['after']} hotels in {len(res['cities'])} cities.", ""]
    examples = s.get("dup_examples") or []
    if examples:
        lines += ["## Duplicates merged", ""] + [f"- {e}" for e in examples] + [""]
    if res["blank"]:
        lines += ["## Hotels without coordinates", "",
                  "| ID | City | Name | Street | Reason |", "|---|---|---|---|---|"]
        for r in res["blank"]:
            lines.append(f"| {r['id']} | {r['city']} | {r['name']} | {r['street']} | {r['geocode_method']} |")
        lines.append("")
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", default=RAW_DEFAULT)
    parser.add_argument("--curated", default=CURATED_DEFAULT)
    parser.add_argument("--out", default=OUT_DEFAULT)
    parser.add_argument("--report", default=REPORT_DEFAULT)
    parser.add_argument("--cache", default=CACHE_DEFAULT)
    parser.add_argument("--no-geocode", action="store_true", help="do not call Photon; use the cache only")
    args = parser.parse_args()
    res = cleanse(args.raw, args.curated, args.out, args.report, args.cache, live=not args.no_geocode)
    s = res["stats"]
    print(f"Raw {res['raw_rows']} + curated {res['curated_rows']} = {res['before']} -> cleansed {res['after']}")
    for key in sorted(s):
        if key != "dup_examples":
            print(f"  {key}: {s[key]}")
    print("Cities:", ", ".join(f"{c} {n}" for c, n in res["cities"].most_common()))
    print(f"Coordinates: {res['with_coords']} / {res['after']}  ({dict(res['methods'])})")
    print(f"Wrote {os.path.relpath(args.out, BASE_DIR)} and {os.path.relpath(args.report, BASE_DIR)}")


if __name__ == "__main__":
    main()

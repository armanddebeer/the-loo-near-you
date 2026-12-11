"""Cleanse the raw multi-city German public-toilets CSV for Poopal.

    python cleanse_dataset.py
    python cleanse_dataset.py --raw data/raw/germany_public_toilets_v5.csv \
                              --out data/germany_toilets.csv

Input : data/raw/germany_public_toilets_v5.csv  (31 columns, ~2,450 records)
Output: data/germany_toilets.csv                (same 31 columns, cleaned)
        data/germany_toilets_cleansing_report.md (before/after metrics)

Steps (each one is counted and written to the report):
  1. Parse with csv.DictReader (the raw file has multi-line quoted fields).
  2. Text fields: strip HTML tags/entities, remove newlines/CR/tabs, collapse
     repeated spaces, trim.
  3. City names: map to the spelling used in web_app.py's CITIES list
     (München -> Munich, Köln -> Cologne, Frankfurt am Main -> Frankfurt).
  4. Yes/no style columns: ja/yes/true/1 -> yes, nein/no/false/0 -> no,
     blank/unknown/nan -> unknown. accessibility_level also carries gender
     labels (männlich/weiblich/...) which are NOT accessibility -> unknown.
  5. Fees: fee_eur -> 0 / 0.50 / 1.00 / unknown; fee_required is reconciled
     with fee_eur (0 -> no, > 0 -> yes).
  6. Opening hours: obvious "open all day" wordings -> 24h.
  7. Coordinates: floats inside Germany's bounding box; a missing decimal
     point (6815849 -> 6.815849) is repaired, anything else is blanked.
  8. Drop unusable rows (no city, or neither name nor street), de-duplicate
     by id and by exact (city, name, latitude, longitude).
"""

from __future__ import annotations

import argparse
import csv
import html
import os
import re
import sys
from collections import Counter

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_DEFAULT = os.path.join(BASE_DIR, "data", "raw", "germany_public_toilets_v5.csv")
OUT_DEFAULT = os.path.join(BASE_DIR, "data", "germany_toilets.csv")
REPORT_DEFAULT = os.path.join(BASE_DIR, "data", "germany_toilets_cleansing_report.md")

# Same spelling as the CITIES list in web_app.py (English key used by the city picker).
CITY_CANONICAL = {
    "münchen": "Munich", "muenchen": "Munich", "munich": "Munich",
    "köln": "Cologne", "koeln": "Cologne", "cologne": "Cologne",
    "frankfurt am main": "Frankfurt", "frankfurt a.m.": "Frankfurt", "frankfurt": "Frankfurt",
    "duesseldorf": "Düsseldorf", "düsseldorf": "Düsseldorf",
    "nürnberg": "Nuremberg", "nuernberg": "Nuremberg", "nuremberg": "Nuremberg",
    "hannover": "Hanover", "hanover": "Hanover",
}

TEXT_FIELDS = ("opening_hours", "notes", "name", "street", "district", "city", "operator")
YESNO_FIELDS = (
    "wheelchair_accessible", "baby_changing", "eurokey", "fee_required",
    "staffed", "urinal", "drinking_water", "fee_with_eurokey",
)
YES = {"yes", "ja", "true", "1", "y", "j", "wahr"}
NO = {"no", "nein", "false", "0", "n", "falsch"}
UNKNOWN = {"", "unknown", "nan", "none", "null", "n/a", "na", "?", "unbekannt", "-"}

ACCESS_YES = YES | {"barrierefrei", "divers/unisex und barrierefrei", "rollstuhlgerecht"}
ACCESS_UNKNOWN_LABELS = {"männlich", "weiblich", "divers/unisex", "unisex", "herren", "damen"}

BBOX = (47.0, 55.5, 5.5, 15.5)  # lat_min, lat_max, lon_min, lon_max (Germany)

ALWAYS_OPEN = re.compile(
    r"^(24\s*/\s*7|24\s*h|24\s*std\.?|rund um die uhr|"
    r"(mo\w*\s*-\s*so\w*:?\s*)?(durchgehend( ge(ö|oe)ffnet)?|24\s*(h|stunden))|"
    r"t(ä|ae)glich 24\s*(h|stunden|uhr))$",
    re.IGNORECASE,
)

OUT_COLUMNS = [
    "id", "city", "district", "name", "street", "postal_code", "latitude", "longitude",
    "wheelchair_accessible", "baby_changing", "fee_eur", "opening_hours", "operator",
    "source_record_id", "source_url", "source_updated", "retrieved_at", "eurokey",
    "fee_required", "access_type", "source_name", "source_type", "source_license",
    "notes", "toilet_type", "accessibility_level", "staffed", "urinal", "drinking_water",
    "fee_with_eurokey", "operational_status",
]


def clean_text(value: str, stats: Counter) -> str:
    """Strip HTML, collapse newlines/tabs/runs of spaces."""
    text = value or ""
    if re.search(r"<[^>]+>|&\w+;|&#\d+;", text):
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        stats["html_cleaned"] += 1
    if re.search(r"[\r\n\t]", text):
        stats["newlines_fixed"] += 1
        text = re.sub(r"[\r\n\t]+", " ", text)
    collapsed = re.sub(r"\s{2,}", " ", text).strip()
    if collapsed != text.strip():
        stats["whitespace_collapsed"] += 1
    return collapsed


def norm_yesno(value: str) -> str:
    low = (value or "").strip().lower()
    if low in YES:
        return "yes"
    if low in NO:
        return "no"
    if low in UNKNOWN:
        return "unknown"
    return low  # e.g. "partial", "limited": a real third state, kept as is


def norm_accessibility(value: str) -> str:
    low = (value or "").strip().lower()
    if low in ACCESS_YES:
        return "yes"
    if low in NO:
        return "no"
    if "barrierefrei" in low or low == "designated":
        return "yes"  # also "weiblich und barrierefrei", "Barrierefrei"
    if low in ("zum teil", "teilweise", "partial", "limited"):
        return "limited"
    if low in UNKNOWN or low in ACCESS_UNKNOWN_LABELS or low == "freundlich":
        return "unknown"
    return low


def parse_fee(value: str) -> float | None:
    text = (value or "").strip().replace(",", ".").replace("€", "").strip()
    if text.lower() in UNKNOWN:
        return None
    try:
        fee = float(text)
    except ValueError:
        return None
    return fee if fee >= 0 else None


def fee_text(fee: float | None) -> str:
    if fee is None:
        return "unknown"
    return "0" if fee == 0 else f"{fee:.2f}"


def parse_coord(value: str) -> float | None:
    text = (value or "").strip().replace(",", ".")
    if not text or text.lower() in UNKNOWN:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def in_box(lat: float, lon: float) -> bool:
    return BBOX[0] <= lat <= BBOX[1] and BBOX[2] <= lon <= BBOX[3]


def fix_missing_decimal(raw: float, lo: float, hi: float) -> float | None:
    """6815849 -> 6.815849 : try every decimal position, keep one inside the range."""
    digits = str(int(abs(raw))) if float(raw).is_integer() else ""
    if len(digits) < 3:
        return None
    for pos in range(1, 3):
        cand = float(f"{digits[:pos]}.{digits[pos:]}") * (1 if raw >= 0 else -1)
        if lo <= cand <= hi:
            return cand
    return None


def clean_coordinates(row: dict[str, str], stats: Counter) -> None:
    lat = parse_coord(row["latitude"])
    lon = parse_coord(row["longitude"])
    if lat is None or lon is None:
        stats["coords_missing"] += 1
        row["latitude"] = row["longitude"] = ""
        return
    if not in_box(lat, lon):
        fixed_lat = lat if BBOX[0] <= lat <= BBOX[1] else fix_missing_decimal(lat, BBOX[0], BBOX[1])
        fixed_lon = lon if BBOX[2] <= lon <= BBOX[3] else fix_missing_decimal(lon, BBOX[2], BBOX[3])
        if fixed_lat is not None and fixed_lon is not None:
            stats["coords_repaired"] += 1
            lat, lon = fixed_lat, fixed_lon
        else:
            stats["coords_invalid"] += 1
            row["latitude"] = row["longitude"] = ""
            return
    row["latitude"] = f"{lat:.6f}".rstrip("0").rstrip(".")
    row["longitude"] = f"{lon:.6f}".rstrip("0").rstrip(".")


def clean_row(raw: dict[str, str], stats: Counter) -> dict[str, str]:
    row = {col: (raw.get(col) or "") for col in OUT_COLUMNS}

    for col in OUT_COLUMNS:
        if col in ("source_url",):
            row[col] = row[col].strip()
        else:
            row[col] = clean_text(row[col], stats)

    # City spelling
    city = row["city"]
    canon = CITY_CANONICAL.get(city.lower(), city)
    if canon != city:
        stats["city_renamed"] += 1
    row["city"] = canon

    # Yes/no columns
    for col in YESNO_FIELDS:
        new = norm_yesno(row[col])
        if new != raw.get(col, ""):
            stats["bool_normalized"] += 1
        row[col] = new
    new = norm_accessibility(row["accessibility_level"])
    if new != raw.get("accessibility_level", ""):
        stats["bool_normalized"] += 1
    row["accessibility_level"] = new
    for col in ("access_type", "operational_status"):
        if not row[col]:
            row[col] = "unknown"

    # Postal code: digits only ("10115.0" -> "10115")
    pc = row["postal_code"]
    if re.fullmatch(r"\d{4,5}\.0", pc):
        row["postal_code"] = pc[:-2]
        stats["postal_fixed"] += 1

    # Fees
    fee = parse_fee(row["fee_eur"])
    required = row["fee_required"]
    if fee is not None:
        implied = "no" if fee == 0 else "yes"
        if required != implied:
            stats["fee_required_reconciled"] += 1
            row["fee_required"] = implied
    elif required == "no":
        fee = 0.0  # explicitly free in the source, so the fee is 0
        stats["fee_set_zero_from_required_no"] += 1
    new_fee = fee_text(fee)
    if new_fee != (raw.get("fee_eur") or "").strip():
        stats["fee_normalized"] += 1
    row["fee_eur"] = new_fee

    # Opening hours
    if ALWAYS_OPEN.match(row["opening_hours"]):
        if row["opening_hours"] != "24h":
            stats["hours_to_24h"] += 1
        row["opening_hours"] = "24h"

    clean_coordinates(row, stats)
    return row


def cleanse(raw_path: str, out_path: str, report_path: str) -> dict:
    if not os.path.exists(raw_path):
        sys.exit(f"[Error] Raw file not found: {raw_path}")

    with open(raw_path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        raw_rows = list(reader)
    with open(raw_path, encoding="utf-8-sig", newline="") as handle:
        physical_lines = sum(1 for _ in handle)

    stats: Counter = Counter()
    raw_city_counts = Counter((r.get("city") or "").strip() for r in raw_rows)
    cleaned: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str, str]] = set()

    for raw in raw_rows:
        row = clean_row(raw, stats)
        if not row["city"] or not (row["name"] or row["street"]):
            stats["dropped_unusable"] += 1
            continue
        if not row["name"]:
            row["name"] = row["street"]
        if row["id"] in seen_ids:
            stats["dup_id_removed"] += 1
            continue
        key = (row["city"].lower(), row["name"].lower(), row["latitude"], row["longitude"])
        if row["latitude"] and key in seen_keys:
            stats["dup_exact_removed"] += 1
            continue
        seen_ids.add(row["id"])
        seen_keys.add(key)
        cleaned.append(row)

    cleaned.sort(key=lambda r: (r["city"], r["id"]))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(cleaned)

    city_counts = Counter(r["city"] for r in cleaned)
    result = {
        "raw_physical_lines": physical_lines,
        "raw_rows": len(raw_rows),
        "cleaned_rows": len(cleaned),
        "stats": dict(stats),
        "cities": city_counts,
        "raw_cities": raw_city_counts,
        "free": sum(1 for r in cleaned if r["fee_eur"] == "0"),
        "wheelchair": sum(1 for r in cleaned if r["wheelchair_accessible"] == "yes"),
        "baby": sum(1 for r in cleaned if r["baby_changing"] == "yes"),
        "h24": sum(1 for r in cleaned if r["opening_hours"] == "24h"),
        "with_coords": sum(1 for r in cleaned if r["latitude"]),
    }
    write_report(result, raw_path, out_path, report_path)
    return result


def write_report(res: dict, raw_path: str, out_path: str, report_path: str) -> None:
    s = res["stats"]
    rel = lambda p: os.path.relpath(p, BASE_DIR)  # noqa: E731
    lines = [
        "# Germany public toilets: cleansing report",
        "",
        f"Raw: `{rel(raw_path)}`  ->  Clean: `{rel(out_path)}` (generated by `cleanse_dataset.py`)",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Physical lines in raw file (multi-line quoted fields) | {res['raw_physical_lines']} |",
        f"| Raw records (parsed with csv.DictReader) | {res['raw_rows']} |",
        f"| Cleansed records | {res['cleaned_rows']} |",
        f"| Dropped: no city / no name+street | {s.get('dropped_unusable', 0)} |",
        f"| Duplicates removed by id | {s.get('dup_id_removed', 0)} |",
        f"| Duplicates removed by exact (city, name, lat, lon) | {s.get('dup_exact_removed', 0)} |",
        f"| Fields with newlines/tabs collapsed to one line | {s.get('newlines_fixed', 0)} |",
        f"| Fields with repeated whitespace collapsed | {s.get('whitespace_collapsed', 0)} |",
        f"| Fields with HTML tags/entities cleaned | {s.get('html_cleaned', 0)} |",
        f"| City names renamed to Ha's CITIES spelling | {s.get('city_renamed', 0)} |",
        f"| Yes/no values normalised (incl. accessibility_level) | {s.get('bool_normalized', 0)} |",
        f"| fee_eur values normalised | {s.get('fee_normalized', 0)} |",
        f"| fee_required reconciled with fee_eur | {s.get('fee_required_reconciled', 0)} |",
        f"| fee_eur set to 0 because fee_required = no | {s.get('fee_set_zero_from_required_no', 0)} |",
        f"| Opening hours rewritten to `24h` | {s.get('hours_to_24h', 0)} |",
        f"| Coordinates missing (kept, blanked, no map pin) | {s.get('coords_missing', 0)} |",
        f"| Coordinates repaired (missing decimal point) | {s.get('coords_repaired', 0)} |",
        f"| Coordinates invalid / outside Germany (blanked) | {s.get('coords_invalid', 0)} |",
        f"| Cleansed records with valid coordinates | {res['with_coords']} |",
        "",
        "## Cities (cleansed)",
        "",
        "| City | Records |",
        "|---|---:|",
    ]
    for city, n in sorted(res["cities"].items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {city} | {n} |")
    lines += ["", f"Total: {res['cleaned_rows']} records in {len(res['cities'])} cities.", ""]
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--raw", default=RAW_DEFAULT)
    parser.add_argument("--out", default=OUT_DEFAULT)
    parser.add_argument("--report", default=REPORT_DEFAULT)
    args = parser.parse_args()
    res = cleanse(args.raw, args.out, args.report)
    s = res["stats"]
    print(f"Raw lines {res['raw_physical_lines']} | raw records {res['raw_rows']} -> cleansed {res['cleaned_rows']}")
    for key in sorted(s):
        print(f"  {key}: {s[key]}")
    print("Cities:", ", ".join(f"{c} {n}" for c, n in res["cities"].most_common()))
    print(f"Wrote {os.path.relpath(args.out, BASE_DIR)} and {os.path.relpath(args.report, BASE_DIR)}")


if __name__ == "__main__":
    main()

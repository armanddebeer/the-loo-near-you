"""Load, clean, inspect, and filter public toilet CSV data for The Loo Near You."""

from __future__ import annotations

import csv
import math
import os
import re
from collections import Counter

DISTRICTS = [
    "mitte",
    "friedrichshain",
    "kreuzberg",
    "charlottenburg",
    "wilmersdorf",
    "tempelhof",
    "schöneberg",
    "schoeneberg",
    "neukölln",
    "neukoelln",
    "treptow",
    "köpenick",
    "koepenick",
    "pankow",
    "reinickendorf",
    "lichtenberg",
    "steglitz",
    "zehlendorf",
    "spandau",
    "marzahn",
    "hellersdorf",
]

GENERIC_PLACE_WORDS = {
    "platz", "platze", "strasse", "strase", "allee", "ufer", "damm", "weg",
    "bahnhof", "hotel", "lobby",
}

DEFAULT_SOURCE = "data/berlin_toilets.csv"
GERMANY_SOURCE = "data/germany_toilets.csv"  # cleansed by cleanse_dataset.py
SNEAKY_SOURCE = "data/berlin_hotels.csv"  # the 5 hand-verified Berlin hotels (merged into the file below)
HOTELS_SOURCE = "data/germany_hotels.csv"  # cleansed + geocoded by cleanse_hotels.py, all cities
SNEAKY_RADIUS_M = 2000  # Sneaky Mode: hotels must be within 2 km of the matched toilets
MAX_SNEAKY_HOTELS = 6
SNEAKY_TAG = "[SNEAKY MODE — Hotel Lobby]"
HOTEL_TYPE = "hotel_lobby"

STOPWORDS = {
    "find", "need", "want", "with", "near", "around", "berlin", "public",
    "toilet", "toilets", "restroom", "restrooms", "bathroom", "bathrooms",
    "loo", "loos", "where", "please", "open", "free", "kostenlos", "gratis",
    "wheelchair", "accessible", "disabled", "barrierefrei", "baby", "changing",
    "table", "wickeltisch", "diaper", "24h", "night", "always", "city", "best",
    "good", "give", "show", "list", "that", "this", "there", "have", "from",
    "sneaky", "mode", "hotel", "hotels", "lobby", "lobbies", "please",
    # German function words and Sneaky Mode wording (never place names)
    "hotellobby", "hotellobbys", "hotellobbies", "diskret", "diskrete", "diskreten",
    "diskreter", "diskretes", "discreet", "finden", "finde", "suche", "suchen",
    "eine", "einen", "einem", "einer", "eines", "welche", "welcher", "gibt",
    "mich", "mir", "mein", "meine", "bitte", "nahe", "beim", "oder", "auch",
    "für", "fuer", "und", "der", "die", "das", "ein", "dem", "den", "des",
    "ich", "wir", "sie", "ist", "sind", "auf", "mit", "von", "zur", "zum",
    "toilette", "toiletten", "klo", "wc",
}


# City spellings people type (English / German / ASCII) -> canonical city key used
# by the city picker and by data/germany_toilets.csv.
CITY_ALIASES = {
    "Berlin": ["berlin"],
    "Hamburg": ["hamburg"],
    "Munich": ["munich", "muenchen", "münchen"],
    "Cologne": ["cologne", "koeln", "köln"],
    "Frankfurt": ["frankfurt", "frankfurt am main"],
    "Stuttgart": ["stuttgart"],
    "Dortmund": ["dortmund"],
    "Düsseldorf": ["duesseldorf", "düsseldorf", "dusseldorf"],
    "Leipzig": ["leipzig"],
    "Essen": ["essen"],
    "Ahrensburg": ["ahrensburg"],
    "Großhansdorf": ["grosshansdorf", "großhansdorf"],
}
# Everyday filler words (EN/DE) that describe the request, never a place: without these,
# "nearby loos in Frankfurt" searched for a place called "nearby" and found nothing.
STOPWORDS.update({
    "nearby", "nearest", "nearer", "closest", "close", "closeby", "here", "now", "right", "currently",
    "any", "some", "anything", "someone", "get", "can", "could", "would", "should", "looking", "look",
    "know", "tell", "which", "what", "are", "any", "around", "within", "walking", "distance", "quick",
    "quickly", "fast", "clean", "cleanest", "nice", "decent", "safe", "helpful", "available", "spot",
    "spots", "place", "places", "restroom", "washroom", "washrooms", "lavatory", "lavatories", "gents",
    "ladies", "town", "centre", "center", "downtown", "area", "city", "urgent", "urgently", "need",
    "needed", "morgen", "heute", "jetzt", "sofort", "schnell", "nächste", "naechste", "nächsten",
    "naechsten", "nächstes", "naechstes", "nähe", "naehe", "umgebung", "hier", "gerade", "dringend",
    "öffentliche", "oeffentliche", "öffentlichen", "oeffentlichen", "öffentliches", "oeffentliches",
    "gute", "guten", "gutes", "beste", "besten", "bestes", "sauber", "saubere", "sauberes", "toilettenanlage",
    "toilettenanlagen", "toiletter", "wcs", "lokus", "stadt", "innenstadt", "zentrum", "irgendwo",
    "gebuehr", "gebühr", "frei", "offen", "geöffnet", "geoeffnet", "rollstuhl", "rollstuhlgerecht",
    "behindertengerecht", "wickelraum", "nachts", "rund", "uhr", "tag", "tage",
})
STOPWORDS.update({"main", "muenchen", "koeln", "duesseldorf", "dusseldorf", "grosshansdorf"})
STOPWORDS.update(a for names in CITY_ALIASES.values() for a in names if " " not in a)


def detect_city(question: str, cities: list[str]) -> str | None:
    """Return the covered city named in the question (e.g. 'loo in Munich'), if any."""
    q = f" {_normalize(question)} "
    best: tuple[int, str] | None = None
    for city in cities:
        if city == "Essen":  # also a German verb: only the capitalised city name counts
            if re.search(r"\bEssen\b", question) and (best is None or best[0] < 5):
                best = (5, city)
            continue
        names = set(CITY_ALIASES.get(city, [])) | {city.lower()}
        for name in names:
            n = _normalize(name)
            if re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", q):
                if best is None or len(n) > best[0]:
                    best = (len(n), city)
    return best[1] if best else None


def _yn_legacy(value: str) -> str:
    return {"yes": "ja", "no": "nein"}.get((value or "").lower(), "")


def load_germany(filepath: str = GERMANY_SOURCE, city: str | None = None) -> list[dict[str, str]]:
    """Load the cleansed multi-city CSV, mapped to the field names the app already uses.

    Cleansed column        -> app field
    name                   -> standort (display name)      street -> adresse
    district               -> bezirk                       fee_eur -> nutzungsentgelt
    wheelchair_accessible  -> barrierefrei (ja/nein)       baby_changing -> wickeltisch
    opening_hours          -> oeffnungszeiten              operator -> betreiber
    latitude/longitude     -> lat/lon                      toilet_type -> kategorie
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(
            f"Source file not found: '{filepath}'. "
            "Run `python cleanse_dataset.py` to build it from data/raw/."
        )
    records: list[dict[str, str]] = []
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"Source file '{filepath}' contains no usable headers or text.")
        for row in reader:
            if city and row.get("city") != city:
                continue
            fee = row.get("fee_eur", "")
            street = row.get("street", "")
            if row.get("postal_code") and street:
                street = f"{street}, {row['postal_code']}"
            records.append({
                "id": row.get("id", ""),
                "city": row.get("city", ""),
                "standort": row.get("name") or row.get("street", ""),
                "adresse": street if street != row.get("name") else "",
                "bezirk": row.get("district", ""),
                "nutzungsentgelt": "" if fee == "unknown" else fee,
                "barrierefrei": _yn_legacy(row.get("wheelchair_accessible", "")),
                "wickeltisch": _yn_legacy(row.get("baby_changing", "")),
                "oeffnungszeiten": row.get("opening_hours", ""),
                "betreiber": row.get("operator", ""),
                "kabinen": "",
                "kategorie": row.get("toilet_type", ""),
                "lat": row.get("latitude", ""),
                "lon": row.get("longitude", ""),
                "quelle": row.get("source_name", ""),
                "quelle_url": row.get("source_url", ""),
                "eurokey": row.get("eurokey", ""),
                "status": row.get("operational_status", ""),
            })
    if not records:
        raise ValueError(
            f"Source file '{filepath}' contains no usable toilet records"
            + (f" for {city}." if city else ".")
        )
    return records


def germany_cities(filepath: str = GERMANY_SOURCE) -> dict[str, dict[str, object]]:
    """City -> {'count', 'center': [lat, lon] (median of its pins)} for every city in the data."""
    if not os.path.exists(filepath):
        return {}
    coords: dict[str, list[tuple[float, float]]] = {}
    counts: Counter = Counter()
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            city = row.get("city", "")
            counts[city] += 1
            try:
                coords.setdefault(city, []).append((float(row["latitude"]), float(row["longitude"])))
            except (KeyError, ValueError):
                continue
    out: dict[str, dict[str, object]] = {}
    for city, n in counts.most_common():
        pts = coords.get(city, [])
        center = None
        if pts:
            lats = sorted(p[0] for p in pts)
            lons = sorted(p[1] for p in pts)
            center = [lats[len(lats) // 2], lons[len(lons) // 2]]
        out[city] = {"count": n, "center": center}
    return out


def load_source(filepath: str) -> list[dict[str, str]]:
    """Load and clean records from a CSV file.

    Raises:
        FileNotFoundError: If the source file does not exist.
        ValueError: If the file is empty or has no usable location rows.
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(
            f"Source file not found: '{filepath}'. "
            "Check that the CSV exists inside the data/ folder."
        )

    records: list[dict[str, str]] = []
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(
                f"Source file '{filepath}' contains no usable headers or text."
            )
        for row in reader:
            cleaned = {
                (k.strip() if k else ""): (v.strip() if v else "")
                for k, v in row.items()
            }
            if cleaned.get("standort") or cleaned.get("name"):
                records.append(cleaned)

    if not records:
        raise ValueError(
            f"Source file '{filepath}' contains no usable toilet records."
        )

    return records


def load_sneaky_sources(
    toilet_path: str = DEFAULT_SOURCE,
    hotel_path: str = SNEAKY_SOURCE,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Sneaky Mode: load the official city toilets plus the hotel lobby CSV.

    Returns (combined_records, hotel_records). Hotel records are tagged with
    record_type='hotel_lobby' so retrieval and formatting can mark them.
    """
    toilets = load_source(toilet_path)
    hotels = load_source(hotel_path)
    for hotel in hotels:
        hotel["record_type"] = HOTEL_TYPE
    return toilets + hotels, hotels


GENERIC_HOTEL_TIP = (
    "Walk in like a guest and head for the lobby; the restroom is usually signposted or one question "
    "at reception away (access is not verified)."
)
GENERIC_HOSTEL_TIP = (
    "Hostel common area: the restroom is usually near reception or the lounge; ask politely "
    "(access is not verified)."
)


def load_germany_hotels(filepath: str = HOTELS_SOURCE, city: str | None = None) -> list[dict[str, str]]:
    """Load the cleansed multi-city hotel CSV, mapped to the hotel field names the app already uses.

    Cleansed column -> app field:  name -> name, street+postal_code -> standort, district -> bezirk,
    latitude/longitude -> lat/lon (blank when no verified OSM coordinate), source_url/source_name -> source.
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(
            f"Source file not found: '{filepath}'. Run `python cleanse_hotels.py` to build it from data/raw/."
        )
    records: list[dict[str, str]] = []
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"Source file '{filepath}' contains no usable headers or text.")
        for row in reader:
            if city and row.get("city") != city:
                continue
            if not row.get("name"):
                continue
            where = ", ".join(x for x in (row.get("street", ""), row.get("postal_code", "")) if x)
            hostel = row.get("type") == "hostel"
            records.append({
                "id": row.get("id", ""),
                "city": row.get("city", ""),
                "name": row["name"],
                "standort": where or row.get("city", ""),
                "bezirk": row.get("district", ""),
                "kategorie": "Hostel Lobby (Sneaky Mode)" if hostel else "Hotel Lobby (Sneaky Mode)",
                "betreiber": row["name"],
                "nutzungsentgelt": "unknown",
                "barrierefrei": "unknown",
                "wickeltisch": "unknown",
                "oeffnungszeiten": row.get("opening_hours") or "Hotel lobby",
                "lobby_tip": row.get("lobby_tip") or (GENERIC_HOSTEL_TIP if hostel else GENERIC_HOTEL_TIP),
                "source": row.get("source_url") or row.get("source_name") or "unknown",
                "lat": row.get("latitude", ""),
                "lon": row.get("longitude", ""),
                "toilet_access": row.get("toilet_access", "unknown"),
                "record_type": HOTEL_TYPE,
            })
    if not records:
        raise ValueError(
            f"Source file '{filepath}' contains no usable hotel records" + (f" for {city}." if city else ".")
        )
    return records


def hotel_cities(filepath: str = HOTELS_SOURCE) -> Counter:
    """City -> number of Sneaky Mode hotels (empty Counter when the file is missing)."""
    counts: Counter = Counter()
    if not os.path.exists(filepath):
        return counts
    with open(filepath, mode="r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("city") and row.get("name"):
                counts[row["city"]] += 1
    return counts


def load_sneaky_city(
    toilets: list[dict[str, str]], hotel_path: str = HOTELS_SOURCE, city: str | None = None
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Sneaky Mode for one city: the city's toilets plus that city's hotel lobbies.

    Returns (combined_records, hotel_records); hotels are empty when the city has none.
    """
    try:
        hotels = load_germany_hotels(hotel_path, city)
    except ValueError:  # file exists but this city has no hotels
        hotels = []
    return list(toilets) + hotels, hotels


def is_hotel(record: dict[str, str]) -> bool:
    return record.get("record_type") == HOTEL_TYPE


def record_coordinates(record: dict[str, str]) -> tuple[float | None, float | None]:
    """Return (lat, lon) for a toilet or hotel row, or (None, None) if missing."""
    try:
        lat = float(str(record.get("lat", "")).replace(",", "."))
        lon = float(str(record.get("lon", "")).replace(",", "."))
    except ValueError:
        return None, None
    return lat, lon


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in metres between two (lat, lon) points."""
    r = 6371008.8
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def inspect_source(records: list[dict[str, str]]) -> dict[str, object]:
    """Return summary stats so the user can inspect the loaded source."""
    hotel_count = sum(1 for r in records if is_hotel(r))
    records = [r for r in records if not is_hotel(r)]
    districts = Counter(r.get("bezirk", "Unknown") for r in records if r.get("bezirk"))
    free_count = sum(1 for r in records if r.get("nutzungsentgelt") in ("0", "0.0"))
    wheelchair_count = sum(1 for r in records if r.get("barrierefrei", "").lower() == "ja")
    changing_count = sum(1 for r in records if r.get("wickeltisch", "").lower() == "ja")
    open_24h = sum(1 for r in records if "24h" in r.get("oeffnungszeiten", "").lower())

    return {
        "total_records": len(records),
        "district_count": len(districts),
        "top_districts": districts.most_common(5),
        "free_count": free_count,
        "wheelchair_count": wheelchair_count,
        "changing_table_count": changing_count,
        "open_24h_count": open_24h,
        "hotel_count": hotel_count,
    }


def _normalize(text: str) -> str:
    return (
        text.lower()
        .replace("ö", "oe")
        .replace("ä", "ae")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )


def select_context(
    records: list[dict[str, str]],
    question: str,
    max_results: int = 12,
) -> tuple[list[dict[str, str]], str]:
    """Lightweight retrieval: filter records by district, street keywords, and needs."""
    q_norm = _normalize(question)

    requested_districts = [d for d in DISTRICTS if _normalize(d) in q_norm]

    need_free = any(w in q_norm for w in ("free", "kostenlos", "gratis", "no fee"))
    need_wheelchair = any(
        w in q_norm for w in ("wheelchair", "accessible", "disabled", "barrierefrei")
    )
    need_changing = any(
        w in q_norm for w in ("baby", "changing", "wickeltisch", "diaper")
    )
    need_24h = any(w in q_norm for w in ("24h", "24/7", "night", "always open"))

    tokens = re.findall(r"[a-zA-Z0-9äöüÄÖÜß]+", question)
    place_keywords = [
        _normalize(t)
        for t in tokens
        if len(t) >= 4
        and _normalize(t) not in STOPWORDS
        and _normalize(t) not in {_normalize(d) for d in DISTRICTS}
    ]

    hotels = [r for r in records if is_hotel(r)]
    filtered = [r for r in records if not is_hotel(r)]
    notes: list[str] = []
    city_label = next((r.get("city") for r in filtered if r.get("city")), "") or "this city"

    if requested_districts:
        filtered = [
            r for r in filtered
            if any(_normalize(d) in _normalize(r.get("bezirk", "")) for d in requested_districts)
        ]

    # Need filters (free / wheelchair / baby changing / 24h) only keep rows that explicitly match.
    # If NO row matches, never answer with an empty list: relax the filter, say so in the evidence
    # and let the model explain that the data does not confirm the requested property.
    needs = [
        (need_free, "free of charge", lambda r: r.get("nutzungsentgelt") in ("0", "0.0")),
        (need_wheelchair, "wheelchair-accessible", lambda r: r.get("barrierefrei", "").lower() == "ja"),
        (need_changing, "with a baby changing table", lambda r: r.get("wickeltisch", "").lower() == "ja"),
        (need_24h, "open 24h", lambda r: "24h" in r.get("oeffnungszeiten", "").lower()),
    ]
    for wanted, label, test in needs:
        if not wanted:
            continue
        kept = [r for r in filtered if test(r)]
        if kept or not filtered:
            filtered = kept
        else:
            notes.append(
                f"NOTE: none of the {len(filtered)} toilet records for {city_label} is confirmed as {label} "
                f"in the source data (the field is missing or 'unknown'), so this requirement was NOT applied "
                f"to the rows below. Say clearly that {label} is not confirmed."
            )

    generic_query = not place_keywords
    if place_keywords:
        keyword_hits = [
            r for r in filtered
            if any(kw in _searchable(r) for kw in place_keywords)
        ]
        if keyword_hits or not filtered:
            filtered = keyword_hits
        else:
            notes.append(
                f"NOTE: no toilet record in the source data names '{', '.join(place_keywords)}' "
                f"(many {city_label} rows only have coordinates, not street or landmark names), so these are "
                f"general {city_label} toilets, NOT confirmed to be near that place. Say this clearly."
            )
            generic_query = True

    if generic_query:
        filtered = rank_general(filtered)

    selected = filtered[:max_results]

    if hotels:
        selected = pick_hotels(hotels, selected, requested_districts, place_keywords) + selected

    context = format_context(selected)
    if notes and selected:
        context = "\n".join(notes) + "\n" + context
    return selected, context


def rank_general(records: list[dict[str, str]]) -> list[dict[str, str]]:
    """Order rows for a general question: best documented first, then closest to the city centre.

    Documented = has a real name/address, opening hours, fee and wheelchair information.
    Centre = median of the rows' own coordinates. Rows without coordinates go last. Stable.
    """
    pts = [c for c in (record_coordinates(r) for r in records) if c[0] is not None]
    if not pts:
        return records
    mid = (sorted(p[0] for p in pts)[len(pts) // 2], sorted(p[1] for p in pts)[len(pts) // 2])

    def key(r: dict[str, str]) -> tuple[int, float]:
        score = 0
        if r.get("adresse") or (r.get("standort") and r["standort"].lower() not in ("public toilet", "toilet", "wc")):
            score += 1
        if r.get("oeffnungszeiten"):
            score += 1
        if r.get("nutzungsentgelt"):
            score += 1
        if r.get("barrierefrei"):
            score += 1
        c = record_coordinates(r)
        d = haversine_m(mid, c) if c[0] is not None else float("inf")
        return (-score, d)

    return sorted(records, key=key)


def pick_hotels(
    hotels: list[dict[str, str]],
    toilets: list[dict[str, str]],
    requested_districts: list[str],
    place_keywords: list[str],
) -> list[dict[str, str]]:
    """Choose the Sneaky Mode hotel lobbies for the evidence block (at most MAX_SNEAKY_HOTELS).

    Their fees, accessibility and hours are not verified, so need-filters (free, wheelchair, 24h)
    are never applied to them; the evidence marks those fields as "unknown".
      1. Hotels whose name/street matches a place keyword in the question win ("near Alexanderplatz").
         Generic street words ("Platz", "Strasse") are ignored so "Potsdamer Platz" does not match "Oranienplatz".
      2. Otherwise hotels with coordinates within SNEAKY_RADIUS_M (2 km, Haversine) of any matched
         toilet, nearest first. If none is that close, the 3 nearest are still offered (with their distance).
      3. Without matched toilets that have coordinates: the hotels of the requested district, else all,
         most central first.
    Each picked hotel gets 'dist_m' (distance to the nearest matched toilet) when it can be computed.
    """
    anchors = [c for c in (record_coordinates(t) for t in toilets) if c[0] is not None]

    def dist(h: dict[str, str]) -> float | None:
        hc = record_coordinates(h)
        if hc[0] is None or not anchors:
            return None
        return min(haversine_m(hc, a) for a in anchors)

    def with_dist(items: list[dict[str, str]]) -> list[dict[str, str]]:
        out = []
        for h in items:
            d = dist(h)
            h = dict(h)
            if d is not None:
                h["dist_m"] = str(int(round(d)))
            out.append(h)
        return out

    hotel_keywords = [kw for kw in place_keywords if kw not in GENERIC_PLACE_WORDS]
    keyword_hotels = [h for h in hotels if any(kw in _searchable(h) for kw in hotel_keywords)] if hotel_keywords else []
    if keyword_hotels:
        picked = with_dist(keyword_hotels)
        picked.sort(key=lambda h: float(h.get("dist_m", "inf")))
        return picked[:MAX_SNEAKY_HOTELS]

    if anchors:
        ranked = [h for h in with_dist(hotels) if "dist_m" in h]
        ranked.sort(key=lambda h: float(h["dist_m"]))
        near = [h for h in ranked if float(h["dist_m"]) <= SNEAKY_RADIUS_M]
        if near:
            return near[:MAX_SNEAKY_HOTELS]
        if ranked:
            return ranked[:3]

    pool = hotels
    if requested_districts:
        pool = [
            h for h in hotels
            if any(_normalize(d) in _normalize(h.get("bezirk", "")) for d in requested_districts)
        ] or hotels
    # No usable toilet coordinates: offer the hotels closest to the middle of the city's hotels
    # (a proxy for the centre) instead of an arbitrary alphabetical slice; no distance is shown.
    pts = [c for c in (record_coordinates(h) for h in pool) if c[0] is not None]
    if pts:
        mid = (sorted(p[0] for p in pts)[len(pts) // 2], sorted(p[1] for p in pts)[len(pts) // 2])
        pool = sorted(
            pool,
            key=lambda h: haversine_m(mid, record_coordinates(h)) if record_coordinates(h)[0] is not None else float("inf"),
        )
    return with_dist(pool)[:MAX_SNEAKY_HOTELS]


def _searchable(record: dict[str, str]) -> str:
    return _normalize(
        " ".join(record.get(k, "") for k in ("name", "standort", "bezirk", "adresse"))
    )


def _near_text(record: dict[str, str]) -> str:
    return f"| Distance to nearest matched toilet: {record['dist_m']} m " if record.get("dist_m") else ""


def format_context(records: list[dict[str, str]]) -> str:
    """Format selected toilet records into a compact, readable evidence block."""
    if not records:
        return "NO MATCHING RECORDS FOUND IN SOURCE DATASET."

    lines = []
    for idx, r in enumerate(records, start=1):
        if is_hotel(r):
            lines.append(
                f"{idx}. {SNEAKY_TAG} [ID {r.get('id', '?')}] {r.get('name', 'Unknown hotel')} "
                f"| Address: {r.get('standort', 'Unknown address')} "
                f"| District: {r.get('bezirk', 'Unknown')} "
                f"{_near_text(r)}"
                f"| Fee: unknown (hotel lobby) "
                f"| Hours: {r.get('oeffnungszeiten') or 'Not listed'} "
                f"| Wheelchair: {r.get('barrierefrei') or 'unknown'} "
                f"| Changing table: {r.get('wickeltisch') or 'unknown'} "
                f"| Lobby tip: {r.get('lobby_tip') or 'none'} "
                f"| Source: {r.get('source') or 'unknown'}"
            )
            continue

        fee_raw = r.get("nutzungsentgelt", "")
        if fee_raw in ("0", "0.0"):
            fee = "Free (€0)"
        elif fee_raw:
            fee = f"€{fee_raw}"
        else:
            fee = "Unknown fee"

        address = f"| Address: {r['adresse']} " if r.get("adresse") else ""
        city_tag = f"| City: {r['city']} " if r.get("city") and r.get("quelle") else ""
        lines.append(
            f"{idx}. [ID {r.get('id', '?')}] {r.get('standort', 'Unknown address')} "
            f"{address}{city_tag}"
            f"| District: {r.get('bezirk') or 'Unknown'} "
            f"| Fee: {fee} "
            f"| Hours: {r.get('oeffnungszeiten') or 'Not listed'} "
            f"| Wheelchair: {r.get('barrierefrei') or 'unknown'} "
            f"| Changing table: {r.get('wickeltisch') or 'unknown'} "
            f"| Cabins: {r.get('kabinen') or 'unknown'} "
            f"| Operator: {r.get('betreiber') or 'unknown'}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    data = load_source("data/berlin_toilets.csv")
    stats = inspect_source(data)
    print(f"Loaded {stats['total_records']} toilets across {stats['district_count']} Berlin districts.")
    print(
        f"Free: {stats['free_count']} | Wheelchair: {stats['wheelchair_count']} "
        f"| Changing table: {stats['changing_table_count']} | 24h: {stats['open_24h_count']}"
    )
    sample_q = "free wheelchair accessible toilet in Kreuzberg open 24h"
    matches, evidence = select_context(data, sample_q)
    print(f"\nSample query: {sample_q}\nMatches found: {len(matches)}\n")
    print(evidence)


# ---------------------------------------------------------------------------
# Step 1 (AI search) is Germany-wide: when no city is named, find which covered
# city a landmark / street / district / postal code belongs to.
# ---------------------------------------------------------------------------

# German cities WITHOUT data in Poopal. If one is named and no covered city is,
# say so honestly instead of silently searching Berlin.
UNCOVERED_CITY_ALIASES = {
    "Bonn": ["bonn"],
    "Münster": ["muenster", "munster"],
    "Bremen": ["bremen"],
    "Nürnberg": ["nuernberg", "nuremberg"],
    "Hannover": ["hannover", "hanover"],
    "Dresden": ["dresden"],
    "Aachen": ["aachen"],
    "Bielefeld": ["bielefeld"],
    "Bochum": ["bochum"],
    "Wuppertal": ["wuppertal"],
    "Duisburg": ["duisburg"],
    "Karlsruhe": ["karlsruhe"],
    "Mannheim": ["mannheim"],
    "Wiesbaden": ["wiesbaden"],
    "Mainz": ["mainz"],
    "Kiel": ["kiel"],
    "Lübeck": ["luebeck", "lubeck"],
    "Rostock": ["rostock"],
    "Potsdam": ["potsdam"],
    "Freiburg": ["freiburg"],
    "Augsburg": ["augsburg"],
    "Kassel": ["kassel"],
    "Braunschweig": ["braunschweig"],
    "Erfurt": ["erfurt"],
    "Magdeburg": ["magdeburg"],
    "Heidelberg": ["heidelberg"],
    "Regensburg": ["regensburg"],
    "Würzburg": ["wuerzburg"],
    "Darmstadt": ["darmstadt"],
    "Osnabrück": ["osnabrueck"],
    "Oldenburg": ["oldenburg"],
    "Gelsenkirchen": ["gelsenkirchen"],
    "Mönchengladbach": ["moenchengladbach"],
    "Krefeld": ["krefeld"],
    "Oberhausen": ["oberhausen"],
    "Chemnitz": ["chemnitz"],
    "Halle": ["halle an der saale", "halle (saale)"],
    "Ulm": ["ulm"],
    "Koblenz": ["koblenz"],
    "Trier": ["trier"],
    "Göttingen": ["goettingen"],
    "Wolfsburg": ["wolfsburg"],
    "Saarbrücken": ["saarbruecken"],
    "Bamberg": ["bamberg"],
    "Schwerin": ["schwerin"],
    "Cottbus": ["cottbus"],
    "Jena": ["jena"],
    "Passau": ["passau"],
    "Konstanz": ["konstanz"],
    "Flensburg": ["flensburg"],
    "Bremerhaven": ["bremerhaven"],
    "Ingolstadt": ["ingolstadt"],
    "Fürth": ["fuerth"],
    "Offenbach": ["offenbach"],
    "Paderborn": ["paderborn"],
    "Heilbronn": ["heilbronn"],
}

# Extra request words that are never a place (used only for city inference / no-match checks).
_INFERENCE_FILLER = {
    "toilet", "toilets", "loos", "restroom", "help", "find", "where", "please", "something",
    "somewhere", "anywhere", "station", "train", "trains", "shop", "shops", "cafe", "park",
    "the", "and", "for", "you", "your", "our", "not", "but", "all", "was", "are", "can",
    "gibt", "eine", "einem", "einen", "mein", "keine", "kein", "auch", "noch", "sehr",
    "germany", "deutschland", "german", "deutsche", "need", "want", "have", "with", "without",
    "today", "tonight", "morning", "evening", "please", "thanks", "thank", "hello", "hallo",
    "moin", "servus", "located", "location", "locations", "find", "suche", "brauche", "muss",
    "mal", "pipi", "pullern", "pinkeln", "kacken", "poop", "pee", "wee", "loo's",
}
_INFERENCE_FILLER |= {
    "old", "town", "central", "gate", "gates", "tor", "cathedral", "dom's", "altstadt's", "zoo's",
    "changing", "accessible", "access", "kostenlose", "kostenlosen", "kostenloser", "kostenloses",
    "barrierefreie", "barrierefreien", "barrierefreier", "barrierefreies", "öffentliche", "saubere",
    "vom", "am", "im", "bei", "beim", "ans", "ins", "zur", "zum", "dem", "den", "des",
    "emergency", "notfall", "toiletten?", "restrooms", "bath room", "wc's", "women", "men", "kids",
    "family", "families", "baby's", "stroller", "children", "child", "kind", "kinder",
}
_INFERENCE_STOP = {_normalize(w) for w in (STOPWORDS | GENERIC_PLACE_WORDS | _INFERENCE_FILLER)}
# German adjective endings: "kostenloses" -> "kostenlos", "barrierefreies" -> "barrierefrei".
_ADJ_SUFFIXES = ("es", "en", "er", "em", "e")


def _is_filler(term: str) -> bool:
    if term in _INFERENCE_STOP:
        return True
    return any(term.endswith(sfx) and term[: -len(sfx)] in _INFERENCE_STOP for sfx in _ADJ_SUFFIXES)
_DISTRICT_NORM = {_normalize(d) for d in DISTRICTS}


def detect_uncovered_city(question: str) -> str | None:
    """Return a German city named in the question that Poopal has no data for, if any."""
    q = f" {_normalize(question)} "
    for city, names in UNCOVERED_CITY_ALIASES.items():
        for name in names:
            if re.search(rf"(?<![a-z]){re.escape(_normalize(name))}(?![a-z])", q):
                return city
    return None


def place_terms(question: str) -> list[str]:
    """Place-like terms in the question (landmarks, streets, districts, 5-digit postal codes)."""
    terms: list[str] = []
    for tok in re.findall(r"[a-zA-Z0-9äöüÄÖÜß]+", question):
        n = _normalize(tok)
        if tok.isdigit():
            if len(tok) == 5 and tok not in terms:
                terms.append(tok)
            continue
        if len(n) < 3 or _is_filler(n):
            continue
        if n not in terms:
            terms.append(n)
    return terms


def _term_pattern(term: str) -> re.Pattern[str]:
    # Whole-word match so "dom" does not match "Dominicusstr." and "bonn" not "Bonner Str.".
    # Longer terms (6+ chars) may also start a word, so "brandenburg" finds "Brandenburger Tor".
    end = "" if len(term) >= 6 else "(?![a-z0-9])"
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}{end}")


def count_term_hits(records: list[dict[str, str]], term: str) -> int:
    """How many records name this term (whole word) in name, location, district or address."""
    pat = _term_pattern(term)
    hits = 0
    for r in records:
        text = _searchable(r)
        if term in _DISTRICT_NORM:
            text = text + " " + _normalize(r.get("bezirk", ""))
        if pat.search(text):
            hits += 1
    return hits


def infer_city(
    question: str, records_by_city: dict[str, list[dict[str, str]]]
) -> tuple[str | None, list[str], dict[str, int]]:
    """Guess the city from place terms when the question names no city.

    Returns (city or None, place terms, {city: matched term count}). city is None when the
    question has no place terms (general question) or no covered city names any of them.
    """
    terms = place_terms(question)
    if not terms:
        return None, terms, {}
    scores: dict[str, tuple[int, int]] = {}
    for city, records in records_by_city.items():
        matched = 0
        hits = 0
        for term in terms:
            h = count_term_hits(records, term)
            if h:
                matched += 1
                hits += h
        if matched:
            scores[city] = (matched, hits)
    if not scores:
        return None, terms, {}
    # Most distinct terms matched wins; ties go to the city naming them most often,
    # then to Berlin (the default city) if it is among the tied cities.
    best_terms = max(s[0] for s in scores.values())
    top = {c: s for c, s in scores.items() if s[0] == best_terms}
    best_hits = max(s[1] for s in top.values())
    winners = [c for c, s in top.items() if s[1] == best_hits]
    city = "Berlin" if "Berlin" in winners else winners[0]
    return city, terms, {c: s[0] for c, s in scores.items()}


def unmatched_terms(question: str, records: list[dict[str, str]]) -> list[str]:
    """Place terms from the question that no record in this city names (whole word)."""
    return [t for t in place_terms(question) if count_term_hits(records, t) == 0]

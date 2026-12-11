"""Poopal — zero-dependency local web UI (Python stdlib http.server only).

Two-view flow:
  View 1  ChatGPT-style Poopal chat landing  -> grounded AI answer + The Receipts
  View 2  Poop Finder interactive map       -> Mapbox GL JS (if MAPBOX_ACCESS_TOKEN
          is set in .env) or Leaflet + OpenStreetMap fallback.

Run:  python web_app.py   then open  http://localhost:8000
Optional: python web_app.py --port 8765
"""

from __future__ import annotations

import json
import mimetypes
import os
import random
import re
import threading
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

from llm_client import DEFAULT_MODEL, generate_grounded_guide, validate_output_format
from output_writer import save_artifact
from prompt_builder import build_messages
from whitepaper import render_whitepaper
from source_loader import (
    DEFAULT_SOURCE,
    GERMANY_SOURCE,
    HOTELS_SOURCE,
    SNEAKY_SOURCE,
    SNEAKY_TAG,
    detect_city,
    detect_uncovered_city,
    germany_cities,
    infer_city,
    place_terms,
    unmatched_terms,
    hotel_cities,
    inspect_source,
    is_hotel,
    load_germany,
    load_sneaky_city,
    load_sneaky_sources,
    load_source,
    record_coordinates,
    select_context,
)

HOST = "127.0.0.1"
PORT = 8000
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
# Vercel's serverless filesystem is read-only except /tmp, so generated guides go there; locally they go to output/.
OUTPUT_DIR = os.path.join("/tmp", "output") if os.environ.get("VERCEL") else os.path.join(BASE_DIR, "output")

# Berlin keeps its official city file. Every other city in data/germany_toilets.csv (built by
# cleanse_dataset.py) is enabled automatically. Sneaky Mode hotels come from data/germany_hotels.csv
# (built by cleanse_hotels.py): every city that has at least one hotel there gets hotel lobbies.
BERLIN_DATASET = {"toilets": DEFAULT_SOURCE, "hotels": HOTELS_SOURCE}
_germany_cache: dict[str, Any] = {"mtime": None, "cities": {}}

load_dotenv(os.path.join(BASE_DIR, ".env"))


def _abs(path: str) -> str:
    return os.path.join(BASE_DIR, path)


def germany_city_info() -> dict[str, dict[str, Any]]:
    """{city: {count, center}} for the cleansed multi-city CSV (cached until the file changes)."""
    path = _abs(GERMANY_SOURCE)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    if _germany_cache["mtime"] != mtime:
        _germany_cache["cities"] = germany_cities(path)
        _germany_cache["mtime"] = mtime
    return _germany_cache["cities"]


def city_datasets() -> dict[str, dict[str, Any]]:
    """All covered cities -> dataset description (computed from the data, not hard-coded)."""
    hotel_counts = hotel_cities(_abs(HOTELS_SOURCE))
    datasets: dict[str, dict[str, Any]] = {"Berlin": dict(BERLIN_DATASET)}
    if not hotel_counts.get("Berlin"):
        # No cleansed hotel file: Berlin falls back to its 5 curated hotels, other cities have none.
        datasets["Berlin"]["hotels"] = SNEAKY_SOURCE if os.path.exists(_abs(SNEAKY_SOURCE)) else None
    for city in germany_city_info():
        if city != "Berlin":
            datasets[city] = {
                "toilets": GERMANY_SOURCE,
                "hotels": HOTELS_SOURCE if hotel_counts.get(city) else None,
                "germany_city": city,
            }
    return datasets


def load_city_toilets(city: str, paths: dict[str, Any]) -> list[dict[str, str]]:
    if paths.get("germany_city"):
        return load_germany(_abs(paths["toilets"]), paths["germany_city"])
    return load_source(_abs(paths["toilets"]))


def load_city_sneaky(city: str, paths: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Sneaky Mode records for one city: (toilets + hotel lobbies, hotel lobbies)."""
    if paths["hotels"] == SNEAKY_SOURCE:  # legacy fallback: only the 5 curated Berlin hotels
        return load_sneaky_sources(_abs(paths["toilets"]), _abs(paths["hotels"]))
    return load_sneaky_city(load_city_toilets(city, paths), _abs(paths["hotels"]), city)


def mapbox_token() -> str:
    """Public Mapbox GL JS token (pk....) from .env; never returns secret sk. tokens."""
    token = os.getenv("MAPBOX_ACCESS_TOKEN", "").strip()
    return token if token.startswith("pk.") else ""


def public_record(record: dict[str, str], city: str = "Berlin") -> dict[str, Any]:
    """Copy a source row and add numeric lat/lon + flags for the UI and map pins."""
    item: dict[str, Any] = dict(record)
    item["is_hotel"] = is_hotel(record)
    item["city"] = city
    item["lat_num"], item["lon_num"] = record_coordinates(record)
    return item


def dataset_info() -> dict[str, Any]:
    """Counts and map configuration for the UI."""
    datasets = city_datasets()
    info = germany_city_info()
    berlin = len(load_source(_abs(DEFAULT_SOURCE)))
    hotel_counts = {c: n for c, n in hotel_cities(_abs(HOTELS_SOURCE)).items() if c in datasets}
    hotel_count = sum(hotel_counts.values())
    city_counts = {"Berlin": berlin}
    city_counts.update({c: v["count"] for c, v in info.items() if c != "Berlin"})
    return {
        "toilet_count": sum(city_counts.values()),
        "hotel_count": hotel_count,
        "model": DEFAULT_MODEL,
        "mapbox_token": mapbox_token(),
        "map_engine": "mapbox" if mapbox_token() else "leaflet",
        "covered_cities": list(datasets.keys()),
        "city_counts": city_counts,
        # Computed from each city's pins; the UI uses it for cities missing from CITIES.
        "city_centers": {c: v["center"] for c, v in info.items() if v.get("center")},
        "hotel_counts": hotel_counts,
        "sneaky_cities": [c for c, v in datasets.items() if v.get("hotels")],
    }


def list_places(sneaky_mode: bool, city: str = "Berlin") -> dict[str, Any]:
    """All loaded locations for the map's 'All loaded locations' toggle (no LLM call)."""
    datasets = city_datasets()
    if city not in datasets:
        return {"ok": True, "city": city, "records": [], "covered": False}
    paths = datasets[city]
    records = load_city_toilets(city, paths)
    if sneaky_mode and paths.get("hotels"):
        try:
            records, _ = load_city_sneaky(city, paths)
        except (FileNotFoundError, ValueError):
            pass
    return {
        "ok": True,
        "city": city,
        "covered": True,
        "sneaky_mode": sneaky_mode,
        "records": [public_record(r, city) for r in records],
    }



# ---------------------------------------------------------------------------
# No-match banter: 15 cheeky, demo-safe lines (EN + DE), rotated through a
# shuffled bag so every quote is used once before any repeats and never twice
# in a row. Used when a place / city cannot be found in the source data.
# ---------------------------------------------------------------------------
NO_MATCH_BANTER: list[tuple[str, str]] = [
    ("Our porcelain radar scanned every stall and came back empty-handed. Even the pigeons shrugged.",
     "Unser Porzellan-Radar hat jede Kabine gescannt und kam mit leeren Händen zurück. Selbst die Tauben haben mit den Schultern gezuckt."),
    ("We checked under every toilet seat in the dataset. Only dust bunnies and disappointment.",
     "Wir haben unter jeden Klodeckel im Datensatz geschaut. Nur Staubmäuse und Enttäuschung."),
    ("That loo must be on a secret mission, because it is definitely not in our records.",
     "Dieses Klo ist wohl auf geheimer Mission, denn in unseren Daten steht es definitiv nicht."),
    ("Plot twist: the toilet you're looking for is in another dataset.",
     "Plottwist: Die Toilette, die du suchst, ist in einem anderen Datensatz."),
    ("We asked the flush. It just gurgled awkwardly and said nothing.",
     "Wir haben die Spülung gefragt. Sie hat nur verlegen gegluckert und nichts gesagt."),
    ("No match found. Somewhere a roll of toilet paper just fell off the holder in sympathy.",
     "Kein Treffer. Irgendwo ist gerade eine Rolle Klopapier vor Mitgefühl vom Halter gefallen."),
    ("Our map did a little dance, checked twice, and found exactly zero loos there.",
     "Unsere Karte hat kurz getanzt, zweimal nachgesehen und dort genau null WCs gefunden."),
    ("That place is so off our grid that even the flushing sound is on mute.",
     "Dieser Ort liegt so weit außerhalb unserer Daten, dass sogar das Spülgeräusch stummgeschaltet ist."),
    ("We'd love to help, but we refuse to invent a toilet. Our loos are real, even when they are missing.",
     "Wir würden gern helfen, aber wir erfinden keine Toilette. Unsere Klos sind echt, auch wenn sie fehlen."),
    ("Emergency level: high. Data level: zero. Banter level: maximum.",
     "Notfallstufe: hoch. Datenlage: null. Sprücheklopfer-Stufe: maximum."),
    ("We searched high and low, including the fancy hotel lobbies. Nada.",
     "Wir haben oben und unten gesucht, sogar in den schicken Hotellobbys. Nada."),
    ("If there were a toilet there, our dataset would be bragging about it. It is suspiciously quiet.",
     "Gäbe es dort eine Toilette, würde unser Datensatz damit angeben. Es ist verdächtig still."),
    ("The Three Musketeers looked everywhere. One found a duck, none found a loo.",
     "Die drei Musketiere haben überall gesucht. Einer fand eine Ente, keiner ein Klo."),
    ("No results, but please hold on. We believe in you. And in better-mapped cities.",
     "Keine Treffer, aber bitte durchhalten. Wir glauben an dich. Und an besser kartierte Städte."),
    ("That request flushed itself. Let's try a place our dataset actually knows.",
     "Diese Anfrage hat sich selbst weggespült. Versuchen wir einen Ort, den unser Datensatz wirklich kennt."),
]
assert len(NO_MATCH_BANTER) == 15

_banter_lock = threading.Lock()
_banter_state: dict[str, Any] = {"bag": [], "last": None}


def next_banter_index(avoid: int | None = None) -> int:
    """Next quote from a shuffled bag: all 15 are used before any repeat, never the same twice in a row.

    `avoid` is the quote index the same browser saw last (sent back by the frontend), so rotation
    also holds across serverless instances that do not share memory.
    """
    with _banter_lock:
        if not _banter_state["bag"]:
            bag = list(range(len(NO_MATCH_BANTER)))
            random.shuffle(bag)
            # bag is popped from the end: keep the last-used quote away from the end.
            if len(bag) > 1 and bag[-1] == _banter_state["last"]:
                bag[0], bag[-1] = bag[-1], bag[0]
            _banter_state["bag"] = bag
        bag = _banter_state["bag"]
        pick = bag.pop()
        if pick in (_banter_state["last"], avoid) and bag:
            swap = next((i for i in range(len(bag) - 1, -1, -1) if bag[i] not in (_banter_state["last"], avoid)), None)
            if swap is not None:
                bag.append(pick)
                pick = bag.pop(swap)
        _banter_state["last"] = pick
        return pick


_GERMAN_HINTS = {
    "toilette", "toiletten", "klo", "wo", "finde", "finden", "ich", "eine", "einen", "nähe", "naehe",
    "bitte", "kostenlos", "bahnhof", "suche", "gibt", "in der", "und", "für", "nicht", "brauche", "muss",
}


def wants_german(question: str, language: str) -> bool:
    if language in ("de", "en"):
        return language == "de"
    words = set(re.findall(r"[a-zA-ZäöüÄÖÜß]+", question.lower()))
    return bool(words & _GERMAN_HINTS)


def no_match_answer(
    question: str,
    reason: str,
    covered: list[str],
    language: str = "",
    avoid: int | None = None,
    city: str = "",
) -> dict[str, Any]:
    """Honest 'not in our dataset' reply with rotating banter, in the required 3-heading format (no LLM call)."""
    idx = next_banter_index(avoid)
    de = wants_german(question, language)
    quote = NO_MATCH_BANTER[idx][1 if de else 0]
    cities = ", ".join(covered)
    if de:
        matching = "Keine passenden Einträge in den Quelldaten, deshalb wird hier nichts aufgelistet und nichts erfunden."
        note = f"{reason} Poopal nutzt nur offizielle Quelldaten für: {cities}. Unbekannte Orte werden nie geraten."
    else:
        matching = "No matching records in the source data, so nothing is listed here and nothing is invented."
        note = f"{reason} Poopal only uses official source data for: {cities}. Unknown places are never guessed."
    answer = (
        f"## Recommendation\n{quote}\n\n{reason}\n\n"
        f"## Matching Toilets\n{matching}\n\n"
        f"## Source Grounding Note\n{note}\n"
    )
    validate_output_format(answer)
    return {
        "ok": True,
        "question": question,
        "city": city,
        "no_match": True,
        "banter_index": idx,
        "answer_markdown": answer,
        "records": [],
        "record_count": 0,
        "hotel_match_count": 0,
        "sneaky_note": "",
        "source": "No matching source rows",
        "model": "none (no-match banter, no LLM call)",
        "saved_path": "",
        "sneaky_tag": SNEAKY_TAG,
        "missing_coords": 0,
    }


def answer_question(
    question: str,
    sneaky_mode: bool,
    city: str = "Berlin",
    language: str = "",
    avoid_banter: int | None = None,
) -> dict[str, Any]:
    """Run the exact grounded pipeline used by app.py.

    City resolution:
      1. A covered city named in the question wins ("free loo in Munich").
      2. A German city named in the question that has no data (Bonn, Bremen, ...) -> honest no-match banter.
      3. An explicitly passed covered city (CLI / API callers) is used.
      4. No city at all (Step 1 AI search sends city ""): infer the city from the landmark, street,
         district or postal code across all covered cities; general questions default to Berlin.
    If the requested place is not named anywhere in the source data, reply with rotating banter
    instead of offering unrelated toilets.
    """
    datasets = city_datasets()
    covered = list(datasets)
    city = (city or "").strip()
    mentioned = detect_city(question, covered)
    if mentioned:  # "free loo in Munich" overrides any passed city
        city = mentioned
    else:
        uncovered = detect_uncovered_city(question)
        if uncovered:
            reason_en = f"“{uncovered}” is not in Poopal's dataset yet. Covered cities: {', '.join(covered)}."
            reason_de = f"„{uncovered}“ ist noch nicht in Poopals Datensatz. Städte mit Daten: {', '.join(covered)}."
            return no_match_answer(
                question, reason_de if wants_german(question, language) else reason_en,
                covered, language, avoid_banter,
            )
        if not city:
            per_city: dict[str, list[dict[str, str]]] = {}
            for c, p in datasets.items():
                try:
                    if sneaky_mode and p.get("hotels"):
                        per_city[c] = load_city_sneaky(c, p)[0]
                    else:
                        per_city[c] = load_city_toilets(c, p)
                except (FileNotFoundError, ValueError):
                    continue
            inferred, terms, _scores = infer_city(question, per_city)
            if inferred:
                city = inferred
            elif terms:  # a place was named, but no covered city has it
                place = ", ".join(terms)
                reason_en = f"No record in Poopal's source data names “{place}”. Covered cities: {', '.join(covered)}."
                reason_de = f"Kein Eintrag in Poopals Quelldaten nennt „{place}“. Städte mit Daten: {', '.join(covered)}."
                return no_match_answer(
                    question, reason_de if wants_german(question, language) else reason_en,
                    covered, language, avoid_banter,
                )
            else:
                city = "Berlin"  # general question with no place: default city
        elif city not in datasets:
            city = detect_city(city, covered) or city
    if city not in datasets:
        raise ValueError(
            f"No official toilet dataset is loaded for {city} yet. "
            f"Available: {', '.join(datasets)}."
        )
    paths = datasets[city]
    hotels: list[dict[str, str]] = []
    sneaky_note = ""
    if sneaky_mode and paths.get("hotels"):
        records, hotels = load_city_sneaky(city, paths)
        source_name = f"{paths['toilets']}{' (' + city + ')' if paths.get('germany_city') else ''} + {paths['hotels']} ({city}, Sneaky Mode)"
    else:
        records = load_city_toilets(city, paths)
        source_name = paths["toilets"] + (f" ({city})" if paths.get("germany_city") else "")
        if sneaky_mode:
            sneaky_note = f"No Sneaky Mode hotel lobbies are listed for {city} yet; showing public toilets only."

    # No covered city was named, but a place was, and no row in the chosen city names it
    # (e.g. an explicit city from an API caller): honest banter instead of unrelated substitutes.
    # When the user names a covered city ("toilet in Cologne near the cathedral"), keep that
    # city's grounded answer, which already says when the landmark itself is not in the rows.
    missing = unmatched_terms(question, records)
    if not mentioned and missing and len(missing) == len(place_terms(question)):
        # The question names a place, and no row in this city names it: honest banter, no substitutes.
        place = ", ".join(missing)
        reason_en = f"No record for {city} in Poopal's source data names “{place}”. Covered cities: {', '.join(covered)}."
        reason_de = f"Kein Eintrag für {city} in Poopals Quelldaten nennt „{place}“. Städte mit Daten: {', '.join(covered)}."
        return no_match_answer(
            question, reason_de if wants_german(question, language) else reason_en,
            covered, language, avoid_banter, city=city,
        )

    selected, context_text = select_context(records, question)
    messages = build_messages(
        question=question,
        source_name=source_name,
        context_text=context_text,
        sneaky_mode=bool(sneaky_mode and hotels),
    )
    answer = generate_grounded_guide(messages)
    saved_path = save_artifact(
        question=question,
        source_name=source_name,
        context_text=context_text,
        generated_text=answer,
        output_dir=OUTPUT_DIR,
    )

    receipts = [public_record(r, city) for r in selected]
    stats = inspect_source(records)
    return {
        "ok": True,
        "question": question,
        "city": city,
        "no_match": False,
        "sneaky_mode": sneaky_mode,
        "sneaky_note": sneaky_note,
        "source": source_name,
        "model": DEFAULT_MODEL,
        "answer_markdown": answer,
        "records": receipts,
        "record_count": len(receipts),
        "hotel_match_count": sum(1 for r in receipts if r["is_hotel"]),
        "hotel_total": len(hotels),
        "toilet_total": stats["total_records"],
        "context_text": context_text,
        "saved_path": os.path.relpath(saved_path, BASE_DIR) if saved_path else "",
        "sneaky_tag": SNEAKY_TAG,
        "missing_coords": sum(1 for r in receipts if r["lat_num"] is None or r["lon_num"] is None),
    }


def resolve_asset(url_path: str) -> str | None:
    """Map /assets/<path> to a file inside assets/, blocking path traversal."""
    rel = unquote(url_path[len("/assets/"):])
    if not rel or "\x00" in rel:
        return None
    root = os.path.realpath(ASSETS_DIR)
    candidate = os.path.realpath(os.path.join(root, rel))
    if not candidate.startswith(root + os.sep) or not os.path.isfile(candidate):
        return None
    return candidate


ASSET_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".css": "text/css; charset=utf-8",
    ".ico": "image/x-icon",
}


class LooHandler(BaseHTTPRequestHandler):
    server_version = "Poopal/2.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path in ("/whitepaper", "/whitepaper/"):
            try:
                stats = dataset_info()
            except (FileNotFoundError, ValueError):
                stats = {}
            self._send(200, render_whitepaper(stats).encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/info":
            try:
                self._send_json(200, {"ok": True, **dataset_info()})
            except (FileNotFoundError, ValueError) as err:
                self._send_json(500, {"ok": False, "error": str(err)})
        elif path == "/api/places":
            query = parse_qs(parsed.query)
            sneaky = (query.get("sneaky_mode", ["false"])[0] or "").lower() in ("1", "true", "yes")
            city = query.get("city", ["Berlin"])[0] or "Berlin"
            try:
                self._send_json(200, list_places(sneaky, city))
            except (FileNotFoundError, ValueError) as err:
                self._send_json(404, {"ok": False, "error": str(err)})
        elif path.startswith("/assets/"):
            filepath = resolve_asset(path)
            if not filepath:
                self._send_json(404, {"ok": False, "error": "Asset not found."})
                return
            ext = os.path.splitext(filepath)[1].lower()
            ctype = ASSET_TYPES.get(ext) or mimetypes.guess_type(filepath)[0] or "application/octet-stream"
            with open(filepath, "rb") as handle:
                self._send(200, handle.read(), ctype)
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send_json(404, {"ok": False, "error": f"Not found: {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/ask":
            self._send_json(404, {"ok": False, "error": f"Not found: {path}"})
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            payload = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("Request body must be a JSON object.")
        except (ValueError, UnicodeDecodeError) as err:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON request: {err}"})
            return

        question = str(payload.get("question") or "").strip()
        sneaky_mode = bool(payload.get("sneaky_mode"))
        # Empty / missing city = Germany-wide Step 1 search (city is inferred from the question).
        city = str(payload.get("city") or "").strip()
        language = str(payload.get("language") or "").strip().lower()
        try:
            avoid_banter = int(payload.get("last_banter"))
        except (TypeError, ValueError):
            avoid_banter = None
        if not question:
            self._send_json(400, {"ok": False, "error": "Please enter a question or location request."})
            return
        if len(question) > 500:
            self._send_json(400, {"ok": False, "error": "Question is too long (max 500 characters)."})
            return

        try:
            self._send_json(200, answer_question(question, sneaky_mode, city, language, avoid_banter))
        except FileNotFoundError as err:
            hint = " Tip: run `python cleanse_hotels.py` to build data/germany_hotels.csv for Sneaky Mode." if sneaky_mode else ""
            self._send_json(404, {"ok": False, "error": f"{err}{hint}"})
        except ValueError as err:
            self._send_json(422, {"ok": False, "error": str(err)})
        except RuntimeError as err:
            self._send_json(502, {"ok": False, "error": str(err)})
        except Exception as err:  # keep the UI alive on unexpected errors
            self._send_json(500, {"ok": False, "error": f"Unexpected error ({type(err).__name__}): {err}"})

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[web] " + (fmt % args) + "\n")




INDEX_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Poopal — The loo near you</title>
<link rel="icon" href="/assets/logo.png">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root{--ink:#351b10;--muted:#806d60;--primary:#713b19;--accent:#bb7738;--gold:#e5b671;--bg:#fcf8f2;--paper:#fffdfa;--soft:#f7efe5;--line:#e7d8c8;--shadow:0 10px 38px #4c27152b;--green:#247245;--on:#fff;--radius:19px;--font-ui:Manrope,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;font-family:var(--font-ui);color:var(--ink)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-size:14px;font-optical-sizing:auto;-webkit-font-smoothing:antialiased}
/* Sneaky Mode: the whole Chat view goes dark; the Map view keeps only its header dark. */
body.sneaky #chatView{--ink:#f7ecd9;--muted:#b9b6ad;--primary:#e5bd7c;--accent:#b7894d;--gold:#e5bd7c;--bg:#142337;--paper:#111e30;--soft:#1d3046;--line:#3a4651;--shadow:0 12px 38px #06101a66;--green:#8ad6aa;--on:#17202f;background:#142337;color:#f7ecd9}
body.sneaky:has(#chatView:not(.hidden)){background:#142337}
body.sneaky .top{--ink:#f7ecd9;--muted:#b9b6ad;--primary:#e5bd7c;--accent:#b7894d;--gold:#e5bd7c;--bg:#142337;--paper:#111e30;--soft:#1d3046;--line:#3a4651;--shadow:0 12px 38px #06101a66;--green:#8ad6aa;--on:#17202f}
button,input,select,textarea,summary{font-family:var(--font-ui);font:inherit;color:inherit}
button{cursor:pointer;border:1px solid var(--line);background:var(--paper);border-radius:11px;padding:9px 12px;display:inline-flex;align-items:center;justify-content:center;gap:7px;white-space:nowrap}
button:hover{border-color:var(--accent);background:var(--soft)}
button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
button:disabled{opacity:.5;cursor:default}
.icon{width:18px;height:18px;flex-shrink:0;vertical-align:middle;stroke:currentColor;fill:none;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}
.icon.big{width:30px;height:30px}
.top{position:relative;z-index:20;background:var(--paper);border-bottom:1px solid var(--line);box-shadow:0 3px 12px #35201010;display:flex;align-items:center;gap:13px;padding:13px 22px;min-height:77px;flex-wrap:wrap;transition:background .3s}
.brand{display:flex;align-items:center;flex-shrink:0;padding-right:15px;border-right:1px solid var(--line)}
.brand img{width:164px;height:auto;display:block}
.brand img.logo-gold{filter:none}
.city-wrap{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:13px;padding:5px 9px;background:var(--soft);flex-shrink:0}
select{background:transparent;border:0;max-width:170px;font-weight:700;outline:none;letter-spacing:-.2px}
select option{background:var(--paper);color:var(--ink)}
select option:disabled{color:var(--muted)}
[data-city-icon]{width:34px;height:36px;border-radius:8px;display:grid;place-items:center;flex:0 0 34px;background:#fffdfa;border:1px solid #dfd6cc;position:relative;color:#713b19;overflow:hidden}
[data-city-icon] img{width:27px;height:29px;object-fit:contain;display:block;position:absolute;inset:0;margin:auto}
[data-city-icon] img[hidden]{display:none}
[data-city-icon] .icon{width:20px;height:20px;color:#806d60}
[data-city-icon][data-status="loaded"] .icon{visibility:hidden}
.sneaky [data-city-icon]{background:#fffdfa;border-color:#a88c62}
.search{display:flex;align-items:center;gap:8px;flex:1;min-width:215px;padding:5px 5px 5px 13px;border:1px solid var(--line);border-radius:14px;background:var(--bg)}
.search input{border:0;background:none;min-width:0;width:100%;outline:none!important;font-size:13px}
.search input::placeholder{color:var(--muted)}
.search button,.primary{background:var(--primary);border-color:var(--primary);color:var(--on);font-weight:750}
.search button:hover,.primary:hover{filter:brightness(1.1);background:var(--primary)}
.lang{display:flex;border:1px solid var(--line);border-radius:12px;overflow:hidden}
.lang button{border:0;border-radius:0;font-size:12px;font-weight:800;padding:8px 9px}
.lang button[aria-pressed=true]{background:var(--primary);color:var(--on)}
.lang-select{border:1px solid var(--line);border-radius:11px;background-color:var(--soft);color:var(--ink);font-weight:800;font-size:12px;line-height:20px;height:38px;padding:0 34px 0 14px;cursor:pointer;max-width:none;-webkit-appearance:none;-moz-appearance:none;appearance:none;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%23713b19' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 12px center;background-size:12px 12px}
.sneaky .lang-select{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%23e5bd7c' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E")}
.mode{height:38px}
.brand[data-home]{cursor:pointer;border-radius:10px}
.brand[data-home]:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.header-actions{display:flex;align-items:center;gap:10px;margin-left:auto}
#chatHeader.top{background:transparent;border-bottom:0;box-shadow:none}
body.sneaky .top,body.sneaky #chatHeader.top{background:#142337;color:#f7ecd9;border-bottom:1px solid #3a4651;box-shadow:0 3px 12px #06101a55}
body.sneaky #chatHeader.top{background:transparent;border-bottom:none;box-shadow:none}
body.sneaky .top .mode,body.sneaky .top .lang-select{background-color:#1d3046;border-color:#3a4651;color:#f7ecd9}
body.sneaky .top .city-wrap{background:#1d3046;border-color:#3a4651;color:#f7ecd9}
#chatHeader .brand{border-right:0;padding-right:0}
.mode{background:var(--soft);border:1px solid var(--line);padding:8px 12px;font-weight:800;gap:8px}
.switch{width:35px;height:20px;border-radius:14px;background:#a49a90;padding:3px;display:flex;align-items:center}
.switch:after{content:'';width:14px;height:14px;border-radius:50%;background:white;transition:transform .28s}
.sneaky .switch{background:#b88a4e}
.sneaky .switch:after{transform:translateX(15px)}
.mode .icon{width:22px;height:22px}
.filters{display:flex;gap:6px;flex-wrap:wrap}
.chip{border-radius:20px;padding:7px 10px;font-size:12px;font-weight:650}
.chip[aria-pressed=true]{background:var(--primary);color:var(--on);border-color:var(--primary)}
.layout{position:relative;height:calc(100dvh - var(--header,77px));min-height:520px;overflow:hidden}
.map{position:absolute;inset:0;background:#e7ebdf}
.map #realMap,.map #fallback{position:absolute;inset:0;width:100%;height:100%}
.map #realMap{z-index:1}
.map #fallback{z-index:0;overflow:hidden}
.map #fallback svg{width:100%;height:100%;display:block}
.map #fallback svg .pin{cursor:pointer}
.map #fallback svg .pin:focus{outline:none;filter:drop-shadow(0 0 5px #fff)}
.map #fallback svg .pin:hover{filter:drop-shadow(0 0 5px #a85522)}
.map.real #fallback{visibility:hidden}
.map.real #realMap{visibility:visible}
.map:not(.real) #realMap{visibility:hidden}
.map.picking,.map.picking .leaflet-container{cursor:crosshair}
.leaflet-container{font-family:inherit!important;background:#e7ebdf!important}
.leaflet-marker-icon.pp-pin{background:transparent;border:0}
.map-note{position:absolute;top:17px;right:20px;z-index:5;background:var(--paper);color:var(--muted);padding:8px 13px;border-radius:30px;box-shadow:var(--shadow);font-size:11px;font-weight:700;border:1px solid var(--line);display:flex;gap:7px;align-items:center}
.map-controls{position:absolute;z-index:5;right:20px;bottom:40px;display:flex;flex-direction:column;gap:7px}
.map-controls button{width:44px;height:44px;padding:0;box-shadow:0 3px 12px #40261524}
.map-controls button[aria-pressed=true]{background:var(--primary);color:var(--on)}
.map-credit{position:absolute;right:12px;bottom:8px;z-index:5;color:#4f514a;background:#fffc;border-radius:5px;font-size:10px;padding:3px 5px}
.map.real+.map-credit{display:none}
.panel{position:absolute;z-index:10;left:18px;top:17px;bottom:17px;width:445px;max-width:calc(100% - 36px);background:var(--paper);border:1px solid var(--line);box-shadow:var(--shadow);border-radius:var(--radius);overflow:auto;scrollbar-width:thin;transition:background .28s,border .28s;overscroll-behavior:contain}
.panel-inner{padding:20px}
.panel h1,.panel h2,.panel h3,.panel p{margin:0}
.panel h1{font-size:27px;line-height:1.16;letter-spacing:-.85px;font-weight:800;font-family:var(--font-ui)}
.eyebrow{font-size:10px;letter-spacing:1.3px;font-weight:800;color:var(--primary);display:flex;align-items:center;gap:6px;margin-bottom:8px}
.head-row{display:flex;align-items:center;gap:12px}
.hero-icon{width:49px;height:49px;border-radius:14px;background:linear-gradient(145deg,#ce9053,#703615);color:#fff7e6;display:grid;place-items:center;flex-shrink:0;box-shadow:inset 0 1px 2px #fff5}
.sneaky .hero-icon{background:linear-gradient(145deg,#30435a,#142335);color:var(--gold);border:1px solid #8e744c}
.head-text{flex:1;min-width:0}
.head-text p{font-size:12px;color:var(--muted);margin-top:5px;line-height:1.4}
.rule{height:1px;background:var(--line);margin:16px 0}
.row{display:flex;align-items:center;gap:7px}
.spread{justify-content:space-between}
.muted{color:var(--muted);font-size:12px}
.tiny{font-size:10px;color:var(--muted);line-height:1.4}
.pill{display:inline-flex;align-items:center;gap:4px;padding:4px 7px;font-size:10px;border-radius:20px;background:var(--soft);color:var(--primary);font-weight:700}
.dot{width:7px;height:7px;border-radius:50%;background:var(--green);display:inline-block}
.cards{display:grid;gap:9px;margin:12px 0}
.card{width:100%;padding:12px;display:block;text-align:left;border:1px solid var(--line);background:var(--paper);border-radius:14px;white-space:normal;box-shadow:0 2px 6px #4c271508}
.card:hover{border-color:var(--accent);background:var(--bg);transform:translateY(-1px)}
.card.featured{border-color:var(--accent);background:linear-gradient(130deg,var(--bg),var(--paper))}
.card.hotel{border-style:solid}
.card h3{font-size:14px;font-weight:800;line-height:1.2;margin:0}
.tile{width:45px;height:45px;border-radius:11px;background:linear-gradient(145deg,#cd955d,#85491e);color:#fff6e5;display:grid;place-items:center;flex-shrink:0;overflow:hidden}
.sneaky .tile{background:linear-gradient(145deg,#30435a,#142335);color:var(--gold);border:1px solid #8e744c}
.card .sub{font-size:11px;color:var(--muted);margin-top:4px;line-height:1.4;display:flex;gap:4px;align-items:flex-start}
.card .sub .icon{width:13px;height:13px;margin-top:1px}
.badges{display:flex;gap:5px;flex-wrap:wrap;font-size:11px;margin-top:5px;align-items:center}
.badge{display:inline-flex;align-items:center;gap:4px;padding:3px 7px;border-radius:20px;background:var(--soft);color:var(--primary);font-weight:700;font-size:10px}
.badge .icon{width:13px;height:13px}
.badge.free{color:var(--green)}
.badge.warn{color:var(--accent)}
.stats{display:grid;grid-template-columns:repeat(3,1fr);margin-top:10px;padding:9px 0 0;border-top:1px solid var(--line);gap:5px}
.stat{display:flex;align-items:center;gap:6px;min-width:0;color:var(--primary)}
.stat+.stat{border-left:1px solid var(--line);padding-left:7px}
.stat b{display:block;color:var(--ink);font-size:12px;overflow-wrap:anywhere}
.stat small{display:block;color:var(--muted);font-size:10px}
.ai{background:var(--soft);border:1px solid var(--line);border-radius:14px;padding:13px;margin:12px 0}
.ai h2{font-size:13px;display:flex;align-items:center;gap:7px;color:var(--primary);margin:0}
.md{font-size:12px;line-height:1.55;margin-top:7px}
.md h3,.md h4{font-size:12.5px;margin:10px 0 3px;color:var(--primary);font-weight:800}
.md ul,.md ol{margin:4px 0 6px;padding-left:18px}
.md p{margin:4px 0}
.receipt{border:1px dashed var(--accent);border-radius:12px;padding:12px;margin:12px 0;background:var(--bg)}
summary{cursor:pointer;font-weight:750;font-size:13px;line-height:1.5}
.receipt-table{width:100%;border-collapse:collapse;font-size:10.5px;margin-top:8px}
.receipt-table th,.receipt-table td{text-align:left;padding:5px 4px;border-bottom:1px solid var(--line);vertical-align:top}
.receipt-table th{color:var(--muted);font-weight:700}
.receipt-table tr.hotel td{background:#b7894d1f}
pre{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere;font-size:10px;max-height:220px;overflow:auto;background:var(--soft);padding:10px;border-radius:9px;color:var(--ink)}
.footer{font-size:10px;color:var(--muted);line-height:1.5;padding-top:12px;border-top:1px solid var(--line);margin-top:15px}
.close{padding:7px;width:35px;height:35px;align-self:start;flex-shrink:0}
.fact-grid{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin:14px 0}
.fact{border:1px solid var(--line);border-radius:11px;padding:10px;display:flex;gap:8px;align-items:center}
.fact .icon{color:var(--primary);width:22px;height:22px}
.fact b{display:block;font-size:12px;margin-top:3px;overflow-wrap:anywhere}
.fact small{font-size:10px;color:var(--muted)}
.full{width:100%}
.examples{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}
.examples .chip{font-size:11px}
.map-stats{position:absolute;bottom:25px;left:calc(465px + 18px);z-index:5;display:flex;align-items:center;gap:12px;background:var(--paper);border:1px solid var(--line);box-shadow:var(--shadow);border-radius:15px;padding:12px 17px;color:var(--ink);font-size:12px}
.map-stats span+span{border-left:1px solid var(--line);padding-left:12px}
.map-stats .icon{color:var(--primary)}
.map-stats img{width:16px;height:18px;object-fit:contain;vertical-align:middle}
.toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);z-index:100;background:var(--ink);color:var(--paper);border-radius:12px;padding:12px 18px;box-shadow:var(--shadow);font-size:13px;max-width:90%;display:none}
.toast.show{display:block}
.demo-banner{font-size:11px;color:var(--muted);background:var(--soft);border-radius:10px;padding:8px 10px;margin-bottom:12px;display:flex;align-items:flex-start;gap:7px;line-height:1.45}
.demo-banner .icon{margin-top:1px}
.error-box{border:1px solid #c2410c;background:#c2410c14;border-radius:12px;padding:11px;font-size:12px;margin:12px 0;line-height:1.5}
.sneaky .error-box{border-color:var(--accent)}
.spinner{display:inline-block;width:13px;height:13px;border:2px solid var(--line);border-top-color:var(--primary);border-radius:50%;animation:spin .8s linear infinite;vertical-align:-2px;margin-right:6px}
@keyframes spin{to{transform:rotate(360deg)}}
.mode-flash{animation:flash .4s ease}
@keyframes flash{0%{opacity:.5;transform:translateY(4px)}100%{opacity:1;transform:translateY(0)}}
.tip{font-size:11px;color:var(--muted);margin-top:6px;line-height:1.45}
a.dir{display:inline-flex;align-items:center;gap:6px;margin-top:12px;color:var(--primary);font-weight:700;font-size:12px}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media(max-width:1550px){.top{gap:9px;padding:11px 15px}.filters{order:6;width:100%}.brand img{width:143px}.layout{--header:115px}}
@media(max-width:700px){
.top{gap:8px;padding:10px 11px}
.brand{padding-right:7px}
.brand img{width:116px}
.city-wrap{padding:4px 6px;gap:4px}
.city-wrap select{max-width:110px;font-size:12px}
[data-city-icon]{width:27px;height:30px;flex-basis:27px;border-radius:6px}
[data-city-icon] img{width:21px;height:24px}
.mode{padding:6px 8px;font-size:11px;margin-left:auto}
.mode .icon{display:none}
.mode .switch{width:31px}
.sneaky .switch:after{transform:translateX(11px)}
.lang{margin-left:auto}
.search{order:5;flex-basis:100%}
.filters{flex-wrap:nowrap;overflow-x:auto;padding-bottom:2px}
.chip{font-size:11px;padding:7px 9px}
.layout{height:auto;min-height:0;overflow:visible}
.map{position:relative;height:40vh;min-height:260px;inset:auto}
.panel{position:relative;top:auto;bottom:auto;left:auto;width:auto;max-width:none;margin:-12px 9px 12px;overflow:visible;border-radius:17px}
.panel-inner{padding:17px}
.map-note{top:9px;right:9px;font-size:10px;padding:5px 8px}
.map-controls{right:10px;bottom:28px}
.map-controls button{width:36px;height:36px}
.map-stats{display:none}
.map-credit{bottom:auto;top:calc(40vh - 26px);right:7px}
.head-text h1{font-size:24px}
}
.hidden{display:none!important}
#chatView{min-height:100dvh;background:var(--bg);transition:background .3s;padding:12px 18px 60px}
.chat-shell{max-width:720px;margin:0 auto;display:flex;flex-direction:column;gap:18px}
.hero{display:flex;flex-direction:column;align-items:center;text-align:center;padding:1.5vh 0 6px;transition:padding .3s}
.hero.compact{padding:6px 0 0}
.hero .hero-icon{width:64px;height:64px;border-radius:18px;margin-bottom:14px}
.hero.compact .hero-icon{display:none}
.hero h1{margin:0;font-size:38px;line-height:1.12;letter-spacing:-1px;font-weight:800}
.hero.compact h1{font-size:24px}
.hero p{margin:10px 0 0;color:var(--muted);font-size:15px;max-width:560px;line-height:1.5}
.hero .eyebrow{justify-content:center}
.hero-logo{width:210px;height:auto;margin-bottom:18px}
.sneaky .hero-logo{filter:brightness(1.7) sepia(.35)}
.hero.compact .hero-logo{display:none}
.composer{background:var(--paper);border:1px solid var(--line);border-radius:22px;box-shadow:var(--shadow);padding:10px 10px 10px 18px;display:flex;align-items:center;gap:10px}
.composer input{flex:1;border:0;background:none;outline:none!important;font-size:15px;min-width:0;padding:8px 0}
.composer input::placeholder{color:var(--muted)}
.composer button{border-radius:14px;padding:11px 18px}
.chat-tools{display:flex;flex-direction:column;align-items:center;gap:10px}
.chat-tools .filters,.chat-tools .examples{justify-content:center}
.examples{display:flex;gap:6px;flex-wrap:wrap}
.thread{display:flex;flex-direction:column;gap:16px}
.msg{display:flex;gap:12px}
.msg.user{justify-content:flex-end}
.msg.user .bubble{background:var(--primary);color:var(--on);padding:11px 16px;border-radius:18px 18px 4px 18px;font-size:14px;max-width:80%;line-height:1.45;font-weight:600}
.avatar-bot{width:38px;height:38px;border-radius:50%;background:var(--paper);border:1px solid var(--line);display:grid;place-items:center;flex-shrink:0;overflow:hidden;font-size:22px;line-height:1}
.avatar-bot span{display:block;transform:translateY(1px)}
.answer-card{flex:1;min-width:0;background:var(--paper);border:1px solid var(--line);border-radius:19px;box-shadow:var(--shadow);padding:18px}
.answer-card .md{font-size:13.5px}
.grounded{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--soft);color:var(--primary);border-radius:999px;padding:6px 11px;font-size:11px;font-weight:800;white-space:nowrap}
.grounded .dot{background:var(--green)}
.open-finder{width:100%;margin-top:14px;padding:14px 18px;border-radius:14px;font-size:15px;font-weight:800}
.saved{margin-top:8px}
.saved code{color:var(--primary)}
.wp-pill{position:fixed;right:18px;bottom:16px;z-index:30;display:inline-flex;align-items:center;gap:7px;padding:8px 14px;border-radius:999px;border:1px solid var(--line);background:var(--paper);color:var(--primary);font-size:12.5px;font-weight:800;letter-spacing:.2px;text-decoration:none;box-shadow:0 4px 16px #4c271526;opacity:.92;transition:border-color .15s,background .15s,transform .15s,opacity .15s}
.wp-pill:hover,.wp-pill:focus-visible{opacity:1;border-color:var(--accent);background:var(--soft);transform:translateY(-1px)}
.wp-pill .icon{width:15px;height:15px}
body.sneaky .wp-pill{box-shadow:0 4px 16px #06101a80}
@media(max-width:700px){.wp-pill{right:12px;bottom:12px;padding:7px 12px;font-size:12px}#chatView{padding-bottom:78px}}
.credit-foot{text-align:center;color:var(--muted);font-size:12px;line-height:1.6;margin:2px 0 0;padding:0 4px}
.trio{position:relative;display:inline-block;cursor:help;font-weight:700;color:var(--primary);text-decoration:underline dotted;text-decoration-thickness:1.5px;text-underline-offset:3px;outline:0}
.trio::after{content:attr(data-tip);position:absolute;left:50%;bottom:calc(100% + 10px);transform:translate(-50%,4px);background:var(--ink);color:var(--bg);font-size:12.5px;font-weight:700;letter-spacing:.1px;white-space:nowrap;padding:8px 13px;border-radius:11px;box-shadow:var(--shadow);opacity:0;visibility:hidden;pointer-events:none;transition:opacity .15s,transform .15s;z-index:20}
.trio::before{content:"";position:absolute;left:50%;bottom:calc(100% + 4px);width:10px;height:10px;background:var(--ink);transform:translateX(-50%) rotate(45deg);opacity:0;visibility:hidden;transition:opacity .15s;z-index:19}
.trio:hover::after,.trio:focus::after,.trio:focus-visible::after{opacity:1;visibility:visible;transform:translate(-50%,0)}
.trio:hover::before,.trio:focus::before,.trio:focus-visible::before{opacity:1;visibility:visible}
.trio:focus-visible{box-shadow:0 0 0 3px #bb773855;border-radius:4px}
body.sneaky .trio::after,body.sneaky .trio::before{background:var(--gold);color:#17202f}
body.sneaky .trio::before{background:var(--gold)}
@media(max-width:700px){.credit-foot{font-size:11px}}
.chat-foot{text-align:center;color:var(--muted);font-size:11px;line-height:1.5;background:transparent;width:100%;max-width:100%;padding:0 4px;overflow-wrap:anywhere}
.footer{max-width:100%;overflow-wrap:anywhere}

/* ---------- chat result: prove-it toggle, matching carousel, ask again ---------- */
.answer-head{gap:10px;flex-wrap:wrap}
.prove-btn{border:1px solid var(--accent);background:var(--soft);color:var(--primary);border-radius:999px;padding:6px 12px;font-size:11.5px;font-weight:800;margin-left:auto}
.prove-btn:hover{background:var(--bg);border-color:var(--primary)}
.prove-btn .icon{width:14px;height:14px}
.answer-view{animation:ppFade .22s ease}
@keyframes ppFade{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.sec-card{border:1px solid var(--line);background:var(--bg);border-radius:14px;padding:12px 14px;margin-top:12px}
.sec-title{font-size:11px;letter-spacing:1.1px;font-weight:800;color:var(--primary);text-transform:uppercase;display:flex;align-items:center;gap:6px;margin:0}
.sec-title .pill{text-transform:none;letter-spacing:0}
.sec-card .md{margin-top:6px}
.sec-card .md>:first-child{margin-top:0}
.match-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:16px 0 8px}.match-head .sec-title{flex-wrap:wrap}
.carousel-nav{display:flex;align-items:center;gap:6px}
.carousel-count{font-size:11px;font-weight:700;color:var(--muted);min-width:38px;text-align:center;white-space:nowrap}
.carousel-btn{width:32px;height:32px;padding:0;border-radius:50%;font-size:18px;line-height:1;color:var(--primary);background:var(--paper)}
.carousel-btn:disabled{opacity:.35;cursor:default}
.carousel{display:flex;gap:10px;overflow-x:auto;scroll-snap-type:x mandatory;scroll-behavior:smooth;padding:2px 2px 16px;scrollbar-width:thin;-webkit-overflow-scrolling:touch;max-width:100%}
.carousel:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:12px}
.slide-card{flex:0 0 232px;max-width:82%;scroll-snap-align:start;display:flex;flex-direction:column;align-items:flex-start;gap:6px;text-align:left;white-space:normal;padding:12px 13px;border:1px solid var(--line);border-radius:15px;background:var(--paper);box-shadow:0 2px 8px #4c27150a;transition:border-color .15s,transform .15s}
.slide-card:hover,.slide-card:focus-visible{border-color:var(--accent);transform:translateY(-1px)}
.slide-card.hotel{border-color:#b7894d88;background:linear-gradient(140deg,#b7894d14,var(--paper))}
.slide-top{display:flex;align-items:center;justify-content:flex-start;gap:8px;margin-bottom:-2px;text-align:left}
.slide-top .tile{width:36px;height:36px;border-radius:10px}
.slide-id{font-size:9.5px;font-weight:600;letter-spacing:.3px;color:var(--muted);opacity:.75}
.slide-card h3{text-align:left;font-size:13.5px;font-weight:800;line-height:1.3;margin:0;overflow-wrap:anywhere}
.slide-card .sub{font-size:11px;color:var(--muted);display:flex;gap:4px;align-items:flex-start;line-height:1.4}
.slide-card .sub .icon{width:13px;height:13px;margin-top:1px;flex-shrink:0}
.slide-card .badges{margin-top:0}
.slide-meta{font-size:11px;color:var(--muted);display:flex;gap:5px;align-items:center}
.slide-meta .icon{width:13px;height:13px;flex-shrink:0}
.slide-cta{margin-top:auto;padding-top:6px;border-top:1px dashed var(--line);font-size:11.5px;font-weight:800;color:var(--primary);display:flex;align-items:center;justify-content:flex-start;gap:6px;text-align:left}
.carousel-dots{display:flex;justify-content:center;gap:6px;margin-top:14px;flex-wrap:wrap}
.carousel-dots button{width:7px;height:7px;padding:0;border-radius:999px;border:0;background:var(--line);transition:width .2s,background .2s}
.carousel-dots button[aria-current="true"]{width:20px;background:var(--primary)}
.ground-note{display:flex;gap:8px;align-items:flex-start;border:1px solid var(--line);background:var(--soft);border-radius:12px;padding:9px 12px;margin-top:12px;font-size:11.5px;color:var(--muted);line-height:1.5}
.ground-note>.icon{width:14px;height:14px;margin-top:2px;flex-shrink:0;color:var(--primary)}
.ground-note b{color:var(--primary);font-size:10.5px;letter-spacing:.8px;text-transform:uppercase;display:block;margin-bottom:2px}
.ground-note .md{font-size:11.5px;margin-top:0}
.ground-note .md>:first-child{margin-top:0}
.proof-view .receipt{margin-top:12px}
.proof-files{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}
.proof-files code{font-size:11px;background:var(--soft);border:1px solid var(--line);border-radius:8px;padding:3px 8px;color:var(--primary);font-weight:700}
.result-actions{display:flex;gap:10px;justify-content:center;flex-wrap:wrap}
.result-actions button{border-radius:14px;padding:13px 22px;font-size:14.5px;font-weight:800}
.result-actions .ask-again{background:var(--paper);color:var(--primary);border:1px solid var(--accent)}
.result-actions .ask-again:hover{background:var(--soft)}
@media(max-width:700px){.slide-card{flex-basis:78%;max-width:78%}.answer-head .eyebrow{font-size:9.5px}.prove-btn{padding:5px 10px;font-size:11px}.result-actions button{flex:1 1 150px;padding:12px 14px;font-size:14px}}
/* ---------- map sidebar: clean cards, lazy list, sneaky radius ---------- */
.map-card{padding:12px 14px}
.map-card .sub{margin-top:3px}
.lazy-sentinel{padding:10px 0 2px;text-align:center;font-size:11px;color:var(--muted);font-weight:700}
.lazy-sentinel .spinner{margin-right:6px}
.sneaky-empty{border:1px dashed var(--accent);border-radius:12px;padding:10px 12px;margin-top:10px;font-size:12px;color:var(--primary);background:var(--soft)}
.head-row.compact-head{margin-top:14px}
/* keep answer content and footers inside narrow screens */
html,body{overflow-x:clip}
#chatView,.thread,.msg,.answer-card,.panel,details.receipt{min-width:0;max-width:100%}
.chat-shell{min-width:0;max-width:min(720px,100%)}
.answer-card{overflow-wrap:anywhere}
.receipt-scroll{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
.saved{overflow-wrap:anywhere;word-break:break-word}
.saved code{overflow-wrap:anywhere;word-break:break-all}
@media(max-width:700px){.receipt-table{width:max-content;min-width:100%}.receipt-table th,.receipt-table td{white-space:nowrap}}
.back-chat{font-weight:800}
.seg{display:flex;gap:6px;flex-wrap:wrap}
.origin-dot{width:14px;height:14px;border-radius:50%;background:#3985e5;border:2px solid #fff;box-shadow:0 0 0 6px #3985e52b}
.pp-popup{font-family:var(--font-ui);font-size:12px;line-height:1.5;color:#351b10;min-width:210px}
.pp-popup .icon{width:13px;height:13px}
.pp-popup .chip{margin-top:6px;font-size:11px;padding:5px 9px}
.mapboxgl-popup-content{border-radius:12px!important;padding:12px 14px!important}
.mapboxgl-ctrl-bottom-right .mapboxgl-ctrl{margin-bottom:36px}
.leaflet-marker-icon.pp-pin{background:transparent;border:0}
#mapView{display:block}
@media(min-width:701px){#mapView:not(.hidden){display:flex;flex-direction:column;height:100dvh;overflow:hidden}#mapView .layout{flex:1 1 auto;height:auto;min-height:0}}
@media(max-width:700px){.hero h1{font-size:28px}.hero-logo{width:160px}.grounded{order:7}.answer-card{padding:14px}.header-actions{gap:6px}.lang-select{padding:0 28px 0 10px;font-size:11px;background-position:right 9px center}.mode{height:38px}#chatHeader.top{flex-wrap:nowrap}.chat-foot{font-size:10.5px}}
</style></head>
<body>
<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden" aria-hidden="true"><defs>
<symbol id="i-toilet" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="10" rx="1"/><path d="M4 13h17c0 4-3 6-7 6l1 3H8l1-4c-3-1-5-3-5-5zm6-2h10M6 6h1"/></symbol><symbol id="i-bell" viewBox="0 0 24 24"><path d="M3 17h18M4 15a8 8 0 0 1 16 0M2 19h20M12 5V3m-2 0h4"/></symbol><symbol id="i-search" viewBox="0 0 24 24"><circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/></symbol><symbol id="i-pin" viewBox="0 0 24 24"><path d="M20 9c0 5-8 12-8 12S4 14 4 9a8 8 0 1 1 16 0z"/><circle cx="12" cy="9" r="2.5"/></symbol><symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/></symbol><symbol id="i-coin" viewBox="0 0 24 24"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v5c0 4 16 4 16 0V6M4 11v5c0 4 16 4 16 0v-5"/></symbol><symbol id="i-access" viewBox="0 0 24 24"><circle cx="11" cy="4" r="2"/><path d="m10 8 1 7h6l3 5M11 11h6M8 11a6 6 0 1 0 8 8"/></symbol><symbol id="i-baby" viewBox="0 0 24 24"><circle cx="12" cy="9" r="5"/><path d="M8 14l-2 4 6 3 6-3-2-4M12 4c3-2 4 2 1 3M10 10h.1m3.9 0h.1m-4 2q2 2 4 0"/></symbol><symbol id="i-mask" viewBox="0 0 24 24"><path d="M2 8q5-3 10 0 5-3 10 0l-2 7q-4 3-8-2-4 5-8 2z"/><path d="M5 10q3-1 4 1m6 0q1-2 4-1"/></symbol><symbol id="i-spark" viewBox="0 0 24 24"><path d="m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5zM20 2v4m-2-2h4"/></symbol><symbol id="i-roll" viewBox="0 0 24 24"><ellipse cx="8" cy="7" rx="5" ry="4"/><ellipse cx="8" cy="7" rx="1.5" ry="1.5"/><path d="M3 7v10c0 5 10 5 10 0V7m0 5h7v8h-7"/></symbol><symbol id="i-users" viewBox="0 0 24 24"><circle cx="9" cy="7" r="3"/><path d="M3 20v-3a6 6 0 0 1 12 0v3M16 4a3 3 0 0 1 0 6m2 3a5 5 0 0 1 3 5v2"/></symbol><symbol id="i-star" viewBox="0 0 24 24"><path d="m12 2 3 6.5 7 .9-5 5 1.2 7-6.2-3.4-6.2 3.4L7 14.4l-5-5 7-.9z"/></symbol><symbol id="i-x" viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></symbol><symbol id="i-locate" viewBox="0 0 24 24"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 1v4m0 14v4M1 12h4m14 0h4"/></symbol><symbol id="i-receipt" viewBox="0 0 24 24"><path d="M5 3l2 2 2-2 3 2 3-2 2 2 2-2v18l-2-2-2 2-3-2-3 2-2-2-2 2zM9 9h6m-6 4h6m-6 4h4"/></symbol><symbol id="i-info" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10h.01"/></symbol><symbol id="i-camera" viewBox="0 0 24 24"><path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/></symbol><symbol id="i-lock" viewBox="0 0 24 24"><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 5v2"/></symbol><symbol id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/></symbol><symbol id="i-smell" viewBox="0 0 24 24"><path d="M5 21c-6-5 6-7 0-13-2-2-2-4 0-6m7 19c-6-5 6-7 0-13-2-2-2-4 0-6m7 19c-6-5 6-7 0-13-2-2-2-4 0-6"/></symbol><symbol id="i-soap" viewBox="0 0 24 24"><rect x="6" y="10" width="12" height="12" rx="2"/><path d="M9 10V6h6v4M12 6V3h6m-7 13h2"/></symbol><symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol><symbol id="i-minus" viewBox="0 0 24 24"><path d="M5 12h14"/></symbol><symbol id="i-arrow" viewBox="0 0 24 24"><path d="m3 11 18-8-8 18-2-8z"/></symbol><symbol id="i-tree" viewBox="0 0 24 24"><path d="m12 2 6 8h-3l6 7H3l6-7H6zm0 15v5"/></symbol><symbol id="i-building" viewBox="0 0 24 24"><path d="M3 21h18M5 21V7l7-4 7 4v14M9 10h1m4 0h1m-6 4h1m4 0h1m-4 7v-4h2v4"/></symbol><symbol id="i-crown" viewBox="0 0 24 24"><path d="m3 6 5 5 4-8 4 8 5-5-2 14H5zM5 16h14"/></symbol><symbol id="i-city-berlin" viewBox="0 0 24 24"><path d="M4 20h16M6 20V10m4 10V10m4 10V10m4 10V10M3 10h18V7H3zm5-3V4h8v3M2 20h20"/></symbol><symbol id="i-city-hamburg" viewBox="0 0 24 24"><path d="M3 20h18V8h-3v4h-3V5h-3v7H9V8H6v4H3zm7 0v-5h4v5M1 22q3-2 6 0 3-2 6 0 3-2 6 0"/></symbol><symbol id="i-city-munich" viewBox="0 0 24 24"><path d="M4 22V10h6v12m4 0V10h6v12M4 10a3 3 0 0 1 6 0m4 0a3 3 0 0 1 6 0M7 3v4m10-4v4M10 22V14h4v8"/></symbol><symbol id="i-city-cologne" viewBox="0 0 24 24"><path d="M3 22V11l4-9 4 9v11m2 0V11l4-9 4 9v11M3 22h18M7 14v4m10-4v4m-6-2h2"/></symbol><symbol id="i-city-frankfurt" viewBox="0 0 24 24"><path d="M2 22h20M4 22V10h4v12m2 0V3h5v19m2 0V7h4v15M12 7h1m-1 4h1m-1 4h1"/></symbol>
</defs></svg>
<!-- ===== View 1: ChatGPT-style Poopal landing ===== -->
<div id="chatView">
  <header class="top" id="chatHeader">
    <div class="brand" data-home role="button" tabindex="0" title="Back to Poopal chat" aria-label="Back to Poopal chat"><img data-logo src="/assets/logo.png" alt="Poopal" onerror="this.onerror=null;this.src='/assets/poopal-logo.png'"></div>
    <div class="header-actions">
      <select class="lang-select" data-lang-select aria-label="Language"><option value="en">English</option><option value="de">Deutsch</option></select>
      <button data-mode class="mode" role="switch" aria-checked="false"><svg class="icon" aria-hidden="true"><use href="#i-mask"/></svg><span>Sneaky Mode</span><span class="switch"></span></button>
    </div>
  </header>
  <main class="chat-shell" style="margin-top:22px">
    <section class="hero" id="chatHero">
      <h1 id="heroTitle">Gotta go? We got you.</h1>
      <p id="heroSub"></p>
    </section>
    <section class="thread" id="chatThread" aria-live="polite"></section>
    <form class="composer" id="searchForm">
      <svg class="icon" aria-hidden="true" style="color:var(--muted)"><use href="#i-search"/></svg>
      <input id="question" aria-label="Ask Poopal" autocomplete="off" maxlength="500">
      <button type="submit" class="primary"><svg class="icon" aria-hidden="true"><use href="#i-spark"/></svg> <span id="sendLabel">Ask</span></button>
    </form>
    <div class="chat-tools">
      <div class="examples" id="examples"></div>
    </div>
    <div class="result-actions hidden" id="resultActions"></div>
    <p class="chat-foot" data-i18n data-en="Poopal answers only from official city open data and shows the exact source rows (“The Receipts”) behind every answer." data-de="Poopal antwortet nur aus offiziellen städtischen Open Data und zeigt die genauen Quellzeilen („Die Belege“) hinter jeder Antwort."></p>
    <p class="credit-foot">Brought to you by the <span class="trio" tabindex="0" role="button" aria-label="Three Musketeers: Armand de Beer · Benjamin Müller · Hà S. Phương" data-tip="Armand de Beer · Benjamin Müller · Hà S. Phương">Three Musketeers</span>, powered by the Ironhack ChatGPT API.</p>
  </main>
  <a class="wp-pill" href="/whitepaper" target="_blank" rel="noopener" title="How Poopal is built: the code, explained" aria-label="White Paper: how Poopal is built (opens in a new tab)"><svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/></svg><span data-i18n data-en="White Paper" data-de="Whitepaper">White Paper</span></a>
</div>

<!-- ===== View 2: Poop Finder interactive map ===== -->
<div id="mapView" class="hidden">
  <header class="top" id="header">
    <div class="brand" data-home role="button" tabindex="0" title="Back to Poopal chat" aria-label="Back to Poopal chat"><img data-logo src="/assets/logo.png" alt="Poopal" onerror="this.onerror=null;this.src='/assets/poopal-logo.png'"></div>
    <div class="city-wrap"><span data-city-icon role="img" aria-label="City emblem"></span><select data-city-select aria-label="City"></select></div>
    <div class="header-actions">
      <select class="lang-select" data-lang-select aria-label="Language"><option value="en">English</option><option value="de">Deutsch</option></select>
      <button data-mode class="mode" role="switch" aria-checked="false"><svg class="icon" aria-hidden="true"><use href="#i-mask"/></svg><span>Sneaky Mode</span><span class="switch"></span></button>
    </div>
  </header>
  <main class="layout" id="layout">
    <div class="map" id="map"><div id="fallback"></div><div id="realMap"></div><div class="map-note" id="mapNote"></div>
      <div class="map-controls"><button id="gps" aria-label="Use my location"></button><button id="pick" aria-label="Select a point on map" aria-pressed="false"></button><button id="plus" aria-label="Zoom in"></button><button id="minus" aria-label="Zoom out"></button></div>
    </div>
    <div class="map-credit" id="fallbackCredit">Illustrative map · not for navigation</div>
    <aside class="panel" id="panel" aria-label="Search results"></aside>
    <div class="map-stats" id="mapStats"></div>
    <span id="mapEngine" hidden></span>
  </main>
</div>
<div class="toast" id="toast" role="status"></div>
<script>
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const icon = (n, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${n}"/></svg>`;

// Cities that have toilet data (Ha's Branding/ v3 list, trimmed to loaded cities). lat/lon = city centre, used only to centre the map.
// Cities without data (Bonn, Münster, Bremen, ...) are intentionally NOT listed; Ahrensburg and Großhansdorf are added from /api/info.
const CITIES = [
  ["Berlin","Berlin",52.5200,13.4050,"Alexanderplatz"],["Hamburg","Hamburg",53.5507,9.9920,"Jungfernstieg"],
  ["Munich","München",48.1374,11.5755,"Marienplatz"],["Cologne","Köln",50.9413,6.9583,"Dom"],
  ["Frankfurt","Frankfurt",50.1109,8.6821,"Römer"],["Stuttgart","Stuttgart",48.7785,9.1800,"Schlossplatz"],
  ["Düsseldorf","Düsseldorf",51.2254,6.7763,"Altstadt"],["Leipzig","Leipzig",51.3397,12.3731,"Markt"],
  ["Dortmund","Dortmund",51.5136,7.4653,""],["Essen","Essen",51.4556,7.0116,""],
];

const state = {
  view: "chat", lang: "en", sneaky: false, city: "Berlin", filters: new Set(),
  question: "", loading: false, error: "", result: null, request: 0,
  info: {toilet_count: 537, hotel_count: 0, mapbox_token: "", covered_cities: ["Berlin"], city_centers: {}, hotel_counts: {}, sneaky_cities: []},
  places: {}, placesSneaky: null, showAll: false, selected: null, sort: "source",
  picking: false, origin: null, zoom: 1, proof: false, carouselIndex: 0, listLimit: 10,
};

const t = (en, de) => (state.lang === "de" ? de : en);
const cityRow = () => CITIES.find((c) => c[0] === state.city) || CITIES[0];
const cityLabel = () => (state.lang === "de" ? cityRow()[1] : cityRow()[0]);
const cityCovered = () => (state.info.covered_cities || ["Berlin"]).includes(state.city);
const slug = (name) => name.toLowerCase().replace(/ü/g, "ue").replace(/ö/g, "oe").replace(/ä/g, "ae");

const FILTERS = [
  ["free", "coin", "Free", "Kostenlos"],
  ["open", "clock", "Open now", "Jetzt offen"],
  ["access", "access", "Wheelchair", "Barrierefrei"],
  ["baby", "baby", "Baby changing", "Wickeltisch"],
  ["allDay", "sun", "24h", "24h"],
];
const FILTER_WORDS = {free: "free", access: "wheelchair accessible", baby: "baby changing table", allDay: "24h"};

const EXAMPLES = [
  ["Free wheelchair-accessible toilet in Kreuzberg open 24h", "Kostenloses, barrierefreies WC in Kreuzberg, 24h geöffnet", false],
  ["Toilet with a baby changing table in Mitte", "WC mit Wickeltisch in Mitte", false],
  ["Toilet near Alexanderplatz", "WC nahe Alexanderplatz", false],
  ["Hotel lobby near Potsdamer Platz", "Hotellobby nahe Potsdamer Platz", true],
];

/* ---------- record helpers (values come straight from the CSV rows) ---------- */
const isHotel = (r) => !!r.is_hotel;
function feeText(r) {
  const f = String(r.nutzungsentgelt ?? "").trim().toLowerCase();
  if (isHotel(r) || !f || f === "unknown") return t("Unknown", "Unbekannt");
  if (f === "0" || f === "0.0" || f === "0,0") return t("Free", "Kostenlos");
  const n = Number(f.replace(",", "."));
  return Number.isFinite(n) ? "€" + n.toFixed(2) : f;
}
function isFree(r) { return ["0", "0.0", "0,0"].includes(String(r.nutzungsentgelt ?? "").trim()); }
function yn(v) {
  const s = String(v ?? "").trim().toLowerCase();
  if (s === "ja" || s === "yes") return t("Yes", "Ja");
  if (s === "nein" || s === "no") return t("No", "Nein");
  return t("Unknown", "Unbekannt");
}
const isYes = (v) => ["ja", "yes"].includes(String(v ?? "").trim().toLowerCase());
const hoursText = (r) => (r.oeffnungszeiten && String(r.oeffnungszeiten).trim()) || t("Not listed", "Nicht angegeben");
const recName = (r) => (isHotel(r) ? r.name : r.standort) || t("Unknown location", "Unbekannter Ort");
const hasCoords = (r) => Number.isFinite(r.lat_num) && Number.isFinite(r.lon_num);

function haversine(a, b) {
  const R = 6371000, rad = (x) => (x * Math.PI) / 180;
  const dLat = rad(b[0] - a[0]), dLon = rad(b[1] - a[1]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}
function distanceText(r) {
  if (!hasCoords(r)) return t("No coordinates", "Keine Koordinaten");
  const from = state.origin || [cityRow()[2], cityRow()[3]];
  const m = haversine(from, [r.lat_num, r.lon_num]);
  const label = state.origin ? t("straight line from chosen point", "Luftlinie vom gewählten Punkt") : t("straight line from city centre", "Luftlinie vom Stadtzentrum");
  return (m < 1000 ? Math.round(m) + " m" : (m / 1000).toFixed(1) + " km") + " · " + label;
}

/* ---------- markdown (escaped) ---------- */
function inline(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
}
function renderMarkdown(md) {
  const lines = String(md || "").split(/\r?\n/);
  let html = "", list = null;
  const close = () => { if (list) { html += "</" + list + ">"; list = null; } };
  for (const raw of lines) {
    const line = raw.trimEnd();
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { close(); html += "<h3>" + inline(m[2]) + "</h3>"; }
    else if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += "<li>" + inline(m[1]) + "</li>"; }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += "<li>" + inline(m[1]) + "</li>"; }
    else if (!line.trim()) close();
    else { close(); html += "<p>" + inline(line) + "</p>"; }
  }
  close();
  return html;
}

/* ---------- data ---------- */
async function getJSON(url, options) {
  const res = await fetch(url, options);
  let data;
  try { data = await res.json(); } catch (e) { throw new Error("Server returned a non-JSON response (HTTP " + res.status + ")."); }
  if (!res.ok || data.ok === false) throw new Error(data.error || "Request failed (HTTP " + res.status + ").");
  return data;
}

// Cities found in the data but missing from Ha's CITIES list get a computed map centre.
function addDataCities() {
  const centers = state.info.city_centers || {};
  (state.info.covered_cities || []).forEach((name) => {
    if (CITIES.some((c) => c[0] === name)) return;
    const c = centers[name];
    if (c) CITIES.push([name, name, c[0], c[1], ""]);
  });
}

async function loadInfo() {
  try {
    const d = await getJSON("/api/info");
    state.info = Object.assign(state.info, d);
    addDataCities();
  } catch (e) { /* keep defaults */ }
}

async function loadPlaces(sneaky) {
  const key = sneaky ? "sneaky" : "normal";
  if (state.places[key]) return state.places[key];
  const d = await getJSON("/api/places?sneaky_mode=" + (sneaky ? "true" : "false") + "&city=" + encodeURIComponent(state.city));
  state.places[key] = d.records || [];
  return state.places[key];
}

function buildQuestion() {
  const extra = [...state.filters].map((f) => FILTER_WORDS[f]).filter(Boolean);
  return [state.question, ...extra].filter(Boolean).join(" ").trim();
}

async function ask(question) {
  state.question = (question ?? state.question).trim();
  $("question").value = state.question;
  const q = buildQuestion();
  if (!q) { toast(t("Please enter a question or pick a filter.", "Bitte eine Frage eingeben oder einen Filter wählen.")); return; }
  const n = ++state.request;
  state.loading = true; state.error = ""; state.selected = null;
  state.proof = false; state.carouselIndex = 0;
  renderChat();
  // Step 1 (AI search) is never locked to the city picked on the map: send no city and let the
  // backend detect it from the question (city name, landmark, street, district or postal code).
  try {
    const d = await getJSON("/api/ask", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question: q, sneaky_mode: state.sneaky, city: "", language: state.lang, last_banter: state.lastBanter ?? null}),
    });
    if (n !== state.request) return;
    state.result = d;
    if (d.no_match && Number.isInteger(d.banter_index)) state.lastBanter = d.banter_index;
    if (d.city && d.city !== state.city && CITIES.some((c) => c[0] === d.city)) {
      state.city = d.city; state.origin = null; state.places = {};
      document.querySelectorAll("[data-city-select]").forEach(renderCityOptions);
    }
    if (d.sneaky_note) toast(d.sneaky_note);
  } catch (e) {
    if (n !== state.request) return;
    state.result = null;
    state.error = e.message || String(e);
  } finally {
    if (n === state.request) { state.loading = false; renderChat(); }
  }
}

/* ---------- header ---------- */
function renderCityOptions(selectEl) {
  // Only cities that actually have data are offered: no "no data yet" rows.
  const covered = state.info.covered_cities || ["Berlin"];
  selectEl.innerHTML = CITIES.filter((c) => covered.includes(c[0])).map((c) => {
    const label = state.lang === "de" ? c[1] : c[0];
    return `<option value="${esc(c[0])}" ${c[0] === state.city ? "selected" : ""}>${esc(label)}</option>`;
  }).join("");
}

const emblemCache = {};
function renderEmblem(slot) {
  if (!slot) return;
  const key = state.city;
  slot.setAttribute("aria-label", key + ": " + t("City coat of arms", "Stadtwappen"));
  slot.title = key + " — " + t("City coat of arms (geographic identification only)", "Stadtwappen (nur zur geografischen Kennzeichnung)");
  if (slot.dataset.city === key) return;
  slot.dataset.city = key;
  slot.dataset.status = "fallback";
  slot.innerHTML = icon("building");
  const img = new Image();
  img.alt = ""; img.hidden = true;
  img.onload = () => { if (slot.dataset.city !== key) return; img.hidden = false; slot.dataset.status = "loaded"; };
  img.onerror = () => { img.remove(); };
  img.src = "/assets/emblems/" + slug(key) + ".svg";
  slot.appendChild(img);
}

function renderHeader() {
  document.documentElement.lang = state.lang;
  document.body.classList.toggle("sneaky", state.sneaky);
  document.querySelectorAll("[data-city-select]").forEach(renderCityOptions);
  document.querySelectorAll("[data-city-icon]").forEach(renderEmblem);
  document.querySelectorAll("[data-mode]").forEach((b) => b.setAttribute("aria-checked", state.sneaky));
  document.querySelectorAll("[data-lang-select]").forEach((sel) => { sel.value = state.lang; });
  const logoSrc = state.sneaky ? "/assets/logo-gold.png" : "/assets/logo.png";
  document.querySelectorAll("img[data-logo]").forEach((img) => { if (!img.getAttribute("src").endsWith(logoSrc)) img.setAttribute("src", logoSrc); });
  $("question").placeholder = state.sneaky
    ? t("Find a discreet hotel lobby…", "Diskrete Hotellobby finden…")
    : t(`Free loo near ${cityRow()[4] || cityLabel()}…`, `Kostenloses WC nahe ${cityRow()[4] || cityLabel()}…`);
  $("sendLabel").textContent = t("Ask", "Fragen");
  $("examples").innerHTML = EXAMPLES.map(([en, de, sn], i) =>
    `<button class="chip" data-example="${i}">${sn ? icon("mask") : icon("search")}${esc(t(en, de))}</button>`).join("");
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.en, el.dataset.de); });
}

/* ---------- view 1: chat ---------- */
function recordBadges(r) {
  const out = [];
  if (isHotel(r)) {
    out.push(`<span class="badge warn">${icon("bell")} ${t("Sneaky Mode — Hotel Lobby", "Sneaky-Modus — Hotellobby")}</span>`);
    out.push(`<span class="badge">${icon("lock")} ${t("Access unconfirmed · ask staff", "Zugang unbestätigt · Personal fragen")}</span>`);
  } else {
    out.push(isFree(r) ? `<span class="badge free">${icon("coin")} ${feeText(r)}</span>` : `<span class="badge">${icon("coin")} ${feeText(r)}</span>`);
    if (isYes(r.barrierefrei)) out.push(`<span class="badge">${icon("access")} ${t("Wheelchair", "Barrierefrei")}</span>`);
    if (isYes(r.wickeltisch)) out.push(`<span class="badge">${icon("baby")} ${t("Changing table", "Wickeltisch")}</span>`);
    if (/24h/i.test(r.oeffnungszeiten || "")) out.push(`<span class="badge">${icon("sun")} 24h</span>`);
  }
  return out.join("");
}

function chatCard(r, i) {
  const hotel = isHotel(r);
  return `<button class="card ${i === 0 ? "featured" : ""} ${hotel ? "hotel" : ""}" data-open-map="${esc(r.id)}">
    <div class="row"><div class="tile">${icon(hotel ? "bell" : "toilet", "big")}</div>
    <div style="flex:1;min-width:0"><h3>${esc(recName(r))}</h3>
      <div class="sub">${icon("pin")}<span>${hotel ? esc(r.standort) + " · " : ""}${esc(r.bezirk || "")}${r.bezirk ? ", " : ""}${esc(r.city || "Berlin")}</span></div>
      <div class="badges">${recordBadges(r)}</div></div>
    <div class="tiny" style="text-align:right">[ID ${esc(r.id || "?")}]${i === 0 ? `<div>${icon("crown")}</div>` : ""}</div></div>
    <div class="stats">
      <div class="stat">${icon("clock")}<div><small>${t("Hours", "Zeiten")}</small><b>${esc(hoursText(r))}</b></div></div>
      <div class="stat">${icon("access")}<div><small>${t("Wheelchair", "Barrierefrei")}</small><b>${hotel ? t("Unknown", "Unbekannt") : yn(r.barrierefrei)}</b></div></div>
      <div class="stat">${icon("baby")}<div><small>${t("Changing table", "Wickeltisch")}</small><b>${hotel ? t("Unknown", "Unbekannt") : yn(r.wickeltisch)}</b></div></div>
    </div></button>`;
}

function receiptsBlock(records, contextText) {
  const rows = (records || []).map((r, i) => `<tr class="${isHotel(r) ? "hotel" : ""}">
      <td>${i + 1}</td><td>${esc(r.id || "?")}</td>
      <td>${isHotel(r) ? "<b>" + esc(r.name) + "</b><br>" + esc(r.standort) : esc(r.standort)}</td>
      <td>${esc(r.bezirk || "")}</td><td>${esc(feeText(r))}</td><td>${esc(hoursText(r))}</td>
      <td>${esc(isHotel(r) ? t("Unknown", "Unbekannt") : yn(r.barrierefrei))}</td>
      <td>${esc(isHotel(r) ? t("Unknown", "Unbekannt") : yn(r.wickeltisch))}</td>
      <td>${esc(isHotel(r) ? t("Hotel lobby", "Hotellobby") : (r.quelle || t("City of Berlin", "Stadt Berlin")))}</td></tr>`).join("");
  return `<details class="receipt" id="receipts"><summary>${icon("receipt")} ${state.sneaky ? t("Classified files · The Receipts", "Geheimakte · Die Belege") : t("The Receipts · Source evidence", "Die Belege · Quelldaten")} <span class="pill">${(records || []).length}</span></summary>
    <p class="tiny" style="margin-top:8px">${t("Exact source rows sent to the AI model as context. Nothing else was used.", "Genau diese Quellzeilen wurden dem KI-Modell als Kontext gegeben. Sonst wurde nichts verwendet.")}</p>
    <div class="receipt-scroll"><table class="receipt-table"><thead><tr><th>#</th><th>ID</th><th>${t("Location", "Ort")}</th><th>${t("District", "Bezirk")}</th><th>${t("Fee", "Gebühr")}</th><th>${t("Hours", "Zeiten")}</th><th>${t("Wheelchair", "Barrierefrei")}</th><th>${t("Changing", "Wickeltisch")}</th><th>${t("Source", "Quelle")}</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="9">${t("No matching records in the source dataset.", "Keine passenden Einträge im Quelldatensatz.")}</td></tr>`}</tbody></table></div>
    <details style="margin-top:8px"><summary class="tiny">${t("Show exact evidence text", "Exakten Belegtext anzeigen")}</summary><pre>${esc(contextText || "")}</pre></details></details>`;
}

function receiptsTable(records, contextText) {
  const rows = (records || []).map((r, i) => `<tr class="${isHotel(r) ? "hotel" : ""}">
      <td>${i + 1}</td><td>${esc(r.id || "?")}</td>
      <td>${isHotel(r) ? "<b>" + esc(r.name) + "</b><br>" + esc(r.standort) : esc(r.standort)}</td>
      <td>${esc(r.bezirk || "")}</td><td>${esc(feeText(r))}</td><td>${esc(hoursText(r))}</td>
      <td>${esc(isHotel(r) ? t("Unknown", "Unbekannt") : yn(r.barrierefrei))}</td>
      <td>${esc(isHotel(r) ? t("Unknown", "Unbekannt") : yn(r.wickeltisch))}</td>
      <td>${esc(isHotel(r) ? t("Hotel lobby", "Hotellobby") : (r.quelle || t("City of Berlin", "Stadt Berlin")))}</td></tr>`).join("");
  return `<div class="receipt" id="receipts">
    <p class="tiny" style="margin:0">${t("Exact source rows sent to the AI model as context. Nothing else was used.", "Genau diese Quellzeilen wurden dem KI-Modell als Kontext gegeben. Sonst wurde nichts verwendet.")}</p>
    <div class="receipt-scroll"><table class="receipt-table"><thead><tr><th>#</th><th>ID</th><th>${t("Location", "Ort")}</th><th>${t("District", "Bezirk")}</th><th>${t("Fee", "Gebühr")}</th><th>${t("Hours", "Zeiten")}</th><th>${t("Wheelchair", "Barrierefrei")}</th><th>${t("Changing", "Wickeltisch")}</th><th>${t("Source", "Quelle")}</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="9">${t("No matching records in the source dataset.", "Keine passenden Einträge im Quelldatensatz.")}</td></tr>`}</tbody></table></div>
    <details style="margin-top:8px"><summary class="tiny">${t("Show exact evidence text", "Exakten Belegtext anzeigen")}</summary><pre>${esc(contextText || "")}</pre></details></div>`;
}

// Split the model's Markdown into its three required sections (frontend only; backend output untouched).
function splitSections(md) {
  const out = {recommendation: "", matching: "", note: "", ok: false};
  const lines = String(md || "").split(/\r?\n/);
  let current = null;
  const buckets = {recommendation: [], matching: [], note: []};
  for (const line of lines) {
    const m = line.match(/^\s*#{1,4}\s*\**\s*(Recommendation|Matching Toilets|Source Grounding Note)\s*\**\s*:?\s*$/i);
    if (m) {
      const k = m[1].toLowerCase();
      current = k === "recommendation" ? "recommendation" : k === "matching toilets" ? "matching" : "note";
      out.ok = true;
      continue;
    }
    if (current) buckets[current].push(line);
    else buckets.recommendation.push(line);
  }
  out.recommendation = buckets.recommendation.join("\n").trim();
  out.matching = buckets.matching.join("\n").trim();
  out.note = buckets.note.join("\n").trim();
  return out;
}

function slideCard(r, i) {
  const hotel = isHotel(r);
  return `<button class="slide-card ${hotel ? "hotel" : ""}" data-open-map="${esc(r.id)}" data-slide="${i}" aria-label="${esc(recName(r))} — ${t("open on map", "auf der Karte öffnen")}">
    <div class="slide-top"><span class="slide-id">ID ${esc(r.id || "?")}</span></div>
    <h3>${esc(recName(r))}</h3>
    <div class="sub"><span>${hotel && r.standort ? esc(r.standort) + " · " : ""}${esc(r.bezirk || "")}${r.bezirk ? ", " : ""}${esc(r.city || "Berlin")}</span></div>
    <div class="badges">${recordBadges(r)}</div>
    ${hotel ? "" : `<div class="slide-meta">${icon("clock")}<span>${esc(hoursText(r))}</span></div>`}
    <div class="slide-cta"><span>${t("Open on map", "Auf der Karte öffnen")}</span><span aria-hidden="true">→</span></div>
  </button>`;
}

function carouselBlock(recs) {
  const n = recs.length;
  const title = state.sneaky ? t("Matching toilets & hotel lobbies", "Passende WCs & Hotellobbys") : t("Matching toilets", "Passende WCs");
  if (!n) return `<div class="match-head"><h3 class="sec-title">${icon("toilet")} ${title}</h3></div>
    <p class="muted" style="padding:4px 0">${state.result && state.result.no_match
      ? t(`Covered cities: ${(state.info.covered_cities || []).join(", ")}.`, `Städte mit Daten: ${(state.info.covered_cities || []).join(", ")}.`)
      : t("Well, that’s awkward. No matches in the source data.", "Das ist unangenehm. Keine Treffer in den Quelldaten.")}</p>`;
  const idx = Math.min(state.carouselIndex || 0, n - 1);
  return `<div class="match-head">
      <h3 class="sec-title">${icon("toilet")} ${title} <span class="pill">${n}</span></h3>
      ${n > 1 ? `<div class="carousel-nav"><button class="carousel-btn" data-carousel="-1" aria-label="${t("Previous", "Zurück")}">‹</button><span class="carousel-count" id="carouselCount">${idx + 1} / ${n}</span><button class="carousel-btn" data-carousel="1" aria-label="${t("Next", "Weiter")}">›</button></div>` : ""}
    </div>
    <div class="carousel" id="matchCarousel" tabindex="0" aria-roledescription="carousel" aria-label="${title}">${recs.map(slideCard).join("")}</div>
    ${n > 1 ? `<div class="carousel-dots" id="carouselDots">${recs.map((_, i) => `<button data-dot="${i}" aria-label="${t("Result", "Treffer")} ${i + 1}" aria-current="${i === idx}"></button>`).join("")}</div>` : ""}`;
}

function answerView(d) {
  const recs = d.records || [];
  const sec = splitSections(d.answer_markdown);
  let html = `<div class="answer-view">`;
  if (!sec.ok) {
    html += `<div class="md">${renderMarkdown(d.answer_markdown)}</div>`;
  } else if (sec.recommendation) {
    html += `<div class="sec-card rec-card"><h3 class="sec-title">${icon("spark")} ${t("Recommendation", "Empfehlung")}</h3><div class="md">${renderMarkdown(sec.recommendation)}</div></div>`;
  }
  html += carouselBlock(recs);
  if (sec.note) html += `<div class="ground-note">${icon("info")}<div><b>${t("Source Grounding Note", "Hinweis zur Quellenbindung")}</b><div class="md">${renderMarkdown(sec.note)}</div></div></div>`;
  html += `</div>`;
  return html;
}

function proofView(d) {
  const recs = d.records || [];
  const files = String(d.source || "").replace(/\s*\(Sneaky Mode\)\s*$/, "").split(/\s*\+\s*/).filter(Boolean);
  return `<div class="answer-view proof-view">
    <div class="sec-card" style="margin-top:12px"><h3 class="sec-title">${icon("receipt")} ${state.sneaky ? t("Classified files · The proof", "Geheimakte · Der Beweis") : t("The proof · The Receipts", "Der Beweis · Die Belege")} <span class="pill">${recs.length} ${t("source rows", "Quellzeilen")}</span></h3>
      <div class="proof-files">${files.map((f) => `<code>${esc(f)}</code>`).join("")}${d.sneaky_mode ? `<span class="pill">${icon("mask")} Sneaky Mode</span>` : ""}</div>
      ${receiptsTable(recs, d.context_text)}
      <div class="saved tiny">${icon("receipt")} ${t("Saved guide + source evidence:", "Gespeicherter Guide + Quelldaten:")} <code>${esc(d.saved_path || "")}</code></div>
    </div></div>`;
}

function carouselGo(i) {
  const c = $("matchCarousel"); if (!c) return;
  const cards = [...c.querySelectorAll(".slide-card")];
  if (!cards.length) return;
  i = Math.max(0, Math.min(cards.length - 1, i));
  state.carouselIndex = i;
  c.scrollTo({left: cards[i].offsetLeft - cards[0].offsetLeft, behavior: "smooth"});
  syncCarousel();
}
function currentSlide() {
  const c = $("matchCarousel"); if (!c) return 0;
  const cards = [...c.querySelectorAll(".slide-card")];
  if (!cards.length) return 0;
  const base = cards[0].offsetLeft;
  let best = 0, dist = Infinity;
  cards.forEach((card, i) => { const dd = Math.abs(card.offsetLeft - base - c.scrollLeft); if (dd < dist) { dist = dd; best = i; } });
  return best;
}
function syncCarousel() {
  const c = $("matchCarousel"); if (!c) return;
  const n = c.querySelectorAll(".slide-card").length;
  const i = currentSlide();
  state.carouselIndex = i;
  const count = $("carouselCount"); if (count) count.textContent = `${i + 1} / ${n}`;
  document.querySelectorAll("#carouselDots [data-dot]").forEach((b) => b.setAttribute("aria-current", Number(b.dataset.dot) === i));
  const prev = document.querySelector('[data-carousel="-1"]'), next = document.querySelector('[data-carousel="1"]');
  if (prev) prev.disabled = i === 0 && c.scrollLeft < 2;
  if (next) next.disabled = c.scrollLeft + c.clientWidth >= c.scrollWidth - 2;
}
function wireCarousel() {
  const c = $("matchCarousel"); if (!c) return;
  let tick = false;
  c.addEventListener("scroll", () => { if (tick) return; tick = true; requestAnimationFrame(() => { tick = false; syncCarousel(); }); }, {passive: true});
  c.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight") { e.preventDefault(); carouselGo(currentSlide() + 1); }
    if (e.key === "ArrowLeft") { e.preventDefault(); carouselGo(currentSlide() - 1); }
  });
  const cards = [...c.querySelectorAll(".slide-card")];
  const i = Math.min(state.carouselIndex || 0, Math.max(0, cards.length - 1));
  if (i > 0 && cards[i]) c.scrollLeft = cards[i].offsetLeft - cards[0].offsetLeft;
  syncCarousel();
}

function askAgain() {
  state.request++;
  state.result = null; state.error = ""; state.loading = false; state.selected = null;
  state.question = ""; state.filters.clear(); state.proof = false; state.carouselIndex = 0;
  // Back on Step 1: drop the map's city so the next AI search starts Germany-wide.
  if (state.city !== "Berlin") { state.city = "Berlin"; state.origin = null; state.places = {}; }
  $("question").value = "";
  renderChat();
  window.scrollTo({top: 0, behavior: "smooth"});
  setTimeout(() => $("question").focus({preventScroll: true}), 50);
}

function renderResultActions(show) {
  const box = $("resultActions");
  $("searchForm").classList.toggle("hidden", show);
  document.querySelector(".chat-tools").classList.toggle("hidden", show);
  const showActions = show && !state.loading;
  box.classList.toggle("hidden", !showActions);
  if (!showActions) { box.innerHTML = ""; return; }
  box.innerHTML = `${state.result ? `<button class="primary" id="openFinderBottom">${icon("pin")} ${t("Open in Poop Finder →", "Im Poop Finder öffnen →")}</button>` : ""}
    <button class="ask-again" id="askAgain">${icon("spark")} ${t("Ask again", "Neu fragen")}</button>`;
}

function renderChat() {
  renderHeader();
  const hero = $("chatHero");
  const thread = $("chatThread");
  const hasAnswer = !!(state.result || state.error || state.loading);
  hero.classList.toggle("compact", hasAnswer);
  $("heroTitle").textContent = state.sneaky ? t("Discreet throne access", "Diskreter Thronzugang") : t("Gotta go? We got you.", "Du musst mal? Wir helfen dir.");
  $("heroSub").textContent = state.sneaky
    ? t("Hotel lobbies · Sit on a throne. Access is never guaranteed — be discreet and polite.", "Hotellobbys · Thron statt Stress. Zugang nie garantiert — diskret und höflich bleiben.")
    : t("Ask Poopal for a loo in a German city. Every answer shows its receipts.", "Frag Poopal nach einem WC in einer deutschen Stadt. Jede Antwort zeigt ihre Belege.");

  // Hide the search bar and suggestion chips while searching and on results; show them again on the landing page or after an error so the user can retry.
  renderResultActions(hasAnswer && !state.error);
  if (!hasAnswer) { thread.innerHTML = ""; thread.classList.add("hidden"); return; }
  thread.classList.remove("hidden");
  const asked = state.result ? state.result.question : buildQuestion();
  let html = `<div class="msg user"><div class="bubble">${esc(asked)}</div></div>`;
  html += `<div class="msg bot"><div class="avatar-bot" role="img" aria-label="Poopal"><span>💩</span></div><div class="answer-card">`;
  if (state.loading) {
    html += `<p class="muted"><span class="spinner"></span>${t("Checking the official source data and asking the model…", "Offizielle Quelldaten werden geprüft und das Modell gefragt…")}</p>`;
  } else if (state.error) {
    html += `<div class="error-box">${icon("info")} ${esc(state.error)}</div>`;
  } else {
    const d = state.result;
    const proof = !!state.proof;
    html += `<div class="row spread answer-head"><span class="eyebrow" style="margin:0">${icon(proof ? "receipt" : "spark")} ${proof ? (state.sneaky ? t("CLASSIFIED PROOF", "GEHEIMER BEWEIS") : t("PROOF · SOURCE RECEIPTS", "BEWEIS · QUELLBELEGE")) : (state.sneaky ? t("MISSION BRIEFING", "MISSIONSBERICHT") : t("AI RECOMMENDATION", "KI-EMPFEHLUNG"))} <span class="pill">${esc(d.model || "AI")}</span></span>
      <button class="prove-btn" id="proveToggle" aria-pressed="${proof}">${proof ? "← " + t("Back to Answer", "Zurück zur Antwort") : icon("receipt") + " " + t("Prove it · Source", "Beweis · Quelle")}</button></div>`;
    html += proof ? proofView(d) : answerView(d);
  }
  html += `</div></div>`;
  thread.innerHTML = html;
  if (!state.loading && !state.error && state.result && !state.proof) wireCarousel();
}

/* ---------- view 2: map ---------- */
function matchedRecords() { return (state.result && state.result.records) || []; }
function mapRecords() {
  let base;
  if (state.showAll || !state.result) base = state.places[state.sneaky ? "sneaky" : "normal"] || [];
  else base = matchedRecords();
  if (!state.sneaky) return base.filter((r) => !isHotel(r));
  // Sneaky Mode: add the hotel lobbies (visibleRecords keeps only those within the 2 km radius).
  const ids = new Set(base.map((r) => String(r.id)));
  const hotels = (state.places.sneaky || []).filter((r) => isHotel(r) && !ids.has(String(r.id)));
  return [...base, ...hotels];
}
const SNEAKY_RADIUS_M = 2000;

// Anchors for the Sneaky Mode radius: the selected location, otherwise every currently
// loaded/matched toilet with coordinates (a hotel counts when it is within 2 km of ANY of them).
function sneakyAnchors() {
  const pool = mapRecords();
  if (state.selected) {
    const sel = pool.find((x) => String(x.id) === String(state.selected))
      || [...matchedRecords(), ...(state.places.sneaky || [])].find((x) => String(x.id) === String(state.selected));
    if (sel && hasCoords(sel) && !isHotel(sel)) return [[sel.lat_num, sel.lon_num]];
  }
  let toilets = pool.filter((r) => !isHotel(r) && hasCoords(r));
  if (!toilets.length) toilets = matchedRecords().filter((r) => !isHotel(r) && hasCoords(r));
  return toilets.map((r) => [r.lat_num, r.lon_num]);
}
function anchorDistance(r, anchors) {
  if (!hasCoords(r)) return Infinity;
  const pts = anchors || sneakyAnchors();
  let best = Infinity;
  for (const a of pts) best = Math.min(best, haversine(a, [r.lat_num, r.lon_num]));
  return best;
}
function anchorDistanceText(r) {
  const m = anchorDistance(r);
  if (!Number.isFinite(m)) return t("Distance unknown", "Entfernung unbekannt");
  const d = m < 1000 ? Math.round(m) + " m" : (m / 1000).toFixed(1) + " km";
  return d + " · " + (state.selected ? t("from selected location", "vom gewählten Ort") : t("from nearest result", "vom nächsten Treffer"));
}

function visibleRecords() {
  // The free/wheelchair/baby/24h chips also narrow the map list client-side using only CSV values.
  const sneakyOn = state.sneaky;
  const anchors = sneakyOn ? sneakyAnchors() : [];
  return mapRecords().filter((r) => {
    if (sneakyOn && isHotel(r) && anchorDistance(r, anchors) > SNEAKY_RADIUS_M) return false;
    if (isHotel(r)) return true; // hotel details are unknown; never hide them with need-filters
    if (state.filters.has("free") && !isFree(r)) return false;
    if (state.filters.has("access") && !isYes(r.barrierefrei)) return false;
    if (state.filters.has("baby") && !isYes(r.wickeltisch)) return false;
    if (state.filters.has("allDay") && !/24h/i.test(r.oeffnungszeiten || "")) return false;
    return true;
  });
}
function sortedRecords() {
  const rs = [...visibleRecords()];
  if (state.sort === "price") rs.sort((a, b) => (Number(a.nutzungsentgelt) || (isFree(a) ? 0 : Infinity)) - (Number(b.nutzungsentgelt) || (isFree(b) ? 0 : Infinity)));
  else if (state.sort === "nearest") {
    const from = state.origin || [cityRow()[2], cityRow()[3]];
    rs.sort((a, b) => (hasCoords(a) ? haversine(from, [a.lat_num, a.lon_num]) : Infinity) - (hasCoords(b) ? haversine(from, [b.lat_num, b.lon_num]) : Infinity));
  }
  return rs;
}

function mapCard(r, i) {
  const hotel = isHotel(r);
  return `<button class="card map-card ${i === 0 ? "featured" : ""} ${hotel ? "hotel" : ""}" data-id="${esc(r.id)}">
    <div class="row">
    <div style="flex:1;min-width:0"><h3>${esc(recName(r))}</h3>
      <div class="sub"><span>${esc(hotel && state.sneaky ? anchorDistanceText(r) : distanceText(r))}</span></div>
      <div class="sub"><span>${hotel ? esc(r.standort) + " · " : ""}${esc(r.bezirk || "")}</span></div>
      <div class="badges">${recordBadges(r)}</div></div>
    <div class="tiny" style="text-align:right">[ID ${esc(r.id || "?")}]</div></div></button>`;
}

function fact(ic, label, value) { return `<div class="fact">${icon(ic)}<div><small>${label}</small><b>${esc(value)}</b></div></div>`; }

function detailPanel(r) {
  const hotel = isHotel(r);
  const dir = hasCoords(r) ? `<a class="dir" target="_blank" rel="noopener noreferrer" href="https://www.google.com/maps/dir/?api=1&destination=${r.lat_num}%2C${r.lon_num}">${icon("arrow")} ${t("Open directions", "Route öffnen")}</a>` : "";
  return `<div class="panel-inner mode-flash"><div class="eyebrow">${icon("pin")} ${t("LOCATION DETAILS", "ORTSDETAILS")}</div>
    <div class="head-row">
    <div class="head-text"><h1>${esc(recName(r))}</h1><p>[ID ${esc(r.id || "?")}] · ${hotel ? t("Sneaky Mode — Hotel Lobby", "Sneaky-Modus — Hotellobby") : esc(r.kategorie || t("Public toilet", "Öffentliches WC"))}</p></div>
    <button id="closeDetail" class="close" aria-label="${t("Close details", "Details schließen")}">${icon("x")}</button></div>
    <div class="row" style="margin-top:4px">${icon("pin")} <b style="font-size:12px">${esc(hotel ? r.standort : r.standort)}</b></div>${dir}
    <div class="fact-grid">
      ${fact("clock", t("Opening hours", "Öffnungszeiten"), hoursText(r))}
      ${fact("coin", t("Fee", "Gebühr"), feeText(r))}
      ${fact("access", t("Wheelchair access", "Barrierefrei"), hotel ? t("Unknown", "Unbekannt") : yn(r.barrierefrei))}
      ${fact("baby", t("Baby changing", "Wickeltisch"), hotel ? t("Unknown", "Unbekannt") : yn(r.wickeltisch))}
      ${fact("pin", t("Distance", "Entfernung"), distanceText(r))}
      ${fact("building", t("District", "Bezirk"), r.bezirk || t("Unknown", "Unbekannt"))}
      ${hotel ? fact("lock", t("Lobby access", "Lobby-Zugang"), t("Unconfirmed · ask staff", "Unbestätigt · Personal fragen")) : fact("users", t("Operator", "Betreiber"), r.betreiber || t("Unknown", "Unbekannt"))}
      ${hotel ? fact("spark", t("Lobby tip", "Lobby-Tipp"), r.lobby_tip || "—") : fact("lock", t("Cabins", "Kabinen"), r.kabinen || t("Unknown", "Unbekannt"))}
    </div>
    ${hotel && r.source ? `<p class="tiny">${t("Source", "Quelle")}: <a href="${esc(r.source)}" target="_blank" rel="noopener noreferrer" style="color:var(--primary)">${esc(r.source)}</a></p>` : ""}
    <button class="full" id="backList">${icon("arrow")} ${t("Back to results", "Zurück zur Übersicht")}</button>
    <div class="footer">${t("Unknown attributes are not inferred. Straight-line distance is not walking distance.", "Unbekannte Angaben werden nicht geschätzt. Luftlinie ist keine Gehdistanz.")}</div></div>`;
}

function overviewPanel() {
  const rs = sortedRecords();
  const matched = matchedRecords();
  const showingAll = state.showAll || !state.result;
  let html = `<div class="panel-inner"><button class="chip back-chat" id="backChat">← ${t("Back to Chat", "Zurück zum Chat")}</button>
    <div class="head-row compact-head"><div class="head-text">
      <h1>${state.sneaky ? t("Discreet throne access", "Diskreter Thronzugang") : t("Nearby loos", "Toiletten in der Nähe")}</h1>
      <p>${state.sneaky ? t("Hotel lobbies within 2 km of these results.", "Hotellobbys im Umkreis von 2 km um diese Treffer.") : t("Gotta go? We got you.", "Du musst mal? Wir helfen dir.")}</p></div></div>
    <div class="rule"></div>
    <div class="seg" role="group" aria-label="${t("Show", "Anzeigen")}">
      <button class="chip" id="showMatched" aria-pressed="${!showingAll}" ${state.result ? "" : "disabled"}>${icon("spark")} ${t("Matched results", "Passende Treffer")} (${matched.length})</button>
      <button class="chip" id="showAll" aria-pressed="${showingAll}">${icon("pin")} ${t("All loaded locations", "Alle geladenen Orte")}</button>
    </div>
    <div class="row spread" style="margin-top:12px"><span class="muted">${icon("pin")} ${esc(cityLabel())} · ${rs.length} ${showingAll ? t("loaded", "geladen") : t("results", "Treffer")}</span>
      <label class="tiny">${t("Sort:", "Sortieren:")} <select id="sort"><option value="source" ${state.sort === "source" ? "selected" : ""}>${t("Source order", "Quellreihenfolge")}</option><option value="nearest" ${state.sort === "nearest" ? "selected" : ""}>${t("Nearest", "Nächste")}</option><option value="price" ${state.sort === "price" ? "selected" : ""}>${t("Price", "Preis")}</option></select></label></div>`;
  if (state.result && !showingAll) html += `<div class="demo-banner" style="margin-top:12px">${icon("spark")} ${t("Showing the exact source rows behind your chat answer:", "Zeigt genau die Quellzeilen hinter deiner Chat-Antwort:")} “${esc(state.result.question)}”</div>`;
  else html += `<div class="demo-banner" style="margin-top:12px">${icon("info")} ${state.sneaky ? t("All loaded official toilets plus the Sneaky Mode hotel lobbies.", "Alle geladenen offiziellen WCs plus die Hotellobbys im Sneaky-Modus.") : t("All loaded locations from the official city dataset.", "Alle geladenen Orte aus dem offiziellen Stadtdatensatz.")}</div>`;
  if (state.sneaky) html += `<div class="demo-banner">${icon("lock")} ${t("Hotel lobby access is not confirmed — a lobby is not a guaranteed toilet. Ask staff politely.", "Zugang zur Hotellobby ist nicht bestätigt — eine Lobby ist kein garantiertes WC. Freundlich das Personal fragen.")}</div>`;
  const limit = Math.max(10, state.listLimit || 10);
  html += `<div class="cards" id="mapCards">${rs.length ? rs.slice(0, limit).map(mapCard).join("") : `<p class="muted" style="padding:12px 0">${t("Well, that’s awkward. No matches.", "Das ist unangenehm. Keine Treffer.")}</p>`}</div>`;
  if (rs.length > limit) html += `<div class="lazy-sentinel" id="lazySentinel"><span class="spinner"></span>${t(`Scroll for more · showing ${Math.min(limit, rs.length)} of ${rs.length}`, `Scrollen für mehr · ${Math.min(limit, rs.length)} von ${rs.length}`)}</div>`;
  if (state.sneaky && !rs.some(isHotel)) html += `<div class="sneaky-empty">${t("No sneaky hotels within 2 km of these results.", "Keine Sneaky-Hotels im Umkreis von 2 km um diese Treffer.")}</div>`;
  html += `<div class="footer">${icon("info")} ${t("Source-grounded: pins and cards come only from the loaded official dataset. The map does not verify toilet access.", "Quellengestützt: Pins und Karten stammen nur aus dem geladenen offiziellen Datensatz. Die Karte bestätigt keinen WC-Zugang.")}</div></div>`;
  return html;
}

let lazyObserver = null;
function appendMoreCards() {
  const box = $("mapCards"); if (!box) return;
  const rs = sortedRecords();
  const from = box.querySelectorAll(".map-card").length;
  if (from >= rs.length) return;
  const to = Math.min(rs.length, from + 10);
  box.insertAdjacentHTML("beforeend", rs.slice(from, to).map((r, i) => mapCard(r, from + i)).join(""));
  state.listLimit = to;
  const sentinel = $("lazySentinel");
  if (sentinel) {
    if (to >= rs.length) sentinel.remove();
    else sentinel.innerHTML = `<span class="spinner"></span>${t(`Scroll for more · showing ${to} of ${rs.length}`, `Scrollen für mehr · ${to} von ${rs.length}`)}`;
  }
}
function watchSentinel() {
  if (lazyObserver) { lazyObserver.disconnect(); lazyObserver = null; }
  const sentinel = $("lazySentinel"); if (!sentinel) return;
  if ("IntersectionObserver" in window) {
    lazyObserver = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) appendMoreCards(); }, {root: null, rootMargin: "240px 0px"});
    lazyObserver.observe(sentinel);
  }
}
function nearBottomLazy() {
  const sentinel = $("lazySentinel"); if (!sentinel) return;
  const rect = sentinel.getBoundingClientRect();
  if (rect.top < window.innerHeight + 240) appendMoreCards();
  const panel = $("panel");
  if (panel && panel.scrollHeight - panel.scrollTop - panel.clientHeight < 240) appendMoreCards();
}

function renderPanel() {
  state.listLimit = 10;
  renderPanelKeep();
}
function renderPanelKeep() {
  const pool = mapRecords();
  const r = state.selected ? pool.find((x) => String(x.id) === String(state.selected)) : null;
  $("panel").innerHTML = r ? detailPanel(r) : overviewPanel();
  if (!r) watchSentinel();
}

function renderStats() {
  const rs = visibleRecords();
  const free = rs.filter((r) => !isHotel(r) && isFree(r)).length;
  const hotels = rs.filter(isHotel).length;
  $("mapStats").innerHTML = `<span><img src="/assets/emblems/${slug(state.city)}.svg" alt="" onerror="this.style.display='none'"> <b>${esc(cityLabel())}</b> · ${state.sneaky ? t("Lobby intel", "Lobby-Infos") : t("Loo stats", "WC-Infos")}</span>
    <span>${icon(state.sneaky ? "bell" : "toilet")} ${rs.length} ${t("locations", "Orte")}</span><span>${icon("coin")} ${free} ${t("free", "kostenlos")}</span>
    ${state.sneaky ? `<span>${icon("bell")} ${hotels} ${t("hotel lobbies", "Hotellobbys")}</span>` : ""}<span class="tiny">${mapEngine === "mapbox" ? "MAPBOX" : mapEngine === "leaflet" ? "OSM" : "DATA"}</span>`;
}

/* ---------- map engines ---------- */
let mapEngine = null; // "mapbox" | "leaflet"
let mbMap = null, mbMarkers = [], mbOrigin = null;
let lfMap = null, lfLayer = null, lfOrigin = null, tileOk = false;

function pinSVG(r, active) {
  const hotel = isHotel(r);
  const fill = hotel ? "#E5BD7C" : "#8c4c22";
  const glyph = hotel ? "#142337" : "#fff8eb";
  const stroke = active ? "#e8b75b" : hotel ? "#142337" : "#fff8e9";
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${active ? 52 : 39}" height="${active ? 64 : 49}" viewBox="0 0 42 53" style="filter:drop-shadow(0 3px 4px #40261577);display:block"><path d="M21 2C10 2 3 10 3 21c0 12 18 29 18 29s18-17 18-29C39 10 32 2 21 2z" fill="${fill}" stroke="${stroke}" stroke-width="${active ? 4 : 2.5}"/><svg x="10" y="9" width="22" height="22" viewBox="0 0 24 24" stroke="${glyph}" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><use href="#i-${hotel ? "bell" : "toilet"}"/></svg></svg>`;
}

function popupHTML(r) {
  const hotel = isHotel(r);
  return `<div class="pp-popup"><b>${esc(recName(r))}</b> <span class="tiny">[ID ${esc(r.id || "?")}]</span>
    ${hotel ? `<div class="tiny">${esc(r.standort)}</div>` : ""}
    <div>${icon("pin")} ${esc(r.bezirk || t("Unknown", "Unbekannt"))}</div>
    <div>${icon("coin")} ${esc(feeText(r))} · ${icon("clock")} ${esc(hoursText(r))}</div>
    <div>${icon("access")} ${t("Wheelchair", "Barrierefrei")}: ${esc(hotel ? t("Unknown", "Unbekannt") : yn(r.barrierefrei))} · ${icon("baby")} ${t("Changing table", "Wickeltisch")}: ${esc(hotel ? t("Unknown", "Unbekannt") : yn(r.wickeltisch))}</div>
    ${hotel ? `<div class="tiny">${icon("lock")} ${t("Hotel lobby · access unconfirmed, ask staff", "Hotellobby · Zugang unbestätigt, Personal fragen")}</div>` : ""}
    ${hotel && state.sneaky ? `<div class="tiny">${icon("pin")} ${esc(anchorDistanceText(r))}</div>` : ""}
    <button class="chip" data-popup-id="${esc(r.id)}">${t("Details", "Details")}</button></div>`;
}

function loadScript(src) { return new Promise((res, rej) => { const s = document.createElement("script"); s.src = src; s.async = true; s.onload = res; s.onerror = rej; document.head.appendChild(s); }); }
function loadCSS(href) { const l = document.createElement("link"); l.rel = "stylesheet"; l.href = href; document.head.appendChild(l); }

async function initMap() {
  if (mapEngine) return;
  const token = state.info.mapbox_token || "";
  if (token) {
    try {
      loadCSS("https://api.mapbox.com/mapbox-gl-js/v3.9.0/mapbox-gl.css");
      await loadScript("https://api.mapbox.com/mapbox-gl-js/v3.9.0/mapbox-gl.js");
      if (window.mapboxgl) {
        mapboxgl.accessToken = token;
        mbMap = new mapboxgl.Map({container: "realMap", style: "mapbox://styles/mapbox/streets-v12", center: [cityRow()[3], cityRow()[2]], zoom: 13, attributionControl: true});
        mbMap.addControl(new mapboxgl.NavigationControl({showCompass: false}), "bottom-right");
        let loaded = false;
        await new Promise((resolve) => {
          const timer = setTimeout(() => resolve(), 8000);
          mbMap.on("load", () => { loaded = true; clearTimeout(timer); resolve(); });
          mbMap.on("error", () => { if (!loaded) { clearTimeout(timer); resolve(); } });
        });
        if (loaded) {
          mapEngine = "mapbox";
          mbMap.on("click", () => { if (state.picking) return; });
          $("map").classList.add("real");
          setNote();
          return;
        }
        try { mbMap.remove(); } catch (e) {}
        mbMap = null;
      }
    } catch (e) { mbMap = null; }
  }
  await initLeaflet();
}

async function initLeaflet() {
  try {
    if (!window.L) {
      loadCSS("https://unpkg.com/leaflet@1.9.4/dist/leaflet.css");
      await loadScript("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js");
    }
    if (!window.L) throw new Error("Leaflet unavailable");
    lfMap = L.map("realMap", {zoomControl: false}).setView([cityRow()[2], cityRow()[3]], 13);
    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'});
    tiles.on("tileload", () => { if (!tileOk) { tileOk = true; mapEngine = "leaflet"; $("map").classList.add("real"); setNote(); renderStats(); } });
    tiles.addTo(lfMap);
    lfLayer = L.layerGroup().addTo(lfMap);
    lfMap.on("click", (e) => { if (state.picking) { setOrigin(e.latlng.lat, e.latlng.lng); return; } closeDetail(); });
    mapEngine = mapEngine || "leaflet";
    $("map").classList.add("real");
  } catch (e) {
    mapEngine = "offline";
  }
  setNote();
}

function setNote() {
  const label = mapEngine === "mapbox" ? t("Mapbox map · source records", "Mapbox-Karte · Quelldaten")
    : mapEngine === "leaflet" ? t("OpenStreetMap · source records", "OpenStreetMap · Quelldaten")
    : t("Offline illustration · not for navigation", "Offline-Skizze · nicht zur Navigation");
  $("mapNote").innerHTML = icon("info") + label;
  $("mapNote").hidden = mapEngine === "mapbox" || mapEngine === "leaflet";
  $("mapEngine").textContent = mapEngine || "";
}

function selectRecord(id) {
  state.selected = String(id);
  renderPanel();
  $("panel").scrollTop = 0;
  updateMap(false);
  const r = mapRecords().find((x) => String(x.id) === String(id));
  if (r && hasCoords(r)) flyTo(r);
  if (window.innerWidth <= 700) $("panel").scrollIntoView({block: "start", behavior: "smooth"});
}
function closeDetail() { if (state.selected) { state.selected = null; renderPanel(); updateMap(false); } }

function flyTo(r) {
  if (mapEngine === "mapbox" && mbMap) mbMap.flyTo({center: [r.lon_num, r.lat_num], zoom: 16});
  else if (lfMap) lfMap.setView([r.lat_num, r.lon_num], 16);
}

function fitToRecords(rs) {
  const pts = rs.filter(hasCoords);
  if (!pts.length) {
    if (mapEngine === "mapbox" && mbMap) mbMap.flyTo({center: [cityRow()[3], cityRow()[2]], zoom: 12});
    else if (lfMap) lfMap.setView([cityRow()[2], cityRow()[3]], 12);
    return;
  }
  if (mapEngine === "mapbox" && mbMap) {
    if (pts.length === 1) { mbMap.flyTo({center: [pts[0].lon_num, pts[0].lat_num], zoom: 16}); return; }
    const b = new mapboxgl.LngLatBounds();
    pts.forEach((r) => b.extend([r.lon_num, r.lat_num]));
    const pad = window.innerWidth > 700 ? {top: 80, bottom: 80, left: 500, right: 90} : {top: 40, bottom: 40, left: 40, right: 40};
    mbMap.fitBounds(b, {padding: pad, maxZoom: 16, duration: 800});
  } else if (lfMap) {
    if (pts.length === 1) { lfMap.setView([pts[0].lat_num, pts[0].lon_num], 16); return; }
    const b = L.latLngBounds(pts.map((r) => [r.lat_num, r.lon_num]));
    const left = window.innerWidth > 700 ? 490 : 30;
    lfMap.fitBounds(b, {paddingTopLeft: [left, 60], paddingBottomRight: [70, 60], maxZoom: 16});
  }
}

function updateMap(fit = true) {
  const rs = visibleRecords();
  fallbackMap(rs);
  if (mapEngine === "mapbox" && mbMap) {
    mbMarkers.forEach((m) => m.remove());
    mbMarkers = [];
    rs.filter(hasCoords).forEach((r) => {
      const active = String(r.id) === String(state.selected);
      const el = document.createElement("div");
      el.className = "pp-pin" + (isHotel(r) ? " hotel" : "");
      el.innerHTML = pinSVG(r, active);
      el.title = recName(r);
      el.addEventListener("click", (e) => { e.stopPropagation(); selectRecord(r.id); });
      const popup = new mapboxgl.Popup({offset: active ? 60 : 46, closeButton: true}).setHTML(popupHTML(r));
      const marker = new mapboxgl.Marker({element: el, anchor: "bottom"}).setLngLat([r.lon_num, r.lat_num]).setPopup(popup).addTo(mbMap);
      mbMarkers.push(marker);
    });
    if (mbOrigin) { mbOrigin.remove(); mbOrigin = null; }
    if (state.origin) { const d = document.createElement("div"); d.className = "origin-dot"; mbOrigin = new mapboxgl.Marker({element: d}).setLngLat([state.origin[1], state.origin[0]]).addTo(mbMap); }
  } else if (lfMap && lfLayer && window.L) {
    lfLayer.clearLayers();
    rs.filter(hasCoords).forEach((r) => {
      const active = String(r.id) === String(state.selected);
      const m = L.marker([r.lat_num, r.lon_num], {icon: L.divIcon({className: "pp-pin", html: pinSVG(r, active), iconSize: active ? [52, 64] : [39, 49], iconAnchor: active ? [26, 63] : [19, 48]}), title: recName(r), keyboard: true, zIndexOffset: active ? 500 : 0});
      m.bindPopup(popupHTML(r));
      m.on("click", () => { state.selected = String(r.id); renderPanel(); });
      m.addTo(lfLayer);
    });
    if (lfOrigin) { lfLayer.removeLayer(lfOrigin); lfOrigin = null; }
    if (state.origin) lfOrigin = L.circleMarker(state.origin, {radius: 6, color: "#fff", weight: 2, fillColor: "#3985e5", fillOpacity: 1, interactive: false}).addTo(lfLayer);
  }
  if (fit) fitToRecords(rs);
  renderStats();
}

function fallbackMap(rs) {
  let roads = "", minor = "", blocks = "";
  for (let i = -6; i < 23; i++) { const x = i * 76; roads += `<path d="M${x} -160 L${x + 270} 930"/>`; minor += `<path d="M${x + 31} -160 L${x + 301} 930"/>`; }
  for (let i = -6; i < 18; i++) { const y = i * 73; roads += `<path d="M-150 ${y} L1650 ${y - 320}"/>`; minor += `<path d="M-150 ${y + 32} L1650 ${y - 288}"/>`; }
  for (let x = 0; x < 16; x++) for (let y = 0; y < 10; y++) { const a = x * 88 + ((y * 17) % 40), b = y * 76 + ((x * 13) % 31); blocks += `<rect x="${a}" y="${b}" width="${24 + (x * y) % 37}" height="${17 + (x + y) % 23}" rx="3" fill="${["#e1dbd1", "#e9dfd4", "#dfddd6"][(x + y) % 3]}" transform="rotate(-10 ${a} ${b})"/>`; }
  const pts = rs.filter(hasCoords);
  const c = cityRow();
  const project = (lat, lon) => [790 + (lon - c[3]) * 29000 * state.zoom, 390 - (lat - c[2]) * 42000 * state.zoom];
  const pins = pts.map((r) => { const [x, y] = project(r.lat_num, r.lon_num); return `<g class="pin" data-map-id="${esc(r.id)}" transform="translate(${x - 21},${y - 50})">${pinSVG(r, String(r.id) === String(state.selected))}</g>`; }).join("");
  $("fallback").innerHTML = `<svg viewBox="0 0 1440 800" preserveAspectRatio="xMidYMid slice" aria-label="Illustrative offline map"><rect width="1440" height="800" fill="#e9e6dd"/>${blocks}<path d="M1000 -70Q1280 -30 1440 120L1440 360Q1270 260 1210 280Q1080 230 1000 -70" fill="#cfe0bd"/><path d="M-80 250C220 150 340 530 650 435S1000 300 1540 590" stroke="#b6d5e0" stroke-width="66" fill="none"/><g stroke="#f8f6f0" stroke-width="5" fill="none">${minor}</g><g stroke="#d5c9b8" stroke-width="15" fill="none">${roads}</g><g stroke="#fffcf6" stroke-width="12" fill="none">${roads}</g><text x="820" y="375" font-family="Manrope, system-ui, sans-serif" font-weight="800" font-size="36" fill="#464b41" opacity=".8" text-anchor="middle">${esc(cityLabel())}</text>${pins}</svg>`;
}

function setOrigin(lat, lon) {
  state.origin = [lat, lon];
  state.picking = false;
  $("map").classList.remove("picking");
  $("pick").setAttribute("aria-pressed", "false");
  renderPanel();
  updateMap(false);
  toast(t("Distance origin updated (straight-line).", "Ausgangspunkt für Entfernung aktualisiert (Luftlinie)."));
}

/* ---------- view switching ---------- */
async function openFinder(focusId) {
  state.view = "map";
  state.showAll = !state.result;
  state.selected = focusId ? String(focusId) : null;
  $("chatView").classList.add("hidden");
  $("mapView").classList.remove("hidden");
  renderHeader();
  try { await loadPlaces(state.sneaky); } catch (e) { toast(e.message); }
  renderPanel();
  await initMap();
  if (mbMap) mbMap.resize();
  if (lfMap) lfMap.invalidateSize();
  updateMap(!focusId);
  if (focusId) { const r = mapRecords().find((x) => String(x.id) === String(focusId)); if (r && hasCoords(r)) flyTo(r); }
  setNote();
}
function backToChat() {
  state.view = "chat";
  $("mapView").classList.add("hidden");
  $("chatView").classList.remove("hidden");
  renderChat();
}

async function setSneaky(on) {
  state.sneaky = on;
  state.selected = null;
  document.body.classList.toggle("sneaky", on);
  if (state.view === "map") {
    try { await loadPlaces(on); } catch (e) {}
    // Keep the current matched/loaded context; Sneaky Mode only adds nearby hotel lobbies (2 km radius).
    if (state.result && !on && state.result.sneaky_mode) state.showAll = false;
    renderHeader(); renderPanel(); updateMap(true);
  } else {
    renderChat();
  }
  toast(on ? t("Agent 00-Loo reporting for duty.", "Agent 00-Loo meldet sich zum Dienst.") : t("Back to normal business.", "Zurück zum normalen Geschäft."));
}

let toastTimer;
function toast(s) { const el = $("toast"); el.textContent = s; el.classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove("show"), 3200); }

/* ---------- events ---------- */
function wire() {
  $("searchForm").addEventListener("submit", (e) => { e.preventDefault(); ask($("question").value); });
  const goHome = () => {
    if (state.view === "map") { state.view = "chat"; $("mapView").classList.add("hidden"); $("chatView").classList.remove("hidden"); }
    askAgain();
  };
  document.querySelectorAll(".brand[data-home]").forEach((b) => {
    b.addEventListener("click", goHome);
    b.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); goHome(); } });
  });
  $("resultActions").addEventListener("click", (e) => {
    if (e.target.closest("#openFinderBottom")) { openFinder(); return; }
    if (e.target.closest("#askAgain")) askAgain();
  });
  $("examples").addEventListener("click", (e) => {
    const b = e.target.closest("[data-example]"); if (!b) return;
    const ex = EXAMPLES[Number(b.dataset.example)];
    if (ex[2] && !state.sneaky) { state.sneaky = true; document.body.classList.add("sneaky"); }
    state.filters.clear();
    ask(t(ex[0], ex[1]));
  });
  document.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => setSneaky(!state.sneaky)));
  document.querySelectorAll("[data-lang-select]").forEach((sel) => sel.addEventListener("change", () => { state.lang = sel.value === "de" ? "de" : "en"; if (state.view === "map") { renderHeader(); renderPanel(); updateMap(false); } else renderChat(); }));
  document.querySelectorAll("[data-city-select]").forEach((s) => s.addEventListener("change", async (e) => {
    state.city = e.target.value; state.origin = null; state.places = {};
    if (state.result && state.result.city !== state.city) { state.result = null; state.showAll = true; state.selected = null; }
    if (!cityCovered()) toast(t(`${cityLabel()}: no official dataset loaded yet.`, `${cityLabel()}: noch kein offizieller Datensatz geladen.`));
    if (state.view === "map") {
      renderHeader();
      if (cityCovered()) { try { await loadPlaces(state.sneaky); } catch (err) { toast(err.message); } }
      renderPanel(); updateMap(true);
    } else renderChat();
  }));
  $("chatThread").addEventListener("click", (e) => {
    if (e.target.closest("#openFinder")) { openFinder(); return; }
    if (e.target.closest("#proveToggle")) { state.proof = !state.proof; renderChat(); return; }
    const nav = e.target.closest("[data-carousel]"); if (nav) { carouselGo(currentSlide() + Number(nav.dataset.carousel)); return; }
    const dot = e.target.closest("[data-dot]"); if (dot) { carouselGo(Number(dot.dataset.dot)); return; }
    const card = e.target.closest("[data-open-map]"); if (card) { openFinder(card.dataset.openMap); return; }
  });
  $("panel").addEventListener("click", (e) => {
    if (e.target.closest("#backChat")) { backToChat(); return; }
    if (e.target.closest("#showMatched")) { if (state.result) { state.showAll = false; state.selected = null; renderPanel(); updateMap(true); } return; }
    if (e.target.closest("#showAll")) { state.showAll = true; state.selected = null; renderPanel(); updateMap(true); return; }
    if (e.target.closest("#closeDetail,#backList")) { closeDetail(); return; }
    const b = e.target.closest("[data-id]"); if (b) { selectRecord(b.dataset.id); }
  });
  $("panel").addEventListener("change", (e) => { if (e.target.id === "sort") { state.sort = e.target.value; renderPanel(); } });
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-popup-id]"); if (b) selectRecord(b.dataset.popupId); });
  $("fallback").addEventListener("click", (e) => { const p = e.target.closest("[data-map-id]"); if (p) selectRecord(p.dataset.mapId); else closeDetail(); });
  $("gps").innerHTML = icon("locate"); $("pick").innerHTML = icon("pin"); $("plus").innerHTML = icon("plus"); $("minus").innerHTML = icon("minus");
  $("gps").onclick = () => {
    if (!navigator.geolocation) { toast(t("Location unavailable.", "Standort nicht verfügbar.")); return; }
    navigator.geolocation.getCurrentPosition((p) => { setOrigin(p.coords.latitude, p.coords.longitude); if (mbMap) mbMap.flyTo({center: [p.coords.longitude, p.coords.latitude], zoom: 14}); else if (lfMap) lfMap.setView([p.coords.latitude, p.coords.longitude], 14); },
      () => toast(t("Location not shared.", "Standort nicht geteilt.")), {timeout: 8000});
  };
  $("pick").onclick = () => { state.picking = !state.picking; $("pick").setAttribute("aria-pressed", state.picking); $("map").classList.toggle("picking", state.picking); if (state.picking) toast(t("Click a point on the map to measure straight-line distance.", "Punkt auf der Karte wählen, um die Luftlinie zu messen.")); };
  if (window.mapboxgl) {}
  $("realMap").addEventListener("click", () => {}, true);
  $("plus").onclick = () => { if (mbMap) mbMap.zoomIn(); else if (lfMap) lfMap.zoomIn(); else { state.zoom = Math.min(2, state.zoom + .2); fallbackMap(visibleRecords()); } };
  $("minus").onclick = () => { if (mbMap) mbMap.zoomOut(); else if (lfMap) lfMap.zoomOut(); else { state.zoom = Math.max(.6, state.zoom - .2); fallbackMap(visibleRecords()); } };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.view === "map") closeDetail(); });
  window.addEventListener("resize", () => { if (mbMap) mbMap.resize(); if (lfMap) lfMap.invalidateSize(); });
  $("panel").addEventListener("scroll", nearBottomLazy, {passive: true});
  window.addEventListener("scroll", nearBottomLazy, {passive: true});
}

// Mapbox pick-a-point support is attached once the map exists.
const origInitMap = initMap;
initMap = async function () {
  await origInitMap();
  if (mbMap && !mbMap.__pickWired) { mbMap.__pickWired = true; mbMap.on("click", (e) => { if (state.picking) setOrigin(e.lngLat.lat, e.lngLat.lng); }); }
};

async function boot() {
  wire();
  await loadInfo();
  renderChat();
  loadPlaces(false).catch(() => {});
}
boot();

</script>
</body></html>
"""


def _port_from_args() -> int:
    if "--port" in sys.argv:
        try:
            return int(sys.argv[sys.argv.index("--port") + 1])
        except (IndexError, ValueError):
            print("[Error] --port needs a number, e.g. --port 8000")
            sys.exit(1)
    return PORT


def main() -> None:
    port = _port_from_args()
    try:
        info = dataset_info()
    except (FileNotFoundError, ValueError) as err:
        print(f"[Error] {err}")
        sys.exit(1)

    try:
        server = ThreadingHTTPServer((HOST, port), LooHandler)
    except OSError as err:
        print(f"[Error] Could not start server on {HOST}:{port}: {err}")
        print(f"Tip: another program may already be using port {port}. Try: python web_app.py --port 8001")
        sys.exit(1)

    print("=" * 60)
    print("  POOPAL — The loo near you · Local Web App")
    print("=" * 60)
    print(f"Loaded {info['toilet_count']} official toilets + {info['hotel_count']} sneaky hotel lobbies.")
    print("Map engine: " + ("Mapbox GL JS" if info["mapbox_token"] else "Leaflet + OpenStreetMap (add MAPBOX_ACCESS_TOKEN=pk... to .env for Mapbox)"))
    print(f"\n  Open  http://localhost:{port}  in your browser\n")
    print("Press Ctrl+C to stop the server.")

    if "--open" in sys.argv:
        webbrowser.open(f"http://localhost:{port}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

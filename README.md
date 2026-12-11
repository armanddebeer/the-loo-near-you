<p align="center">
  <img src="assets/poopal-logo.png" alt="Poopal logo" width="420">
</p>

# Poopal — Source-Grounded Berlin Public Toilet Finder

> **Poopal™** is the new brand name for this project (formerly *The Loo Near You*). The repo URL stays the same: https://github.com/armanddebeer/the-loo-near-you

A mini NotebookLM-style Python application that helps people in Berlin find a reliable public restroom when they actually need one—by district, street, fee, wheelchair access, baby changing table, and opening hours.

**Why this beats plain ChatGPT:** Plain ChatGPT guesses from old training data and can invent toilets that do not exist or guess accessibility. **Poopal** is locked to one verified official City of Berlin dataset, prints the exact source records behind every answer, and admits when no matching facility is in the data.

## Branding

| Element | Value |
|---|---|
| **Name** | Poopal™ (formerly *The Loo Near You*) |
| **Logo** | `assets/poopal-logo.png` — PayPal-style overlapping double-P monogram + bold italic `Poopal` wordmark with `™` |
| **Espresso brown** (back P, wordmark) | `#4D1E08` / `#52230A` |
| **Caramel brown** (front P) | `#B96B2F` / `#C47533` |
| **Overlap shade** | `#321204` |
| **Sneaky Mode accent** | Gold |

Branding assets from Ha live in the shared Google Drive `Branding/` folder. The Python AI logic is unchanged by the rebrand.

## Required Decisions

| Decision | Our Answer |
|---|---|
| **Source** | Official City of Berlin Public Toilets dataset (`data/berlin_toilets.csv`, 537 facilities from [Berlin Open Data WFS](https://daten.berlin.de/datensaetze/offentliche-toiletten-wfs-ad2c0c24), updated Nov 2026, license `dl-de-zero-2.0`) |
| **Question or content task** | Find reliable public restrooms in Berlin matching a user's area and needs (e.g., *"Free wheelchair-accessible toilet in Kreuzberg open 24h"*) |
| **Audience** | Everyday residents, tourists, parents, and wheelchair users walking around Berlin who need a trustworthy restroom fast |
| **Content artifact** | Source-grounded Restroom Guide with cited facility IDs and attached raw source evidence |
| **Output format** | Structured Markdown (`## Recommendation`, `## Matching Toilets`, `## Source Grounding Note`) saved to `output/` |
| **LLM provider and model** | OpenAI `gpt-4o-mini` |
| **Context method** | Lightweight keyword/filter retrieval in Python |
| **Why this context method fits one source** | The full Berlin dataset has 537 facilities across 12 districts (~61,000 tokens in JSON), so injecting the entire file on every question would be slow, noisy, and needlessly expensive. Because users ask about a specific district, street, or need (free, wheelchair-accessible, changing table, 24h), filtering in Python first narrows the context to at most 12 relevant rows in milliseconds. This keeps token cost minimal, prevents the model from losing details in a huge prompt, and gives the user clean, verifiable source evidence. |
| **One known limitation** | The dataset is updated annually by the city, so it does not reflect temporary real-time closures, broken locks, or live cleanliness—human verification on the ground is still needed. |

## Project Structure

```text
the-loo-near-you/
├── README.md
├── app.py                  # Main CLI entry point + 4-case error handling
├── web_app.py              # Local web UI (stdlib http.server) at http://localhost:8000
├── source_loader.py        # Load, clean, inspect, and filter city CSVs (Berlin + multi-city Germany)
├── cleanse_dataset.py      # Cleanses data/raw/*.csv -> data/germany_toilets.csv (+ report)
├── cleanse_hotels.py       # Cleanses + geocodes (Photon/OSM) the hotels -> data/germany_hotels.csv (+ report)
├── prompt_builder.py       # Strict source-grounded prompt template
├── llm_client.py           # OpenAI gpt-4o-mini call + output format check
├── output_writer.py        # Save Markdown guide + source evidence to output/
├── assets/
│   ├── poopal-logo.png     # Poopal brand logo
│   ├── logo.png            # Ha's cropped Poopal logo (web UI)
│   └── emblems/            # 38 German city coats of arms (Wikimedia Commons)
├── data/
│   ├── berlin_toilets.csv  # 537 official City of Berlin public toilets
│   ├── germany_toilets.csv # 2,444 cleansed public toilets in 12 German cities
│   ├── germany_toilets_cleansing_report.md  # before/after cleansing metrics
│   ├── raw/germany_public_toilets_v5.csv    # untouched raw export (input of cleanse_dataset.py)
│   ├── germany_hotels.csv  # 285 cleansed + geocoded Sneaky Mode hotels/hostels in 10 cities
│   ├── germany_hotels_cleansing_report.md   # hotel cleansing + geocoding audit
│   ├── raw/germany_hotels_hostels_v2.csv    # untouched raw hotels export (input of cleanse_hotels.py)
│   ├── raw/hotel_geocode_cache.json         # Photon answers, so cleanse_hotels.py re-runs offline
│   └── berlin_hotels.csv   # 5 hand-verified Berlin luxury hotels (merged into germany_hotels.csv)
├── output/                 # Saved generated restroom guides
├── requirements.txt
├── .env.example
└── .gitignore
```

## Multi-city dataset (Germany)

`data/germany_toilets.csv` covers Hamburg, Berlin, Munich, Frankfurt, Stuttgart, Cologne,
Dortmund, Düsseldorf, Leipzig, Essen, Ahrensburg and Großhansdorf. It is produced from the raw
export by `python cleanse_dataset.py`, which: parses multi-line quoted fields safely, collapses
newlines/tabs/HTML/extra spaces, maps city names to the picker's spelling (München → Munich),
normalises yes/no columns to `yes` / `no` / `unknown`, normalises `fee_eur` (`0`, `0.50`, `1.00`,
`unknown`) and reconciles `fee_required`, validates coordinates against Germany's bounding box,
and drops unusable rows and duplicates. Metrics are written to
`data/germany_toilets_cleansing_report.md`. The web app enables every city found in the file
automatically (and computes the map centre for cities not in the picker's list); Berlin keeps its
official file. Asking about a city by name
("free loo in Munich") switches the city automatically. Re-run `python cleanse_dataset.py` after
replacing the raw file; no restart of the code is needed except the server itself.

## Sneaky Mode hotels (multi-city)

`data/germany_hotels.csv` holds 285 hotels/hostels in Berlin, Hamburg, Munich, Frankfurt, Stuttgart,
Cologne, Dortmund, Düsseldorf, Leipzig and Essen. Build it with `python cleanse_hotels.py`
(`--no-geocode` re-uses `data/raw/hotel_geocode_cache.json` and needs no network). The script:
drops footer/malformed lines, collapses whitespace, maps city names to the picker's spelling
(München → Munich, Köln → Cologne, Frankfurt am Main → Frankfurt), normalises `type` (`hotel` /
`hostel`) and `toilet_access`, keeps postal codes as 5-digit text (`04109`), moves non-URL sources
to `source_name`, merges the 5 hand-verified Berlin hotels from `data/berlin_hotels.csv` (their tips
and exact coordinates win; duplicates are removed by normalised `(city, name)`), and geocodes
the rest with Photon (OpenStreetMap data, no API key). A coordinate is kept only when it is inside
Germany, within 25 km of the city centre and matches the hotel's name or street + house number;
otherwise `latitude`/`longitude` stay empty (no fake pins) and the hotel still appears in chat and
search. Details: `data/germany_hotels_cleansing_report.md`.

In Sneaky Mode the chat picks up to 6 hotels within 2 km (Haversine) of the matched toilets (or
the hotels whose name/street matches the question), and the map shows only hotels within 2 km of the
loaded toilets. Cities without hotels in the file (Ahrensburg, Großhansdorf) fall back to public
toilets with a short note.

## Setup Instructions

1. Create and activate a virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and add your OpenAI API key:
   ```bash
   cp .env.example .env
   ```
   Required environment variable:
   - `OPENAI_API_KEY` (never commit `.env` to git)

## How to Run

Run the interactive finder:
```bash
python app.py
```

Run the local web app (no extra installs needed), then open http://localhost:8000 in your browser:
```bash
python web_app.py
```
Use the **Sneaky Mode** toggle in the top-right to add the hotel lobbies of the selected city (`data/germany_hotels.csv`) to the source evidence.

The web app has two views, styled with Ha's Poopal design guidelines (`assets/logo.png`, `assets/emblems/`):
1. **Chat** — a ChatGPT-style landing page: ask a question, get the grounded AI recommendation, the matching cards, and **The Receipts**.
2. **Poop Finder** — click **Open in Poop Finder →** to open the interactive map, zoomed to the exact matched toilets and hotels (gold pins for Sneaky Mode hotel lobbies), with **← Back to Chat** and a *Matched results / All loaded locations* switch.

The map uses **Mapbox GL JS** when a public `MAPBOX_ACCESS_TOKEN=pk...` is set in `.env`; otherwise it falls back automatically to **Leaflet + OpenStreetMap**.

Verify all 4 error-handling cases (missing file, empty source, failed LLM call, output format mismatch):
```bash
python app.py --test-errors
```

## Output Location

Every run saves a timestamped Markdown guide—including the exact source records sent to the LLM—into `output/` (e.g., `output/loo_guide_...md`).

## Limitation & Next Improvements

- **Limitation:** City open data is static (no live out-of-order alerts or cleanliness ratings).
- **Next improvements:**
  - Multi-city CSV support (Hamburg, Frankfurt, Munich) via our shared `Cities/` folder.
  - **Sneaky Mode** toggle showing nearby hotel lobbies — done for 10 cities with 285 cleansed, geocoded hotels in `data/germany_hotels.csv` (CLI + web UI).
  - English / German (`i18n`) toggle and a public Vercel web interface.

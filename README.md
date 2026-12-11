<p align="center">
  <img src="assets/poopal-logo.png" alt="Poopal logo" width="420">
</p>

# Poopal — Source-Grounded Public Toilet Finder for German Cities

> **Poopal™** is the new brand name for this project (formerly *The Loo Near You*). The repo URL stays the same: https://github.com/armanddebeer/the-loo-near-you

A mini NotebookLM-style Python application that helps people across **12 German cities** find a reliable public restroom when they actually need one—by city, district, street, landmark, fee, wheelchair access, baby changing table, and opening hours. With **Sneaky Mode** it also suggests nearby hotel lobbies in the 10 cities that have hotel data.

**Why this beats plain ChatGPT:** Plain ChatGPT guesses from old training data and can invent toilets that do not exist or guess accessibility. **Poopal** is locked to cleansed, verifiable source datasets (2,444 public toilets in 12 German cities), prints the exact source records behind every answer ("The Receipts"), and admits when no matching facility is in the data.

**Team — The Three Musketeers:** Armand de Beer · Benjamin Müller · Hà S. Phương

## Live App

| | Link |
|---|---|
| 🚽 **Live app (Vercel)** | https://poopal-roan.vercel.app |
| 📄 **White Paper** — real code excerpts and the Week 2 principles behind them | https://poopal-roan.vercel.app/whitepaper |
| 🖥️ **Presentation** | [docs/PooPal_Day10_Presentation.pptx](docs/PooPal_Day10_Presentation.pptx) |

The live app is public (no login required) and redeploys automatically on every push to `main`.

## Presentation

📥 **Download / open:** [docs/PooPal_Day10_Presentation.pptx](docs/PooPal_Day10_Presentation.pptx) (PowerPoint, 2 slides)

The deck for the **Mini AI Creator Project** (Ironhack — AI Consulting & Integration Bootcamp, 11 December 2026):

| Slide | Title | Summary |
|---|---|---|
| **1** | **Mini AI Creator Project** | Title slide introducing the project and the team — Armand de Beer · Benjamin Müller · Hà S. Phương — for the Ironhack AI Consulting & Integration Bootcamp, 11 December 2026. Speaker note: introduce PooPal and the team (about 20 seconds); the live demonstration follows the decisions slide. |
| **2** | **Required decisions** | A table of the project's key decisions: **Source** — core official Berlin Open Data CSV (537 toilets), extended with the German CSV (2,444 toilets across 12 cities) and the optional hotel CSV (285 hotels). **Question/content task** — help users quickly and reliably find a suitable public toilet whenever nature calls, across Germany's supported cities. **Audience** — residents, tourists, parents and people with accessibility needs. **Content artifact** — a source-grounded restroom guide with matching facilities, record IDs and transparent source evidence. **Output format** — structured Markdown, saved as a file and displayed in an interactive, map-based web app. **LLM** — OpenAI GPT-4o-mini. **Context method** — lightweight keyword and rule-based retrieval in Python, injecting only the selected source records into the prompt, because the dataset is far larger than any single search needs (fewer tokens, faster, cheaper, easier to verify). **Limitation** — static datasets cannot verify temporary closures, real-time cleanliness or guaranteed access to hotel toilets. |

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
| **Source** | **Core:** official City of Berlin Public Toilets dataset (`data/berlin_toilets.csv`, 537 facilities from [Berlin Open Data WFS](https://daten.berlin.de/datensaetze/offentliche-toiletten-wfs-ad2c0c24), updated Nov 2026, license `dl-de-zero-2.0`). **Extension:** the cleansed multi-city German dataset (`data/germany_toilets.csv`, 2,444 public toilets across 12 German cities, from `data/raw/germany_public_toilets_v5.csv`) and the optional Sneaky Mode hotel dataset (`data/germany_hotels.csv`, 285 hotels/hostels in 10 cities). |
| **Question or content task** | Help users quickly and reliably find a suitable public toilet whenever nature calls, across Germany's supported cities — matching their city, area and needs (e.g., *"Free wheelchair-accessible toilet in Kreuzberg open 24h"*, *"nearby loos in Frankfurt"*) |
| **Audience** | Residents, tourists, parents, and people with accessibility needs — essentially anyone in a supported German city who needs a trustworthy restroom fast |
| **Content artifact** | Source-grounded Restroom Guide with matching facilities, cited record IDs and attached raw source evidence |
| **Output format** | Structured Markdown (`## Recommendation`, `## Matching Toilets`, `## Source Grounding Note`) saved to `output/`, and displayed in the interactive, map-based web application |
| **LLM provider and model** | OpenAI `gpt-4o-mini` |
| **Context method** | Lightweight keyword and rule-based retrieval in Python, with only the selected source records injected into the LLM prompt |
| **Why this context method fits one source** | The datasets contain far more information than each individual search requires: the Berlin core alone has 537 facilities across 12 districts (~61,000 tokens in JSON), and the German extension has 2,444 toilets across 12 cities. Injecting the entire file on every question would be slow, noisy, and needlessly expensive. Because users ask about a specific city, district, street, landmark, or need (free, wheelchair-accessible, changing table, 24h), filtering in Python first narrows the context to a handful of relevant rows in milliseconds. This keeps token cost minimal, prevents the model from losing details in a huge prompt, and gives the user clean, verifiable source evidence. |
| **One known limitation** | The datasets are static, so they cannot verify temporary closures, broken locks, real-time cleanliness, or guaranteed access to hotel toilets—human verification on the ground is still needed. |

## Data — 12 German Cities

| City | Public toilets | Sneaky Mode hotels/hostels |
|---|---:|---:|
| Hamburg | 635 | 28 |
| Berlin | 537 | 33 |
| Munich | 321 | 29 |
| Frankfurt | 251 | 27 |
| Stuttgart | 240 | 23 |
| Cologne | 180 | 26 |
| Dortmund | 151 | 36 |
| Düsseldorf | 85 | 30 |
| Leipzig | 21 | 31 |
| Essen | 20 | 22 |
| Ahrensburg | 2 | — |
| Großhansdorf | 1 | — |
| **Total** | **2,444** | **285** |

- **2,444** cleansed public toilets across **12** German cities (2,388 with valid map coordinates; 56 without coordinates stay searchable but get no map pin).
- **285** cleansed Sneaky Mode hotels/hostels across **10** German cities, **282** of them with verified OpenStreetMap coordinates (the 3 unverified ones stay in chat/search without a map pin).
- The city picker lists only these 12 cities, so every city you can choose has data.
- Berlin keeps its official city file (`data/berlin_toilets.csv`, 537 facilities); the other 11 cities are served from `data/germany_toilets.csv`.

## Project Structure

```text
the-loo-near-you/
├── README.md
├── app.py                  # Main CLI entry point (choose city + Sneaky Mode) + 4-case error handling
├── web_app.py              # Local web UI (stdlib http.server) at http://localhost:8000
├── whitepaper.py           # /whitepaper page: real code excerpts + Week 2 principles
├── api/index.py            # Vercel Python serverless entrypoint (serves web_app's handler)
├── vercel.json             # Vercel config: bundles data/assets/code, rewrites all routes to api/index.py
├── source_loader.py        # Load, clean, inspect, and filter city CSVs (Berlin + multi-city Germany)
├── cleanse_dataset.py      # Cleanses data/raw/*.csv -> data/germany_toilets.csv (+ report)
├── cleanse_hotels.py       # Cleanses + geocodes (Photon/OSM) the hotels -> data/germany_hotels.csv (+ report)
├── prompt_builder.py       # Strict source-grounded prompt template
├── llm_client.py           # OpenAI gpt-4o-mini call + output format check
├── output_writer.py        # Save Markdown guide + source evidence to output/ (or /tmp/output on Vercel)
├── docs/
│   └── PooPal_Day10_Presentation.pptx   # Project presentation (2 slides)
├── assets/
│   ├── poopal-logo.png     # Poopal brand logo
│   ├── logo.png            # Ha's cropped Poopal logo (web UI)
│   └── emblems/            # 38 German city coats of arms (Wikimedia Commons)
├── data/
│   ├── berlin_toilets.csv  # 537 official City of Berlin public toilets (core source)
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

## Data Cleansing — Multi-city public toilets (Germany)

`data/germany_toilets.csv` covers Hamburg, Berlin, Munich, Frankfurt, Stuttgart, Cologne,
Dortmund, Düsseldorf, Leipzig, Essen, Ahrensburg and Großhansdorf. It is produced from the raw
export by `python cleanse_dataset.py`, which: parses multi-line quoted fields safely, collapses
newlines/tabs/HTML/extra spaces, maps city names to the picker's spelling (München → Munich,
Köln → Cologne, Frankfurt am Main → Frankfurt),
normalises yes/no columns to `yes` / `no` / `unknown`, normalises `fee_eur` (`0`, `0.50`, `1.00`,
`unknown`) and reconciles `fee_required`, validates coordinates against Germany's bounding box,
and drops unusable rows and duplicates. Metrics are written to
`data/germany_toilets_cleansing_report.md`. The web app enables every city found in the file
automatically (and computes the map centre for cities not in the picker's list); Berlin keeps its
official file. Asking about a city by name
("free loo in Munich") switches the city automatically. Re-run `python cleanse_dataset.py` after
replacing the raw file; no restart of the code is needed except the server itself.

## Data Cleansing — Sneaky Mode hotels (multi-city)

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
3. Copy `.env.example` to `.env` and add your OpenAI API key (and optionally a public Mapbox token):
   ```bash
   cp .env.example .env
   ```
   Environment variables:
   - `OPENAI_API_KEY` (required; never commit `.env` to git)
   - `MAPBOX_ACCESS_TOKEN` (optional public `pk.` token for the Mapbox map)

## How to Run

Run the interactive CLI finder (choose one of the 12 German cities, then optionally enable Sneaky Mode):
```bash
.venv/bin/python app.py
```

Run the local web app (no extra installs needed), then open http://localhost:8000 in your browser:
```bash
.venv/bin/python web_app.py
```
Pick a city in the city picker, or just name it in your question (e.g. *"toilet in Stuttgart"*). Use the **Sneaky Mode** toggle in the top-right to add the hotel lobbies of the selected city (`data/germany_hotels.csv`) to the source evidence.

The web app has two views, styled with Ha's Poopal design guidelines (`assets/logo.png`, `assets/emblems/`):
1. **Chat** — a ChatGPT-style landing page: ask a question, get the grounded AI recommendation, the matching cards, and **The Receipts**. English/German toggle included.
2. **Poop Finder** — click **Open in Poop Finder →** to open the interactive map, zoomed to the exact matched toilets and hotels (gold pins for Sneaky Mode hotel lobbies), with **← Back to Chat** and a *Matched results / All loaded locations* switch.

The homepage also has a **White Paper** button in the bottom-right corner, which opens `/whitepaper` in a new tab: the real code behind Poopal, what each piece is used for, and how it applies the Week 2 principles.

The map uses **Mapbox GL JS** when a public `MAPBOX_ACCESS_TOKEN=pk...` is set in `.env`; otherwise it falls back automatically to **Leaflet + OpenStreetMap**.

### Error Handling

Verify all 4 error-handling cases (missing file, empty source, failed LLM call, output format mismatch):
```bash
.venv/bin/python app.py --test-errors
```

## Output Location

Every run saves a timestamped Markdown guide—including the exact source records sent to the LLM—into `output/` (e.g., `output/loo_guide_...md`). On Vercel the filesystem is read-only, so guides are written to `/tmp/output` and shown in the web app.

## Deployment (Vercel)

Poopal is deployed on Vercel (Hobby plan) at https://poopal-roan.vercel.app and linked to this GitHub repo, so every push to `main` redeploys automatically.

- `api/index.py` — the Vercel Python serverless entrypoint; it imports and serves `web_app.py`'s request handler, so local and live behaviour stay identical.
- `vercel.json` — bundles the data CSVs, assets and Python modules with the function (`includeFiles`) and rewrites every route (`/`, `/whitepaper`, `/api/...`) to `api/index.py`.
- `OPENAI_API_KEY` and `MAPBOX_ACCESS_TOKEN` are set as Vercel environment variables (no secrets in the repo).
- Locally nothing changes: `.venv/bin/python web_app.py` still serves http://localhost:8000.

## Limitation & Next Improvements

- **Limitation:** The city datasets are static (no live out-of-order alerts or cleanliness ratings), and hotel lobby access cannot be guaranteed from the data.
- **Done:**
  - Multi-city support for 12 German cities — 2,444 cleansed public toilets in `data/germany_toilets.csv`.
  - **Sneaky Mode** toggle showing nearby hotel lobbies — done for 10 cities with 285 cleansed, geocoded hotels in `data/germany_hotels.csv` (CLI + web UI).
  - English / German toggle in the web app.
  - Public live web app on Vercel: https://poopal-roan.vercel.app (plus the [White Paper](https://poopal-roan.vercel.app/whitepaper)).
- **Next improvements:**
  - Add more German cities (e.g. Bonn, Münster, Bremen) once reliable toilet data is available.
  - Live status/closure information where cities publish it.

---

*Brought to you by the Three Musketeers — Armand de Beer · Benjamin Müller · Hà S. Phương — powered by the Ironhack ChatGPT API.*

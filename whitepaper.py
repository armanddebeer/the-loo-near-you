"""Poopal White Paper: the /whitepaper page.

Every code excerpt on the page is read from the real files of this repo at request time
(by function name via `ast`, or between two exact marker lines), so the snippets can never
drift from the code that actually runs. Python stdlib only.
"""

from __future__ import annotations

import ast
import html
import os
import re
from functools import lru_cache
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_URL = "https://github.com/armanddebeer/the-loo-near-you"


# --------------------------------------------------------------------------- snippet extraction
def _read(rel: str) -> str:
    with open(os.path.join(BASE_DIR, rel), encoding="utf-8") as handle:
        return handle.read()


def _py_block(rel: str, names: list[str]) -> tuple[str, str]:
    """Return (code, 'lines a-b') for the named top-level functions / assignments of a Python file."""
    source = _read(rel)
    lines = source.splitlines()
    tree = ast.parse(source)
    parts: list[str] = []
    first = last = None
    for name in names:
        for node in tree.body:
            hit = False
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                hit = node.name == name
            elif isinstance(node, ast.Assign):
                hit = any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
            elif isinstance(node, ast.AnnAssign):
                hit = isinstance(node.target, ast.Name) and node.target.id == name
            if hit:
                start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
                parts.append("\n".join(lines[start - 1 : node.end_lineno]))
                first = start if first is None else min(first, start)
                last = node.end_lineno if last is None else max(last, node.end_lineno)
                break
        else:
            raise KeyError(f"{rel}: {name} not found")
    label = f"lines {first}\u2013{last}" if len(names) == 1 else "excerpt"
    return "\n\n".join(parts), label


def _marker_block(rel: str, start_marker: str, end_marker: str) -> tuple[str, str]:
    """Return the lines from the first line containing start_marker to the next line containing end_marker."""
    lines = _read(rel).splitlines()
    for i, line in enumerate(lines):
        if start_marker in line:
            for j in range(i, len(lines)):
                if end_marker in lines[j]:
                    return "\n".join(lines[i : j + 1]), f"lines {i + 1}\u2013{j + 1}"
            break
    raise KeyError(f"{rel}: markers not found: {start_marker!r}")


def _whole(rel: str) -> tuple[str, str]:
    text = _read(rel).rstrip("\n")
    return text, f"{len(text.splitlines())} lines"


# --------------------------------------------------------------------------- tiny syntax highlighter
_PY_KW = (
    "def class return if elif else for while in not and or is import from as with try except finally raise "
    "lambda None True False yield pass break continue async await global nonlocal"
).split()
_JS_KW = (
    "function async await return if else for while const let var new try catch finally throw typeof of in "
    "null true false this class"
).split()

_TOKEN = {
    "py": re.compile(
        r"(?P<com>#[^\n]*)|(?P<str>[rbfRBF]{0,2}(?:\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'))"
        r"|(?P<num>\b\d[\d_.]*\b)|(?P<kw>\b(?:" + "|".join(_PY_KW) + r")\b)|(?P<fn>\b[A-Za-z_]\w*(?=\())"
    ),
    "js": re.compile(
        r"(?P<com>//[^\n]*)|(?P<str>`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*')"
        r"|(?P<num>\b\d[\d_.]*\b)|(?P<kw>\b(?:" + "|".join(_JS_KW) + r")\b)|(?P<fn>\b[A-Za-z_$][\w$]*(?=\())"
    ),
    "json": re.compile(r"(?P<str>\"(?:\\.|[^\"\\\n])*\")|(?P<num>\b\d[\d_.]*\b)|(?P<kw>\b(?:true|false|null)\b)"),
}


def highlight(code: str, lang: str) -> str:
    out: list[str] = []
    pos = 0
    for m in _TOKEN[lang].finditer(code):
        out.append(html.escape(code[pos : m.start()]))
        out.append(f'<span class="t-{m.lastgroup}">{html.escape(m.group())}</span>')
        pos = m.end()
    out.append(html.escape(code[pos:]))
    return "".join(out)


def code_card(title: str, rel: str, lang: str, block: tuple[str, str], used_for: str, collapsed: bool = False) -> str:
    code, where = block
    gh = f"{REPO_URL}/blob/main/{rel}"
    head = (
        f'<div class="code-head"><span class="fname">{html.escape(rel)}</span>'
        f'<span class="where">{html.escape(where)}</span>'
        f'<a href="{gh}" target="_blank" rel="noopener">View on GitHub \u2197</a></div>'
    )
    body = f'<pre class="code"><code>{highlight(code, lang)}</code></pre>'
    if collapsed:
        n = len(code.splitlines())
        inner = (
            f'<details class="fold"><summary>{html.escape(title)} <em>({n} lines \u2014 click to expand)</em></summary>'
            f"{head}{body}</details>"
        )
    else:
        inner = f'<h4 class="code-title">{html.escape(title)}</h4>{head}{body}'
    return f'<div class="code-card">{inner}<p class="used"><b>Used for:</b> {used_for}</p></div>'


# --------------------------------------------------------------------------- page content
def _sections(stats: dict[str, Any]) -> str:
    toilets = stats.get("toilet_count")
    hotels = stats.get("hotel_count")
    cities = len(stats.get("covered_cities") or [])
    scale = (
        f"{toilets:,} cleansed public toilets across {cities} German cities and {hotels:,} Sneaky Mode hotel lobbies"
        if toilets and hotels
        else "a cleansed multi-city German public-toilet dataset plus Sneaky Mode hotel lobbies"
    )

    c = []  # chunks of HTML

    # --- overview
    c.append(
        f"""
<section id="overview">
  <h2><span class="num">1</span>Overview: a restroom guide that is not allowed to guess</h2>
  <p>Poopal answers one question \u2014 <em>\u201cwhere is the nearest usable loo?\u201d</em> \u2014 using ONLY open data we cleansed ourselves
  (currently {scale}). The AI never searches the web and never \u201cremembers\u201d places: it is handed a small block of
  <b>SOURCE EVIDENCE</b> rows and is only allowed to rewrite those rows into a friendly answer. If a fact (fee, opening hours,
  wheelchair access) is not in the row, the answer must say it is unknown.</p>
  <div class="pipeline" role="list">
    <div class="step" role="listitem"><span class="n">1</span><h3>Load &amp; Cleanse</h3><p>Raw CSVs are parsed, normalised, geocoded and checked <em>offline</em> by two scripts, so the app only ever reads clean files.</p><code>cleanse_dataset.py<br>cleanse_hotels.py</code></div>
    <div class="arrow" aria-hidden="true">\u2192</div>
    <div class="step" role="listitem"><span class="n">2</span><h3>Filter &amp; Match</h3><p>Detect the city, strip filler words, filter by needs (free, wheelchair, \u2026), score matches and pick hotels within 2&nbsp;km.</p><code>source_loader.py</code></div>
    <div class="arrow" aria-hidden="true">\u2192</div>
    <div class="step" role="listitem"><span class="n">3</span><h3>Source-Grounded Prompt</h3><p>The matched rows become the only evidence in a strict prompt that forbids inventing places, addresses or hours.</p><code>prompt_builder.py</code></div>
    <div class="arrow" aria-hidden="true">\u2192</div>
    <div class="step" role="listitem"><span class="n">4</span><h3>Strict Output Validation</h3><p>The reply must contain three exact headings or it is repaired once, then rejected with a clear error.</p><code>llm_client.py</code></div>
  </div>
  <p class="note">The same four steps run in the command-line tool (<code>app.py</code>) and in this web app (<code>web_app.py</code>) \u2014 the web UI is a thin shell around the tested pipeline.</p>
</section>"""
    )

    # --- step 1
    c.append(
        """
<section id="cleanse">
  <h2><span class="num">2</span>Step 1 \u2014 Load &amp; Cleanse the data</h2>
  <p>Raw open data is messy: quoted fields containing line breaks, <code>ja</code>/<code>nein</code>/<code>true</code> mixed together,
  fees like <code>0,50 \u20ac</code>, coordinates with a missing decimal point, and no coordinates at all for the hotel list.
  We fixed this <b>once, offline, in a script that writes an audit report</b> \u2014 never inside the live app.</p>
  <h3>Multi-line CSV parsing</h3>
  <p>Opening hours and notes contain embedded newlines inside quotes. Reading the file line by line would have turned 2,662 physical lines into broken rows;
  <code>csv.DictReader</code> with <code>newline=""</code> keeps each quoted field attached to its real record.</p>"""
        + code_card(
            "Parsing the raw file with csv.DictReader",
            "cleanse_dataset.py",
            "py",
            _marker_block("cleanse_dataset.py", 'with open(raw_path, encoding="utf-8-sig", newline="") as handle:', "physical_lines = sum"),
            "Reading the raw toilet CSV so multi-line quoted fields stay in the right row (physical lines vs. real records are both counted for the audit report).",
        )
        + """
  <h3>Text, boolean and fee normalisation</h3>
  <p>Every mixed spelling collapses to one small vocabulary (<code>yes</code> / <code>no</code> / <code>unknown</code>), HTML tags and stray whitespace are removed,
  and fees become one of a few clean values. <b>Unknown stays unknown</b> \u2014 a missing value is never turned into a guess.</p>"""
        + code_card(
            "clean_text, norm_yesno, parse_fee, fee_text",
            "cleanse_dataset.py",
            "py",
            _py_block("cleanse_dataset.py", ["clean_text", "norm_yesno", "parse_fee", "fee_text"]),
            "Normalising text fields, German/English yes\u2013no values and the fee column before they ever reach the app.",
        )
        + """
  <h3>Coordinate bounding-box check &amp; repair</h3>
  <p>Every coordinate must fall inside Germany\u2019s bounding box. A value such as <code>6815849</code> (a lost decimal point) is repaired to <code>6.815849</code>
  only if the repaired number lands inside the box; otherwise the pin is dropped but the row stays searchable.</p>"""
        + code_card(
            "BBOX, in_box, fix_missing_decimal, clean_coordinates",
            "cleanse_dataset.py",
            "py",
            _py_block("cleanse_dataset.py", ["BBOX", "in_box", "fix_missing_decimal", "clean_coordinates"]),
            "Guaranteeing that no fake or out-of-country map pin is ever shown.",
            collapsed=True,
        )
        + """
  <h3>Photon / OpenStreetMap geocoding with an offline cache</h3>
  <p>The hotel list had addresses but no coordinates. <code>cleanse_hotels.py</code> asks the free Photon (OpenStreetMap) geocoder, then
  <b>accepts a result only if it passes three checks</b>: inside Germany, within 25&nbsp;km of the city centre, and matching the hotel\u2019s name or street + house number.
  Everything else stays blank instead of getting a bogus pin. Every answer is stored in <code>data/raw/hotel_geocode_cache.json</code>, so
  <code>python cleanse_hotels.py --no-geocode</code> rebuilds the exact same file offline.</p>"""
        + code_card(
            "judge() \u2014 trust a geocoding result only if it checks out",
            "cleanse_hotels.py",
            "py",
            _py_block("cleanse_hotels.py", ["judge"]),
            "The three-check gate (country, distance to city centre, name/street match) that decides whether a geocoded coordinate is accepted.",
        )
        + code_card(
            "photon_retry() and geocode_all() with the cache",
            "cleanse_hotels.py",
            "py",
            _py_block("cleanse_hotels.py", ["photon_retry", "geocode_all"]),
            "Calling Photon with one quick retry, reading/writing the JSON cache, and keeping curated coordinates untouched. Network errors are never cached as answers.",
            collapsed=True,
        )
        + "\n</section>"
    )

    # --- step 2
    c.append(
        """
<section id="match">
  <h2><span class="num">3</span>Step 2 \u2014 Filter &amp; Match (city detection, scoring, Sneaky Mode)</h2>
  <p><code>source_loader.py</code> turns a free-text question such as <em>\u201cfree wheelchair-accessible toilet near the Dom in K\u00f6ln\u201d</em> into a short list of real rows.</p>
  <h3>City detection</h3>
  <p>Spellings people actually type (<code>M\u00fcnchen</code>, <code>Munich</code>, <code>Muenchen</code>) all map to one canonical city key. The longest match wins, and \u201cEssen\u201d only counts when it is capitalised, because
  <em>essen</em> is also a German verb.</p>"""
        + code_card(
            "detect_city()",
            "source_loader.py",
            "py",
            _py_block("source_loader.py", ["detect_city"]),
            "Choosing which city\u2019s dataset to search from the user\u2019s sentence, with alias handling and the \u201cEssen\u201d special case.",
        )
        + """
  <h3>Stop-word stripping, need filters and fallback matching</h3>
  <p>Filler words (<code>nearby</code>, <code>please</code>, <code>toilette</code>, <code>finden</code>, \u2026) are removed so they are never mistaken for place names \u2014 this was the cause of an earlier
  \u201cno nearby loos in Frankfurt\u201d bug. What is left are the place keywords. Need filters (free / wheelchair / baby changing / 24h) only keep rows that <em>explicitly</em> match; if nothing matches,
  the filter is relaxed <b>and the evidence says so</b>, so the model has to tell the user that the property is not confirmed instead of pretending.</p>"""
        + code_card(
            "select_context() \u2014 retrieval with honest fallbacks",
            "source_loader.py",
            "py",
            _py_block("source_loader.py", ["select_context"]),
            "Filtering by district, needs and place keywords; ranking general results; and adding explicit <code>NOTE:</code> lines when a requirement could not be applied.",
            collapsed=True,
        )
        + """
  <h3>Sneaky Mode: hotels within 2&nbsp;km (Haversine)</h3>
  <p>Sneaky Mode adds discreet hotel lobbies. Distance is computed with the Haversine great-circle formula between each hotel and the matched toilets;
  hotels within <code>SNEAKY_RADIUS_M = 2000</code> metres are offered nearest-first (max 6), each with its real distance. Their fee/hours/accessibility are unverified, so those fields are always shown as <em>unknown</em>.</p>"""
        + code_card(
            "haversine_m()",
            "source_loader.py",
            "py",
            _py_block("source_loader.py", ["haversine_m"]),
            "Measuring the real distance in metres between two coordinates.",
        )
        + code_card(
            "pick_hotels()",
            "source_loader.py",
            "py",
            _py_block("source_loader.py", ["pick_hotels"]),
            "Choosing up to six hotel lobbies for the evidence block: keyword hits first, then hotels within 2\u00a0km of the matched toilets, then sensible fallbacks.",
            collapsed=True,
        )
        + "\n</section>"
    )

    # --- step 3
    c.append(
        """
<section id="prompt">
  <h2><span class="num">4</span>Step 3 \u2014 Source-Grounded Prompt</h2>
  <p>The prompt gives the model a <b>role, audience, rules and a strict output format</b>. The facts come exclusively from the <code>SOURCE EVIDENCE</code> block built in step 2.
  The rules forbid inventing an address, fee, opening hour, wheelchair status or changing table; unknown values must be marked as unknown; and every toilet must be cited by its record ID, e.g. <code>[ID 926]</code> \u2014
  so every claim in the answer can be traced to a row (the \u201cThe Receipts\u201d panel in the app).</p>"""
        + code_card(
            "REQUIRED_SECTIONS + build_messages()",
            "prompt_builder.py",
            "py",
            _py_block("prompt_builder.py", ["REQUIRED_SECTIONS", "build_messages"]),
            "Defining the output contract (three exact headings) and the system/user messages sent to the model with the evidence attached.",
        )
        + "\n</section>"
    )

    # --- step 4
    c.append(
        """
<section id="validate">
  <h2><span class="num">5</span>Step 4 \u2014 Strict Output Validation &amp; one automatic repair</h2>
  <p>A prompt is a request, not a guarantee. After every model call, <code>validate_output_format()</code> checks that the reply is non-empty and contains all three required headings.
  If it does not, <code>_repair_output_format()</code> makes <b>exactly one</b> follow-up call that shows the model what was missing, then validates again \u2014 and raises a clear error if it still fails.
  API errors are wrapped into one readable message, and a missing <code>OPENAI_API_KEY</code> is reported before any network call.</p>"""
        + code_card(
            "validate_output_format()",
            "llm_client.py",
            "py",
            _py_block("llm_client.py", ["validate_output_format"]),
            "Rejecting empty or badly formatted replies with a precise message naming the missing sections.",
        )
        + code_card(
            "generate_grounded_guide() and _repair_output_format()",
            "llm_client.py",
            "py",
            _py_block("llm_client.py", ["generate_grounded_guide", "_repair_output_format"]),
            "Calling the model at low temperature (0.2), validating the reply, and making a single-shot repair retry before giving up.",
            collapsed=True,
        )
        + "\n</section>"
    )

    # --- app shell
    c.append(
        """
<section id="app">
  <h2><span class="num">6</span>The app shell: zero-framework server, maps and Vercel</h2>
  <h3>Zero-framework Python HTTP server</h3>
  <p><code>web_app.py</code> uses only <code>http.server</code> from the standard library: a <code>LooHandler</code> class serves the single-page UI (<code>GET /</code>), the data endpoints
  (<code>/api/info</code>, <code>/api/places</code>), the assets, this white paper, and <code>POST /api/ask</code> \u2014 which validates the JSON body, limits the question to 500 characters, and maps each failure type
  (missing file, bad data, LLM error) to its own HTTP status so the UI can show a friendly message instead of crashing.</p>"""
        + code_card(
            "LooHandler.do_POST (/api/ask)",
            "web_app.py",
            "py",
            _marker_block("web_app.py", "    def do_POST(self) -> None:", "    def log_message"),
            "Defensive request handling: input validation first, then one explicit error status per failure type.",
            collapsed=True,
        )
        + """
  <h3>Mapbox GL with Leaflet fallback</h3>
  <p>The Poop Finder map starts Mapbox GL JS when a public <code>pk.</code> token is configured (the server never exposes secret <code>sk.</code> tokens). If Mapbox cannot load within 8 seconds,
  or there is no token, it falls back to Leaflet with OpenStreetMap tiles \u2014 so the map always works.</p>"""
        + code_card(
            "initMap() \u2014 Mapbox first, Leaflet as fallback (embedded JavaScript)",
            "web_app.py",
            "js",
            _marker_block("web_app.py", "async function initMap() {", "  await initLeaflet();"),
            "Choosing the map engine at runtime. The JavaScript is embedded in <code>web_app.py</code>, so one Python file ships the whole UI.",
            collapsed=True,
        )
        + """
  <h3>Vercel serverless deployment</h3>
  <p>Vercel imports <code>api/index.py</code> and serves its <code>handler</code> class \u2014 a thin subclass of the very same <code>LooHandler</code> used locally, so
  <code>python web_app.py</code> and the live site run identical code. <code>vercel.json</code> rewrites every path to that function and bundles the CSV data and assets. Because Vercel\u2019s filesystem is read-only
  except <code>/tmp</code>, generated guides are written to <code>/tmp/output</code> when running there (<code>output_writer.py</code> also falls back automatically). API keys live in Vercel environment variables, never in the repo.</p>"""
        + code_card("api/index.py", "api/index.py", "py", _whole("api/index.py"), "The Vercel Python entry point (imports the same handler as the local server).")
        + code_card(
            "OUTPUT_DIR: the /tmp fallback",
            "web_app.py",
            "py",
            _marker_block("web_app.py", "# Vercel's serverless filesystem", "OUTPUT_DIR ="),
            "Choosing a writable folder for the saved guides on Vercel vs. on a laptop.",
        )
        + code_card("vercel.json", "vercel.json", "json", _whole("vercel.json"), "Routing all requests to the serverless function and including the data files.")
        + "\n</section>"
    )

    # --- week 2 principles
    c.append(
        """
<section id="principles">
  <h2><span class="num">7</span>Ironhack Week 2 principles applied</h2>
  <p>Each technical choice above maps directly to what we studied in Week 2.</p>
  <div class="grid">
    <article class="card"><h3>Data Cleansing &amp; Validation</h3>
      <p>Raw files are never trusted. Multi-line CSV parsing, yes/no and fee normalisation, bounding-box checks, de-duplication and an audit report turn messy open data into a dataset we can prove is clean.</p>
      <p class="where-used"><b>In the code:</b> <code>cleanse_dataset.py</code>, <code>cleanse_hotels.py</code>, <code>data/*_cleansing_report.md</code></p></article>
    <article class="card"><h3>Source-Grounded AI / Anti-Hallucination</h3>
      <p>The model only sees evidence rows, must cite record IDs, and must say \u201cunknown\u201d when the data is silent. Retrieval is deterministic Python \u2014 the AI never decides which facts exist.</p>
      <p class="where-used"><b>In the code:</b> <code>select_context()</code>, <code>pick_hotels()</code>, <code>format_context()</code>, the rules in <code>build_messages()</code></p></article>
    <article class="card"><h3>Prompt Engineering &amp; Output Contracts</h3>
      <p>Role, audience, numbered rules and an exact three-heading format. The contract is machine-checkable, which is why validation and repair are possible.</p>
      <p class="where-used"><b>In the code:</b> <code>prompt_builder.py</code>, <code>validate_output_format()</code>, <code>_repair_output_format()</code></p></article>
    <article class="card"><h3>Defensive Error Handling &amp; <code>--test-errors</code></h3>
      <p>Four failure cases are demonstrated and handled cleanly: missing file, empty source, failed LLM call and format mismatch. Run <code>python app.py --test-errors</code> to see all four pass.</p>
      <p class="where-used"><b>In the code:</b> <code>run_error_self_test()</code> in <code>app.py</code>, status-code mapping in <code>LooHandler.do_POST</code></p></article>
    <article class="card"><h3>Modular Refactoring: script \u2192 shippable app</h3>
      <p>One small module per responsibility (<code>source_loader</code>, <code>prompt_builder</code>, <code>llm_client</code>, <code>output_writer</code>) lets the same pipeline power the CLI, the local web app and the Vercel deployment without copy-paste.</p>
      <p class="where-used"><b>In the code:</b> <code>app.py</code>, <code>web_app.py</code>, <code>api/index.py</code></p></article>
    <article class="card"><h3>Team Workflow: Armand / Benjamin / HA</h3>
      <p>Everything lives in one public Git repository: small, descriptive commits pushed to <code>main</code>, teammates pull the same cleansed data and scripts, and every push to <code>main</code> redeploys the live site automatically.</p>
      <p class="where-used"><b>In the repo:</b> <a href="https://github.com/armanddebeer/the-loo-near-you" target="_blank" rel="noopener">armanddebeer/the-loo-near-you</a></p></article>
  </div>
</section>"""
    )

    # --- error self-test (supporting evidence)
    c.append(
        "<section id=\"tests\"><h2><span class=\"num\">8</span>Proof: the built-in error self-test</h2>"
        "<p>This is the real function behind <code>python app.py --test-errors</code>.</p>"
        + code_card(
            "run_error_self_test()",
            "app.py",
            "py",
            _py_block("app.py", ["run_error_self_test"]),
            "Demonstrating four failure cases (missing file, empty source, failed LLM call, format mismatch) and proving each one is handled with a clear message.",
            collapsed=True,
        )
        + "</section>"
    )
    return "\n".join(c)


_CSS = r"""
:root{--ink:#351b10;--muted:#806d60;--primary:#713b19;--accent:#bb7738;--gold:#e5b671;--bg:#fcf8f2;--paper:#fffdfa;--soft:#f7efe5;--line:#e7d8c8;--code-bg:#2a1710;--code-ink:#f6e9d6;--font:Manrope,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:84px}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);font-size:16px;line-height:1.65;-webkit-font-smoothing:antialiased}
a{color:var(--primary)}
a:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:2px;border-radius:6px}
.bar{position:sticky;top:0;z-index:10;background:#fffdfaee;backdrop-filter:blur(8px);border-bottom:1px solid var(--line);display:flex;align-items:center;gap:14px;padding:10px 22px}
.bar img{height:44px;width:auto;display:block}
.bar .title{font-weight:800;letter-spacing:.2px;color:var(--primary)}
.bar .sp{flex:1}
.btn{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);background:var(--paper);color:var(--primary);text-decoration:none;font-weight:700;font-size:14px;padding:8px 14px;border-radius:999px;transition:border-color .15s,background .15s}
.btn:hover{border-color:var(--accent);background:var(--soft)}
.btn.solid{background:var(--primary);color:#fff;border-color:var(--primary)}
.btn.solid:hover{background:#5a2e12}
header.hero{max-width:980px;margin:0 auto;padding:46px 22px 14px}
.eyebrow{display:inline-block;font-size:12px;font-weight:800;letter-spacing:1.4px;text-transform:uppercase;color:var(--accent);margin-bottom:8px}
h1{font-size:clamp(30px,5vw,46px);line-height:1.12;margin:0 0 14px;letter-spacing:-.5px}
.lede{font-size:18px;color:var(--muted);max-width:760px;margin:0 0 18px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 6px}
.chips span{background:var(--soft);border:1px solid var(--line);border-radius:999px;padding:4px 12px;font-size:13px;font-weight:700;color:var(--primary)}
.layout{max-width:980px;margin:0 auto;padding:0 22px 70px}
nav.toc{background:var(--paper);border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin:18px 0 8px;box-shadow:0 2px 10px #4c27150d}
nav.toc b{font-size:12px;letter-spacing:1.2px;text-transform:uppercase;color:var(--muted)}
nav.toc ol{margin:8px 0 0;padding:0;list-style:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:4px 18px}
nav.toc a{text-decoration:none;font-weight:600;font-size:14.5px}
nav.toc a:hover{text-decoration:underline}
section{margin:46px 0 0}
h2{font-size:clamp(22px,3.2vw,28px);margin:0 0 12px;letter-spacing:-.2px;display:flex;align-items:center;gap:12px}
h2 .num{flex:0 0 auto;display:inline-grid;place-items:center;width:36px;height:36px;border-radius:50%;background:var(--primary);color:#fff;font-size:16px;font-weight:800}
h3{font-size:18px;margin:26px 0 6px;color:var(--primary)}
p{margin:0 0 12px}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.88em;background:var(--soft);border:1px solid var(--line);padding:1px 6px;border-radius:6px;color:var(--primary);overflow-wrap:anywhere}
.note{background:var(--soft);border-left:4px solid var(--accent);padding:10px 14px;border-radius:0 12px 12px 0;font-size:14.5px}
.pipeline{display:flex;align-items:stretch;gap:8px;margin:18px 0;flex-wrap:wrap}
.pipeline .step{flex:1 1 190px;background:var(--paper);border:1px solid var(--line);border-radius:16px;padding:14px;box-shadow:0 3px 12px #4c27150f;position:relative}
.pipeline .step h3{margin:6px 0 4px;font-size:16px}
.pipeline .step p{font-size:13.5px;line-height:1.5;color:var(--muted);margin-bottom:8px}
.pipeline .step code{display:block;background:transparent;border:0;padding:0;font-size:12px;color:var(--accent);font-weight:700}
.pipeline .n{display:inline-grid;place-items:center;width:26px;height:26px;border-radius:50%;background:var(--accent);color:#fff;font-weight:800;font-size:13px}
.pipeline .arrow{align-self:center;color:var(--accent);font-size:22px;font-weight:800}
.code-card{margin:16px 0 22px;border-radius:16px;overflow:hidden;border:1px solid #4a2c1d;background:var(--code-bg);box-shadow:0 10px 28px #2a171033}
.code-title{margin:0;padding:12px 16px 0;color:var(--gold);font-size:15px;background:var(--code-bg)}
.code-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;padding:8px 16px 10px;background:var(--code-bg);border-bottom:1px solid #4a2c1d;font-size:12.5px}
.code-head .fname{font-family:ui-monospace,Menlo,Consolas,monospace;color:var(--gold);font-weight:700}
.code-head .where{color:#b79e88}
.code-head a{margin-left:auto;color:#f0c98f;text-decoration:none;font-weight:700}
.code-head a:hover{text-decoration:underline}
pre.code{margin:0;padding:14px 16px 16px;overflow:auto;max-height:560px;color:var(--code-ink);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;line-height:1.55;tab-size:4;background:var(--code-bg)}
pre.code code{background:transparent;border:0;padding:0;color:inherit;font-size:inherit;overflow-wrap:normal}
.t-com{color:#9c8472;font-style:italic}.t-str{color:#e9b872}.t-num{color:#f09d75}.t-kw{color:#e08a5b;font-weight:600}.t-fn{color:#f6d9a8}
.used{margin:0;padding:11px 16px 13px;background:#fffdfa;border-top:1px solid #4a2c1d;font-size:14px;color:var(--ink)}
details.fold>summary{cursor:pointer;list-style:none;padding:13px 16px;background:var(--code-bg);color:var(--gold);font-weight:700;font-size:15px}
details.fold>summary::-webkit-details-marker{display:none}
details.fold>summary::before{content:"\25B8";display:inline-block;margin-right:8px;transition:transform .15s}
details.fold[open]>summary::before{transform:rotate(90deg)}
details.fold>summary em{color:#b79e88;font-weight:500;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:16px;margin-top:14px}
.card{background:var(--paper);border:1px solid var(--line);border-radius:18px;padding:18px;box-shadow:0 4px 16px #4c27150f}
.card h3{margin:0 0 8px;font-size:17px}
.card p{font-size:14.5px;margin-bottom:10px}
.card .where-used{font-size:13px;color:var(--muted);margin:0}
.cta{margin:46px 0 0;background:var(--primary);color:#fff;border-radius:20px;padding:26px;display:flex;flex-wrap:wrap;align-items:center;gap:14px 24px}
.cta h2{margin:0;color:#fff;font-size:22px}
.cta p{margin:4px 0 0;color:#ecd9c4}
.cta .sp{flex:1}
.cta .btn{background:#fffdfa}
footer{max-width:980px;margin:0 auto;padding:0 22px 40px;color:var(--muted);font-size:13px;text-align:center}
@media(max-width:700px){.pipeline .arrow{display:none}.bar{padding:8px 14px}.bar .title{display:none}.code-head a{margin-left:0}pre.code{font-size:12px}}
@media print{.bar,nav.toc{display:none}.code-card{break-inside:avoid}pre.code{max-height:none}}
"""


def _page(stats: dict[str, Any]) -> str:
    try:
        sections = _sections(stats)
        error = ""
    except (OSError, KeyError, SyntaxError) as err:  # never crash the route
        sections = ""
        error = (
            f'<p class="note">Some source files are not available in this deployment, so the code excerpts '
            f'cannot be shown here ({html.escape(str(err))}). Read them on <a href="{REPO_URL}">GitHub</a>.</p>'
        )
    toc = [
        ("overview", "Overview &amp; 4-step pipeline"),
        ("cleanse", "1 \u00b7 Load &amp; Cleanse"),
        ("match", "2 \u00b7 Filter &amp; Match"),
        ("prompt", "3 \u00b7 Source-grounded prompt"),
        ("validate", "4 \u00b7 Output validation"),
        ("app", "App shell, maps &amp; Vercel"),
        ("principles", "Week 2 principles applied"),
        ("tests", "The error self-test"),
    ]
    toc_html = "".join(f'<li><a href="#{a}">{b}</a></li>' for a, b in toc)
    return (
        """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Poopal White Paper \u2014 how it is built</title>
<meta name="description" content="How Poopal is built: data cleansing, source-grounded prompting, output validation and the Week 2 principles behind it, with the real code.">
<link rel="icon" href="/assets/logo.png">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>"""
        + _CSS
        + """</style></head><body>
<div class="bar">
  <a href="/" aria-label="Back to Poopal"><img src="/assets/logo.png" alt="Poopal" onerror="this.onerror=null;this.src='/assets/poopal-logo.png'"></a>
  <span class="title">White Paper</span><span class="sp"></span>
  <a class="btn" href="https://github.com/armanddebeer/the-loo-near-you" target="_blank" rel="noopener">GitHub repo \u2197</a>
  <a class="btn solid" href="/">\u2190 Back to Poopal</a>
</div>
<header class="hero">
  <span class="eyebrow">White Paper \u00b7 Ironhack Week 2</span>
  <h1>How Poopal is built: a restroom guide that never guesses</h1>
  <p class="lede">The real code behind Poopal, what each part is used for, and which Week 2 principle it applies. Every snippet below is read live from the project\u2019s source files.</p>
  <div class="chips"><span>Python stdlib server</span><span>Cleansed open data</span><span>Source-grounded prompts</span><span>Validated output</span><span>Vercel serverless</span></div>
</header>
<div class="layout">
  <nav class="toc" aria-label="Contents"><b>Contents</b><ol>"""
        + toc_html
        + """</ol></nav>
"""
        + error
        + sections
        + """
  <div class="cta">
    <div><h2>Want to read it all?</h2><p>The whole project is public. Built by the Three Musketeers: Armand de Beer · Benjamin Müller · Hà S. Phương.</p></div>
    <span class="sp"></span>
    <a class="btn" href="https://github.com/armanddebeer/the-loo-near-you" target="_blank" rel="noopener">View on GitHub \u2197</a>
    <a class="btn" href="/">\u2190 Back to Poopal</a>
  </div>
</div>
<footer>Poopal \u2014 powered by the Ironhack ChatGPT API. Answers come only from the cleansed city data shown above.</footer>
</body></html>
"""
    )


@lru_cache(maxsize=4)
def _cached(toilets: int, hotels: int, cities: tuple[str, ...]) -> str:
    return _page({"toilet_count": toilets, "hotel_count": hotels, "covered_cities": list(cities)})


def render_whitepaper(stats: dict[str, Any] | None = None) -> str:
    """Return the full /whitepaper HTML. `stats` is optional (dataset_info() output)."""
    stats = stats or {}
    return _cached(
        int(stats.get("toilet_count") or 0),
        int(stats.get("hotel_count") or 0),
        tuple(stats.get("covered_cities") or ()),
    )

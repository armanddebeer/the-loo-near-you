"""The Loo Near You — zero-dependency local web UI (Python stdlib http.server only).

Run:  python web_app.py   then open  http://localhost:8000
"""

from __future__ import annotations

import json
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from llm_client import DEFAULT_MODEL, generate_grounded_guide
from output_writer import save_artifact
from prompt_builder import build_messages
from source_loader import (
    DEFAULT_SOURCE,
    SNEAKY_SOURCE,
    SNEAKY_TAG,
    inspect_source,
    is_hotel,
    load_sneaky_sources,
    load_source,
    select_context,
)

HOST = "127.0.0.1"
PORT = 8000
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _abs(path: str) -> str:
    return os.path.join(BASE_DIR, path)


def dataset_info() -> dict[str, Any]:
    """Counts for the header badges."""
    toilets = load_source(_abs(DEFAULT_SOURCE))
    try:
        hotels = load_source(_abs(SNEAKY_SOURCE))
        hotel_count = len(hotels)
    except (FileNotFoundError, ValueError):
        hotel_count = 0
    return {
        "toilet_count": len(toilets),
        "hotel_count": hotel_count,
        "model": DEFAULT_MODEL,
    }


def answer_question(question: str, sneaky_mode: bool) -> dict[str, Any]:
    """Run the exact grounded pipeline used by app.py."""
    hotels: list[dict[str, str]] = []
    if sneaky_mode:
        records, hotels = load_sneaky_sources(_abs(DEFAULT_SOURCE), _abs(SNEAKY_SOURCE))
        source_name = f"{DEFAULT_SOURCE} + {SNEAKY_SOURCE} (Sneaky Mode)"
    else:
        records = load_source(_abs(DEFAULT_SOURCE))
        source_name = DEFAULT_SOURCE

    selected, context_text = select_context(records, question)
    messages = build_messages(
        question=question,
        source_name=source_name,
        context_text=context_text,
        sneaky_mode=sneaky_mode,
    )
    answer = generate_grounded_guide(messages)
    saved_path = save_artifact(
        question=question,
        source_name=source_name,
        context_text=context_text,
        generated_text=answer,
        output_dir=_abs("output"),
    )

    receipts = []
    for record in selected:
        item = dict(record)
        item["is_hotel"] = is_hotel(record)
        receipts.append(item)

    stats = inspect_source(records)
    return {
        "ok": True,
        "question": question,
        "sneaky_mode": sneaky_mode,
        "source": source_name,
        "model": DEFAULT_MODEL,
        "answer_markdown": answer,
        "records": receipts,
        "record_count": len(receipts),
        "hotel_match_count": sum(1 for r in receipts if r["is_hotel"]),
        "hotel_total": len(hotels),
        "toilet_total": stats["total_records"],
        "context_text": context_text,
        "saved_path": os.path.relpath(saved_path, BASE_DIR),
        "sneaky_tag": SNEAKY_TAG,
    }


class LooHandler(BaseHTTPRequestHandler):
    server_version = "LooNearYou/1.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/info":
            try:
                self._send_json(200, {"ok": True, **dataset_info()})
            except (FileNotFoundError, ValueError) as err:
                self._send_json(500, {"ok": False, "error": str(err)})
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send_json(404, {"ok": False, "error": f"Not found: {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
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
        if not question:
            self._send_json(400, {"ok": False, "error": "Please enter a question or location request."})
            return
        if len(question) > 500:
            self._send_json(400, {"ok": False, "error": "Question is too long (max 500 characters)."})
            return

        try:
            self._send_json(200, answer_question(question, sneaky_mode))
        except FileNotFoundError as err:
            hint = " Tip: add data/berlin_hotels.csv to use Sneaky Mode." if sneaky_mode else ""
            self._send_json(404, {"ok": False, "error": f"{err}{hint}"})
        except ValueError as err:
            self._send_json(422, {"ok": False, "error": str(err)})
        except RuntimeError as err:
            self._send_json(502, {"ok": False, "error": str(err)})
        except Exception as err:  # keep the UI alive on unexpected errors
            self._send_json(500, {"ok": False, "error": f"Unexpected error ({type(err).__name__}): {err}"})

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[web] " + (fmt % args) + "\n")


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Loo Near You — Berlin</title>
<style>
  :root {
    --bg: #0f1220; --panel: #171b2e; --panel-2: #1f2440; --text: #eef0fa; --muted: #9aa1c3;
    --accent: #5eead4; --accent-2: #818cf8; --border: #2a3055; --danger: #fb7185;
    --gold: #e8c36a; --gold-2: #b8893a;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background: radial-gradient(1200px 600px at 10% -10%, #1d2347 0%, var(--bg) 60%);
    color: var(--text); min-height: 100vh; transition: background .4s ease;
  }
  body.sneaky {
    background: radial-gradient(1200px 600px at 90% -10%, #3a2c12 0%, #0c0b0a 60%);
    --accent: var(--gold); --accent-2: var(--gold-2); --border: #4a3c1e; --panel: #16130e; --panel-2: #211c13;
  }
  .wrap { max-width: 980px; margin: 0 auto; padding: 28px 20px 60px; }
  header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
  h1 { margin: 0; font-size: 2rem; letter-spacing: -.02em; }
  h1 span { background: linear-gradient(90deg, var(--accent), var(--accent-2)); -webkit-background-clip: text; background-clip: text; color: transparent; }
  .tagline { color: var(--muted); margin: 6px 0 12px; }
  .badges { display: flex; gap: 8px; flex-wrap: wrap; }
  .badge { font-size: .8rem; padding: 5px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel); color: var(--muted); }
  .badge.gold { color: var(--gold); border-color: #5a4820; }
  .toggle { display: flex; align-items: center; gap: 10px; background: var(--panel); border: 1px solid var(--border); padding: 10px 14px; border-radius: 14px; cursor: pointer; user-select: none; }
  .toggle .label { font-weight: 600; }
  .toggle small { display: block; color: var(--muted); font-weight: 400; }
  .switch { position: relative; width: 48px; height: 26px; flex: none; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider { position: absolute; inset: 0; background: #3a4068; border-radius: 999px; transition: .3s; }
  .slider:before { content: ""; position: absolute; height: 20px; width: 20px; left: 3px; top: 3px; background: white; border-radius: 50%; transition: .3s; }
  .switch input:checked + .slider { background: linear-gradient(90deg, var(--gold-2), var(--gold)); }
  .switch input:checked + .slider:before { transform: translateX(22px); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 18px; padding: 18px; margin-top: 22px; box-shadow: 0 10px 30px rgba(0,0,0,.25); }
  .search { display: flex; gap: 10px; }
  input[type=text] { flex: 1; font-size: 1rem; padding: 14px 16px; border-radius: 12px; border: 1px solid var(--border); background: var(--panel-2); color: var(--text); outline: none; }
  input[type=text]:focus { border-color: var(--accent); }
  button.go { font-size: 1rem; font-weight: 700; padding: 0 22px; border-radius: 12px; border: 0; cursor: pointer; color: #0b0d17; background: linear-gradient(90deg, var(--accent), var(--accent-2)); }
  button.go:disabled { opacity: .6; cursor: wait; }
  .pills { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
  .pill { font-size: .85rem; padding: 7px 12px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel-2); color: var(--text); cursor: pointer; }
  .pill:hover { border-color: var(--accent); }
  .pill.sneaky-pill { border-color: #5a4820; color: var(--gold); }
  .mode-note { margin-top: 10px; color: var(--muted); font-size: .88rem; }
  body.sneaky .mode-note { color: var(--gold); }
  h2.sec { font-size: 1.05rem; margin: 0 0 10px; display: flex; align-items: center; gap: 8px; }
  .answer h2 { color: var(--accent); font-size: 1.1rem; margin: 18px 0 6px; }
  .answer h2:first-child { margin-top: 0; }
  .answer p, .answer li { line-height: 1.55; }
  .answer ul, .answer ol { padding-left: 22px; }
  .answer code { background: var(--panel-2); padding: 1px 5px; border-radius: 5px; }
  .meta { color: var(--muted); font-size: .85rem; margin-bottom: 8px; }
  table { width: 100%; border-collapse: collapse; font-size: .86rem; }
  th, td { text-align: left; padding: 8px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 600; }
  tr.hotel td { background: rgba(232,195,106,.08); }
  .tag { display: inline-block; font-size: .72rem; padding: 2px 7px; border-radius: 999px; background: #3a2c12; color: var(--gold); border: 1px solid #5a4820; white-space: nowrap; }
  .tag.city { background: #14283a; color: #7dd3fc; border-color: #1e3f5a; }
  details { margin-top: 12px; }
  summary { cursor: pointer; color: var(--muted); }
  pre { white-space: pre-wrap; background: var(--panel-2); padding: 12px; border-radius: 10px; font-size: .8rem; overflow-x: auto; }
  .saved { margin-top: 12px; font-size: .88rem; color: var(--muted); }
  .saved code { color: var(--accent); }
  .error { border-color: var(--danger); color: #fecdd3; }
  .hidden { display: none; }
  .spinner { display: inline-block; width: 14px; height: 14px; border: 2px solid var(--muted); border-top-color: var(--accent); border-radius: 50%; animation: spin .8s linear infinite; vertical-align: -2px; margin-right: 6px; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .table-wrap { overflow-x: auto; }
  footer { margin-top: 30px; color: var(--muted); font-size: .8rem; text-align: center; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>🚻 <span>The Loo Near You</span> — Berlin</h1>
      <p class="tagline">Source-grounded restroom finder. Every answer shows its receipts — zero invented loos.</p>
      <div class="badges">
        <span class="badge" id="badge-toilets">537 Official Berlin Toilets</span>
        <span class="badge gold" id="badge-hotels">5 Sneaky Hotel Lobbies</span>
        <span class="badge" id="badge-model">OpenAI</span>
      </div>
    </div>
    <label class="toggle" title="Include hotel lobbies in the source evidence">
      <span class="label">🕵️ Sneaky Mode<small>hotel lobbies</small></span>
      <span class="switch"><input type="checkbox" id="sneaky"><span class="slider"></span></span>
    </label>
  </header>

  <section class="card">
    <form class="search" id="form">
      <input type="text" id="question" placeholder="e.g. Free wheelchair-accessible toilet in Kreuzberg open 24h" autocomplete="off" maxlength="500">
      <button class="go" id="go" type="submit">Find a loo</button>
    </form>
    <div class="pills">
      <button class="pill" data-q="Free wheelchair-accessible toilet in Kreuzberg open 24h">♿ Free &amp; wheelchair-accessible in Kreuzberg, 24h</button>
      <button class="pill" data-q="Toilet with a baby changing table in Mitte">🍼 Changing table in Mitte</button>
      <button class="pill" data-q="Toilet near Alexanderplatz">📍 Near Alexanderplatz</button>
      <button class="pill sneaky-pill" data-q="Hotel lobby near Potsdamer Platz" data-sneaky="1">🕵️ Sneaky: hotel lobby near Potsdamer Platz</button>
    </div>
    <div class="mode-note" id="mode-note">Standard Mode: answers come only from the official City of Berlin toilet dataset.</div>
  </section>

  <section class="card hidden" id="loading"><span class="spinner"></span>Checking the source data and asking the model…</section>
  <section class="card error hidden" id="error"></section>

  <section class="card hidden" id="result">
    <h2 class="sec">✨ AI Answer</h2>
    <div class="meta" id="result-meta"></div>
    <div class="answer" id="answer"></div>
    <div class="saved" id="saved"></div>
  </section>

  <section class="card hidden" id="receipts-card">
    <h2 class="sec">🧾 The Receipts <span class="meta" id="receipts-count"></span></h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>#</th><th>Source</th><th>ID</th><th>Name / Location</th><th>District</th><th>Fee</th><th>Hours</th><th>Wheelchair</th><th>Changing table</th></tr></thead>
        <tbody id="receipts"></tbody>
      </table>
    </div>
    <details><summary>Show exact evidence text sent to the LLM</summary><pre id="context"></pre></details>
  </section>

  <footer>Grounded in official City of Berlin Open Data (dl-de-zero-2.0) + 5 real Berlin hotel lobbies for Sneaky Mode.</footer>
</div>

<script>
const $ = (id) => document.getElementById(id);
const sneaky = $("sneaky");

function setSneaky(on) {
  sneaky.checked = on;
  document.body.classList.toggle("sneaky", on);
  $("mode-note").textContent = on
    ? "🕵️ Sneaky Mode ON: matching hotel lobbies are added to the source evidence, tagged [SNEAKY MODE — Hotel Lobby]."
    : "Standard Mode: answers come only from the official City of Berlin toilet dataset.";
}
sneaky.addEventListener("change", () => setSneaky(sneaky.checked));

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function inline(s) {
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
}
function renderMarkdown(md) {
  const lines = String(md || "").split(/\r?\n/);
  let html = "", list = null;
  const closeList = () => { if (list) { html += "</" + list + ">"; list = null; } };
  for (const raw of lines) {
    const line = raw.trimEnd();
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      closeList(); html += "<h2>" + inline(m[2]) + "</h2>";
    } else if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) {
      if (list !== "ul") { closeList(); html += "<ul>"; list = "ul"; }
      html += "<li>" + inline(m[1]) + "</li>";
    } else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (list !== "ol") { closeList(); html += "<ol>"; list = "ol"; }
      html += "<li>" + inline(m[1]) + "</li>";
    } else if (!line.trim()) {
      closeList();
    } else {
      closeList(); html += "<p>" + inline(line) + "</p>";
    }
  }
  closeList();
  return html;
}

function fee(r) {
  if (r.is_hotel) return "unknown";
  const f = r.nutzungsentgelt;
  if (f === "0" || f === "0.0") return "Free (€0)";
  return f ? "€" + f : "unknown";
}

function show(id, on) { $(id).classList.toggle("hidden", !on); }
function showError(msg) { $("error").textContent = "⚠️ " + msg; show("error", true); }

async function ask(question) {
  question = (question || "").trim();
  if (!question) { showError("Please enter a question or location request."); return; }
  show("error", false); show("result", false); show("receipts-card", false); show("loading", true);
  $("go").disabled = true;
  try {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question: question, sneaky_mode: sneaky.checked}),
    });
    let data;
    try { data = await res.json(); } catch (e) { throw new Error("Server returned a non-JSON response (HTTP " + res.status + ")."); }
    if (!res.ok || !data.ok) throw new Error(data.error || ("Request failed (HTTP " + res.status + ")."));

    $("answer").innerHTML = renderMarkdown(data.answer_markdown);
    $("result-meta").textContent = (data.sneaky_mode ? "🕵️ Sneaky Mode" : "Standard Mode") + " · Source: " + data.source + " · Model: " + data.model;
    $("saved").innerHTML = "💾 Saved guide + source evidence to: <code>" + esc(data.saved_path) + "</code>";
    show("result", true);

    const rows = (data.records || []).map((r, i) => {
      const hotel = !!r.is_hotel;
      const name = hotel ? "<strong>" + esc(r.name) + "</strong><br><span class='meta'>" + esc(r.standort) + "</span>" + (r.lobby_tip ? "<br><span class='meta'>💡 " + esc(r.lobby_tip) + "</span>" : "") : esc(r.standort);
      return "<tr class='" + (hotel ? "hotel" : "") + "'><td>" + (i + 1) + "</td>"
        + "<td>" + (hotel ? "<span class='tag'>SNEAKY MODE — Hotel Lobby</span>" : "<span class='tag city'>City of Berlin</span>") + "</td>"
        + "<td>" + esc(r.id || "?") + "</td><td>" + name + "</td><td>" + esc(r.bezirk || "Unknown") + "</td>"
        + "<td>" + esc(fee(r)) + "</td><td>" + esc(r.oeffnungszeiten || "Not listed") + "</td>"
        + "<td>" + esc(r.barrierefrei || "unknown") + "</td><td>" + esc(r.wickeltisch || "unknown") + "</td></tr>";
    }).join("");
    $("receipts").innerHTML = rows || "<tr><td colspan='9'>No matching records found in the source dataset.</td></tr>";
    $("receipts-count").textContent = "— " + data.record_count + " record(s) sent to the LLM" + (data.sneaky_mode ? ", incl. " + data.hotel_match_count + " hotel lobby/lobbies" : "");
    $("context").textContent = data.context_text || "";
    show("receipts-card", true);
  } catch (err) {
    showError(err.message || String(err));
  } finally {
    show("loading", false);
    $("go").disabled = false;
  }
}

$("form").addEventListener("submit", (e) => { e.preventDefault(); ask($("question").value); });
document.querySelectorAll(".pill").forEach((p) => p.addEventListener("click", () => {
  $("question").value = p.dataset.q;
  if (p.dataset.sneaky) setSneaky(true);
  ask(p.dataset.q);
}));

fetch("/api/info").then((r) => r.json()).then((d) => {
  if (!d.ok) return;
  $("badge-toilets").textContent = d.toilet_count + " Official Berlin Toilets";
  $("badge-hotels").textContent = d.hotel_count + " Sneaky Hotel Lobbies";
  $("badge-model").textContent = "OpenAI " + d.model;
}).catch(() => {});
</script>
</body>
</html>
"""


def main() -> None:
    try:
        info = dataset_info()
    except (FileNotFoundError, ValueError) as err:
        print(f"[Error] {err}")
        sys.exit(1)

    try:
        server = ThreadingHTTPServer((HOST, PORT), LooHandler)
    except OSError as err:
        print(f"[Error] Could not start server on {HOST}:{PORT}: {err}")
        print("Tip: another program may already be using port 8000.")
        sys.exit(1)

    print("=" * 60)
    print("  THE LOO NEAR YOU — Berlin · Local Web App")
    print("=" * 60)
    print(f"Loaded {info['toilet_count']} official Berlin toilets + {info['hotel_count']} sneaky hotel lobbies.")
    print(f"\n  Open  http://localhost:{PORT}  in your browser\n")
    print("Press Ctrl+C to stop the server.")

    if "--open" in sys.argv:
        webbrowser.open(f"http://localhost:{PORT}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

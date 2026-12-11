"""Save the generated restroom guide and source evidence to output/."""

from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime

# On Vercel (serverless) the project folder is read-only; only the temp dir is writable.
FALLBACK_OUTPUT_DIR = os.path.join(tempfile.gettempdir(), "output")


def save_artifact(
    question: str,
    source_name: str,
    context_text: str,
    generated_text: str,
    output_dir: str = "output",
) -> str:
    """Write a complete Markdown artifact containing the answer and source evidence."""
    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError:
        output_dir = FALLBACK_OUTPUT_DIR
        os.makedirs(output_dir, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", question.lower()).strip("_")[:40] or "guide"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"loo_guide_{slug}_{timestamp}.md"
    filepath = os.path.join(output_dir, filename)

    document = (
        "# The Loo Near You — Generated Restroom Guide\n\n"
        f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"- **Source:** `{source_name}`\n"
        f"- **Question:** {question}\n\n"
        "---\n\n"
        f"{generated_text}\n\n"
        "---\n\n"
        "## Source Evidence Sent to LLM\n\n"
        "```text\n"
        f"{context_text}\n"
        "```\n"
    )

    try:
        with open(filepath, mode="w", encoding="utf-8") as handle:
            handle.write(document)
    except OSError:
        # Read-only or full disk: retry once in the temp dir, then skip saving rather than failing the answer.
        try:
            os.makedirs(FALLBACK_OUTPUT_DIR, exist_ok=True)
            filepath = os.path.join(FALLBACK_OUTPUT_DIR, filename)
            with open(filepath, mode="w", encoding="utf-8") as handle:
                handle.write(document)
        except OSError:
            return ""

    return filepath

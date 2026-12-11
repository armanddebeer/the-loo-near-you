"""OpenAI client wrapper with clear error handling and output format validation."""

from __future__ import annotations

import os
from dotenv import load_dotenv
from openai import OpenAI

from prompt_builder import REQUIRED_SECTIONS

load_dotenv()

DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


def validate_output_format(text: str) -> None:
    """Verify the LLM output contains all required Markdown headings."""
    if not text or not text.strip():
        raise ValueError("Output format mismatch: the model returned an empty response.")

    missing = [heading for heading in REQUIRED_SECTIONS if heading not in text]
    if missing:
        raise ValueError(
            "Output format mismatch: response is missing required section(s): "
            + ", ".join(missing)
        )


def generate_grounded_guide(
    messages: list[dict[str, str]],
    model: str = DEFAULT_MODEL,
) -> str:
    """Call OpenAI and validate the returned format."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "LLM call failed: OPENAI_API_KEY is missing. "
            "Add it to your local .env file (see .env.example)."
        )

    try:
        client = OpenAI(api_key=api_key, timeout=30.0)
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.2,
            max_tokens=700,
        )
        content = response.choices[0].message.content or ""
    except Exception as exc:
        raise RuntimeError(f"LLM call failed ({type(exc).__name__}): {exc}") from exc

    validate_output_format(content)
    return content.strip()

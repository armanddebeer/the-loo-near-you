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

    try:
        validate_output_format(content)
    except ValueError:
        content = _repair_output_format(client, model, messages, content)
    return content.strip()


def _repair_output_format(client: "OpenAI", model: str, messages: list[dict[str, str]], content: str) -> str:
    """One automatic retry when the first reply is missing required headings.

    Asks the model to rewrite its reply with the missing heading(s). The strict
    validate_output_format() check is applied again to the repaired reply.
    """
    missing = [h for h in REQUIRED_SECTIONS if h not in (content or "")]
    if not (content or "").strip():
        missing = list(REQUIRED_SECTIONS)
    repair_messages = list(messages) + [
        {"role": "assistant", "content": content or ""},
        {
            "role": "user",
            "content": (
                "Your previous reply is missing these required Markdown heading(s): "
                + ", ".join(missing)
                + ". Rewrite the full reply and include ALL three headings exactly as written, "
                "in English, each on its own line and in this order: ## Recommendation, "
                "## Matching Toilets, ## Source Grounding Note. Keep the same facts from the "
                "SOURCE EVIDENCE and do not add anything else."
            ),
        },
    ]
    try:
        response = client.chat.completions.create(
            model=model,
            messages=repair_messages,
            temperature=0.0,
            max_tokens=900,
        )
        repaired = response.choices[0].message.content or ""
    except Exception as exc:
        raise RuntimeError(f"LLM call failed ({type(exc).__name__}): {exc}") from exc

    validate_output_format(repaired)
    return repaired

"""Build the strict source-grounded prompt for The Loo Near You."""

from __future__ import annotations

REQUIRED_SECTIONS = [
    "## Recommendation",
    "## Matching Toilets",
    "## Source Grounding Note",
]


def build_messages(
    question: str,
    source_name: str,
    context_text: str,
    sneaky_mode: bool = False,
) -> list[dict[str, str]]:
    """Build system and user messages with defined role, task, audience, and format."""
    mode_label = (
        "Sneaky Mode (Hotel Lobbies)" if sneaky_mode else "Standard Mode (Public City Toilets)"
    )

    system_prompt = (
        "You are 'The Loo Near You', a helpful, slightly witty, strictly factual city restroom guide.\n"
        "Audience: Everyday people walking around a German city (Berlin, Hamburg, Munich, ...) who need a reliable restroom fast.\n"
        "Rules:\n"
        "1. Use ONLY the facts inside the SOURCE EVIDENCE block provided by the user.\n"
        "2. NEVER invent an address, fee, opening hour, wheelchair status, or changing table.\n"
        "3. If the SOURCE EVIDENCE says no matching records were found, or lacks a requested detail, "
        "state that clearly instead of guessing.\n"
        "4. Always cite the record ID (e.g., [ID 926]) for every toilet you mention.\n"
        "5. You MUST use these exact three Markdown headings in this order:\n"
        "   ## Recommendation\n"
        "   ## Matching Toilets\n"
        "   ## Source Grounding Note\n"
        "6. All three headings are MANDATORY in EVERY reply: in Standard Mode and in Sneaky Mode, "
        "in English and in German, and also when there are few or no matching records. "
        "Write each heading exactly as shown, in English, on its own line, starting with '## '. "
        "Never translate, rename, merge, or omit a heading. If you answer in German, keep the three "
        "headings in English and write only the text under them in German.\n"
        "7. Never stop before writing '## Source Grounding Note' followed by one or two sentences "
        "explaining which source rows the answer is based on.\n"
    )

    user_prompt = (
        f"Mode: {mode_label}\n"
        f"Source: {source_name}\n"
        f"User Request: {question}\n\n"
        f"SOURCE EVIDENCE:\n{context_text}\n\n"
        "Write a short, practical, source-grounded restroom guide for the user using ONLY the evidence above. "
        "Include all three required headings exactly as specified: ## Recommendation, "
        "## Matching Toilets, and ## Source Grounding Note (always in English, even if the rest is German)."
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

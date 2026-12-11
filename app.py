"""The Loo Near You — One-source NotebookLM-style Berlin Public Toilet Finder."""

from __future__ import annotations

import os
import sys
import tempfile

from llm_client import DEFAULT_MODEL, generate_grounded_guide, validate_output_format
from output_writer import save_artifact
from prompt_builder import build_messages
from source_loader import (
    DEFAULT_SOURCE,
    GERMANY_SOURCE,
    HOTELS_SOURCE,
    SNEAKY_SOURCE,
    detect_city,
    germany_cities,
    hotel_cities,
    inspect_source,
    is_hotel,
    load_germany,
    load_sneaky_city,
    load_sneaky_sources,
    load_source,
    select_context,
)


def run_error_self_test() -> None:
    """Demonstrate all 4 required error-handling cases cleanly."""
    print("\n=== Running 4-Case Error Handling Check ===")

    try:
        load_source("data/does_not_exist.csv")
    except FileNotFoundError as err:
        print(f"[PASS 1/4 - Missing file] {err}")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        load_source(tmp_path)
    except ValueError as err:
        print(f"[PASS 2/4 - Empty source] {err}")
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    original_key = os.environ.pop("OPENAI_API_KEY", None)
    try:
        generate_grounded_guide([{"role": "user", "content": "test"}])
    except RuntimeError as err:
        print(f"[PASS 3/4 - Failed LLM call] {err}")
    finally:
        if original_key is not None:
            os.environ["OPENAI_API_KEY"] = original_key

    try:
        validate_output_format("Here is a random paragraph without the required headings.")
    except ValueError as err:
        print(f"[PASS 4/4 - Format mismatch] {err}")

    print("=== All 4 error cases handled cleanly ===\n")


def main() -> None:
    if "--test-errors" in sys.argv:
        run_error_self_test()
        return

    print("=" * 60)
    print("  THE LOO NEAR YOU — Source-Grounded Berlin Toilet Finder")
    print("=" * 60)
    print("Grounded in official Berlin Open Data + the cleansed multi-city German dataset (zero fake loos).\n")

    covered = ["Berlin"] + [c for c in germany_cities(GERMANY_SOURCE) if c != "Berlin"]
    print(f"Cities with data: {', '.join(covered)}")
    city_input = input("City [Berlin]: ").strip() or "Berlin"
    city = detect_city(city_input, covered)
    if not city:
        print(f"\n[Error] No dataset for '{city_input}'. Available: {', '.join(covered)}.")
        sys.exit(1)

    sneaky_cities = hotel_cities(HOTELS_SOURCE)
    sneaky_choice = input("Enable Sneaky Mode (hotel lobbies)? [y/N]: ").strip().lower()
    sneaky_mode = sneaky_choice == "y"
    if sneaky_mode and not sneaky_cities.get(city) and not (city == "Berlin" and os.path.exists(SNEAKY_SOURCE)):
        print(f"No Sneaky Mode hotel lobbies are listed for {city} yet; continuing without them.")
        sneaky_mode = False
    source_path = DEFAULT_SOURCE
    hotels: list = []

    try:
        if city != "Berlin":
            records = load_germany(GERMANY_SOURCE, city)
            source_path = f"{GERMANY_SOURCE} ({city})"
        else:
            records = load_source(DEFAULT_SOURCE)
        if sneaky_mode:
            if sneaky_cities.get(city):
                records, hotels = load_sneaky_city(records, HOTELS_SOURCE, city)
                hotel_source = HOTELS_SOURCE
            else:  # Berlin without data/germany_hotels.csv: the 5 curated hotels
                records, hotels = load_sneaky_sources(DEFAULT_SOURCE, SNEAKY_SOURCE)
                hotel_source = SNEAKY_SOURCE
            source_path = f"{source_path} + {hotel_source} (Sneaky Mode)"
    except FileNotFoundError as err:
        print(f"\n[Error] {err}")
        if sneaky_mode:
            print("Tip: run `python cleanse_hotels.py` to build data/germany_hotels.csv for Sneaky Mode.")
        sys.exit(1)
    except ValueError as err:
        print(f"\n[Error] {err}")
        sys.exit(1)

    stats = inspect_source(records)
    print(
        f"\nLoaded '{source_path}': {stats['total_records']} facilities across "
        f"{stats['district_count']} districts "
        f"({stats['free_count']} free, {stats['wheelchair_count']} wheelchair-accessible, "
        f"{stats['changing_table_count']} with changing tables)."
    )
    if sneaky_mode:
        print(f"Sneaky Mode ON: added {len(hotels)} hotel lobbies for {city}:")
        for hotel in hotels[:10]:
            print(f"  - [ID {hotel.get('id')}] {hotel.get('name')} | {hotel.get('standort')} | {hotel.get('bezirk')}")

    print("\nExample: Free wheelchair-accessible toilet in Kreuzberg open 24h")
    question = input("What kind of loo do you need? ").strip()
    if not question:
        print("\n[Error] Please enter a question or location request.")
        sys.exit(1)

    selected, context_text = select_context(records, question)
    hotel_matches = sum(1 for r in selected if is_hotel(r))
    print(
        f"\n--- Source Evidence Selected ({len(selected)} matching record(s)"
        + (f", including {hotel_matches} sneaky hotel lobby/lobbies" if sneaky_mode else "")
        + ") ---"
    )
    print(context_text)

    messages = build_messages(
        question=question,
        source_name=source_path,
        context_text=context_text,
        sneaky_mode=sneaky_mode,
    )

    print(f"\nCalling OpenAI ({DEFAULT_MODEL})...")
    try:
        result = generate_grounded_guide(messages)
    except RuntimeError as err:
        print(f"\n[Error] {err}")
        sys.exit(1)
    except ValueError as err:
        print(f"\n[Error] {err}")
        sys.exit(1)

    print("\n--- Generated Source-Grounded Guide ---\n")
    print(result)

    saved_path = save_artifact(
        question=question,
        source_name=source_path,
        context_text=context_text,
        generated_text=result,
    )
    print(f"\nSaved guide + source evidence to: {saved_path}")


if __name__ == "__main__":
    main()

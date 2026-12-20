from utils.study_pack import (
    enrich_study_pack_metadata,
    ensure_study_pack_flashcards,
    infer_lecture_subject,
    parse_notes_to_study_pack,
    sanitize_study_pack_display_content,
)


def test_subject_is_inferred_from_lecture_title():
    assert infer_lecture_subject(
        "Multi-Programmed vs. Multi-Tasking Operating Systems",
    ) == "Operating Systems"


def test_parser_preserves_real_channel_and_adds_subject():
    notes = """# Multi-Programmed Operating Systems

### Overview
CPU scheduling and process execution.

## Process Execution
- **CPU Utilization**: Keeps the processor active.
"""
    pack = parse_notes_to_study_pack(
        notes,
        "abcdefghijk",
        duration=393,
        metadata={"channel": "Gate Smashers"},
    )

    assert pack["channel"] == "Gate Smashers"
    assert pack["subject"] == "Operating Systems"


def test_legacy_pack_is_enriched_without_overwriting_values():
    pack = {
        "title": "Three Schema Architecture in DBMS",
        "notes_markdown": "",
        "channel": "Existing Channel",
    }

    enriched = enrich_study_pack_metadata(pack, {"channel": "Different Channel"})

    assert enriched["channel"] == "Existing Channel"
    assert enriched["subject"] == "Database Management Systems"


def test_source_video_title_replaces_generic_generated_heading():
    pack = {
        "title": "Lecture Study Notes",
        "notes_markdown": "# Lecture Study Notes",
    }

    enriched = enrich_study_pack_metadata(
        pack,
        {
            "source_title": "Cloud Computing Unit 1: Complete One Shot",
            "channel": "Coreconcepts:engineering",
        },
    )

    assert enriched["title"] == "Cloud Computing Unit 1: Complete One Shot"
    assert enriched["channel"] == "Coreconcepts:engineering"


def test_internal_timestamp_comments_are_removed_from_notes_and_topics():
    pack = {
        "notes_markdown": "# Notes\n\n<!-- lectra-start: 01:15 -->\nVisible content.",
        "topics": [{
            "title": "<!-- lectra-start: 01:15 --> Topic title",
            "content": "<!-- lectra-start: 01:15 --> Topic body",
            "key_points": ["<!-- lectra-start: 01:15 --> Key point"],
        }],
    }

    cleaned = sanitize_study_pack_display_content(pack)

    assert "lectra-start" not in cleaned["notes_markdown"]
    assert cleaned["topics"][0]["title"] == "Topic title"
    assert cleaned["topics"][0]["content"] == "Topic body"
    assert cleaned["topics"][0]["key_points"] == ["Key point"]


def test_flashcard_deck_matches_meaningful_lecture_topics():
    notes = """# Cloud Computing

## Cloud Benefits
- **Key Fact**: Why is cloud computing useful? It provides scalable resources on demand.
- **Key Fact**: Resources can be accessed over a network.

## Service Models
- **Key Fact**: What are the main service models? SaaS, PaaS, and IaaS.
- **Key Fact**: SaaS provides complete applications to users.
"""
    pack = parse_notes_to_study_pack(notes, "abcdefghijk")

    assert len(pack["flashcards"]) == 2
    assert all(card["front"] and card["back"] for card in pack["flashcards"])
    assert any(card["front"] == "Why is cloud computing useful?" for card in pack["flashcards"])
    assert {card["topic"] for card in pack["flashcards"]} == {"Cloud Benefits", "Service Models"}


def test_flashcard_count_is_not_capped_at_ten():
    topics = [
        {"title": f"Topic {index}", "key_points": [f"Fact {index} explained."]}
        for index in range(1, 13)
    ]

    repaired = ensure_study_pack_flashcards({"topics": topics, "flashcards": []})

    assert len(repaired["flashcards"]) == 12
    assert repaired["flashcard_generation_version"] == 2


def test_legacy_placeholder_deck_is_rebuilt_from_saved_topics():
    pack = {
        "notes_markdown": "",
        "topics": [
            {"title": "Elasticity", "key_points": ["Resources scale with demand."]},
            {"title": "Service Models", "key_points": ["SaaS, PaaS, and IaaS are service models."]},
        ],
        "flashcards": [
            {"front": "What is the primary lecture focus?", "back": "Cloud Computing"},
        ],
    }

    repaired = ensure_study_pack_flashcards(pack)

    assert len(repaired["flashcards"]) == 2
    assert repaired["flashcard_backfill_version"] == 2
    assert repaired["flashcard_generation_version"] == 2
    assert repaired["flashcards"][0]["topic"] == "Elasticity"

import json

from services import ai as ai_service


def test_translation_retries_malformed_json_as_smaller_batches(monkeypatch):
    calls = []

    def fake_generate(prompt, **_kwargs):
        payload = json.loads(prompt.split("\n\n", 1)[1])
        calls.append([item["id"] for item in payload])
        if len(payload) > 1:
            return '[{"id": 0, "text": "truncated"}'
        return json.dumps([
            {"id": payload[0]["id"], "text": f"English group {payload[0]['id']}"}
        ])

    monkeypatch.setattr(ai_service, "_generate_with_fallback", fake_generate)
    segments = [
        {"start_seconds": 0, "duration_seconds": 2, "end_seconds": 2, "text": "first"},
        {"start_seconds": 30, "duration_seconds": 2, "end_seconds": 32, "text": "second"},
    ]

    translated = ai_service.translate_transcript_segments_to_english(segments)

    assert calls == [[0, 1], [0], [1]]
    assert [item["text"] for item in translated] == ["English group 0", "English group 1"]
    assert [item["start_seconds"] for item in translated] == [0.0, 30.0]

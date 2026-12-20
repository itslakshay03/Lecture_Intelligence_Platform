from types import SimpleNamespace

from services import transcript as transcript_service


class FakeTrack:
    def __init__(self, language_code, text, translated_text=None):
        self.language_code = language_code
        self.is_translatable = translated_text is not None
        self._text = text
        self._translated_text = translated_text

    def fetch(self):
        return [SimpleNamespace(start=0.0, duration=4.0, text=self._text)]

    def translate(self, language_code):
        assert language_code == "en"
        return FakeTrack("en", self._translated_text)


class FakeTranscriptList:
    def __init__(self, tracks):
        self.tracks = tracks

    def __iter__(self):
        return iter(self.tracks)

    def find_transcript(self, language_codes):
        for code in language_codes:
            for track in self.tracks:
                if track.language_code == code:
                    return track
        from youtube_transcript_api import NoTranscriptFound
        raise NoTranscriptFound("abcdefghijk", language_codes, self)


class FakeApi:
    def __init__(self, tracks):
        self.tracks = tracks

    def list(self, video_id):
        assert video_id == "abcdefghijk"
        return FakeTranscriptList(self.tracks)


def test_hindi_source_is_translated_before_returning(monkeypatch):
    hindi = FakeTrack(
        "hi",
        "नमस्ते आज हम कृत्रिम बुद्धिमत्ता पढ़ेंगे",
        translated_text="Hello, today we will study artificial intelligence.",
    )
    monkeypatch.setattr(transcript_service, "_build_api", lambda: FakeApi([hindi]))

    text, duration, segments = transcript_service._fetch_via_transcript_api("abcdefghijk")

    assert "artificial intelligence" in text.lower()
    assert not any("\u0900" <= char <= "\u097f" for char in text)
    assert duration == 4.0
    assert segments[0]["start_seconds"] == 0.0


def test_mislabeled_english_track_is_rejected_and_translated(monkeypatch):
    mislabeled = FakeTrack("en", "नमस्ते यह हिंदी कैप्शन है")
    hindi = FakeTrack(
        "hi",
        "नमस्ते यह हिंदी कैप्शन है",
        translated_text="Hello, this is an English translated caption.",
    )
    monkeypatch.setattr(
        transcript_service,
        "_build_api",
        lambda: FakeApi([mislabeled, hindi]),
    )

    text, _, _ = transcript_service._fetch_via_transcript_api("abcdefghijk")

    assert "English translated caption" in text
    assert transcript_service._is_english_script(text)


def test_nontranslatable_hindi_track_uses_timestamp_preserving_ai_translation(monkeypatch):
    from services import ai as ai_service

    hindi = FakeTrack("hi", "नमस्ते यह हिंदी कैप्शन है")
    monkeypatch.setattr(transcript_service, "_build_api", lambda: FakeApi([hindi]))

    def fake_translate(segments):
        assert segments[0]["start_seconds"] == 0.0
        return [{
            **segments[0],
            "text": "Hello, this caption has been translated into English.",
        }]

    monkeypatch.setattr(ai_service, "translate_transcript_segments_to_english", fake_translate)

    text, duration, segments = transcript_service._fetch_via_transcript_api("abcdefghijk")

    assert "translated into English" in text
    assert duration == 4.0
    assert segments[0]["start_seconds"] == 0.0

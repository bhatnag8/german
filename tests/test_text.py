import pytest

from app.text import InvalidText, audio_cache_key, normalize_text


def test_normalization_nfc_and_whitespace():
    assert normalize_text("  gru\u0308ne\t  Straße\n") == "grüne Straße"


@pytest.mark.parametrize(
    "value",
    ["", "   ", "Hallo 123", "Hallo🙂", "Привет", "https://example.com"],
)
def test_rejects_non_german_phrase_input(value):
    with pytest.raises(InvalidText):
        normalize_text(value)


def test_respects_maximum_unicode_characters():
    assert normalize_text("ä" * 160) == "ä" * 160
    with pytest.raises(InvalidText):
        normalize_text("ä" * 161)


def test_key_is_deterministic_and_identity_sensitive():
    identity = {
        "voice_id": "Vicki",
        "engine": "generative",
        "language_code": "de-DE",
        "sample_rate": "24000",
        "output_format": "mp3",
        "cache_version": "v1",
    }
    first = audio_cache_key("Schloss", identity)
    assert first == audio_cache_key("Schloss", dict(reversed(list(identity.items()))))
    assert first != audio_cache_key("schloss", identity)
    assert first != audio_cache_key("Schloss", {**identity, "voice_id": "Daniel"})

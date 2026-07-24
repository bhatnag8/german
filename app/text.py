from __future__ import annotations

import hashlib
import json
import unicodedata


class InvalidText(ValueError):
    pass


_ALLOWED_PUNCTUATION = frozenset("-‐‑‒–—'’‘‚.,!?;:()[]„“”«» ")


def normalize_text(value: str, max_chars: int = 160) -> str:
    if not isinstance(value, str):
        raise InvalidText("text must be a string")

    normalized = unicodedata.normalize("NFC", " ".join(value.split()))
    if not normalized:
        raise InvalidText("text must not be empty")
    if len(normalized) > max_chars:
        raise InvalidText(f"text must be at most {max_chars} characters")

    has_letter = False
    previous_was_letter_or_mark = False
    for char in normalized:
        category = unicodedata.category(char)
        if category.startswith("L"):
            # German uses the Latin script. This also admits loanwords with Latin
            # diacritics while rejecting Cyrillic, CJK, emoji, and symbols.
            if "LATIN" not in unicodedata.name(char, ""):
                raise InvalidText("text may contain only Latin-script words")
            has_letter = True
            previous_was_letter_or_mark = True
        elif category.startswith("M"):
            # NFC normally composes these; marks remain valid after Latin letters.
            if not previous_was_letter_or_mark:
                raise InvalidText("combining marks must follow a letter")
        elif char not in _ALLOWED_PUNCTUATION:
            raise InvalidText("text contains unsupported characters")
        else:
            previous_was_letter_or_mark = False

    if not has_letter:
        raise InvalidText("text must contain at least one letter")
    return normalized


def audio_cache_key(normalized_text: str, identity: dict[str, str]) -> str:
    payload = {"text": normalized_text, **identity}
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

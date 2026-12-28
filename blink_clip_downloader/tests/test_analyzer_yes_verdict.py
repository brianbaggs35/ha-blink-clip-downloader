"""A verdict written as a word is read for what it says (BCD-241)."""

from __future__ import annotations

import pytest

from blink_downloader.analyzer import ClipAnalyzer


def _analyzer() -> ClipAnalyzer:
    return ClipAnalyzer(
        ollama_url="http://localhost:11434", model="llava", prompt="test"
    )


@pytest.mark.parametrize(
    ("word", "suspicious"),
    [
        ("yes", True),
        ("Yes ", True),
        ("true", True),
        ("no", False),
        ("false", False),
    ],
)
def test_a_verdict_written_as_a_word(word: str, suspicious: bool) -> None:
    response = (
        f'{{"suspicious": "{word}", "confidence": 0.9, '
        '"description": "A person at the door."}'
    )
    analyzer = _analyzer()

    assert analyzer.parse_response(response)[:2] == (suspicious, 0.9)
    assert analyzer._states_verdict(response)

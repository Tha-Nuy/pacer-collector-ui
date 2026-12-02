"""Document type presets. Empty presets and regexes match every description."""
from __future__ import annotations

import re

DOC_TYPE_PRESETS = (
    "COMPLAINT",
    "AMENDED COMPLAINT",
    "MOTION",
    "ORDER",
    "ANSWER",
)

_PRESET_PATTERNS = {
    "COMPLAINT": re.compile(r"\bcomplaint\b", re.I),
    "AMENDED COMPLAINT": re.compile(r"\bamended\s+complaint\b", re.I),
    "MOTION": re.compile(r"\bmotion\b", re.I),
    "ORDER": re.compile(r"\border\b", re.I),
    "ANSWER": re.compile(r"\banswer\b", re.I),
}


def doc_matches_filter(description: str, presets: list[str], regexes: list[str]) -> bool:
    chosen = [p for p in presets if p in _PRESET_PATTERNS]
    patterns = list(regexes or [])
    if not chosen and not patterns:
        return True
    text = description or ""
    if any(_PRESET_PATTERNS[name].search(text) for name in chosen):
        return True
    for pattern in patterns:
        try:
            if re.search(pattern, text, re.I):
                return True
        except re.error:
            continue
    return False

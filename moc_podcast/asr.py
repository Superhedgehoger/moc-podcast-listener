"""Normalize language hints and backend timing without inventing alignment."""
import math
import re


def language_hint(value):
    normalized = str(value or "").strip().lower().replace("_", "-")
    if normalized in {"en-zh", "zh-en"}:
        return None
    primary = normalized.split("-", 1)[0]
    return primary if re.fullmatch(r"[a-z]{2}|yue", primary) else None


def sentence_segments(entries, clean_text):
    """Convert explicit FunASR sentence timings in milliseconds."""
    if not isinstance(entries, list):
        return []
    segments = []
    previous_start = -1.0
    for entry in entries:
        try:
            text = clean_text(entry["text"])
            start, end = float(entry["start"]) / 1000, float(entry["end"]) / 1000
        except (KeyError, TypeError, ValueError):
            return []
        if not text or not math.isfinite(end) or not (0 <= start < end) or start < previous_start:
            return []
        segments.append({"start": start, "end": end, "text": text})
        previous_start = start
    return segments

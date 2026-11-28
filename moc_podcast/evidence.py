"""Numbered transcript paragraphs for sources without aligned times."""
import re


def evidence_paragraphs(text, limit=1000):
    """Bound unusually long lines without dropping text or adding timing."""
    for text_line in text.splitlines():
        line = text_line.strip()
        while len(line) > limit:
            boundaries = list(re.finditer(r"[。！？.!?；;]\s*|\s+", line[:limit]))
            end = boundaries[-1].end() if boundaries and boundaries[-1].end() >= limit // 2 else limit
            yield line[:end].rstrip()
            line = line[end:].lstrip()
        if line:
            yield line


def paragraph_segments(text):
    return [{"paragraph": number, "start": None, "end": None, "text": line}
            for number, line in enumerate(evidence_paragraphs(text), 1)]


def paragraph_matches(segments, number, quote):
    if type(number) is not int or not 1 <= number <= len(segments):
        return False
    segment = segments[number - 1]
    folded_quote = "".join(quote.split())
    return (len(folded_quote) >= 8 and segment.get("paragraph") == number
            and folded_quote in "".join(segment["text"].split()))


def paragraph_quote(line):
    match = re.fullmatch(r"\s*- \[段落\s+(\d+)\][：:]\s*(.+)", line)
    return (int(match[1]), match[2]) if match else None

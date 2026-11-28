"""Candidate discovery, matching and quality checks for published transcripts."""
from __future__ import annotations

from datetime import datetime
from html.parser import HTMLParser
import math
import re
from urllib.parse import urljoin, urlsplit
import xml.etree.ElementTree as ET

QUALITY_VERSION = 1
QUALITY_THRESHOLD = 75
MEDIA_TYPES = {
    ".vtt": "text/vtt", ".srt": "application/x-subrip", ".json": "application/json",
    ".ttml": "application/ttml+xml", ".dfxp": "application/ttml+xml",
    ".txt": "text/plain", ".html": "text/html", ".htm": "text/html",
}


class TranscriptLinks(HTMLParser):
    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.anchor = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.anchor = (dict(attrs), [])

    def handle_data(self, data):
        if self.anchor:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag != "a" or self.anchor is None:
            return
        attrs, parts = self.anchor
        self.anchor = None
        label = " ".join(" ".join(parts).lower().split())
        relations = (attrs.get("rel") or "").lower().split()
        if "transcript" not in relations and not re.fullmatch(
            r"(?:read (?:the )?)?(?:full )?(?:episode )?(?:transcript|transcription)|(?:查看|阅读)?(?:完整)?(?:逐字稿|转录稿|文字稿|文字版)", label
        ):
            return
        href = attrs.get("href")
        if not href:
            return
        try:
            url = urljoin(self.base_url, href)
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                return
        except ValueError:
            return
        kind = attrs.get("type") or next(
            (media for ext, media in MEDIA_TYPES.items() if parsed.path.lower().endswith(ext)),
            "text/html",
        )
        self.links.append({"url": url, "type": kind, "kind": "publisher", "discovery": "show_notes"})


def show_notes_tracks(info):
    parser = TranscriptLinks(str(info.get("url") or ""))
    parser.feed(str(info.get("show_notes") or ""))
    return parser.links


def identity_key(value):
    return "".join(char for char in str(value or "").casefold() if char.isalnum())


def date_value(value):
    for pattern in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value), pattern).date()
        except ValueError:
            pass
    return None


def same_episode_audio(episode, candidate):
    """Check identity before substituting a catalog result for a failed media URL."""
    if not candidate or not candidate.get("audio_url"):
        return False
    if episode.get("url") and episode["url"] == candidate.get("url"):
        return True
    if (episode.get("id") and episode["id"] == candidate.get("id")
            and episode.get("source") and episode["source"] == candidate.get("source")):
        return True
    title = identity_key(episode.get("title"))
    publisher = identity_key(episode.get("show_title"))
    if (len(title) < 8 or title != identity_key(candidate.get("title"))
            or not publisher or publisher != identity_key(candidate.get("show_title"))):
        return False
    first_date = date_value(episode.get("pub_date"))
    second_date = date_value(candidate.get("pub_date"))
    try:
        first_duration = float(episode.get("duration_minutes") or 0)
        second_duration = float(candidate.get("duration_minutes") or 0)
    except (ValueError, TypeError):
        return False
    return bool(first_date and first_date == second_date and first_duration > 0
                and abs(first_duration - second_duration) <= first_duration * 0.1)


def matching_video(episode, video):
    """Require independent title, publisher, publication date and duration agreement."""
    title = identity_key(episode.get("title"))
    publisher = identity_key(episode.get("show_title"))
    if len(title) < 8 or title != identity_key(video.get("title")) or not publisher:
        return False
    if publisher not in {identity_key(video.get(key)) for key in ("channel", "uploader")}:
        return False
    date = date_value(episode.get("pub_date"))
    published = date_value(video.get("upload_date") or video.get("release_date"))
    duration = float(episode.get("duration_minutes") or 0) * 60
    try:
        video_duration = float(video.get("duration") or 0)
    except (ValueError, TypeError):
        return False
    return bool(date and published and duration > 1200 and abs((date - published).days) <= 7
                and abs(video_duration - duration) <= duration * 0.1)


def ttml_time(value):
    if not value:
        return None
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", value)
    if match:
        hours, minutes, seconds = map(float, match.groups())
        return hours * 3600 + minutes * 60 + seconds if minutes < 60 and seconds < 60 else None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", value)
    if match:
        return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[match[2]]
    return None


def ttml_text(node):
    if node.tag.rsplit("}", 1)[-1] == "br":
        return " "
    return (node.text or "") + "".join(ttml_text(child) + (child.tail or "") for child in node)


def parse_ttml(document):
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", document, re.IGNORECASE):
        raise ValueError("TTML declarations with entities are unsupported")
    try:
        root = ET.fromstring(document)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed TTML: {exc}") from exc
    if root.tag.rsplit("}", 1)[-1] != "tt":
        raise ValueError("TTML root element must be tt")
    segments = []
    paragraphs = []
    parent = {child: node for node in root.iter() for child in node}
    for paragraph in root.iter():
        if paragraph.tag.rsplit("}", 1)[-1] != "p":
            continue
        text = " ".join(ttml_text(paragraph).split())
        if not text:
            continue
        paragraphs.append(text)
        ancestor = parent.get(paragraph)
        while ancestor is not None:
            if any(attr in ancestor.attrib for attr in ("begin", "end", "dur", "timeContainer")):
                break
            ancestor = parent.get(ancestor)
        if ancestor is not None:
            continue  # Preserve text when only a nested timeline can establish alignment.
        start = ttml_time(paragraph.get("begin"))
        end = ttml_time(paragraph.get("end"))
        duration = ttml_time(paragraph.get("dur"))
        if end is None and start is not None and duration is not None:
            end = start + duration
        if start is not None and end is not None and end > start:
            segments.append({"start": start, "end": end, "text": text})
    # Incomplete timing is usable as text only.
    return "\n".join(paragraphs), segments if len(segments) == len(paragraphs) else []


def score_transcript(text, segments, minutes, kind, expected_language=None):
    compact = re.sub(r"\W+", "", text.casefold())
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text))
    components = {"source": {"publisher": 20, "platform_manual": 16, "cross_platform_manual": 15,
                             "platform_auto": 12}.get(kind, 12),
                  "density": 25, "timing": 20, "language": 15, "repetition": 20}
    reasons = []
    if minutes >= 1 and cjk + words < minutes * 12:
        components["density"] = 0
        reasons.append("insufficient_density")
    expected = str(expected_language or "").lower().split("-", 1)[0]
    if cjk + words >= 80 and ((expected == "en" and cjk > words * 4)
                             or (expected == "zh" and words > max(80, cjk * 8))):
        components["language"] = 0
        reasons.append("language_mismatch")
    if len(compact) >= 160:
        windows = [compact[i:i + 24] for i in range(0, len(compact) - 23, 24)]
        if len(set(windows)) <= len(windows) * 0.35:
            components["repetition"] = 0
            reasons.append("repetitive_text")
    if segments:
        previous_end = 0.0
        previous_start = 0.0
        for segment in segments:
            try:
                start, end = float(segment["start"]), float(segment["end"])
            except (KeyError, ValueError, TypeError):
                start, end = -1, -1
            if (not math.isfinite(end) or not (previous_start <= start < end)
                    or (minutes >= 2 and start - previous_end > max(60, minutes * 60 * 0.12))
                    or (minutes > 0 and end > minutes * 60 + max(90, minutes * 6))):
                components["timing"] = 0
                reasons.append("invalid_or_discontinuous_timeline")
                break
            previous_start, previous_end = start, max(end, previous_end)
        if minutes >= 2 and previous_end < minutes * 60 * 0.65:
            components["timing"] = 0
            reasons.append("truncated_timeline")
    else:
        components.pop("timing")
    maximum = 100 if segments else 80
    score = round(100 * sum(components.values()) / maximum)
    return {"version": QUALITY_VERSION, "score": score, "components": components,
            "reasons": reasons, "accepted": not reasons and score >= QUALITY_THRESHOLD}

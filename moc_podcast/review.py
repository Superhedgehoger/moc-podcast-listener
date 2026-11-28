"""Generate a local review page and a separate speaker reading copy."""
from html import escape
import os
from pathlib import Path
import re
from urllib.parse import quote

from knowledge_base import atomic_write_text, load_segments, read_json_object
from summary_workflow import listener


def local_link(path: Path, output: Path) -> str:
    try:
        return quote(Path(os.path.relpath(path, output)).as_posix(), safe="/.")
    except ValueError:
        return path.resolve().as_uri()


def local_audio(result, episode, supplied):
    if supplied:
        path = Path(supplied).expanduser().resolve()
        if not path.is_file():
            raise ValueError("The supplied local audio does not exist")
        return path
    if result.get("audio_path"):
        candidate = Path(result["audio_path"]).expanduser()
        if candidate.is_file():
            return candidate.resolve()
    if episode.get("source") == "local_media":
        candidate = Path(episode.get("local_media_path") or episode.get("audio_url") or "")
        if candidate.is_file():
            return candidate.resolve()
    library = Path(result["episode_dir"]).resolve().parent.parent
    stem = Path(result["transcript_path"]).stem.removesuffix("_转录稿")
    allowed = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"}
    matches = sorted(path.resolve() for path in (library / "音频").glob("*")
                     if path.is_file() and path.stem == stem and path.suffix.lower() in allowed)
    return min(matches, key=lambda path: (path.suffix.lower() == ".wav", path.name)) if matches else None


def speaker_label(row):
    value = str(row.get("speaker") or "").strip()
    if not value or value.lower() in {"unknown", "unconfirmed", "none", "未知", "未确认"}:
        return "说话人未确认"
    if re.fullmatch(r"speaker[_ -]?\d+", value, re.IGNORECASE):
        return f"匿名说话人 {value}"
    return f"原稿标注 · {value}"


def timed_rows(rows, result, metadata):
    source_kind = result.get("transcription_source_kind") or metadata.get("source_kind")
    explicit = result.get("timestamp_aligned")
    if explicit is None:
        explicit = metadata.get("timestamp_aligned")
    return (explicit is not False and source_kind != "cross_platform_manual"
            and result.get("evidence_mode") != "paragraph"
            and listener().transcript_has_valid_timestamps(rows))


def render_review(target: Path, *, output_dir: Path | None = None, audio_path: str | None = None) -> dict:
    result = read_json_object(target)
    if result.get("mode") != "transcribe":
        raise ValueError("Review requires a transcription result")
    transcript = Path(result["transcript_path"])
    if not transcript.is_file():
        raise ValueError("Transcript is unavailable")
    metadata = read_json_object(Path(result["metadata_path"]))
    episode = metadata.get("episode") or {}
    transcription = metadata.get("transcription") or {}
    segments = load_segments(Path(result["segments_path"]) if result.get("segments_path") else None)
    segments = [row for row in segments if isinstance(row, dict) and str(row.get("text") or "").strip()]
    aligned = timed_rows(segments, result, transcription)
    if not segments:
        text = listener().extract_transcript_body(transcript.read_text(encoding="utf-8"))
        from moc_podcast.evidence import paragraph_segments
        segments = paragraph_segments(text)
    rows = segments
    if not rows:
        raise ValueError("Transcript has no readable segments")
    directory = (output_dir or target.parent / "复盘").expanduser().resolve()
    page = directory / "复盘.html"
    reading = directory / "说话人阅读稿.txt"
    audio = local_audio(result, episode, audio_path)
    hashes = result.get("source_hashes") or {}
    for key, path in (("transcript", transcript), ("segments", Path(result["segments_path"]) if result.get("segments_path") else None)):
        if key in hashes and (path is None or listener().file_sha256(path) != hashes[key]):
            raise ValueError(f"Review evidence changed: {key}")
    title = str(episode.get("title") or transcript.stem)
    status = "时间轴已对齐" if aligned else "按段落引用，未确认音频时间轴"
    reading_lines = [title, status, "说话人沿用原稿标注，身份未确认时保留原状态。", ""]
    items = []
    for number, row in enumerate(rows, 1):
        speaker = speaker_label(row)
        text = str(row["text"]).strip()
        label = listener().format_transcript_timestamp(float(row["start"])) if aligned else f"段落 {number}"
        action = (f'<button type="button" data-time="{float(row["start"]):.3f}">{escape(label)}</button>'
                  if aligned and audio else f'<span class="time">{escape(label)}</span>')
        items.append(f'<li id="s{number}"><div>{action} <strong>{escape(speaker)}</strong></div><p>{escape(text)}</p></li>')
        reading_lines.extend((f"[{label}] {speaker}", text, ""))
    links = [(transcript, "转录原稿"), (reading, "说话人阅读稿")]
    if result.get("report_path") and Path(result["report_path"]).is_file():
        links.append((Path(result["report_path"]), "总结报告"))
    navigation = " ".join(f'<a href="{escape(local_link(path, directory), quote=True)}">{label}</a>'
                          for path, label in links)
    source = str(episode.get("url") or "")
    if source.startswith(("http://", "https://")) and not any(char.isspace() for char in source):
        navigation += f' <a href="{escape(source, quote=True)}">节目来源</a>'
    player = (f'<audio id="audio" controls preload="metadata" src="{escape(local_link(audio, directory), quote=True)}"></audio>'
              if audio else "<p>本地音频未找到。</p>")
    script = """
<script>
document.addEventListener("click", event => {
  const button = event.target.closest("button[data-time]");
  if (!button) return;
  const player = document.getElementById("audio");
  player.currentTime = Number(button.dataset.time);
  player.play().catch(() => {});
});
</script>""" if aligned and audio else ""
    document = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}｜播客复盘</title>
<style>
:root {{ color-scheme:light dark; font:17px/1.65 system-ui; }}
body {{ max-width:880px; padding:0 1.25rem 2rem; margin:auto; }}
header {{ padding:1rem 0; }} nav {{ display:flex; flex-wrap:wrap; gap:1rem; }}
audio {{ width:100%; margin:1rem 0; }} li {{ margin-bottom:1rem; padding-bottom:.3rem; }}
ol {{ padding-left:1.8rem; }} .time,button {{ margin-right:.45rem; font-variant-numeric:tabular-nums; }}
button {{ cursor:pointer; }} li p {{ white-space:pre-wrap; overflow-wrap:anywhere; }}
</style><body><header><h1>{escape(title)}</h1><nav>{navigation}</nav>{player}<p>{escape(status)}</p></header>
<main><ol>{''.join(items)}</ol></main>{script}</body></html>
"""
    protected = [target, transcript]
    for key in ("metadata_path", "segments_path", "personal_notes_path", "knowledge_path", "report_path"):
        if result.get(key):
            protected.append(Path(result[key]))
    if {page.resolve(), reading.resolve()} & {path.resolve() for path in protected}:
        raise ValueError("Review targets overlap the original episode files")
    atomic_write_text(reading, "\n".join(reading_lines))
    atomic_write_text(page, document)
    return {"ok": True, "html_path": str(page), "reading_path": str(reading),
            "audio_path": str(audio) if audio else None, "timestamp_navigation": bool(aligned and audio),
            "segments": len(rows)}

"""Local MLX Whisper ASR with bounded audio windows."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import time

from moc_podcast.asr import language_hint

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
CHUNK_SECONDS = 20 * 60
OVERLAP_SECONDS = 10


class MLXASRError(ValueError):
    """MLX could not produce a usable transcript."""


@dataclass(frozen=True)
class AudioWindow:
    start: float
    end: float
    core_start: float
    core_end: float


def supported_host() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def audio_windows(duration: float, chunk_seconds: int, overlap_seconds: int):
    if not math.isfinite(duration) or duration <= 0:
        raise MLXASRError("MLX requires a known audio duration")
    if chunk_seconds <= 0 or not 0 <= overlap_seconds < chunk_seconds:
        raise MLXASRError("Invalid MLX chunk or overlap settings")
    for start in range(0, math.ceil(duration), chunk_seconds):
        end = min(duration, start + chunk_seconds)
        yield AudioWindow(max(0, start - overlap_seconds), min(duration, end + overlap_seconds), start, end)


def slice_audio(source: Path, target: Path, window: AudioWindow) -> None:
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(window.start), "-i",
             str(source.resolve()), "-t", str(window.end - window.start), "-map", "0:a:0",
             "-ac", "1", "-ar", "16000", str(target)],
            capture_output=True, check=True, timeout=1800,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MLXASRError(f"MLX audio slicing failed ({type(exc).__name__})") from exc


def mlx_hints(title: str, guests: list[str], notes: str) -> str:
    """Take a short list of names or terms from episode metadata."""
    names = [str(guest) for guest in guests[:6]]
    terms = re.findall(r"《([^》\r\n]{2,28})》|\b([A-Z][A-Z0-9-]{2,19})\b", notes[:4000])
    entries = [title, *names, *(book or acronym for book, acronym in terms)]
    distinct = list(dict.fromkeys(entry.strip() for entry in entries if entry.strip()))
    return " / ".join(distinct[:12])[:240]


def clip_segments(result: dict, window: AudioWindow) -> list[dict]:
    rows = result.get("segments")
    if not isinstance(rows, list) or (not rows and str(result.get("text") or "").strip()):
        raise MLXASRError("MLX returned text without timestamped segments")
    segments = []
    previous_start = -1.0
    duration = window.end - window.start
    for row in rows:
        try:
            start, end = float(row["start"]), float(row["end"])
            text = row["text"].strip()
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise MLXASRError("MLX returned a malformed segment") from exc
        if not (math.isfinite(end) and previous_start <= start and 0 <= start < end
                and start < duration and end <= duration + 1.5):
            raise MLXASRError("MLX returned a segment outside its audio window")
        previous_start = start
        if text:
            segments.append({"start": window.start + start, "end": min(window.start + end, window.end),
                             "text": text})
    return segments


def merge_windows(clips) -> list[dict]:
    primary = []
    boundary = []
    for window, rows in clips:
        for row in rows:
            midpoint = (row["start"] + row["end"]) / 2
            target = primary if window.core_start <= midpoint < window.core_end else boundary
            target.append(row)
    # Keep boundary speech if the corresponding chunk did not cover that interval.
    for row in boundary:
        width = row["end"] - row["start"]
        if not any(min(row["end"], other["end"]) - max(row["start"], other["start"]) > width * 0.4
                   for other in primary):
            primary.append(row)
    output = []
    for row in sorted(primary, key=lambda segment: segment["start"]):
        folded = re.sub(r"\W+", "", row["text"].casefold())
        if folded and any(row["start"] < previous["end"]
                          and folded == re.sub(r"\W+", "", previous["text"].casefold())
                          for previous in output[-6:]):
            continue
        output.append({"start": round(row["start"], 3), "end": round(row["end"], 3), "text": row["text"]})
    return output


def transcribe(
    source: Path, *, duration: float, language: str | None = None, prompt: str = "",
    chunk_seconds: int = CHUNK_SECONDS, overlap_seconds: int = OVERLAP_SECONDS,
) -> dict:
    started = time.monotonic()
    if not supported_host():
        raise MLXASRError("MLX Whisper requires Apple Silicon and native arm64 Python")
    try:
        import mlx_whisper
    except (ImportError, OSError) as exc:
        raise MLXASRError("mlx-whisper runtime is unavailable") from exc

    model = os.environ.get("MLX_WHISPER_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    hint = language_hint(language)
    prompt = prompt if os.environ.get("MLX_ASR_HINTS", "1") != "0" else ""
    clips = []
    languages = []
    with tempfile.TemporaryDirectory(prefix="moc-mlx-") as tmp:
        for index, window in enumerate(audio_windows(duration, chunk_seconds, overlap_seconds)):
            clip = source
            if duration > chunk_seconds:
                clip = Path(tmp) / f"{index:04d}.wav"
                slice_audio(source, clip, window)
            try:
                result = mlx_whisper.transcribe(
                    str(clip), path_or_hf_repo=model, language=hint,
                    initial_prompt=prompt or None, condition_on_previous_text=False,
                    compression_ratio_threshold=2.4, logprob_threshold=-1.0,
                    no_speech_threshold=0.6, verbose=None,
                )
            except Exception as exc:
                raise MLXASRError(f"MLX inference failed: {type(exc).__name__}") from exc
            if not isinstance(result, dict):
                raise MLXASRError("MLX returned an invalid response")
            clips.append((window, clip_segments(result, window)))
            if result.get("language"):
                languages.append(str(result["language"]))
            if clip != source:
                clip.unlink(missing_ok=True)
    segments = merge_windows(clips)
    if not segments:
        raise MLXASRError("MLX returned no usable timed text")
    detected = list(dict.fromkeys(languages))
    elapsed = time.monotonic() - started
    return {
        "text": "\n".join(row["text"] for row in segments), "segments": segments,
        "language": hint or (detected[0] if len(detected) == 1 else "mixed" if detected else "unknown"),
        "model": f"mlx:{model}", "initial_prompt": prompt, "asr_provider": "mlx",
        "asr_diagnostics": {
            "chunks": len(clips), "language_detections": detected, "hotwords_used": bool(prompt),
            "elapsed_seconds": round(elapsed, 3), "real_time_factor": round(elapsed / duration, 4),
        },
    }

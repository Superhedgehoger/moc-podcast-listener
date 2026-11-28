"""Unified podcast and library commands."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4


def script_root() -> Path:
    package = Path(__file__).resolve().parent
    installed = package / "_legacy"
    return installed if installed.is_dir() else package.parent


def output_root(path=None):
    return Path(path or os.environ.get("OUTPUT_DIR") or Path.home() / "Documents" / "播客总结").expanduser().resolve()


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def doctor():
    from moc_podcast.mlx_asr import supported_host

    tools = {name: shutil.which(name) for name in ("ffmpeg", "ffprobe", "yt-dlp", "openclaw")}
    engines = {name: importlib.util.find_spec(name) is not None
               for name in ("funasr", "faster_whisper", "whisper", "silero_vad", "pyannote", "boto3", "mlx_whisper")}
    return {"manifest_version": 1, "ok": True, "python": sys.executable,
            "version": sys.version.split()[0], "tools": tools, "optional_modules": engines,
            "local_asr_available": any(engines[name] for name in ("funasr", "faster_whisper", "whisper"))
            or (supported_host() and engines["mlx_whisper"]),
            "mlx_host_supported": supported_host()}


def manifest(result):
    archive = result.get("shownotes_archive") or {}
    job = read_json(result.get("job_path") or "")
    episode = (job.get("checkpoints") or {}).get("episode") or {}
    quality = result.get("transcription_quality") or {}
    return {"manifest_version": 1, "ok": True, "job_id": result.get("job_id"),
            "episode_id": episode.get("id"), "title": episode.get("title"), "status": result.get("job_status"),
            "result_path": result.get("result_path"), "instruction_path": result.get("instruction_path"),
            "transcript": result.get("transcript_path"), "segments": result.get("segments_path"),
            "shownotes": archive.get("markdown_path"), "report": result.get("report_path"),
            "source": result.get("transcription_source"), "source_kind": result.get("transcription_source_kind"),
            "source_url": result.get("transcription_source_url"), "policy": result.get("transcript_policy"),
            "mode": result.get("workflow_mode"), "evidence_mode": result.get("evidence_mode"),
            "summary_state_path": str(Path(result["episode_dir"]) / "总结过程" / "state.json") if result.get("episode_dir") else None,
            "timestamp_aligned": result.get("timestamp_aligned"),
            "quality_score": quality.get("score"), "quality_reasons": quality.get("reasons", []),
            "audio_download_calls": result.get("audio_download_calls", 0), "asr_calls": result.get("asr_calls", 0),
            "asr_provider": result.get("asr_provider"), "asr_diagnostics": result.get("asr_diagnostics")}


def cli_parser():
    parser = argparse.ArgumentParser(prog="moc-podcast")
    parser.add_argument("--version", action="store_true")
    commands = parser.add_subparsers(dest="command")
    ingest = commands.add_parser("ingest", help="Resolve an episode and prepare its evidence")
    ingest.add_argument("input")
    ingest.add_argument("--mode", choices=("standard", "deep"), default="standard")
    ingest.add_argument("--deep", action="store_const", dest="mode", const="deep")
    ingest.add_argument("--force-asr", action="store_true")
    ingest.add_argument("--refresh", action="store_true")
    ingest.add_argument("--engine", choices=("sensevoice", "whisper", "stitch", "mlx"))
    ingest.add_argument("--model")
    ingest.add_argument("--job-id")
    resume = commands.add_parser("resume")
    resume.add_argument("job_id")
    verify = commands.add_parser("verify")
    verify.add_argument("target")
    verify.add_argument("--require-report", action="store_true")
    for command in (ingest, resume, verify):
        command.add_argument("--output-dir")
        command.add_argument("--json", action="store_true", help="Emit one JSON object (default)")
    commands.add_parser("doctor")
    review = commands.add_parser("review", help="Create a local review page and speaker reading copy")
    review.add_argument("result", help="Result JSON path or job ID")
    review.add_argument("--output-dir", help="Destination for review files")
    review.add_argument("--library-dir", help="Library root when resolving a job ID")
    review.add_argument("--audio", help="Local audio known to match this result")
    summary = commands.add_parser("summary")
    summary.add_argument("forward", nargs=argparse.REMAINDER)
    library = commands.add_parser("library")
    actions = library.add_subparsers(dest="action", required=True)
    search = actions.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--person", default="")
    search.add_argument("--tag", default="")
    search.add_argument("--limit", type=int, default=20)
    export = actions.add_parser("export")
    export.add_argument("format", choices=("all", "obsidian", "notion", "zotero", "notebooklm", "mcp"))
    export.add_argument("--export-dir")
    for name in ("init-subscriptions", "scan-subscriptions", "rebuild-index", "rebuild-knowledge-index"):
        actions.add_parser(name)
    backfill = actions.add_parser("backfill")
    backfill.add_argument("kind", choices=("dates", "shownotes-links"))
    backfill.add_argument("--apply", action="store_true")
    for action in actions.choices.values():
        action.add_argument("--output-dir")
    return parser


def run_transcription(options):
    command = options.command
    output = output_root(options.output_dir)
    job_id = getattr(options, "job_id", None)
    args = ["--output-dir", str(output)]
    if command == "ingest":
        job_id = job_id or f"ingest-{uuid4().hex[:16]}"
        args += ["--job-id", job_id, "--workflow-mode", options.mode]
        for name in ("engine", "model"):
            if value := getattr(options, name):
                args += [f"--{name}", value]
        if options.force_asr:
            args.append("--force-asr")
        if options.refresh:
            args.append("--refresh")
        args += ["--", options.input]
    elif command == "resume":
        if job_id == "latest":
            jobs = sorted((output / ".jobs").glob("*/job.json"), key=lambda path: path.stat().st_mtime)
            if jobs:
                job_id = jobs[-1].parent.name
        args += ["--resume", job_id]
    else:
        args += ["--verify", options.target]
        if options.require_report:
            args.append("--require-report")
    if job_id and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", job_id):
        return 2, {"manifest_version": 1, "ok": False, "error": "Invalid job ID"}
    with tempfile.TemporaryDirectory(prefix="moc-podcast-") as directory:
        target = Path(directory) / "result.json"
        process = subprocess.run([sys.executable, str(script_root() / "podcast-listener.py"), *args],
                                 stdout=sys.stderr, env={**os.environ, "RESULT_JSON": str(target)}, check=False)
        result = read_json(target)
    if result and command == "verify":
        return process.returncode, {"manifest_version": 1, **result}
    if result and process.returncode == 0:
        return 0, manifest(result)
    state = read_json(output / ".jobs" / job_id / "job.json") if job_id and job_id not in {".", ".."} else {}
    phases = state.get("phases") or []
    return process.returncode or 1, {
        "manifest_version": 1, "ok": False, "job_id": state.get("job_id"),
        "status": state.get("status", "failed"), "stage": phases[-1]["name"] if phases else None,
        "resumable": bool(state.get("job_id")), "error": state.get("error") or "Podcast command failed",
    }


def run_library(args):
    root = output_root(args.output_dir)
    if args.action == "search":
        script = "podcast-search.py"
        fields = ["--output-dir", str(root), "--json", "--limit", str(args.limit),
                  "--person", args.person, "--tag", args.tag, "--", args.query]
    elif args.action == "backfill":
        script = {"dates": "scripts/backfill_summary_dates.py",
                  "shownotes-links": "scripts/backfill_shownotes_links.py"}[args.kind]
        fields = [str(root), *(["--apply"] if args.apply else [])]
    else:
        script = "podcast-listener.py"
        fields = ["--output-dir", str(root), f"--{args.action}"]
        if args.action == "export":
            fields += [args.format]
            if args.export_dir:
                fields += ["--export-dir", args.export_dir]
    return subprocess.call([sys.executable, str(script_root() / script), *fields])


def main() -> int:
    parser = cli_parser()
    args = parser.parse_args()
    if args.version:
        return subprocess.call([sys.executable, str(script_root() / "podcast-listener.py"), "--version"])
    if args.command == "summary":
        return subprocess.call([sys.executable, str(script_root() / "podcast-summary.py"), *args.forward])
    if args.command == "library":
        return run_library(args)
    if args.command == "review":
        sys.path.insert(0, str(script_root()))
        from moc_podcast.review import render_review
        from summary_workflow import listener

        try:
            target, _ = listener().resolve_verify_target(output_root(args.library_dir), args.result)
            value = render_review(target, output_dir=Path(args.output_dir) if args.output_dir else None,
                                  audio_path=args.audio)
            code = 0
        except (OSError, KeyError, TypeError, ValueError) as exc:
            code, value = 1, {"ok": False, "error": str(exc)}
    elif args.command == "doctor":
        code, value = 0, doctor()
    elif args.command in {"ingest", "resume", "verify"}:
        code, value = run_transcription(args)
    else:
        parser.print_help()
        return 2
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

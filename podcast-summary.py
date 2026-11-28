#!/usr/bin/env python3
"""Compact coordinator commands; never starts inference in the current session."""
import argparse
import json
import sys

from summary_workflow import prepare, status, assemble, task_event, locate, read, validate_task
from refine_workflow import refine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "refine", "status", "assemble", "start", "fail", "locate", "check"))
    parser.add_argument("result", help="Absolute path to result.json (task.json for check)")
    parser.add_argument("--task")
    parser.add_argument("--evidence")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--reason", default="")
    parser.add_argument("--target-tokens", type=int, default=8000)
    parser.add_argument("--synthesis-tokens", type=int, default=24000)
    parser.add_argument("--model")
    parser.add_argument("--context-window", type=int, help="Model context window in tokens")
    parser.add_argument("--output-reserve", type=int, default=4096, help="Tokens reserved for output and host instructions")
    args = parser.parse_args()
    try:
        if args.command == "check":
            task = read(args.result)
            validate_task(task)
            value = {"ok": True, "task": task["id"]}
        elif args.command == "prepare":
            chunks = args.target_tokens
            synthesis = args.synthesis_tokens
            if args.context_window is not None:
                if args.output_reserve <= 0:
                    raise ValueError("Output reserve must be positive")
                available = args.context_window - args.output_reserve
                chunks, synthesis = min(chunks, available), min(synthesis, available)
            value = prepare(args.result, chunks, synthesis, args.model)
        elif args.command == "refine":
            if not args.task:
                parser.error("--task required")
            value = refine(args.result, args.task)
        elif args.command == "locate":
            if not args.evidence:
                parser.error("--evidence required")
            value = locate(args.result, args.evidence, args.offset, args.limit)
        elif args.command in {"start", "fail"}:
            if not args.task:
                parser.error("--task required")
            value = task_event(args.result, args.task, args.command, args.reason)
        else:
            value = {"status": status, "assemble": assemble}[args.command](args.result)
        print(json.dumps(value, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

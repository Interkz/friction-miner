"""CLI orchestration: scan once, cache judgments, render local artifacts."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from . import __version__
from .ingest import discover_sessions, parse_session, detect_episodes, merge_sessions
from .judge import judge_episodes, atomic_json
from .redact import redact


def date_argument(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected a date in YYYY-MM-DD format") from exc


def nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("Must be zero or greater")
    return number


def utc_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected an ISO timestamp, for example 2026-10-03T12:00:00Z") from exc


def parser():
    p = argparse.ArgumentParser(description="Find friction in local Claude Code and Codex sessions.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="Read sessions and write a self-contained local report")
    scan.add_argument("--sources", default="claude,codex", help="Comma-separated: claude,codex")
    scan.add_argument("--since", type=date_argument, help="Include events on/after this UTC date")
    scan.add_argument("--until", type=utc_timestamp, help="Snapshot cutoff (ISO timestamp); defaults to scan start. Reuse it for identical private/redacted scans.")
    scan.add_argument("--judge", choices=["codex", "claude", "none"], default="none",
                      help="none (default): offline rules only; codex/claude: opt-in provider-backed CLI judge")
    scan.add_argument("--max-judge", type=nonnegative, default=300, help="Hard cap on distinct episodes selected for AI judgment (default 300)")
    scan.add_argument("--batch-size", type=int, choices=range(15, 26), default=20, metavar="15-25")
    scan.add_argument("--cache-dir", type=Path, default=Path(".friction-cache"))
    scan.add_argument("--home", type=Path, help="Alternate transcript home (for exports or testing)")
    scan.add_argument("--redact", action="store_true", help="Mask common secrets and identifiers in all report files")
    scan.add_argument("--out", type=Path, required=True)
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    sources = list(dict.fromkeys(s.strip() for s in args.sources.split(",") if s.strip()))
    if not sources or any(s not in ("codex", "claude") for s in sources):
        p.error("--sources must contain claude and/or codex")
    args.out.mkdir(parents=True, exist_ok=True)
    cutoff = args.until or datetime.now(timezone.utc)
    data = {
        "schema_version": 1,
        "metadata": {"version": __version__, "generated_at": datetime.now(timezone.utc).isoformat(),
                     "sources": sources, "since": args.since, "judge_backend": args.judge,
                     "until": cutoff.isoformat(),
                     "max_judge": args.max_judge, "redacted": args.redact,
                     "selection": "Deterministic source/rule-stratified diagnostic sample, spread across sessions. Cause counts describe this sample, not overall prevalence.",
                     "warnings": [], "incomplete": True},
        "summary": {"sessions": 0, "human_turns": 0, "continue_count": 0, "source_sessions": {}, "session_details": []},
        "episodes": [],
    }
    files = discover_sessions(sources, args.home)
    if args.judge == "none":
        print("Offline mode: heuristic candidates only; no model calls or cause verdicts. "
              "An authenticated CLI (or API key configured in that CLI) plus "
              "--judge claude/codex enables the optional LLM judge.", flush=True)
    source_sessions = Counter()
    print(f"Reading {len(files)} transcript files", flush=True)
    parsed = []
    for i, (source, path) in enumerate(files):
        try:
            session = parse_session(path, source)
        except (OSError, ValueError) as exc:
            data["metadata"]["warnings"].append(f"Unreadable transcript {path}: {type(exc).__name__}")
            continue
        data["metadata"]["warnings"].extend(session.get("warnings", []))
        parsed.append(session)
        if (i + 1) % 200 == 0:
            print(f"Read {i + 1}/{len(files)} files", flush=True)
    for session in merge_sessions(parsed):
        source = session["source"]
        snapshot_turns = []
        for turn in session["turns"]:
            try:
                if not turn.get("timestamp") or utc_timestamp(turn["timestamp"]) <= cutoff:
                    snapshot_turns.append(turn)
            except argparse.ArgumentTypeError:
                data["metadata"]["warnings"].append(f"Invalid timestamp in {source} session {session['session_id']}; turn skipped")
        session["turns"] = snapshot_turns
        turns = [t for t in session["turns"] if not args.since or (t.get("timestamp", "") or "")[:10] >= args.since]
        if not turns:
            continue
        source_sessions[source] += 1
        humans = [t for t in turns if t["role"] == "user" and not t.get("inherited")]
        data["summary"]["human_turns"] += len(humans)
        data["summary"]["continue_count"] += sum(bool(re.fullmatch(r"\s*(?:please\s+)?continue[.!?\s]*", t["text"], re.I)) for t in humans)
        episodes = detect_episodes(session, args.since)
        data["episodes"].extend(episodes)
        data["summary"]["session_details"].append({
            "source": source, "session_id": session["session_id"], "project": session.get("project", "unknown"),
            "model": session.get("model") or "unknown", "timestamp": turns[0].get("timestamp"),
            "human_turns": len(humans), "candidate_count": len(episodes),
        })
    data["summary"]["source_sessions"] = dict(source_sessions)
    data["summary"]["sessions"] = sum(source_sessions.values())
    data["episodes"].sort(key=lambda e: (e.get("timestamp") or "", e["id"]))
    # A rules-only checkpoint survives interruption of a long judge invocation.
    atomic_json(args.out / "findings.json", redact(data) if args.redact else data)
    print(f"Found {len(data['episodes'])} candidates in {data['summary']['sessions']} sessions; {data['summary']['human_turns']} human turns", flush=True)
    stats = judge_episodes(data["episodes"], args.judge, args.max_judge, args.cache_dir,
                           args.batch_size, progress=lambda s: print(s, flush=True))
    data["metadata"]["judge_stats"] = stats
    data["metadata"]["incomplete"] = stats["failed"] > 0
    data["summary"]["candidates"] = len(data["episodes"])
    data["summary"]["judged"] = sum(e.get("judge") is not None for e in data["episodes"])
    data["summary"]["confirmed_friction"] = sum(bool((e.get("judge") or {}).get("is_friction")) for e in data["episodes"])
    if args.redact:
        data = redact(data)
    from .report import write_report
    write_report(data, args.out)
    print(json.dumps({**{k:v for k,v in data["summary"].items() if k != "session_details"}, "judge": stats, "out": str(args.out)}, ensure_ascii=True), flush=True)
    return 2 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

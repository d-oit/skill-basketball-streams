#!/usr/bin/env python3
"""source_ledger.py — auditable source lifecycle ledger (issue #149).

The runtime discovers YouTube channels and web sources during phase-0
evidence collection. Previously, a watched/approved channel was not
distinguishable from an approved source host, and neither automatically made
every video eligible for a calendar event. This module makes the source
lifecycle explicit and auditable:

  DISCOVERED       — seen in evidence, not yet reviewed
  PENDING_APPROVAL — proposed as a source lead, awaiting review
  APPROVED         — on the approved allow-list (config/sources.json)
  REJECTED         — reviewed and refused, with a reason code
  RETIRED          — previously approved, now known dead (config/retired-sources.json)

Key properties:
  * Deduplication is by stable YouTube channel ID, never by display name or
    handle spelling alone — a renamed handle does not produce a duplicate lead.
  * Approval is recorded with timestamp, evidence, and reviewer/source.
  * Channel-level approval does NOT bypass per-game free-access and territory
    checks — those remain separate gates in the planner.
  * Every transition is appended to an append-only JSONL ledger.

Usage:
    python3 scripts/source_ledger.py record --evidence .tmp/phase0-evidence.json --dest .tmp/telemetry
    python3 scripts/source_ledger.py summary --dest .tmp/telemetry --json
    python3 scripts/source_ledger.py approve --channel-id UC... --reviewer human --evidence-url https://...

Exit codes:
    0  PASS — the requested operation completed
    2  USAGE — bad arguments or unreadable input
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

try:  # direct CLI execution
    from youtube_live import is_allowed_handle, load_allowed_handles
except ImportError:
    from scripts.youtube_live import is_allowed_handle, load_allowed_handles  # type: ignore

# Source lifecycle states (issue #149).
STATE_DISCOVERED = "DISCOVERED"
STATE_PENDING_APPROVAL = "PENDING_APPROVAL"
STATE_APPROVED = "APPROVED"
STATE_REJECTED = "REJECTED"
STATE_RETIRED = "RETIRED"

VALID_STATES = frozenset({
    STATE_DISCOVERED,
    STATE_PENDING_APPROVAL,
    STATE_APPROVED,
    STATE_REJECTED,
    STATE_RETIRED,
})

LEDGER_FILENAME = "source-ledger.jsonl"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _channel_key(channel: dict) -> str:
    """Stable dedup key: channel ID preferred, handle as fallback."""
    channel_id = str(channel.get("channel_id") or "").strip()
    if channel_id:
        return f"youtube:{channel_id}"
    handle = str(channel.get("handle") or "").strip().lstrip("@").lower()
    return f"youtube:@{handle}" if handle else ""


def read_ledger(path: Path) -> list[dict]:
    """Read all entries from the append-only source ledger."""
    if not path.is_file():
        return []
    entries: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def latest_states(entries: list[dict]) -> dict[str, dict]:
    """The most recent state per source key."""
    states: dict[str, dict] = {}
    for entry in entries:
        key = str(entry.get("source_key") or "")
        if key:
            states[key] = entry
    return states


def record_discoveries(
    evidence: dict,
    ledger_path: Path,
    *,
    root: Path | str | None = None,
    now: str | None = None,
) -> dict:
    """Record source discoveries from phase-0 evidence into the ledger.

    Returns a summary dict with counts of new/known/pending sources.
    Dedup is by stable channel ID (issue #149 acceptance criterion).
    """
    timestamp = now or _now_iso()
    allowed_handles = load_allowed_handles(root)
    existing = read_ledger(ledger_path)
    known_keys = set(latest_states(existing).keys())

    new_entries: list[dict] = []
    counts = {
        "new_discoveries": 0,
        "already_known": 0,
        "approved_channels": 0,
        "pending_approval": 0,
    }

    youtube = evidence.get("youtube") or {}
    for channel in youtube.get("channels") or []:
        if not isinstance(channel, dict):
            continue
        handle = str(channel.get("handle") or "").strip().lstrip("@").lower()
        channel_id = str(channel.get("channel_id") or "").strip()
        key = _channel_key(channel)
        if not key:
            continue

        is_approved = bool(handle) and is_allowed_handle(
            f"https://www.youtube.com/@{handle}/live", allowed_handles
        )

        if key in known_keys:
            counts["already_known"] += 1
            continue

        if is_approved:
            state = STATE_APPROVED
            counts["approved_channels"] += 1
        else:
            state = STATE_DISCOVERED
            counts["new_discoveries"] += 1
            counts["pending_approval"] += 1

        entry = {
            "ts": timestamp,
            "source_key": key,
            "source_type": "youtube_channel",
            "channel_id": channel_id,
            "channel_handle": f"@{handle}" if handle else "",
            "canonical_url": f"https://www.youtube.com/@{handle}" if handle else "",
            "state": state,
            "reason": (
                "on approved allow-list" if is_approved
                else "discovered in phase-0 evidence, not on approved allow-list"
            ),
            "evidence_urls": [
                f"https://www.youtube.com/@{handle}/streams" if handle else "",
            ],
            "video_count": len(channel.get("videos") or []),
        }
        new_entries.append(entry)
        known_keys.add(key)

    if new_entries:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("a", encoding="utf-8") as handle:
            for entry in new_entries:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    counts["total_ledger_entries"] = len(existing) + len(new_entries)
    return counts


def record_approval(
    ledger_path: Path,
    *,
    source_key: str,
    reviewer: str,
    evidence_url: str,
    now: str | None = None,
) -> dict:
    """Record an auditable approval action (issue #149)."""
    entry = {
        "ts": now or _now_iso(),
        "source_key": source_key,
        "state": STATE_APPROVED,
        "reason": "manually approved",
        "reviewer": reviewer,
        "evidence_urls": [evidence_url] if evidence_url else [],
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def record_rejection(
    ledger_path: Path,
    *,
    source_key: str,
    reason_code: str,
    reviewer: str,
    now: str | None = None,
) -> dict:
    """Record an auditable rejection with a stable reason code."""
    entry = {
        "ts": now or _now_iso(),
        "source_key": source_key,
        "state": STATE_REJECTED,
        "reason": reason_code,
        "reviewer": reviewer,
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def summarize(ledger_path: Path) -> dict:
    """Summarize the ledger by current state (issue #149 run summary)."""
    entries = read_ledger(ledger_path)
    states = latest_states(entries)
    by_state: dict[str, int] = {}
    pending: list[dict] = []
    for entry in states.values():
        state = str(entry.get("state") or "UNKNOWN")
        by_state[state] = by_state.get(state, 0) + 1
        if state in (STATE_DISCOVERED, STATE_PENDING_APPROVAL):
            pending.append(entry)
    return {
        "total_sources": len(states),
        "by_state": by_state,
        "pending_approval": pending,
        "total_ledger_entries": len(entries),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Auditable source lifecycle ledger (issue #149).",
    )
    sub = parser.add_subparsers(dest="mode", required=True)

    record = sub.add_parser("record", help="record discoveries from phase-0 evidence")
    record.add_argument("--evidence", required=True, help="phase-0 evidence JSON")
    record.add_argument("--dest", required=True, help="directory for source-ledger.jsonl")
    record.add_argument("--root", default=".", help="repo root for config/sources.json")
    record.add_argument("--now", help="ISO-8601 override (for tests)")
    record.add_argument("--json", action="store_true")

    approve = sub.add_parser("approve", help="record an approval action")
    approve.add_argument("--dest", required=True, help="directory for source-ledger.jsonl")
    approve.add_argument("--source-key", required=True)
    approve.add_argument("--reviewer", required=True)
    approve.add_argument("--evidence-url", default="")
    approve.add_argument("--now", help="ISO-8601 override (for tests)")

    reject = sub.add_parser("reject", help="record a rejection action")
    reject.add_argument("--dest", required=True, help="directory for source-ledger.jsonl")
    reject.add_argument("--source-key", required=True)
    reject.add_argument("--reason-code", required=True)
    reject.add_argument("--reviewer", required=True)
    reject.add_argument("--now", help="ISO-8601 override (for tests)")

    summary = sub.add_parser("summary", help="summarize the ledger")
    summary.add_argument("--dest", required=True, help="directory containing source-ledger.jsonl")
    summary.add_argument("--json", action="store_true")

    args = parser.parse_args()

    if args.mode == "record":
        evidence_path = Path(args.evidence)
        try:
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"FAIL: source_ledger: {evidence_path}: {exc}", file=sys.stderr)
            return 2
        ledger_path = Path(args.dest) / LEDGER_FILENAME
        counts = record_discoveries(
            evidence, ledger_path, root=args.root, now=args.now,
        )
        if args.json:
            print(json.dumps(counts, indent=2))
        else:
            print(
                f"OK: source_ledger: {counts['new_discoveries']} new, "
                f"{counts['already_known']} known, "
                f"{counts['approved_channels']} approved, "
                f"{counts['pending_approval']} pending approval"
            )
        return 0

    if args.mode == "approve":
        ledger_path = Path(args.dest) / LEDGER_FILENAME
        entry = record_approval(
            ledger_path,
            source_key=args.source_key,
            reviewer=args.reviewer,
            evidence_url=args.evidence_url,
            now=args.now,
        )
        print(f"OK: source_ledger: approved {args.source_key} by {args.reviewer}")
        return 0

    if args.mode == "reject":
        ledger_path = Path(args.dest) / LEDGER_FILENAME
        entry = record_rejection(
            ledger_path,
            source_key=args.source_key,
            reason_code=args.reason_code,
            reviewer=args.reviewer,
            now=args.now,
        )
        print(f"OK: source_ledger: rejected {args.source_key}: {args.reason_code}")
        return 0

    if args.mode == "summary":
        ledger_path = Path(args.dest) / LEDGER_FILENAME
        result = summarize(ledger_path)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"OK: source_ledger: {result['total_sources']} sources tracked")
            for state, count in sorted(result["by_state"].items()):
                print(f"  {state}: {count}")
            if result["pending_approval"]:
                print(f"  Pending approval: {len(result['pending_approval'])}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

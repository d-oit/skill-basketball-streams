#!/usr/bin/env python3
"""decision_report.py — machine-readable run decision report (issue #150).

Every runtime run emits a concise, machine-readable decision report that makes
the entire decision chain visible: from discovered videos through candidate
extraction, source approval, eligibility validation, duplicate lookup, event
planning, and calendar upsert.

Terminal outcome states:
  SUCCESS_CREATED          — at least one calendar event was created/updated
  SUCCESS_NO_ELIGIBLE_EVENTS — run completed, no eligible events found
  SUCCESS_DRY_RUN          — dry-run completed, events planned but not written
  PARTIAL_LLM_FAILURE      — LLM stage failed, deterministic candidates used
  FAILED_EXTRACTION        — no candidates could be extracted from any source
  FAILED_CALENDAR_WRITE    — calendar API write failed
  CANCELLED                — run was cancelled/timed out

Usage:
    python3 scripts/decision_report.py --dest .tmp --out .tmp/decision-report.json
    python3 scripts/decision_report.py --dest .tmp --json

Exit codes:
    0  PASS — report generated
    2  USAGE — bad arguments
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# Terminal outcome states (issue #150).
OUTCOME_SUCCESS_CREATED = "SUCCESS_CREATED"
OUTCOME_SUCCESS_NO_ELIGIBLE = "SUCCESS_NO_ELIGIBLE_EVENTS"
OUTCOME_SUCCESS_DRY_RUN = "SUCCESS_DRY_RUN"
OUTCOME_PARTIAL_LLM_FAILURE = "PARTIAL_LLM_FAILURE"
OUTCOME_FAILED_EXTRACTION = "FAILED_EXTRACTION"
OUTCOME_FAILED_CALENDAR_WRITE = "FAILED_CALENDAR_WRITE"
OUTCOME_CANCELLED = "CANCELLED"


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def build_report(dest: Path) -> dict:
    """Build a decision report from the artifacts in `dest`.

    Reads whatever artifacts exist and computes counts and the terminal
    outcome. Missing artifacts are treated as zero, not as errors — the
    report's job is to make absence visible, not to fail on it.
    """
    dest = Path(dest)

    # Phase-0 evidence.
    evidence = _read_json(dest / "phase0-evidence.json") or {}
    youtube_channels = (evidence.get("youtube") or {}).get("channels") or []
    videos_discovered = sum(
        len(ch.get("videos") or []) for ch in youtube_channels if isinstance(ch, dict)
    )
    sporteurope_games = len((evidence.get("sporteurope") or {}).get("games") or [])
    videos_discovered += sporteurope_games

    # Deterministic extraction results.
    det_extract = _read_json(dest / "candidates-deterministic.json") or {}
    det_candidates = det_extract.get("candidates") or []
    det_rejected = det_extract.get("rejected") or []
    det_source_leads = det_extract.get("source_leads") or []

    # LLM extraction results.
    llm_candidates_path = dest / "candidates.json"
    llm_extract = _read_json(llm_candidates_path) or {}
    llm_candidates = llm_extract.get("candidates") or []

    # Agent telemetry (issue #148).
    agent_telemetry = _read_json(dest / "agent-telemetry.json") or {}
    agent_outcome = agent_telemetry.get("outcome", "")
    agent_attempts = agent_telemetry.get("attempts") or []
    llm_failed = bool(agent_outcome) and agent_outcome != "SUCCESS"

    # Merged candidates (deterministic + LLM, deduped by game_key).
    seen_keys: set[str] = set()
    merged_candidates: list[dict] = []
    for cand in det_candidates + llm_candidates:
        if not isinstance(cand, dict):
            continue
        key = str(cand.get("game_key") or "")
        if key and key in seen_keys:
            continue
        if key:
            seen_keys.add(key)
        merged_candidates.append(cand)

    # Source ledger summary (issue #149).
    source_ledger_path = dest / "source-ledger.jsonl"
    source_entries = _read_jsonl(source_ledger_path)
    source_states: dict[str, dict] = {}
    for entry in source_entries:
        key = str(entry.get("source_key") or "")
        if key:
            source_states[key] = entry
    pending_sources = sum(
        1 for e in source_states.values()
        if e.get("state") in ("DISCOVERED", "PENDING_APPROVAL")
    )

    # Plan results.
    plan = _read_json(dest / "plan.json") or {}
    plan_rows = plan.get("plan") or []
    plan_summary = plan.get("summary") or {}
    planned_creates = plan_summary.get("create", 0)
    planned_updates = plan_summary.get("update", 0)
    planned_skips = plan_summary.get("skip", 0)
    planned_unchanged = plan_summary.get("unchanged", 0)

    # Duplicate detection: count skip rows that mention duplicate/existing.
    duplicates = sum(
        1 for row in plan_rows
        if isinstance(row, dict) and (
            "duplicate" in str(row.get("reason") or "").lower()
            or "already exists" in str(row.get("reason") or "").lower()
            or "verified event exists" in str(row.get("reason") or "").lower()
        )
    )

    # Apply results.
    applied = _read_json(dest / "applied.json") or {}
    applied_rows = applied.get("applied") or applied.get("results") or []
    created_events = sum(
        1 for row in applied_rows
        if isinstance(row, dict) and row.get("action") in ("create", "created")
    )
    updated_events = sum(
        1 for row in applied_rows
        if isinstance(row, dict) and row.get("action") in ("update", "updated")
    )
    calendar_errors = sum(
        1 for row in applied_rows
        if isinstance(row, dict) and row.get("error")
    )

    # Write mode.
    write_mode = _read_json(dest / "write-mode.json") or {}
    dry_run = write_mode.get("dry_run", True)

    # Rejected candidates by reason (from both deterministic and planner).
    rejected_by_reason: dict[str, int] = {}
    for row in det_rejected:
        if isinstance(row, dict):
            code = str(row.get("reason_code") or "unknown")
            rejected_by_reason[code] = rejected_by_reason.get(code, 0) + 1
    for row in plan_rows:
        if isinstance(row, dict):
            reason = str(row.get("reason") or "")
            if reason and row.get("action") == "skip":
                # Normalize planner skip reasons into stable codes.
                code = _normalize_planner_reason(reason)
                rejected_by_reason[code] = rejected_by_reason.get(code, 0) + 1

    # Determine terminal outcome.
    outcome = _determine_outcome(
        agent_outcome=agent_outcome,
        llm_failed=llm_failed,
        merged_count=len(merged_candidates),
        dry_run=dry_run,
        created=created_events,
        updated=updated_events,
        calendar_errors=calendar_errors,
        planned_creates=planned_creates,
        planned_updates=planned_updates,
        has_evidence=bool(evidence),
        has_extraction=bool(det_extract) or bool(llm_extract),
    )

    return {
        "report_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "outcome": outcome,
        "counts": {
            "videos_discovered": videos_discovered,
            "candidates_deterministic": len(det_candidates),
            "candidates_llm": len(llm_candidates),
            "candidates_merged": len(merged_candidates),
            "candidates_rejected": len(det_rejected),
            "rejected_by_reason": rejected_by_reason,
            "source_leads": len(det_source_leads),
            "pending_source_approvals": pending_sources,
            "duplicates": duplicates,
            "planned_creates": planned_creates,
            "planned_updates": planned_updates,
            "planned_skips": planned_skips,
            "planned_unchanged": planned_unchanged,
            "dry_run_planned_events": (planned_creates + planned_updates) if dry_run else 0,
            "created_events": created_events,
            "updated_events": updated_events,
            "calendar_write_errors": calendar_errors,
        },
        "stages": {
            "phase0_evidence": {
                "status": "completed" if evidence else "missing",
                "videos_discovered": videos_discovered,
            },
            "deterministic_extraction": {
                "status": "completed" if det_extract else "missing",
                "candidates": len(det_candidates),
                "rejected": len(det_rejected),
            },
            "llm_agent": {
                "status": agent_outcome or "not_run",
                "attempts": len(agent_attempts),
                "candidates": len(llm_candidates),
            },
            "source_approval": {
                "status": "completed" if source_entries else "missing",
                "pending": pending_sources,
            },
            "planning": {
                "status": "completed" if plan else "missing",
                "creates": planned_creates,
                "updates": planned_updates,
                "skips": planned_skips,
            },
            "calendar_write": {
                "status": (
                    "missing" if not applied and not plan
                    else ("dry_run" if dry_run
                    else ("failed" if calendar_errors else "completed"))
                ),
                "created": created_events,
                "updated": updated_events,
                "errors": calendar_errors,
            },
        },
        "dry_run": dry_run,
    }


def _normalize_planner_reason(reason: str) -> str:
    """Map a planner skip reason to a stable machine-readable code."""
    lower = reason.lower()
    if "duplicate" in lower or "already exists" in lower or "verified event" in lower:
        return "rejected_duplicate"
    if "prob" in lower:
        return "rejected_prob_excluded"
    if "start" in lower and ("not after" in lower or "before now" in lower):
        return "rejected_start_not_future"
    if "beyond" in lower or "window" in lower:
        return "rejected_outside_window"
    if "free access" in lower or "free_confirmed" in lower:
        return "rejected_free_not_confirmed"
    if "live" in lower and "confirmed" in lower:
        return "rejected_live_not_confirmed"
    if "paid" in lower:
        return "rejected_paid"
    if "sourcereference" in lower or "source reference" in lower:
        return "rejected_no_source_reference"
    if "direct" in lower and "url" in lower:
        return "rejected_no_direct_link"
    if "validationtimestamp" in lower or "validation timestamp" in lower:
        return "rejected_bad_validation_timestamp"
    if "validationnotes" in lower or "validation notes" in lower:
        return "rejected_no_validation_notes"
    if "audit" in lower and "wrong" in lower:
        return "rejected_audit_wrong"
    if "access" in lower:
        return "rejected_access_not_free"
    return "rejected_other"


def _determine_outcome(
    *,
    agent_outcome: str,
    llm_failed: bool,
    merged_count: int,
    dry_run: bool,
    created: int,
    updated: int,
    calendar_errors: int,
    planned_creates: int,
    planned_updates: int,
    has_evidence: bool,
    has_extraction: bool,
) -> str:
    """Determine the terminal outcome code for the run."""
    if agent_outcome in ("FAILED_BUDGET_EXHAUSTED",) or "CANCELLED" in agent_outcome.upper():
        return OUTCOME_CANCELLED
    if calendar_errors > 0:
        return OUTCOME_FAILED_CALENDAR_WRITE
    if created > 0 or updated > 0:
        return OUTCOME_SUCCESS_CREATED
    if dry_run and (planned_creates > 0 or planned_updates > 0):
        return OUTCOME_SUCCESS_DRY_RUN
    if llm_failed and merged_count > 0:
        return OUTCOME_PARTIAL_LLM_FAILURE
    # FAILED_EXTRACTION only when there was evidence to extract from but
    # zero candidates emerged. An empty run (no evidence at all) is a
    # legitimate no-eligible-events day, not an extraction failure.
    if has_evidence and has_extraction and merged_count == 0:
        return OUTCOME_FAILED_EXTRACTION
    return OUTCOME_SUCCESS_NO_ELIGIBLE


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate a machine-readable run decision report (issue #150).",
    )
    parser.add_argument("--dest", required=True, help="directory containing run artifacts")
    parser.add_argument("--out", help="write report JSON here")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--markdown", action="store_true", help="emit markdown summary")
    args = parser.parse_args()

    report = build_report(Path(args.dest))

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"OK: decision_report: wrote report to {target}", file=sys.stderr)

    if args.markdown:
        print(_render_markdown(report))
    elif args.json:
        print(json.dumps(report, indent=2))
    else:
        counts = report["counts"]
        print(f"OK: decision_report: outcome={report['outcome']}")
        print(f"  discovered={counts['videos_discovered']} "
              f"candidates={counts['candidates_merged']} "
              f"rejected={counts['candidates_rejected']} "
              f"created={counts['created_events']} "
              f"errors={counts['calendar_write_errors']}")
    return 0


def _render_markdown(report: dict) -> str:
    """Render the decision report as a markdown job summary."""
    counts = report["counts"]
    stages = report["stages"]
    lines = [
        "## Run decision report",
        "",
        f"**Outcome:** `{report['outcome']}`",
        f"**Dry run:** {report['dry_run']}",
        "",
        "### Pipeline counts",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Videos discovered | {counts['videos_discovered']} |",
        f"| Candidates (deterministic) | {counts['candidates_deterministic']} |",
        f"| Candidates (LLM) | {counts['candidates_llm']} |",
        f"| Candidates (merged) | {counts['candidates_merged']} |",
        f"| Candidates rejected | {counts['candidates_rejected']} |",
        f"| Source leads | {counts['source_leads']} |",
        f"| Pending source approvals | {counts['pending_source_approvals']} |",
        f"| Duplicates | {counts['duplicates']} |",
        f"| Planned creates | {counts['planned_creates']} |",
        f"| Planned updates | {counts['planned_updates']} |",
        f"| Created events | {counts['created_events']} |",
        f"| Updated events | {counts['updated_events']} |",
        f"| Calendar write errors | {counts['calendar_write_errors']} |",
        "",
        "### Stage status",
        "",
        "| Stage | Status |",
        "|---|---|",
    ]
    for name, stage in stages.items():
        lines.append(f"| {name} | {stage['status']} |")
    if counts["rejected_by_reason"]:
        lines.extend([
            "",
            "### Rejection reasons",
            "",
            "| Reason code | Count |",
            "|---|---:|",
        ])
        for code, count in sorted(counts["rejected_by_reason"].items()):
            lines.append(f"| `{code}` | {count} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())

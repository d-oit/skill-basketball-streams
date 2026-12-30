"""Tests for source_ledger.py (issue #149) and decision_report.py (issue #150).

Issue #149: auditable source lifecycle — explicit states, dedup by channel ID,
approval recorded with timestamp/evidence/reviewer, per-game checks separate.

Issue #150: machine-readable decision report — counts at every stage, terminal
outcome states, traceability from video to calendar event.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.source_ledger import (
    STATE_APPROVED,
    STATE_DISCOVERED,
    STATE_PENDING_APPROVAL,
    STATE_REJECTED,
    latest_states,
    read_ledger,
    record_approval,
    record_discoveries,
    record_rejection,
    summarize,
)
from scripts.decision_report import (
    OUTCOME_CANCELLED,
    OUTCOME_FAILED_CALENDAR_WRITE,
    OUTCOME_PARTIAL_LLM_FAILURE,
    OUTCOME_SUCCESS_CREATED,
    OUTCOME_SUCCESS_DRY_RUN,
    OUTCOME_SUCCESS_NO_ELIGIBLE,
    build_report,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _evidence(channels: list[dict]) -> dict:
    return {
        "recorded_at": "2026-11-12T07:45:00+00:00",
        "youtube": {"channels": channels},
        "magenta_arena": {"games": []},
        "sporteurope": {"games": []},
    }


def _channel(handle: str, channel_id: str, video_count: int = 1) -> dict:
    return {
        "handle": handle,
        "channel_id": channel_id,
        "videos": [
            {
                "url": f"https://www.youtube.com/watch?v=vid{i:09d}",
                "video_id": f"vid{i:09d}",
                "title": f"Team A v Team B (game {i})",
                "scheduled_start": "2026-11-13T16:30:00+00:00",
                "is_live_now": False,
            }
            for i in range(video_count)
        ],
    }


class TestSourceLedgerDiscovery:
    def test_approved_channel_recorded_as_approved(self, tmp_path):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw"),
        ])
        ledger = tmp_path / "source-ledger.jsonl"
        counts = record_discoveries(evidence, ledger, root=REPO_ROOT)
        assert counts["approved_channels"] == 1
        assert counts["new_discoveries"] == 0
        entries = read_ledger(ledger)
        assert len(entries) == 1
        assert entries[0]["state"] == STATE_APPROVED

    def test_unapproved_channel_recorded_as_discovered(self, tmp_path):
        evidence = _evidence([
            _channel("newleague", "UCNEWLEAGUE123456789012"),
        ])
        ledger = tmp_path / "source-ledger.jsonl"
        counts = record_discoveries(evidence, ledger, root=REPO_ROOT)
        assert counts["new_discoveries"] == 1
        assert counts["pending_approval"] == 1
        entries = read_ledger(ledger)
        assert entries[0]["state"] == STATE_DISCOVERED

    def test_dedup_by_channel_id_not_handle(self, tmp_path):
        """A renamed handle with the same channel ID is not a duplicate lead."""
        evidence = _evidence([
            _channel("oldname", "UCSAMEID12345678901234"),
            _channel("newname", "UCSAMEID12345678901234"),
        ])
        ledger = tmp_path / "source-ledger.jsonl"
        counts = record_discoveries(evidence, ledger, root=REPO_ROOT)
        assert counts["new_discoveries"] == 1, (
            "same channel_id must dedup even when handle spelling changes"
        )

    def test_second_run_no_duplicate_entries(self, tmp_path):
        evidence = _evidence([
            _channel("newleague", "UCNEWLEAGUE123456789012"),
        ])
        ledger = tmp_path / "source-ledger.jsonl"
        record_discoveries(evidence, ledger, root=REPO_ROOT)
        counts = record_discoveries(evidence, ledger, root=REPO_ROOT)
        assert counts["new_discoveries"] == 0
        assert counts["already_known"] == 1
        assert len(read_ledger(ledger)) == 1


class TestSourceLedgerApproval:
    def test_approval_records_reviewer_and_evidence(self, tmp_path):
        ledger = tmp_path / "source-ledger.jsonl"
        entry = record_approval(
            ledger,
            source_key="youtube:UCNEWLEAGUE123456789012",
            reviewer="d-oit",
            evidence_url="https://example.com/official-announcement",
            now="2026-11-12T08:00:00+00:00",
        )
        assert entry["state"] == STATE_APPROVED
        assert entry["reviewer"] == "d-oit"
        assert entry["evidence_urls"] == ["https://example.com/official-announcement"]
        assert entry["ts"] == "2026-11-12T08:00:00+00:00"

    def test_rejection_records_reason_code(self, tmp_path):
        ledger = tmp_path / "source-ledger.jsonl"
        entry = record_rejection(
            ledger,
            source_key="youtube:UCBADCHANNEL123456789",
            reason_code="paid_content_only",
            reviewer="d-oit",
        )
        assert entry["state"] == STATE_REJECTED
        assert entry["reason"] == "paid_content_only"

    def test_latest_state_reflects_most_recent_transition(self, tmp_path):
        ledger = tmp_path / "source-ledger.jsonl"
        evidence = _evidence([_channel("newleague", "UCNEWLEAGUE123456789012")])
        record_discoveries(evidence, ledger, root=REPO_ROOT)
        record_approval(
            ledger,
            source_key="youtube:UCNEWLEAGUE123456789012",
            reviewer="d-oit",
            evidence_url="https://example.com",
        )
        states = latest_states(read_ledger(ledger))
        assert states["youtube:UCNEWLEAGUE123456789012"]["state"] == STATE_APPROVED


class TestSourceLedgerSummary:
    def test_summary_separates_states(self, tmp_path):
        ledger = tmp_path / "source-ledger.jsonl"
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw"),  # approved
            _channel("newleague", "UCNEWLEAGUE123456789012"),   # discovered
            _channel("another", "UCANOTHER1234567890123"),       # discovered
        ])
        record_discoveries(evidence, ledger, root=REPO_ROOT)
        result = summarize(ledger)
        assert result["total_sources"] == 3
        assert result["by_state"].get(STATE_APPROVED, 0) == 1
        assert result["by_state"].get(STATE_DISCOVERED, 0) == 2
        assert len(result["pending_approval"]) == 2

    def test_empty_ledger_summary(self, tmp_path):
        ledger = tmp_path / "source-ledger.jsonl"
        result = summarize(ledger)
        assert result["total_sources"] == 0
        assert result["by_state"] == {}
        assert result["pending_approval"] == []


class TestDecisionReport:
    def test_empty_dest_produces_no_eligible_outcome(self, tmp_path):
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_SUCCESS_NO_ELIGIBLE
        assert report["counts"]["videos_discovered"] == 0
        assert report["counts"]["candidates_merged"] == 0

    def test_success_created_outcome(self, tmp_path):
        (tmp_path / "phase0-evidence.json").write_text(json.dumps({
            "recorded_at": "2026-11-12T07:45:00+00:00",
            "youtube": {"channels": [
                {"handle": "enbleague", "channel_id": "UC1", "videos": [
                    {"url": "https://youtube.com/watch?v=abc", "video_id": "abc",
                     "title": "A v B", "scheduled_start": "2026-11-13T16:30:00+00:00",
                     "is_live_now": False},
                ]},
            ]},
            "sporteurope": {"games": []},
        }))
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [{"game_key": "k1", "league": "ENBL"}],
            "rejected": [],
            "source_leads": [],
        }))
        (tmp_path / "plan.json").write_text(json.dumps({
            "plan": [{"action": "create", "game_key": "k1"}],
            "summary": {"create": 1, "update": 0, "skip": 0, "unchanged": 0},
        }))
        (tmp_path / "applied.json").write_text(json.dumps({
            "dry_run": False,
            "created": 1,
            "updated": 0,
            "failed": [],
        }))
        (tmp_path / "write-mode.json").write_text(json.dumps({"dry_run": False}))
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_SUCCESS_CREATED
        assert report["counts"]["created_events"] == 1
        assert report["counts"]["videos_discovered"] == 1

    def test_dry_run_applied_counters_are_not_created_events(self, tmp_path):
        (tmp_path / "plan.json").write_text(json.dumps({
            "plan": [{"action": "create", "game_key": "k1"}],
            "summary": {"create": 1, "update": 0, "skip": 0, "unchanged": 0},
        }))
        (tmp_path / "applied.json").write_text(json.dumps({
            "dry_run": True,
            "created": 1,
            "updated": 0,
            "failed": [],
        }))
        (tmp_path / "write-mode.json").write_text(json.dumps({"dry_run": True}))
        report = build_report(tmp_path)
        assert report["counts"]["created_events"] == 0
        assert report["counts"]["dry_run_planned_events"] == 1
        assert report["outcome"] == OUTCOME_SUCCESS_DRY_RUN
        assert report["stages"]["calendar_write"]["status"] == "dry_run"

    def test_dry_run_outcome(self, tmp_path):
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [{"game_key": "k1"}],
            "rejected": [],
            "source_leads": [],
        }))
        (tmp_path / "plan.json").write_text(json.dumps({
            "plan": [{"action": "create", "game_key": "k1"}],
            "summary": {"create": 1, "update": 0, "skip": 0, "unchanged": 0},
        }))
        (tmp_path / "write-mode.json").write_text(json.dumps({"dry_run": True}))
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_SUCCESS_DRY_RUN
        assert report["counts"]["dry_run_planned_events"] == 1

    def test_partial_llm_failure_outcome(self, tmp_path):
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [{"game_key": "k1"}],
            "rejected": [],
            "source_leads": [],
        }))
        (tmp_path / "agent-telemetry.json").write_text(json.dumps({
            "outcome": "FAILED_TIMEOUT",
            "attempts": [
                {"attempt": 1, "model": "m1", "outcome": "FAILED_TIMEOUT"},
                {"attempt": 2, "model": "m2", "outcome": "FAILED_STALL"},
            ],
        }))
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_PARTIAL_LLM_FAILURE
        assert report["stages"]["llm_agent"]["status"] == "FAILED_TIMEOUT"
        assert report["stages"]["llm_agent"]["attempts"] == 2

    def test_calendar_write_failure_outcome(self, tmp_path):
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [{"game_key": "k1"}],
            "rejected": [],
            "source_leads": [],
        }))
        (tmp_path / "plan.json").write_text(json.dumps({
            "plan": [{"action": "create", "game_key": "k1"}],
            "summary": {"create": 1, "update": 0, "skip": 0, "unchanged": 0},
        }))
        (tmp_path / "applied.json").write_text(json.dumps({
            "dry_run": False,
            "created": 0,
            "updated": 0,
            "failed": [{"game_key": "k1", "reason": "API 403"}],
        }))
        (tmp_path / "write-mode.json").write_text(json.dumps({"dry_run": False}))
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_FAILED_CALENDAR_WRITE
        assert report["counts"]["calendar_write_errors"] == 1

    def test_cancelled_outcome(self, tmp_path):
        (tmp_path / "agent-telemetry.json").write_text(json.dumps({
            "outcome": "FAILED_BUDGET_EXHAUSTED",
            "attempts": [],
        }))
        report = build_report(tmp_path)
        assert report["outcome"] == OUTCOME_CANCELLED

    def test_rejected_by_reason_counts(self, tmp_path):
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [],
            "rejected": [
                {"reason_code": "rejected_not_a_game", "title": "Press Conference"},
                {"reason_code": "rejected_not_a_game", "title": "Highlights"},
                {"reason_code": "rejected_no_two_teams", "title": "Single Team"},
            ],
            "source_leads": [],
        }))
        report = build_report(tmp_path)
        reasons = report["counts"]["rejected_by_reason"]
        assert reasons["rejected_not_a_game"] == 2
        assert reasons["rejected_no_two_teams"] == 1

    def test_stage_statuses_reflect_artifact_presence(self, tmp_path):
        (tmp_path / "phase0-evidence.json").write_text(json.dumps({
            "youtube": {"channels": []},
            "sporteurope": {"games": []},
        }))
        (tmp_path / "candidates-deterministic.json").write_text(json.dumps({
            "candidates": [], "rejected": [], "source_leads": [],
        }))
        report = build_report(tmp_path)
        assert report["stages"]["phase0_evidence"]["status"] == "completed"
        assert report["stages"]["deterministic_extraction"]["status"] == "completed"
        assert report["stages"]["llm_agent"]["status"] == "not_run"
        assert report["stages"]["planning"]["status"] == "missing"
        assert report["stages"]["calendar_write"]["status"] == "missing"

    def test_source_ledger_integration(self, tmp_path):
        ledger_entries = [
            {"source_key": "youtube:UC1", "state": "APPROVED"},
            {"source_key": "youtube:UC2", "state": "DISCOVERED"},
            {"source_key": "youtube:UC3", "state": "PENDING_APPROVAL"},
        ]
        (tmp_path / "source-ledger.jsonl").write_text(
            "\n".join(json.dumps(e) for e in ledger_entries) + "\n"
        )
        report = build_report(tmp_path)
        assert report["counts"]["pending_source_approvals"] == 2


class TestAgentGuardTelemetry:
    def test_classify_outcome_maps_reasons(self):
        from scripts.agent_guard import _classify_outcome
        assert _classify_outcome("", 0) == "SUCCESS"
        assert _classify_outcome("timed out after 100s", 0) == "FAILED_TIMEOUT"
        assert _classify_outcome("silent for 180s (0 bytes)", 0) == "FAILED_STALL"
        assert _classify_outcome("stalled for 180s (100 bytes)", 100) == "FAILED_STALL"
        assert _classify_outcome("could not start: FileNotFoundError", 0) == "FAILED_START"
        assert _classify_outcome("produced no output (exit 0)", 0) == "FAILED_NO_OUTPUT"
        assert _classify_outcome("exited 1 (500 bytes)", 500) == "FAILED_EXIT"
        assert _classify_outcome("total budget of 2400s exhausted", 0) == "FAILED_TIMEOUT"
        assert _classify_outcome("memory limit exceeded: 64.0 MiB > 48 MiB", 0) == "FAILED_MEMORY"

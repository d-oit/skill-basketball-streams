"""Workflow pins for the read-only calendar audit in the daily runtime report.

The runtime job already reads the next 10 days into `.tmp/existing.json`.
The report step must:

* run the audit only on that local snapshot (`--events`), so it cannot write
  to the calendar and does not add another calendar call;
* put the audit's Markdown section in the job summary on every runtime run;
* report a missing snapshot explicitly instead of looking like zero groups;
* carry no calendar credential and never call the write path.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DAILY = REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml"
AUDIT_STEP = "Report similar existing calendar entries (read-only)"
LIST_STEP = "List existing events for the window"

JOB_START = re.compile(r"^  ([a-z][a-z0-9-]*):$", re.M)
STEP_START = re.compile(r"^      - (?:name|uses|id):", re.M)


def _jobs() -> dict[str, str]:
    text = RUNTIME_DAILY.read_text(encoding="utf-8")
    starts = [(m.group(1), m.start()) for m in JOB_START.finditer(text)]
    return {
        name: text[start : (starts[i + 1][1] if i + 1 < len(starts) else len(text))]
        for i, (name, start) in enumerate(starts)
    }


def _steps(job: str) -> list[str]:
    starts = [m.start() for m in STEP_START.finditer(job)]
    return [job[s:e] for s, e in zip(starts, starts[1:] + [len(job)])]


def _named(job: str, name: str) -> str:
    matches = [
        step
        for step in _steps(job)
        if step.strip().splitlines()[0].strip() == f"- name: {name}"
    ]
    assert len(matches) == 1, f"expected one step named {name!r}"
    return matches[0]


def _without_comments(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


class TestDailyRuntimeReport:
    def _step(self) -> str:
        return _named(_jobs()["runtime"], AUDIT_STEP)

    def test_the_runtime_job_has_one_audit_report_step(self):
        assert "scripts/audit_calendar.py" in _without_comments(self._step())

    def test_the_audit_reads_only_the_local_snapshot(self):
        code = _without_comments(self._step())
        assert "--events .tmp/existing.json" in code
        assert "--out .tmp/calendar-audit.json" in code
        assert "--markdown" in code
        assert "$GITHUB_STEP_SUMMARY" in code
        assert "--api-key" not in code
        assert "--calendar-id" not in code
        assert "--user-id" not in code
        assert "--connected-account-id" not in code

    def test_the_report_step_carries_no_calendar_credential_or_write_path(self):
        step = self._step()
        for name in (
            "COMPOSIO_API_KEY",
            "COMPOSIO_USER_ID",
            "COMPOSIO_CONNECTED_ACCOUNT_ID",
            "BASKETBALL_CALENDAR_ID",
        ):
            assert name not in step
        code = _without_comments(step)
        assert "calendar_io.py" not in code
        assert "--live" not in code

    def test_it_runs_after_the_snapshot_list_and_on_every_runtime_outcome(self):
        steps = _steps(_jobs()["runtime"])
        names = [s.strip().splitlines()[0].strip() for s in steps]
        list_at = next(
            i for i, name in enumerate(names) if f"- name: {LIST_STEP}" == name
        )
        audit_at = next(
            i for i, name in enumerate(names) if f"- name: {AUDIT_STEP}" == name
        )
        assert list_at < audit_at
        assert "if: always()" in self._step()

    def test_a_missing_snapshot_is_named_not_silent(self):
        code = _without_comments(self._step())
        assert "[ ! -f .tmp/existing.json ]" in code
        assert "did not run" in code
        assert "exit 0" in code
        assert "GITHUB_STEP_SUMMARY" in code

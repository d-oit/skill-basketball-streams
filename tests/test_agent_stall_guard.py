"""Offline tests for the agent stall/silence guard and its workflow wiring.

Run 51958503317 lost 40 minutes to `opencode run` writing zero bytes and then
failing at candidate extraction. The guard now kills a silent/stalled attempt
and retries once with the fallback model. These tests use a stub CLI, so no
network or real model is involved.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GUARD = REPO_ROOT / "scripts" / "agent_guard.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml"

STUB = r"""
import json, sys, time
from pathlib import Path

model, state_dir, *extra = sys.argv[1:]
state = Path(state_dir)
with open(state / "calls.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"model": model, "extra": extra}) + "\n")
    fh.flush()

raw = json.loads((state / "behavior.json").read_text(encoding="utf-8"))
mode = raw.get(model, raw.get("*", "ok")) if isinstance(raw, dict) else raw

if mode == "ok":
    print('{"type":"text","part":{"text":"FINAL `token`"}}', flush=True)
elif mode == "silent":
    time.sleep(60)
elif mode == "partial":
    print('{"type":"text","part":{"text":"PARTIAL"}', flush=True)
    time.sleep(60)
elif mode == "empty":
    sys.exit(0)
elif mode == "fail":
    print("stub failure", file=sys.stderr, flush=True)
    sys.exit(4)
elif mode == "trickle":
    while True:
        print("tick", flush=True)
        time.sleep(0.05)
elif mode == "hog":
    data = bytearray(128 * 1024 * 1024)
    data[::4096] = b"x" * (len(data) // 4096)
    print("hog", flush=True)
    time.sleep(60)
else:
    raise SystemExit(f"unknown mode {mode}")
"""


def _run(
    tmp_path: Path,
    behavior,
    *,
    primary: str = "p/primary",
    fallback: str | None = "f/fallback",
    stall: float = 2.0,
    max_seconds: float = 10.0,
    grace: float = 0.2,
    extra_args: tuple[str, ...] = ("PROMPT `backtick` $NOW_UTC",),
    transcript: Path | None = None,
    include_placeholder: bool = True,
    max_memory_mb: float | None = None,
    telemetry: Path | None = None,
):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "behavior.json").write_text(json.dumps(behavior), encoding="utf-8")
    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    transcript = transcript or (tmp_path / ".tmp" / "transcript.json")
    model_arg = "{model}" if include_placeholder else primary
    command = [sys.executable, str(stub), model_arg, str(state), *extra_args]
    argv = [
        sys.executable,
        str(GUARD),
        "--transcript",
        str(transcript),
        "--stall-seconds",
        str(stall),
        "--max-seconds",
        str(max_seconds),
        "--kill-grace",
        str(grace),
        "--model",
        primary,
    ]
    if fallback is not None:
        argv += ["--fallback-model", fallback]
    if max_memory_mb is not None:
        argv += ["--max-memory-mb", str(max_memory_mb)]
    if telemetry is not None:
        argv += ["--telemetry-out", str(telemetry)]
    argv += ["--", *command]
    started = time.monotonic()
    result = subprocess.run(
        argv, cwd=str(tmp_path), capture_output=True, text=True, timeout=15
    )
    return result, transcript, time.monotonic() - started


def _calls(tmp_path: Path) -> list[dict]:
    path = tmp_path / "state" / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class TestAgentGuard:
    def test_primary_success_writes_transcript_and_does_not_fall_back(self, tmp_path):
        result, transcript, elapsed = _run(tmp_path, {"p/primary": "ok"})
        assert result.returncode == 0, result.stderr
        assert "FINAL `token`" in transcript.read_text(encoding="utf-8")
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary"]
        assert "OK: agent_guard" in result.stderr
        assert elapsed < 4

    def test_silent_primary_is_killed_early_and_falls_back(self, tmp_path):
        result, transcript, elapsed = _run(
            tmp_path, {"p/primary": "silent", "f/fallback": "ok"}, stall=2.0
        )
        assert result.returncode == 0, result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        text = transcript.read_text(encoding="utf-8")
        assert "FINAL `token`" in text
        assert "silent for" in result.stderr
        assert "falling back to f/fallback" in result.stderr
        assert elapsed < 6, "a silent run must not wait for the 40-minute budget"

    def test_partial_then_stalled_attempt_is_replaced_by_fallback_output(self, tmp_path):
        result, transcript, _ = _run(
            tmp_path, {"p/primary": "partial", "f/fallback": "ok"}, stall=2.0
        )
        assert result.returncode == 0, result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        text = transcript.read_text(encoding="utf-8")
        assert "FINAL `token`" in text
        assert "PARTIAL" not in text, "the failed attempt's partial output must not be kept"
        assert "stalled for" in result.stderr

    def test_both_silent_fails_fast_and_names_both_models(self, tmp_path):
        result, transcript, elapsed = _run(
            tmp_path,
            {"p/primary": "silent", "f/fallback": "silent"},
            stall=2.0,
        )
        assert result.returncode == 1
        assert elapsed < 8
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        assert result.stderr.count("FAIL: agent_guard: attempt") == 2
        assert "p/primary" in result.stderr and "f/fallback" in result.stderr
        assert "2 attempt(s) failed" in result.stderr
        assert transcript.read_bytes() == b""

    def test_budget_exhausted_before_fallback_reports_only_ran_attempts(self, tmp_path):
        result, _, _ = _run(
            tmp_path,
            {"p/primary": "silent", "f/fallback": "ok"},
            stall=5.0,
            max_seconds=3.0,
        )
        assert result.returncode == 1
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary"]
        assert "falling back" not in result.stderr
        assert "1 attempt(s) failed" in result.stderr
        assert "total budget of 3.0s exhausted" in result.stderr

    def test_empty_exit_zero_counts_as_silent_and_falls_back(self, tmp_path):
        result, transcript, _ = _run(
            tmp_path, {"p/primary": "empty", "f/fallback": "ok"}
        )
        assert result.returncode == 0, result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        assert "produced no output (exit 0)" in result.stderr
        assert "FINAL `token`" in transcript.read_text(encoding="utf-8")

    def test_nonzero_exit_falls_back(self, tmp_path):
        result, _, _ = _run(tmp_path, {"p/primary": "fail", "f/fallback": "ok"})
        assert result.returncode == 0, result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        assert "exited 4" in result.stderr

    def test_same_fallback_model_retries_once(self, tmp_path):
        result, _, _ = _run(
            tmp_path,
            {"m/same": "silent"},
            primary="m/same",
            fallback="m/same",
            stall=2.0,
        )
        assert result.returncode == 1
        assert [c["model"] for c in _calls(tmp_path)] == ["m/same", "m/same"]
        assert "retrying m/same" in result.stderr

    def test_no_fallback_runs_once(self, tmp_path):
        result, _, _ = _run(
            tmp_path, {"p/primary": "silent"}, fallback="", stall=2.0
        )
        assert result.returncode == 1
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary"]
        assert "falling back" not in result.stderr

    def test_model_placeholder_is_required(self, tmp_path):
        result, transcript, _ = _run(
            tmp_path, {"p/primary": "ok"}, fallback="", include_placeholder=False
        )
        assert result.returncode == 2
        assert "{model}" in result.stderr
        assert not transcript.exists()

    def test_stale_transcript_is_truncated_and_not_counted_as_activity(self, tmp_path):
        transcript = tmp_path / ".tmp" / "transcript.json"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("STALE OUTPUT FROM A PREVIOUS STEP", encoding="utf-8")
        result, transcript, _ = _run(
            tmp_path,
            {"p/primary": "silent"},
            fallback="",
            stall=2.0,
            transcript=transcript,
        )
        assert result.returncode == 1
        assert transcript.read_bytes() == b""
        assert "0 bytes" in result.stderr

    def test_total_budget_stops_a_streaming_child(self, tmp_path):
        result, transcript, elapsed = _run(
            tmp_path,
            {"p/primary": "trickle", "f/fallback": "trickle"},
            stall=5.0,
            max_seconds=3.0,
            grace=0.2,
        )
        assert result.returncode == 1
        assert elapsed < 6, "the total budget must cap a child that keeps talking"
        assert "timed out" in result.stderr
        assert "1 attempt(s) failed" in result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary"]
        assert "tick" in transcript.read_text(encoding="utf-8")

    def test_arguments_survive_unchanged_after_model_substitution(self, tmp_path):
        extra_args = (
            "PROMPT `backtick` $NOW_UTC",
            "line1\nline2",
            "--file",
            "config/calendar.json",
        )
        result, _, _ = _run(tmp_path, {"p/primary": "ok"}, extra_args=extra_args)
        assert result.returncode == 0, result.stderr
        calls = _calls(tmp_path)
        assert len(calls) == 1
        assert calls[0]["model"] == "p/primary"
        assert calls[0]["extra"] == list(extra_args), (
            "the guard must not rewrite the prompt or the CLI's other arguments"
        )

    def test_transcript_parent_directories_are_created(self, tmp_path):
        transcript = tmp_path / "nested" / "deep" / "transcript.json"
        result, transcript, _ = _run(
            tmp_path, {"p/primary": "ok"}, transcript=transcript
        )
        assert result.returncode == 0, result.stderr
        assert transcript.is_file()
        assert "FINAL `token`" in transcript.read_text(encoding="utf-8")


class TestAgentGuardMemoryCap:
    def test_memory_hog_is_killed_and_falls_back(self, tmp_path):
        telemetry = tmp_path / "telemetry.json"
        result, transcript, elapsed = _run(
            tmp_path,
            {"p/primary": "hog", "f/fallback": "ok"},
            stall=10.0,
            max_memory_mb=48,
            telemetry=telemetry,
        )
        assert result.returncode == 0, result.stderr
        assert [c["model"] for c in _calls(tmp_path)] == ["p/primary", "f/fallback"]
        assert "memory limit exceeded" in result.stderr
        assert "falling back to f/fallback" in result.stderr
        assert "FINAL `token`" in transcript.read_text(encoding="utf-8")
        assert elapsed < 8, "the cap must stop a growing attempt before the budget"
        payload = json.loads(telemetry.read_text(encoding="utf-8"))
        first = payload["attempts"][0]
        assert first["outcome"] == "FAILED_MEMORY"
        assert first["peak_rss_mb"] >= 48
        assert payload["attempts"][1]["outcome"] == "SUCCESS"
        assert payload["max_memory_mb"] == 48

    def test_both_attempts_over_the_cap_fail_without_waiting_for_the_budget(self, tmp_path):
        telemetry = tmp_path / "telemetry.json"
        result, _, elapsed = _run(
            tmp_path,
            {"p/primary": "hog", "f/fallback": "hog"},
            stall=10.0,
            max_memory_mb=48,
            telemetry=telemetry,
            max_seconds=10.0,
        )
        assert result.returncode == 1
        attempt_lines = [
            line for line in result.stderr.splitlines()
            if line.startswith("FAIL: agent_guard: attempt")
        ]
        assert len(attempt_lines) == 2
        assert all("memory limit exceeded" in line for line in attempt_lines)
        assert "2 attempt(s) failed" in result.stderr
        assert elapsed < 8
        payload = json.loads(telemetry.read_text(encoding="utf-8"))
        assert payload["outcome"] == "FAILED_MEMORY"
        assert [a["outcome"] for a in payload["attempts"]] == [
            "FAILED_MEMORY",
            "FAILED_MEMORY",
        ]


class TestWorkflowWiring:
    @classmethod
    def _skill_step(cls) -> str:
        text = WORKFLOW.read_text(encoding="utf-8")
        start = text.index("- name: Run the skill\n")
        end = text.find("\n      - name:", start + 1)
        return text[start:] if end == -1 else text[start:end]

    def test_the_skill_step_runs_through_the_guard(self):
        step = self._skill_step()
        code = "\n".join(
            line for line in step.splitlines() if not line.lstrip().startswith("#")
        )
        assert "python3 scripts/agent_guard.py" in code
        assert "--transcript .tmp/transcript.json" in code
        assert "--stall-seconds 180" in code
        assert "--max-seconds 2400" in code
        assert "--max-memory-mb 4096" in code, (
            "a runaway agent must be stopped before it can take the runner with it"
        )
        assert "--model {model}" in code, "the guard substitutes each attempt's model id"
        assert "opencode run --port 4096" in code
        assert "tee .tmp/transcript.json" not in code, (
            "the guard owns the transcript now; a tee would race it or mask its exit"
        )
        assert "timeout --signal=TERM --kill-after=30s 2460" in code
        assert "continue-on-error: true" in step

    def test_the_skill_step_receives_the_fallback_model(self):
        step = self._skill_step()
        assert '--model "$LLM_MODEL"' in step
        assert '--fallback-model "$FALLBACK_MODEL"' in step
        assert "FALLBACK_MODEL: ${{ steps.llm.outputs.fallback_model }}" in step

    def test_the_guard_exposes_its_limits_and_placeholder_in_help(self):
        result = subprocess.run(
            [sys.executable, str(GUARD), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0
        assert "--stall-seconds" in result.stdout
        assert "--max-memory-mb" in result.stdout
        assert "{model}" in result.stdout

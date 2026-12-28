"""Tests for the experimental, opt-in, isolated Scrim rung and its benchmark.

Entirely offline: the rung is exercised through stub binaries (small scripts
that stand in for `scrim`), and the benchmark harness runs only its loopback
fixture rows, so no test ever contacts the live web.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

import scripts.render_ladder as render_ladder_module
from scripts.render_ladder import (
    ALL_RUNGS,
    DEFAULT_LADDER,
    HOST_LADDERS,
    SCRIM_ENABLE_ENV,
    SCRIM_PINNED_VERSION,
    SCRIM_PROXY_ENV,
    SCRIM_REQUIRE_PROXY_ENV,
    LICENCE_MIT,
    FetchResult,
    Rung,
    ScrimRung,
    assert_shippable,
    attempt_state,
    build_ladder,
    fetch_with_ladder,
    ssrf_guard_reason,
)
from scripts.scrim_benchmark import MATRIX, run_row

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCHMARK = REPO_ROOT / "scripts" / "scrim_benchmark.py"

EVIDENCE_HTML = (
    "<html><head><title>ALBA Berlin vs Telekom Baskets Bonn - Live</title></head>"
    "<body><video src='x.m3u8'></video><p>Jetzt live</p></body></html>"
)
SHELL_HTML = (
    "<html><head><title>App shell</title></head>"
    "<body><div id=root></div></body></html>"
)


def _write_stub(
    tmp_path: Path,
    body: str = EVIDENCE_HTML,
    *,
    shell_for_vite: bool = False,
    version: str = SCRIM_PINNED_VERSION,
    exit_code: int = 0,
    stderr: str = "",
    sleep: float = 0.0,
    dump_env: bool = False,
    record_argv_to: Path | None = None,
) -> str:
    lines = ["#!/usr/bin/env python3", "import json, os, sys, time"]
    lines.append("if sys.argv[1:] and sys.argv[1] == '--version':")
    lines.append(f"    print('scrim {version}'); raise SystemExit(0)")
    if sleep:
        lines.append(f"time.sleep({sleep})")
    if record_argv_to is not None:
        lines.append(f"open({str(record_argv_to)!r}, 'w').write(json.dumps(sys.argv))")
    if dump_env:
        lines.append(
            "body = '<html><!--env:' + ','.join(sorted(os.environ)) + '--></html>'"
        )
    else:
        lines.append(f"body = {body!r}")
    if shell_for_vite:
        lines.append("if any('vite-dynamic-import' in a for a in sys.argv[2:]):")
        lines.append(f"    body = {SHELL_HTML!r}")
    lines.append("sys.stdout.write(body)")
    if stderr:
        lines.append(f"sys.stderr.write({stderr!r})")
    lines.append(f"raise SystemExit({exit_code})")
    path = tmp_path / "scrim-stub"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


class _FixedRung(Rung):
    """A scripted rung, for ladder-climb assertions."""

    def __init__(self, name, *, ok=False, skipped=False, text=""):
        self.name = name
        self.kind = "hosted"
        self.license = LICENCE_MIT
        self.requires_js = True
        self.opt_in = False
        self._ok = ok
        self._skipped = skipped
        self._text = text

    def installed(self):
        return True

    def fetch(self, url, *, timeout=20.0):
        return FetchResult(
            ok=self._ok, skipped=self._skipped, text=self._text, rung=self.name
        )


@pytest.fixture(autouse=True)
def _reset_scrim_state(monkeypatch):
    monkeypatch.delenv(SCRIM_ENABLE_ENV, raising=False)
    monkeypatch.delenv("SCRIM_BENCHMARK_ALLOW_LIVE", raising=False)
    monkeypatch.delenv("SCRIM_ALLOW_LOCAL", raising=False)
    monkeypatch.delenv("SCRIM_BIN", raising=False)
    monkeypatch.delenv(SCRIM_PROXY_ENV, raising=False)
    monkeypatch.delenv(SCRIM_REQUIRE_PROXY_ENV, raising=False)
    ScrimRung._version = None
    yield
    ScrimRung._version = None


def _enable(monkeypatch, stub_path: str, *, enable: bool = True, **extra):
    monkeypatch.setenv("SCRIM_BIN", stub_path)
    if enable:
        monkeypatch.setenv(SCRIM_ENABLE_ENV, "1")
    for key, value in extra.items():
        monkeypatch.setenv(key, value)


class TestScrimWiring:
    def test_scrim_is_registered(self):
        rung = ALL_RUNGS["scrim"]
        assert rung.opt_in is True
        assert rung.license == LICENCE_MIT
        assert rung.requires_js is True

    def test_scrim_is_in_no_default_or_host_ladder(self):
        assert "scrim" not in DEFAULT_LADDER
        for host, names in HOST_LADDERS.items():
            assert "scrim" not in names, host

    def test_scrim_is_appended_only_behind_allow_opt_in(self):
        ladder = build_ladder("https://www.magenta.tv/tv/live-x")
        assert all(rung.name != "scrim" for rung in ladder)
        ladder = build_ladder("https://www.magenta.tv/tv/live-x", allow_opt_in=True)
        assert [rung.name for rung in ladder][-2:] == ["nodriver", "scrim"]

    def test_scrim_passes_the_shippability_guard(self):
        assert_shippable([ScrimRung()])

    def test_a_held_scrim_does_not_break_the_ladder_climb(self):
        class UnavailableScrim(ScrimRung):
            def installed(self):
                return False

        winner = _FixedRung("firecrawl", ok=True, text=EVIDENCE_HTML)
        result, attempts = fetch_with_ladder(
            "https://www.magenta.tv/tv/live-x",
            rungs=[UnavailableScrim(), winner],
        )
        assert result.ok and result.has_stream_evidence()
        assert attempts[0].skipped
        assert attempts[1].rung == "firecrawl"


class TestScrimGates:
    def test_missing_binary_is_a_reported_skip(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SCRIM_BIN", str(tmp_path / "no-such-binary"))
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert result.skipped and not result.ok
        assert "scrim binary not found" in result.error
        assert SCRIM_PINNED_VERSION in result.error

    def test_without_enable_the_rung_is_held(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path)
        _enable(monkeypatch, stub, enable=False)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert result.skipped
        assert "opt-in" in result.error and "isolated" in result.error

    def test_a_version_off_the_pin_is_a_skip(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, version="9.9.9")
        _enable(monkeypatch, stub)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert result.skipped
        assert "9.9.9" in result.error and SCRIM_PINNED_VERSION in result.error

    def test_require_proxy_refuses_to_run_without_one(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path)
        _enable(monkeypatch, stub, **{SCRIM_REQUIRE_PROXY_ENV: "1"})
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert result.skipped
        assert "SCRIM_PROXY" in result.error

    def test_explicit_proxy_reaches_the_renderer(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, dump_env=True)
        _enable(
            monkeypatch, stub,
            **{SCRIM_REQUIRE_PROXY_ENV: "1", SCRIM_PROXY_ENV: "http://127.0.0.1:3128"},
        )
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert "SCRIM_PROXY" in result.html
        assert "SCRIM_REQUIRE_PROXY" in result.html
        assert "FIRECRAWL_API_KEY" not in result.html

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8123/page.html",
            "http://10.1.2.3/page.html",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/page.html",
            "ftp://example.com/page.html",
        ],
    )
    def test_the_ssrf_guard_refuses_non_public_targets(
        self, monkeypatch, tmp_path, url
    ):
        stub = _write_stub(tmp_path)
        _enable(monkeypatch, stub)
        result = ScrimRung().fetch(url)
        assert result.skipped
        assert result.error.startswith("SSRF guard")

    def test_ssrf_guard_reason_directly(self):
        reason = ssrf_guard_reason("http://169.254.169.254/latest/meta-data/")
        assert "non-public" in reason

    def test_allow_local_admits_loopback_for_the_fixture_benchmark(
        self, monkeypatch, tmp_path
    ):
        stub = _write_stub(tmp_path)
        _enable(monkeypatch, stub, SCRIM_ALLOW_LOCAL="1")
        result = ScrimRung().fetch("http://127.0.0.1:8123/page.html")
        assert result.ok and result.has_stream_evidence()


class TestScrimProcess:
    def test_the_url_is_passed_as_one_argument_never_through_a_shell(
        self, monkeypatch, tmp_path
    ):
        seen = tmp_path / "argv.json"
        stub = _write_stub(tmp_path, body="", record_argv_to=seen)
        _enable(monkeypatch, stub)
        tricky = "https://example.com/live;rm -rf ?a=1&b=2"
        result = ScrimRung().fetch(tricky)
        argv = json.loads(seen.read_text())
        assert argv == [stub, "fetch", tricky, "--dump", "html"]
        assert not result.ok

    def test_credentials_do_not_reach_the_renderer(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, dump_env=True)
        _enable(monkeypatch, stub)
        monkeypatch.setenv("FIRECRAWL_API_KEY", "secret")
        monkeypatch.setenv("SCRIM_TEST_SECRET", "secret")
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert "FIRECRAWL_API_KEY" not in result.html
        assert "SCRIM_TEST_SECRET" not in result.html
        assert "PATH" in result.html

    def test_a_timeout_kills_the_process(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, sleep=30)
        _enable(monkeypatch, stub)
        started = time.monotonic()
        result = ScrimRung().fetch("https://www.magenta.tv/", timeout=1)
        assert not result.ok and not result.skipped
        assert "killed" in result.error
        assert time.monotonic() - started < 15

    def test_oversized_output_is_truncated_and_reported(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, body="x" * 500)
        _enable(monkeypatch, stub)
        monkeypatch.setattr(render_ladder_module, "MAX_SCRIM_CHARS", 100)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert len(result.html) == 100
        assert "output truncated" in result.error

    def test_a_nonzero_exit_is_a_failed_attempt(self, monkeypatch, tmp_path):
        stub = _write_stub(tmp_path, body="", exit_code=1, stderr="error: boom")
        _enable(monkeypatch, stub)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert not result.ok and not result.skipped
        assert "error: boom" in result.error
        assert attempt_state(result) == "failed"

    def test_status_stays_none_scrim_reports_no_http_status(
        self, monkeypatch, tmp_path
    ):
        stub = _write_stub(tmp_path, body=SHELL_HTML)
        _enable(monkeypatch, stub)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert result.ok and result.status is None
        assert attempt_state(result) == "ok-no-evidence"

    def test_a_validated_evidence_page_is_evidence_never_more(
        self, monkeypatch, tmp_path
    ):
        stub = _write_stub(tmp_path, body=EVIDENCE_HTML)
        _enable(monkeypatch, stub)
        result = ScrimRung().fetch("https://www.magenta.tv/")
        assert attempt_state(result) == "evidence"


class TestBenchmarkHarness:
    def _run(self, *args, env_extra=None):
        env = {
            k: v for k, v in os.environ.items()
            if k not in (SCRIM_ENABLE_ENV, "SCRIM_BENCHMARK_ALLOW_LIVE",
                         "SCRIM_BIN", "SCRIM_ALLOW_LOCAL")
        }
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(BENCHMARK), "--json", *args],
            capture_output=True, text=True, env=env, cwd=str(REPO_ROOT),
        )

    def test_with_all_gates_closed_every_row_is_held_and_nothing_runs(self):
        result = self._run()
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        assert report["decision"] == "held"
        assert all(row["state"] == "held" for row in report["rows"])
        assert {row["id"] for row in report["rows"]} == {e["id"] for e in MATRIX}
        assert report["summary"] == {"held": len(MATRIX)}
        assert report["scrim"]["pinned_version"] == SCRIM_PINNED_VERSION

    def test_enabled_local_rows_are_measured_live_rows_stay_held(self, tmp_path):
        stub = _write_stub(tmp_path, shell_for_vite=True)
        result = self._run(env_extra={
            "SCRIM_BIN": stub, SCRIM_ENABLE_ENV: "1",
        })
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        states = {row["id"]: row["state"] for row in report["rows"]}
        assert states["server-rendered-fixture"] == "evidence"
        assert states["spa-hydration"] == "evidence"
        assert states["vite-dynamic-import"] == "ok-no-evidence"
        assert all(
            states[row["id"]] == "held" for row in MATRIX if not row["local"]
        )
        assert report["scrim"]["version"] == SCRIM_PINNED_VERSION
        assert report["decision"] == "measured"

    def test_row_records_the_issue_contract_fields(self, tmp_path):
        stub = _write_stub(tmp_path)
        result = self._run(env_extra={
            "SCRIM_BIN": stub, SCRIM_ENABLE_ENV: "1",
        })
        report = json.loads(result.stdout)
        row = next(r for r in report["rows"] if r["id"] == "spa-hydration")
        for field in ("url", "retrieved_at", "renderer", "final_url", "status",
                      "elapsed_ms", "titles", "evidence", "state", "error"):
            assert field in row
        assert row["renderer"] == "scrim"

    def test_game_anchor_is_recorded_not_assumed(self, tmp_path):
        stub = _write_stub(tmp_path, body=SHELL_HTML)
        result = self._run(env_extra={
            "SCRIM_BIN": stub, SCRIM_ENABLE_ENV: "1",
        })
        report = json.loads(result.stdout)
        row = next(r for r in report["rows"] if r["id"] == "spa-hydration")
        assert row["game"]["matched"] is False
        assert row["evidence"] is False

    def test_matrix_file_overrides_urls(self, tmp_path):
        matrix = tmp_path / "matrix.json"
        matrix.write_text(json.dumps(
            {"magenta-tv-landing": "http://127.0.0.1:1/denied.html"}
        ))
        stub = _write_stub(tmp_path)
        result = self._run("--matrix", str(matrix), env_extra={
            "SCRIM_BIN": stub, SCRIM_ENABLE_ENV: "1",
        })
        assert result.returncode == 0
        report = json.loads(result.stdout)
        row = next(r for r in report["rows"] if r["id"] == "magenta-tv-landing")
        assert row["url"] == "http://127.0.0.1:1/denied.html"
        # The hold outranks the override: a rewritten URL cannot smuggle a live
        # row past the gate.
        assert row["state"] == "held"

    def test_a_bad_matrix_file_is_a_usage_error(self, tmp_path):
        result = self._run("--matrix", str(tmp_path / "absent.json"))
        assert result.returncode == 2

    def test_out_writes_the_same_report(self, tmp_path):
        out = tmp_path / "report.json"
        result = self._run("--out", str(out))
        assert result.returncode == 0
        assert json.loads(out.read_text())["benchmark"] == "scrim-render-ladder"


class TestRunRowUnit:
    def test_a_held_row_records_no_fetch(self):
        entry = {
            "id": "x", "kind": "spa", "url": "https://www.magenta.tv/",
            "local": False,
        }
        fetches = []

        class RecordingRung(ScrimRung):
            def fetch(self, url, *, timeout=30.0):
                fetches.append(url)
                raise AssertionError("must not fetch")

        row = run_row(entry, RecordingRung(), "http://127.0.0.1:1", 30.0)
        assert row["state"] == "held" and not fetches

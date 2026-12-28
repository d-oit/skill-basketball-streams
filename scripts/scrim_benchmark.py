#!/usr/bin/env python3
"""scrim_benchmark.py — run the Scrim renderer test matrix (issue #104).

A repeatable harness for evaluating `d-oit/scrim` as an optional local
renderer. It records, per matrix row: the exact URL, retrieval timestamp,
renderer version, final URL, status, elapsed time, extracted titles, text
size, the game anchor verdict and whether the existing evidence validator
(`FetchResult.has_stream_evidence()`) accepts the page — in one machine-
readable JSON document.

Two gates stand in front of any execution, and the harness performs **no
network request at all** while they are closed:

- `SCRIM_ENABLE=1` — accepts the opt-in renderer. The production path
  additionally requires the `unshare`/proxy sandbox in `scrim_sandbox.py` and
  `SCRIM_REQUIRE_PROXY=1`; the benchmark runs only in an isolated diagnostic
  environment (see `docs/scrim-evaluation.md` and issue #104). Without it
  every row is recorded as `held`.
- `SCRIM_BENCHMARK_ALLOW_LIVE=1` — additionally allows the live rows (the
  MagentaTV, YouTube and server-rendered URLs). Without it the loopback
  fixture rows still run, so the renderer's extraction behaviour is
  measurable in isolation.

Exit codes:
    0  the harness ran and recorded (held/skipped rows are valid records)
    2  usage error (bad arguments, unreadable --matrix file)

Usage:
    python3 scripts/scrim_benchmark.py --json
    python3 scripts/scrim_benchmark.py --json --out telemetry/scrim-benchmark.json
    SCRIM_ENABLE=1 SCRIM_BENCHMARK_ALLOW_LIVE=1 python3 scripts/scrim_benchmark.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # direct CLI execution
    from render_ladder import (
        SCRIM_ENABLE_ENV,
        SCRIM_PINNED_VERSION,
        ScrimRung,
        _scrim_binary,
        _scrim_release_version,
        anchor_game,
        attempt_state,
        page_titles,
    )
except ImportError:  # imported as a package module
    from scripts.render_ladder import (  # type: ignore
        SCRIM_ENABLE_ENV,
        SCRIM_PINNED_VERSION,
        ScrimRung,
        _scrim_binary,
        _scrim_release_version,
        anchor_game,
        attempt_state,
        page_titles,
    )

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "scrim"
ALLOW_LIVE_ENV = "SCRIM_BENCHMARK_ALLOW_LIVE"
RENDERER = "scrim"

# The issue's test matrix. Live rows are measured only behind both gates; the
# fixture rows are served from loopback so the renderer itself is exercised
# with no egress at all.
MATRIX = (
    {
        "id": "magenta-tv-landing",
        "kind": "spa-landing",
        "url": "https://www.magenta.tv/",
        "local": False,
    },
    {
        "id": "magenta-tv-game",
        "kind": "spa-event",
        "url": "https://www.magenta.tv/tv/live-basketball-euroleague-88213",
        "local": False,
        "expect_teams": "ALBA Berlin vs Telekom Baskets Bonn",
    },
    {
        "id": "youtube-channel",
        "kind": "source-discovery",
        "url": "https://www.youtube.com/@EuroLeague",
        "local": False,
    },
    {
        "id": "server-rendered-live",
        "kind": "server-rendered",
        "url": "https://www.championsleague.basketball/",
        "local": False,
    },
    {
        "id": "server-rendered-fixture",
        "kind": "server-rendered",
        "fixture": "server-rendered.html",
        "local": True,
        "expect_teams": "ALBA Berlin vs Telekom Baskets Bonn",
    },
    {
        "id": "spa-hydration",
        "kind": "spa-hydration",
        "fixture": "spa-hydration.html",
        "local": True,
        "expect_teams": "ALBA Berlin vs Telekom Baskets Bonn",
    },
    {
        "id": "vite-dynamic-import",
        "kind": "classic-inline-dynamic-import",
        "fixture": "vite-dynamic-import.html",
        "local": True,
    },
)


def renderer_version() -> str:
    """The installed scrim's version, or "" when there is no binary."""
    binary = _scrim_binary()
    if not binary:
        return ""
    return _scrim_release_version(binary)


def _handler_for(root: Path):
    class _QuietHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

        def log_message(self, *args):  # keep stdout/stderr for the report
            pass

    return _QuietHandler


class _FixtureServer:
    """Loopback-only server for the fixture rows; an ephemeral port each run."""

    def __init__(self, root: Path):
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(root))
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"

    def __enter__(self):
        import threading

        self._thread = threading.Thread(target=self._server.serve_forever)
        self._thread.daemon = True
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        return False


def _hold_reason(entry: dict) -> str:
    """Why this row may not run now; "" when it may."""
    if os.environ.get(SCRIM_ENABLE_ENV) != "1":
        return (
            f"scrim is opt-in: set {SCRIM_ENABLE_ENV}=1 only inside the "
            "isolated sandbox/proxy runner used by scrim_sandbox.py "
            "(issue #104)"
        )
    if entry["local"]:
        return ""
    if os.environ.get(ALLOW_LIVE_ENV) != "1":
        return (
            f"live stream sources are held per issue #104; set {ALLOW_LIVE_ENV}=1 "
            "only inside an SSRF-isolated runner"
        )
    return ""


def run_row(entry: dict, rung: ScrimRung, fixture_base: str, timeout: float) -> dict:
    """One matrix row, recorded. Never raises; a failure is a record."""
    url = entry.get("url") or (
        f"{fixture_base}/{entry['fixture']}" if entry["local"] else entry["url"]
    )
    row = {
        "id": entry["id"],
        "kind": entry["kind"],
        "url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "renderer": RENDERER,
        "final_url": None,  # scrim's one-shot fetch does not report redirects
        "status": None,
        "elapsed_ms": None,
        "titles": [],
        "text_chars": 0,
        "game": None,
        "evidence": False,
        "state": "skipped",
        "error": "",
    }
    hold = _hold_reason(entry)
    if hold:
        row["state"] = "held"
        row["error"] = hold
        return row
    if not rung.installed():
        row["error"] = "scrim binary not found (set SCRIM_BIN or put it on PATH)"
        return row

    allow_local_before = os.environ.get("SCRIM_ALLOW_LOCAL")
    if entry["local"]:
        os.environ["SCRIM_ALLOW_LOCAL"] = "1"
    try:
        result = rung.fetch(url, timeout=timeout)
    finally:
        if entry["local"]:
            if allow_local_before is None:
                os.environ.pop("SCRIM_ALLOW_LOCAL", None)
            else:
                os.environ["SCRIM_ALLOW_LOCAL"] = allow_local_before

    body = f"{result.text or ''}\n{result.html or ''}"
    row["status"] = result.status
    row["elapsed_ms"] = result.elapsed_ms
    row["titles"] = list(page_titles(body))
    row["text_chars"] = len(body.strip())
    row["evidence"] = bool(result.ok and result.has_stream_evidence())
    row["error"] = result.error
    if entry.get("expect_teams") and (result.text or result.html):
        anchor = anchor_game(body, entry["expect_teams"])
        row["game"] = {
            "matched": anchor.matched,
            "ambiguous": anchor.ambiguous,
            "title": anchor.title,
            "reason": anchor.reason(),
        }
    row["state"] = attempt_state(result)
    return row


def build_report(rows: list[dict], timeout: float, matrix_file: str | None) -> dict:
    version = renderer_version()
    counted = [row for row in rows if row["state"] not in ("held", "skipped")]
    elapsed = sorted(
        row["elapsed_ms"] for row in counted if row["elapsed_ms"] is not None
    )
    summary: dict[str, int] = {}
    for row in rows:
        summary[row["state"]] = summary.get(row["state"], 0) + 1
    return {
        "benchmark": "scrim-render-ladder",
        "issue": 104,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scrim": {
            "binary": _scrim_binary() or None,
            "version": version or None,
            "pinned_version": SCRIM_PINNED_VERSION,
            "version_matches_pinned": (
                bool(version) and version == SCRIM_PINNED_VERSION
            ),
        },
        "gates": {
            "scrim_enable": os.environ.get(SCRIM_ENABLE_ENV) == "1",
            "allow_live": os.environ.get(ALLOW_LIVE_ENV) == "1",
        },
        "timeout_s": timeout,
        "matrix_file": matrix_file,
        "rows": rows,
        "summary": summary,
        "decision_inputs": {
            "measured_rows": len(counted),
            "evidence_rows": sum(1 for row in rows if row["evidence"]),
            "held_rows": sum(1 for row in rows if row["state"] == "held"),
            "median_elapsed_ms": statistics.median(elapsed) if elapsed else None,
        },
        "decision": "measured" if counted else "held",
    }


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Run the Scrim renderer test matrix (issue #104)."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print only the JSON report on stdout (human lines go to stderr)",
    )
    parser.add_argument("--out", type=Path, help="also write the JSON report here")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument(
        "--matrix",
        type=Path,
        help='JSON file overriding row URLs: {"<row id>": "<url>"}',
    )
    args = parser.parse_args()

    overrides: dict = {}
    if args.matrix:
        try:
            overrides = json.loads(args.matrix.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(
                f"FAIL: scrim_benchmark: cannot read {args.matrix}: {exc}",
                file=sys.stderr,
            )
            sys.exit(2)
        if not isinstance(overrides, dict):
            print(
                "FAIL: scrim_benchmark: --matrix must be a JSON object of id -> url",
                file=sys.stderr,
            )
            sys.exit(2)

    matrix = [dict(entry) for entry in MATRIX]
    for entry in matrix:
        if entry["id"] in overrides:
            entry["url"] = overrides[entry["id"]]

    rung = ScrimRung()
    rows: list[dict] = []
    with _FixtureServer(FIXTURE_DIR) as server:
        for entry in matrix:
            rows.append(run_row(entry, rung, server.base_url, args.timeout))

    report = build_report(
        rows, args.timeout, str(args.matrix) if args.matrix else None
    )
    payload = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload + "\n", encoding="utf-8")
    if args.json:
        print(payload)
    else:
        for row in rows:
            title = row["titles"][0][:80] if row["titles"] else ""
            print(
                f"OK: scrim_benchmark: {row['id']}: {row['state']} "
                f"(status={row['status']}, {row['elapsed_ms']}ms) "
                f"evidence={row['evidence']} {title} {row['error']}".rstrip()
            )
        print(
            f"OK: scrim_benchmark: decision={report['decision']} "
            f"summary={report['summary']} "
            f"scrim={report['scrim']['version'] or 'not found'}"
        )
    sys.exit(0)


if __name__ == "__main__":
    main()

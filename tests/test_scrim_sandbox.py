"""Offline tests for the fail-closed Scrim sandbox."""
from __future__ import annotations

import json
from pathlib import Path

import scripts.scrim_sandbox as sandbox


HTML = "<html><head><title>Team A vs Team B live</title></head><body>Basketball</body></html>"

MAIN_EVENT = (
    '<p class="mb-0 asset-meta__date">'
    '<time class="text-muted" datetime="2027-01-02T14:45:00.000000Z">'
    " 02.01.27, 15:45 Uhr </time>"
    '<app-asset-badges><span class="asset-card__label--honey">'
    "<!----> UPCOMING </span></app-asset-badges></p>"
)


def test_page_summary_reads_the_main_event_status_not_a_sidebar_card():
    sidebar = (
        '<div class="asset-card__labels"><span class="asset-card__label">'
        "UPCOMING</span></div>"
    )
    row = sandbox.page_summary(sidebar + MAIN_EVENT)
    assert row["event_status"] == "UPCOMING"
    assert row["event_start"] == "2027-01-02T14:45:00.000000Z"
    assert sandbox.page_summary(sidebar)["event_status"] == ""


def test_page_summary_extracts_the_page_title_and_flags_navigation_failure():
    row = sandbox.page_summary(HTML)
    assert row["title"] == "Team A vs Team B live"
    assert row["basketball_marker"] is True
    assert row["navigation_failed"] is False
    failure = sandbox.page_summary("Navigation failed: no route")
    assert failure["navigation_failed"] is True
    assert failure["title"] == ""


def test_stream_marker_accepts_a_video_object_or_a_player_but_not_bare_basketball():
    assert sandbox.page_summary(HTML)["stream_marker"] is False
    assert sandbox.page_summary(
        '<html><body>Basketball <script type="application/ld+json">'
        '{"@type": "VideoObject"}</script></body></html>'
    )["stream_marker"] is True
    assert sandbox.page_summary(
        "<html><body>Basketball <video src=\"x.m3u8\"></video></body></html>"
    )["stream_marker"] is True
    assert sandbox.page_summary(
        "<html><body>Basketball Video-Livestream</body></html>"
    )["stream_marker"] is True


def test_public_target_refuses_private_addresses(monkeypatch):
    monkeypatch.setattr(
        sandbox.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, "", ("127.0.0.1", 443))],
    )
    addresses, reason = sandbox.public_target("example.test", 443)
    assert addresses == ["127.0.0.1"]
    assert "non-public" in reason


def test_public_target_refuses_non_web_ports(monkeypatch):
    addresses, reason = sandbox.public_target("example.test", 22)
    assert addresses == [] and "80/443" in reason


def test_fetch_many_rejects_an_ssrf_target_before_starting_a_process(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "ssrf_guard_reason", lambda url: "private target")
    calls = []

    def runner(command):
        calls.append(command)
        raise AssertionError("must not spawn a sandbox for a private target")

    rows = sandbox.fetch_many(
        [{"id": "one", "url": "http://127.0.0.1/"}],
        binary="/bin/false",
        work_dir=tmp_path,
        runner=runner,
    )
    assert len(rows) == 1 and not rows[0].ok
    assert "SSRF guard" in rows[0].error
    assert calls == []


def test_fetch_many_reads_a_worker_result_and_rejects_navigation_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "ssrf_guard_reason", lambda url: "")
    import subprocess

    def runner(command):
        out = Path(command[command.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "url": command[command.index("--url") + 1],
            "ok": True,
            "title": "Team A vs Team B live",
            "basketball_marker": True,
            "navigation_failed": False,
            "elapsed_seconds": 1.25,
            "html_bytes": 42,
        }
        out.write_text(json.dumps(payload), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    rows = sandbox.fetch_many(
        [{"id": "one", "url": "https://example.test/event"}],
        binary="/bin/false",
        work_dir=tmp_path,
        runner=runner,
    )
    assert rows[0].ok is True
    assert rows[0].title == "Team A vs Team B live"
    assert rows[0].html_bytes == 42


def test_fetch_many_marks_a_navigation_failure_as_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "ssrf_guard_reason", lambda url: "")
    import subprocess

    def runner(command):
        out = Path(command[command.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "url": "https://example.test/event",
                    "ok": True,
                    "title": "Team A vs Team B live",
                    "basketball_marker": True,
                    "navigation_failed": True,
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    rows = sandbox.fetch_many(
        [{"id": "one", "url": "https://example.test/event"}],
        binary="/bin/false",
        work_dir=tmp_path,
        runner=runner,
    )
    assert rows[0].ok is False
    assert rows[0].navigation_failed is True

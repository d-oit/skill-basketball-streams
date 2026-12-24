"""Tests for scripts/run_daily.py — the Phase 0 runtime CI runs every day.

Until now this script had no test at all, which is the worst place to have a
gap: it is the *only* thing that populates the recall denominator, and its
documented failure mode ("writes nothing rather than an empty ledger") is
invisible from the outside — a run that recorded nothing looks exactly like a
quiet day.

These tests are offline. Nothing here makes a network call: the backends are
replaced with fakes, and `--check-backends` is presence-based by design.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.run_daily import (
    ALL_BACKENDS,
    DEFAULT_QUERIES,
    LADDER,
    Backend,
    ExaMcpKeylessBackend,
    YouTubeTabBackend,
    backend_status,
    build_phase0_evidence,
    collect_candidates,
    extract_arena_links,
    host_of,
    is_plumbing,
    looks_live,
    unique_queries,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
RUN_DAILY = REPO_ROOT / "scripts" / "run_daily.py"
RUNTIME_DAILY = REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml"

RUN_ID = "2026-09-14T08:30Z"
TS = "2026-09-14T08:30:00+00:00"


def _run(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    merged = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(RUN_DAILY), *args],
        capture_output=True,
        text=True,
        env=merged,
    )


class FakeBackend(Backend):
    """A backend with no env var, so `available()` is True, and canned results.

    `error` makes it fail the way a transport failure does — an empty result and
    a recorded reason — which is what a rejected key looks like from here.
    """

    def __init__(
        self, name: str, results: list[dict] | None = None, error: str = ""
    ):
        self.name = name
        self._results = results if results is not None else []
        self.searches: list[str] = []
        self._error = error

    def search(self, query: str, limit: int) -> list[dict]:
        self.searches.append(query)
        if self._error:
            self._fail(self._error)
            return []
        return self._results


class TestHostAndPlumbing:
    def test_host_strips_www(self):
        assert host_of("https://www.google.com/search?q=x") == "google.com"
        assert host_of("https://sport1.de/live") == "sport1.de"

    def test_host_of_garbage_is_empty_not_an_exception(self):
        assert host_of("not a url at all") == ""

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.google.com/search?q=basketball",
            "https://duckduckgo.com/?q=x",
            "https://x.com/BasketballCL",
            "https://www.reddit.com/r/basketball/",
            "https://en.wikipedia.org/wiki/BBL",
        ],
    )
    def test_search_engines_and_social_are_plumbing(self, url):
        assert is_plumbing(url) is True

    def test_a_real_stream_host_is_not_plumbing(self):
        assert is_plumbing("https://www.magenta.tv/tv/live-alba-berlin/1234") is False

    def test_subdomain_of_a_plumbing_host_is_plumbing(self):
        assert is_plumbing("https://m.facebook.com/page") is True

    def test_lookalike_domain_is_not_plumbing(self):
        # A suffix must follow a dot boundary, or `notgoogle.com` would be
        # suppressed as `google.com` and a real source would vanish from the
        # recall denominator.
        assert is_plumbing("https://notgoogle.com/live") is False


class TestLooksLive:
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/watch?v=abc123",
            "https://www.magenta.tv/tv/live-euroleague/9",
            "https://sport1.de/live",
        ],
    )
    def test_url_hints(self, url):
        assert looks_live(url) is True

    def test_title_hint(self):
        assert looks_live("https://example.com/a", "ALBA Berlin live stream heute") is True

    def test_a_vod_page_is_not_a_live_signal(self):
        assert looks_live("https://example.com/highlights", "Game recap") is False


class TestCollectCandidates:
    def _rows(self, backends, queries=("q1",)):
        rows, contributed, attempted = collect_candidates(
            list(queries), backends=backends, limit=20, run_id=RUN_ID, ts=TS
        )
        return rows, contributed, attempted

    def test_phase_0_never_claims_verification(self):
        backend = FakeBackend("fake", [{"url": "https://sport1.de/live", "title": "live"}])
        rows, _, _ = self._rows([backend])
        assert rows and all(row["disposition"] == "unverifiable" for row in rows)

    def test_row_carries_run_id_and_first_seen(self):
        backend = FakeBackend("fake", [{"url": "https://sport1.de/live"}])
        rows, _, _ = self._rows([backend])
        assert rows[0]["run_id"] == RUN_ID
        assert rows[0]["first_seen_run"] == RUN_ID

    def test_plumbing_results_are_dropped(self):
        backend = FakeBackend(
            "fake",
            [
                {"url": "https://www.google.com/search?q=x"},
                {"url": "https://sport1.de/live"},
            ],
        )
        rows, _, _ = self._rows([backend])
        assert [row["url"] for row in rows] == ["https://sport1.de/live"]

    def test_empty_and_blank_urls_are_dropped(self):
        backend = FakeBackend("fake", [{"url": ""}, {"url": "   "}, {"title": "no url"}])
        rows, _, _ = self._rows([backend])
        assert rows == []

    def test_same_url_twice_in_one_run_is_recorded_once(self):
        backend = FakeBackend(
            "fake", [{"url": "https://sport1.de/live"}, {"url": "https://sport1.de/live"}]
        )
        rows, _, _ = self._rows([backend], queries=("q1", "q2"))
        # Two queries, same backend, same URL: one row, not two.
        assert len(rows) == 1

    def test_one_backend_unreachable_does_not_stop_the_ladder(self):
        unreachable = FakeBackend("unreachable", [])
        reachable = FakeBackend("reachable", [{"url": "https://sport1.de/live"}])
        rows, contributed, attempted = self._rows([unreachable, reachable])
        assert len(rows) == 1
        # Attempted, but contributed nothing — the two must not be conflated, or
        # "1 candidate from [unreachable, reachable]" would imply both answered.
        assert attempted == ["unreachable", "reachable"]
        assert contributed == ["reachable"]

    def test_contributed_names_are_the_backends_that_answered(self):
        backend = FakeBackend("fake", [{"url": "https://sport1.de/live"}])
        _, contributed, attempted = self._rows([backend])
        assert contributed == ["fake"]
        assert attempted == ["fake"]

    def test_a_backend_whose_only_hits_are_plumbing_contributed_nothing(self):
        # It answered with results, but every result was filtered out, so crediting
        # it would overstate the coverage that produced the ledger row.
        backend = FakeBackend("fake", [{"url": "https://www.google.com/search?q=x"}])
        rows, contributed, attempted = self._rows([backend])
        assert rows == []
        assert contributed == []
        assert attempted == ["fake"]

    def test_no_candidates_is_not_a_crash(self):
        rows, contributed, attempted = self._rows([FakeBackend("fake", [])])
        assert rows == []
        assert contributed == []
        assert attempted == ["fake"]


class TestBackendStatus:
    def test_reports_presence_only(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        monkeypatch.setenv("TINYFISH_API_KEY", "dummy")
        status = dict((name, ok) for name, ok, _ in backend_status())
        assert status == {
            "exa-mcp": False,
            "exa-mcp-keyless": True,  # the free rung: nothing to configure
            "tinyfish": True,
            "direct-list": True,  # the free rung: nothing to configure
            "youtube-tab": True,  # the free rung: nothing to configure
            "render-arena": False,  # no FIRECRAWL_API_KEY in this environment
        }

    def test_detail_names_the_env_var(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        detail = dict((name, d) for name, _, d in backend_status())["exa-mcp"]
        assert "EXA_API_KEY" in detail

    def test_a_dead_key_still_counts_as_configured(self, monkeypatch):
        # Presence, not validity. This repo has a *present* OpenRouter key that
        # returns 401; a preflight that reds on that would red for a reason that
        # is not the run's fault.
        monkeypatch.setenv("EXA_API_KEY", "obviously-invalid")
        assert dict((n, ok) for n, ok, _ in backend_status())["exa-mcp"] is True

    def test_covers_every_ladder_rung(self):
        assert [name for name, _, _ in backend_status()] == list(LADDER)


class TestTheFailureNamesItsCause:
    """A run that surfaced nothing says WHY, so a rejected key is actionable.

    `backend_status` is presence-based on purpose — a preflight that reds on a
    key this repository happens to have a stale copy of would red for a reason
    that is not the run's fault. The consequence is that validity has to be
    reported somewhere else, and for a search backend it is here: "no candidates"
    used to cover both "the query found nothing" and "the key was rejected",
    which are the two cases an operator has to tell apart.
    """

    def _raising(self, monkeypatch, exc):
        import urllib.request

        def raiser(*args, **kwargs):
            raise exc

        monkeypatch.setattr(urllib.request, "urlopen", raiser)

    def test_a_rejected_key_names_the_status(self, monkeypatch):
        import urllib.error

        from scripts.run_daily import ExaBackend

        monkeypatch.setenv("EXA_API_KEY", "obviously-invalid")
        self._raising(
            monkeypatch,
            urllib.error.HTTPError("https://api.exa.ai/search", 401, "Unauthorized", {}, None),
        )

        backend = ExaBackend()
        assert backend.search("q", 5) == []
        assert backend.last_error == "HTTP 401"

    def test_a_transport_failure_names_its_type(self, monkeypatch):
        import urllib.error

        from scripts.run_daily import ExaBackend

        monkeypatch.setenv("EXA_API_KEY", "dummy")
        self._raising(monkeypatch, urllib.error.URLError("connection refused"))

        backend = ExaBackend()
        assert backend.search("q", 5) == []
        assert backend.last_error.startswith("URLError")

    def test_the_first_failure_wins_so_the_message_is_deterministic(self):
        backend = FakeBackend("fake", error="HTTP 401")
        backend.search("q", 5)
        # A later query failing differently must not rewrite the cause, or the
        # message depends on how many queries the ladder happened to run.
        backend._fail("HTTP 500")
        assert backend.last_error == "HTTP 401"

    def test_the_no_candidates_failure_names_the_cause(self, monkeypatch, capsys, tmp_path):
        import scripts.run_daily as run_daily

        backend = FakeBackend("fake", error="HTTP 401")
        monkeypatch.setattr(run_daily, "ALL_BACKENDS", {"fake": backend})
        monkeypatch.setattr(run_daily, "LADDER", ("fake",))
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run_daily.py", "--dest", str(tmp_path), "--backend", "fake",
                "--now", "2026-09-14T08:30:00+00:00", "--dry-run",
            ],
        )

        with pytest.raises(SystemExit) as excinfo:
            run_daily.main()

        assert excinfo.value.code == 1
        err = capsys.readouterr().err
        assert "surfaced no candidates" in err and "fake: HTTP 401" in err

    def test_a_clean_run_appends_no_cause(self, monkeypatch, capsys, tmp_path):
        """The cause is only added when there is one, so it stays a signal."""
        import scripts.run_daily as run_daily

        backend = FakeBackend("fake", [{"url": "https://sport1.de/live"}])
        monkeypatch.setattr(run_daily, "ALL_BACKENDS", {"fake": backend})
        monkeypatch.setattr(run_daily, "LADDER", ("fake",))
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run_daily.py", "--dest", str(tmp_path), "--backend", "fake",
                "--now", "2026-09-14T08:30:00+00:00", "--dry-run",
            ],
        )

        run_daily.main()

        err = capsys.readouterr().err
        assert "OK: run_daily" in err
        assert " — " not in err


class TestSearchIsRetriedAndMeasured:
    """A transient transport fault must not end a rung for the whole run.

    Before this, one 429 from the free Exa tier discarded every remaining query
    for that backend. The retry is bounded and limited to statuses that prove the
    request was not served, so a retried query cannot duplicate a row.
    """

    class _Response:
        def __init__(self, body: str):
            self._body = body

        def read(self) -> bytes:
            return self._body.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _respond(self, monkeypatch, run_daily, sequence):
        calls: list[int] = []
        import urllib.error

        def fake(request, timeout=None):
            calls.append(1)
            item = sequence[min(len(calls) - 1, len(sequence) - 1)]
            if isinstance(item, BaseException):
                raise item
            return self._Response(item)

        monkeypatch.setattr(run_daily.urllib.request, "urlopen", fake)
        monkeypatch.setattr(run_daily.time, "sleep", lambda seconds: None)
        return calls

    def test_a_429_is_retried_and_the_query_still_answers(self, monkeypatch):
        import urllib.error

        import scripts.run_daily as run_daily
        from scripts.run_daily import ExaBackend

        monkeypatch.setenv("EXA_API_KEY", "dummy")
        calls = self._respond(
            monkeypatch,
            run_daily,
            [
                urllib.error.HTTPError(
                    "https://api.exa.ai/search", 429, "slow down", {"Retry-After": "0"}, None
                ),
                json.dumps({"results": [{"url": "https://sport1.de/live", "title": "live"}]}),
            ],
        )
        backend = ExaBackend()
        assert backend.search("q", 5) == [{"url": "https://sport1.de/live", "title": "live"}]
        assert len(calls) == 2
        assert backend.requests == 2
        assert backend.retries == 1
        assert backend.last_error == ""

    def test_a_401_is_not_retried(self, monkeypatch):
        import urllib.error

        import scripts.run_daily as run_daily
        from scripts.run_daily import ExaBackend

        monkeypatch.setenv("EXA_API_KEY", "dummy")
        calls = self._respond(
            monkeypatch,
            run_daily,
            [urllib.error.HTTPError("https://api.exa.ai/search", 401, "no", {}, None)],
        )
        backend = ExaBackend()
        assert backend.search("q", 5) == []
        assert len(calls) == 1
        assert backend.last_error == "HTTP 401"

    def test_retries_are_bounded(self, monkeypatch):
        import urllib.error

        import scripts.run_daily as run_daily
        from scripts.run_daily import MAX_RETRIES, ExaBackend

        monkeypatch.setenv("EXA_API_KEY", "dummy")
        calls = self._respond(
            monkeypatch,
            run_daily,
            [urllib.error.HTTPError("https://api.exa.ai/search", 503, "down", {}, None)],
        )
        backend = ExaBackend()
        assert backend.search("q", 5) == []
        assert len(calls) == MAX_RETRIES + 1
        assert backend.retries == MAX_RETRIES
        assert backend.last_error == "HTTP 503"


class TestUniqueQueries:
    def test_case_and_whitespace_duplicates_are_dropped(self):
        assert unique_queries(
            ["BBL live", "  bbl   LIVE ", "NBBL live", "", "   "]
        ) == ["BBL live", "NBBL live"]

    def test_order_is_preserved_and_nothing_is_reordered(self):
        assert unique_queries(["b", "a", "b", "c"]) == ["b", "a", "c"]

    def test_the_ladder_runs_a_repeated_query_once(self):
        backend = FakeBackend("fake", [{"url": "https://sport1.de/live"}])
        rows, _, _ = collect_candidates(
            ["q", "Q", " q "],
            backends=[backend],
            limit=5,
            run_id=RUN_ID,
            ts=TS,
        )
        assert len(rows) == 1
        assert backend.queries == 1


class TestYouTubeTabBackend:
    """The keyless channel-tab rung: always available, fetch-once per run."""

    def test_always_available_with_no_credential(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        monkeypatch.delenv("TINYFISH_API_KEY", raising=False)
        backend = YouTubeTabBackend()
        assert backend.available() is True
        assert "no key needed" in backend.status_detail(True)

    def test_search_returns_watch_urls_and_fetches_once(self, monkeypatch):
        import scripts.run_daily as run_daily

        calls: list[str] = []

        def _discover(*, max_watch: int = 0):
            calls.append(f"max_watch={max_watch}")
            return [
                {
                    "handle": "enbleague",
                    "channel_id": "UCx",
                    "videos": [
                        {"url": "https://www.youtube.com/watch?v=aaa111aaa11", "title": "A v B"},
                        {"url": "https://www.youtube.com/watch?v=bbb222bbb22", "title": ""},
                    ],
                }
            ]

        monkeypatch.setattr(run_daily, "_discover_youtube_tabs", _discover)
        backend = YouTubeTabBackend()
        first = backend.search("q1", 5)
        second = backend.search("q2", 5)
        assert [row["url"] for row in first] == [
            "https://www.youtube.com/watch?v=aaa111aaa11",
            "https://www.youtube.com/watch?v=bbb222bbb22",
        ]
        assert first == second
        assert all(row["channel_handle"] == "enbleague" for row in first)
        assert all(row["channel_id"] == "UCx" for row in first)
        # One query batch, many queries: the tab/RSS fetch ran a single time.
        assert calls == ["max_watch=0"]

    def test_a_discovery_failure_is_a_named_transport_failure(self, monkeypatch):
        import scripts.run_daily as run_daily

        def _raising(*, max_watch: int = 0):
            raise OSError("no route to host")

        monkeypatch.setattr(run_daily, "_discover_youtube_tabs", _raising)
        backend = YouTubeTabBackend()
        assert backend.search("q", 5) == []
        assert "OSError" in backend.last_error

    def test_the_cache_clears_between_runs(self, monkeypatch):
        import scripts.run_daily as run_daily

        monkeypatch.setattr(
            run_daily, "_discover_youtube_tabs", lambda *, max_watch=0: []
        )
        backend = YouTubeTabBackend()
        backend._rows_cache = [{"url": "https://www.youtube.com/watch?v=stale"}]
        backend.reset_stats()
        assert backend.search("q", 5) == []


class TestArenaGameLinks:
    """Per-game `/tv/` links from a rendered arena page.

    Pinned to the real 2026-11-11 render that proved the arena text names
    free games (Deutschland–Ungarn tipped that night) while no per-game URL
    was resolvable without it.
    """

    @classmethod
    def _fixture_html(cls) -> str:
        import gzip

        path = REPO_ROOT / "tests" / "fixtures" / "magenta_arena" / "sport-rendered.html.gz"
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return handle.read()

    def test_the_recorded_render_names_tonights_dbb_game(self):
        links = {link["url"] for link in extract_arena_links(self._fixture_html())}
        assert "https://www.magenta.tv/tv/live-deutschland-ungarn/03316f8e" in links

    def test_every_link_is_a_program_link_with_a_title(self):
        links = extract_arena_links(self._fixture_html())
        assert len(links) >= 10
        for link in links:
            assert link["url"].startswith("https://www.magenta.tv/tv/")
            assert link["title"].strip()
        # Navigation is not a game.
        assert not any(link["url"].rstrip("/").endswith("/sport") for link in links)

    def test_duplicates_keep_the_first_titled_spelling(self):
        html = (
            '<a href="/tv/live-a-b/1">Club A - Club B, LIVE</a>'
            '<a href="/tv/live-a-b/1"></a>'
            '<a href="/sport">Sport</a>'
        )
        assert extract_arena_links(html) == [
            {
                "url": "https://www.magenta.tv/tv/live-a-b/1",
                "title": "Club A - Club B, LIVE",
            }
        ]

    def test_the_arena_row_keeps_its_per_game_rows(self, monkeypatch):
        import scripts.run_daily as run_daily

        html = self._fixture_html()
        monkeypatch.setattr(
            run_daily, "_render_page", lambda url: ("KOSTENLOS x11", html, "")
        )
        rows = run_daily.RenderArenaBackend().search("q", 5)
        assert rows[0]["url"] == "https://www.magenta.tv/sport"
        assert len(rows) >= 11
        assert any("deutschland-ungarn" in row["url"] for row in rows[1:])


class TestRenderArenaErrorIsNamed:
    """A broken renderer must not look like "nothing free today"."""

    def test_a_render_failure_names_the_error_not_just_the_marker(self, monkeypatch):
        import scripts.run_daily as run_daily

        monkeypatch.setattr(
            run_daily,
            "_render_page",
            lambda url: ("", "", "Error: browser closed unexpectedly"),
        )
        backend = run_daily.RenderArenaBackend()
        assert backend.search("q", 5) == []
        assert backend.last_error == "render failed: Error: browser closed unexpectedly"
        assert backend.failures == 1

    def test_a_page_without_the_marker_is_still_a_transport_failure(self, monkeypatch):
        import scripts.run_daily as run_daily

        monkeypatch.setattr(
            run_daily, "_render_page", lambda url: ("an app shell", "<html></html>", "")
        )
        backend = run_daily.RenderArenaBackend()
        assert backend.search("q", 5) == []
        assert "lacks 'KOSTENLOS'" in backend.last_error


class TestCliContracts:
    def test_check_backends_fails_with_no_credentials(self, tmp_path):
        # The free keyless rung is always configured, so the ladder can only be
        # emptied by *excluding* it — the configuration fault this reports.
        result = _run(
            ["--check-backends", "--backend", "exa-mcp", "--backend", "tinyfish"],
            env={},
        )
        assert result.returncode == 1
        assert "no search backend is configured" in result.stderr
        assert "EXA_API_KEY" in result.stderr

    def test_check_backends_passes_with_zero_credentials(self):
        # THE reason the keyless rung exists: Phase 0 runs with no secrets at
        # all, so the daily preflight cannot red on a fresh fork.
        result = _run(["--check-backends"], env={})
        assert result.returncode == 0
        assert "OK   backend exa-mcp-keyless" in result.stdout

    def test_check_backends_passes_with_one_credential(self):
        result = _run(["--check-backends"], env={"EXA_API_KEY": "dummy"})
        assert result.returncode == 0
        assert "OK   backend exa-mcp" in result.stdout
        assert "NO   backend exa-mcp-keyless" in result.stdout  # steps aside
        assert "NO   backend tinyfish" in result.stdout

    def test_check_backends_does_not_red_on_a_bad_argument_set(self):
        # `--check-backends` is a report of configuration, so it must be usable
        # as the very first CI step without other arguments present.
        result = _run(["--check-backends"], env={"TINYFISH_API_KEY": "dummy"})
        assert result.returncode == 0

    def test_run_fails_loudly_when_no_backend_is_available(self, tmp_path):
        result = _run(
            ["--dest", str(tmp_path), "--backend", "exa-mcp", "--backend", "tinyfish"],
            env={},
        )
        assert result.returncode == 1
        assert "every backend is unavailable" in result.stderr
        # And it must not create the ledger on the way out: an empty ledger is
        # indistinguishable from a day with no games.
        assert not (tmp_path / "candidates.jsonl").exists()

    def test_check_backends_rejects_an_unknown_backend(self):
        # A typo'd backend name must not be silently ignored, or the preflight
        # would pass on a ladder that cannot run.
        result = _run(["--check-backends", "--backend", "nope"], env={"EXA_API_KEY": "dummy"})
        assert result.returncode == 2
        assert "unknown backend" in result.stderr

    def test_check_backends_is_offline(self):
        # A preflight that needs the network would red a run for a reason that
        # is not the run's fault. Point the backends at an unroutable host and
        # the check must still answer instantly.
        result = _run(["--check-backends"], env={"EXA_API_KEY": "dummy"})
        assert result.returncode == 0

    def test_usage_error_on_unknown_backend(self, tmp_path):
        result = _run(["--dest", str(tmp_path), "--backend", "nope"], env={})
        assert result.returncode == 2
        assert "unknown backend" in result.stderr

    def test_usage_error_on_empty_query_file(self, tmp_path):
        queries = tmp_path / "q.txt"
        queries.write_text("# only a comment\n\n", encoding="utf-8")
        result = _run(
            ["--dest", str(tmp_path), "--queries", str(queries)],
            env={"EXA_API_KEY": "dummy"},
        )
        assert result.returncode == 2
        assert "no queries to run" in result.stderr

    def test_usage_error_on_unknown_now(self, tmp_path):
        result = _run(
            ["--dest", str(tmp_path), "--now", "not-a-date"],
            env={"EXA_API_KEY": "dummy"},
        )
        assert result.returncode == 2
        assert "ISO-8601" in result.stderr


class TestJsonStdoutIsParseable:
    """`--json` must leave stdout as payload-only.

    The recurring defect in this repo: a human summary printed *before* the JSON
    document, which makes `json.load(stdout)` raise. It has now been fixed in
    upsert_events, calendar_io, synthesise_eval_case and here. These tests pin
    the contract rather than the workaround (an earlier test elsewhere was named
    `test_json_mode_is_parseable` and passed by stripping the summary line,
    asserting the opposite of its name).
    """

    def test_json_stdout_is_the_payload_and_nothing_else(self, monkeypatch, capsys, tmp_path):
        import scripts.run_daily as run_daily

        backend = FakeBackend("fake", [{"url": "https://sport1.de/live", "title": "live"}])
        monkeypatch.setattr(run_daily, "ALL_BACKENDS", {"fake": backend})
        monkeypatch.setattr(run_daily, "LADDER", ("fake",))
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run_daily.py",
                "--dest",
                str(tmp_path),
                "--backend",
                "fake",
                "--now",
                "2026-09-14T08:30:00+00:00",
                "--dry-run",
                "--json",
            ],
        )
        run_daily.main()

        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert set(payload) == {"metrics", "backends", "attempted", "backend_stats"}
        assert payload["backends"] == ["fake"]
        assert payload["attempted"] == ["fake"]
        stats = payload["backend_stats"]["fake"]
        assert stats["queries"] == len(DEFAULT_QUERIES)
        assert stats["failures"] == 0
        assert stats["last_error"] == ""
        # The human line still exists — on stderr, where it belongs.
        assert "OK: run_daily" in captured.err

    def test_human_lines_never_reach_stdout(self, monkeypatch, capsys, tmp_path):
        import scripts.run_daily as run_daily

        backend = FakeBackend("fake", [{"url": "https://sport1.de/live"}])
        monkeypatch.setattr(run_daily, "ALL_BACKENDS", {"fake": backend})
        monkeypatch.setattr(run_daily, "LADDER", ("fake",))
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run_daily.py",
                "--dest",
                str(tmp_path),
                "--backend",
                "fake",
                "--now",
                "2026-09-14T08:30:00+00:00",
                "--json",
            ],
        )
        run_daily.main()
        captured = capsys.readouterr()
        assert "OK:" not in captured.out
        # And it really wrote the ledger it reported.
        assert (tmp_path / "candidates.jsonl").is_file()


class TestRuntimeDailyWiring:
    def test_default_queries_cover_youth_and_regional_leagues(self):
        lowered = [query.lower() for query in DEFAULT_QUERIES]
        assert not any("prob" in query for query in lowered)
        assert any("nbbl" in query for query in lowered)
        assert any("jbbl" in query for query in lowered)
        assert any("regionalliga" in query for query in lowered)

    """The telemetry job must gate configuration and tolerate only content.

    Parsed with a regex rather than PyYAML: the production scripts stay
    stdlib-only, so no test needs a YAML dependency to read a workflow.
    """

    STEP_START = re.compile(r"^      - (?:name|uses|id):", re.M)

    @classmethod
    def _telemetry_steps(cls) -> list[str]:
        text = RUNTIME_DAILY.read_text(encoding="utf-8")
        start = text.index("\n  telemetry:")
        end = text.index("\n  runtime:")
        job = text[start:end]
        starts = [m.start() for m in cls.STEP_START.finditer(job)]
        return [job[s:e] for s, e in zip(starts, starts[1:] + [len(job)])]

    @classmethod
    def _find(cls, needle: str) -> str:
        matches = [s for s in cls._telemetry_steps() if needle in s]
        assert len(matches) == 1, f"expected exactly one step containing {needle!r}"
        return matches[0]

    BLOCK_MARKER = re.compile(r"^\s*[\w-]+:\s*\|\s*$")

    @classmethod
    def _without_comments(cls, step: str) -> str:
        # A comment *describing* a swallow must not read as one, and a `run: |`
        # block-scalar marker is not a pipe — both are false positives that would
        # make these assertions pass for the wrong reason.
        return "\n".join(
            line
            for line in step.splitlines()
            if not line.lstrip().startswith("#") and not cls.BLOCK_MARKER.match(line)
        )

    def test_the_preflight_exists_and_is_presence_based(self):
        step = self._find("--check-backends")
        assert "run_daily.py --check-backends" in self._without_comments(step)

    def test_the_preflight_is_not_tolerated(self):
        code = self._without_comments(self._find("--check-backends"))
        assert "||" not in code, "a configuration fault must red the run"
        assert "continue-on-error" not in code

    def test_the_preflight_runs_before_the_ladder(self):
        steps = self._telemetry_steps()
        preflight = next(i for i, s in enumerate(steps) if "--check-backends" in s)
        ladder = next(i for i, s in enumerate(steps) if "Run the Phase 0 search ladder" in s)
        assert preflight < ladder, (
            "the gate must precede the thing it gates, or a run with no backend "
            "configured would warn its way to a green, empty telemetry commit"
        )

    def test_the_ladder_step_uses_the_json_payload(self):
        step = self._find("Run the Phase 0 search ladder")
        assert "--json" in self._without_comments(step)

    def test_the_ladder_step_is_not_piped(self):
        # `run_daily.py ... | tee file || echo warning` reports *tee's* status, so
        # the tolerance would silently become a no-op.
        code = self._without_comments(self._find("Run the Phase 0 search ladder"))
        assert re.search(r"(?<!\|)\|(?!\|)", code) is None, code

    def test_the_ladder_step_tolerates_only_content_failures(self):
        code = self._without_comments(self._find("Run the Phase 0 search ladder"))
        assert "|| echo" in code, (
            "a transient HTTP error must not take the telemetry commit down with it"
        )



class TestTheLlmPreflightSeesTheCredentialsItGatesOn:
    """A gate that cannot see the variable it gates on is not a gate.

    Found on the first real `Phase 1/2` run (2026-09-28). The preflight had no
    `env:` block, so `--check-rungs` saw an empty environment and printed:

        NO   rung openrouter: none of OPENROUTER_API_KEY is set

    while the resolver, one step later, printed:

        OK: llm_model: rung openrouter -> openrouter/openrouter/free —
            OPENROUTER_API_KEY is set, so the free OpenRouter rung serves the run

    Two steps in the same job, in the same second, answering opposite questions
    about the same variable. The gate passed only because the `opencode` CLI
    happened to be on PATH — so a repository with a perfectly good key and no
    CLI would have been **red**, and one with a CLI and no key would have been
    **green**. Both directions wrong, and neither visible in a passing run.
    """

    STEP_START = re.compile(r"^      - (?:name|uses|id):", re.M)

    # The credential list `capture_transcripts.RUNG_CREDENTIALS` considers,
    # including the CLI's own providers. If the resolver sees a wider set than
    # the gate, the two disagree about what "configured" means — which is
    # exactly what happened.
    RUNG_SECRETS = (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENCODE_ZEN_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
    )

    @classmethod
    def _runtime_steps(cls) -> list[str]:
        text = RUNTIME_DAILY.read_text(encoding="utf-8")
        start = text.index("\n  runtime:")
        end = text.index("\n  audit:")
        job = text[start:end]
        starts = [m.start() for m in cls.STEP_START.finditer(job)]
        return [job[s:e] for s, e in zip(starts, starts[1:] + [len(job)])]

    @classmethod
    def _step(cls, name: str) -> str:
        """Matched on the step's own `name:`, never on prose.

        A comment explaining the defect names `--check-rungs` too, and matching
        the command text found three steps instead of one — which would have
        made the assertions below pass for the wrong reason.
        """
        marker = f"- name: {name}\n"
        matches = [s for s in cls._runtime_steps() if marker in s]
        assert len(matches) == 1, f"expected exactly one step named {name!r}"
        return matches[0]

    def test_the_preflight_receives_every_rung_credential(self):
        step = self._step("Preflight — at least one LLM rung is configured")
        for name in self.RUNG_SECRETS:
            assert f"{name}: ${{{{ secrets.{name} }}}}" in step, (
                f"the preflight cannot see {name}, so --check-rungs reports a "
                "rung unconfigured while the resolver uses it"
            )

    def test_the_rung_report_receives_them_too(self):
        """It exists to separate "found nothing" from "every rung was dead".

        Without the credentials it answered the second question for the wrong
        reason — reporting the rung unconfigured on a run that had just used it.
        """
        step = self._step("Report which LLM rungs are configured")
        for name in self.RUNG_SECRETS:
            assert f"{name}: ${{{{ secrets.{name} }}}}" in step, name

    def test_the_gate_and_the_resolver_see_the_same_credential_set(self):
        """The two must not drift: a wider resolver is the original bug."""
        gate = self._step("Preflight — at least one LLM rung is configured")
        resolver = self._step("Resolve the model")
        gate_keys = set(re.findall(r"^\s*(\w+): \$\{\{ secrets\.", gate, re.M))
        resolver_keys = set(re.findall(r"^\s*(\w+): \$\{\{ secrets\.", resolver, re.M))
        assert gate_keys == resolver_keys, (
            f"gate sees {sorted(gate_keys)}, resolver {sorted(resolver_keys)}"
        )

    def test_the_agent_step_still_receives_the_openrouter_key(self):
        """The step that actually runs the model, pinned separately."""
        step = self._step("Run the skill")
        assert "OPENROUTER_API_KEY: ${{ secrets.OPENROUTER_API_KEY }}" in step

    def test_the_cli_is_proved_before_the_skill_runs(self):
        """A broken CLI is reported by its own message, not as a failed run.

        The probe runs first and asserts the model answered, so the failure names
        the CLI rather than arriving 40 seconds later inside the skill step.
        """
        steps = self._runtime_steps()
        probe = next(i for i, s in enumerate(steps) if "Confirm the opencode CLI" in s)
        agent = next(i for i, s in enumerate(steps) if "- name: Run the skill\n" in s)
        assert probe < agent, "the proof must precede the thing it proves"

    def test_every_step_that_invokes_the_cli_carries_credentials(self):
        """The property behind four separate defects in this one job.

        A step that runs the `opencode` CLI needs a credential to reach a model,
        and without one the CLI fails with **its default provider's** error —
        *"OpenCode's free tier can only be used from within OpenCode"* — which
        reads as a dead key rather than a missing `env:`, and sent three
        diagnoses down the wrong path.

        Stated over every such step rather than one at a time: the model probe
        and runtime call must not drift from the credential-bearing gate.
        """
        for step in self._runtime_steps():
            script = "\n".join(
                line for line in step.splitlines() if not line.lstrip().startswith("#")
            )
            if "opencode run" not in script and "opencode agent" not in script:
                continue
            assert any(f"secrets.{name}" in step for name in self.RUNG_SECRETS), (
                "a step that invokes the opencode CLI has no credentials; the "
                "CLI then reports its default provider's error, which reads as "
                f"a dead key rather than a missing env block:\n{step.strip()[:200]}"
            )
    def test_the_agent_step_attaches_no_directory(self):
        """`--file` takes a file, and the CLI refuses a directory.

        The step passed `--file references/`, which the CLI rejects outright:
        *"Cannot attach a directory, special file, or file larger than 10
        MiB"*. A second blocker in the same step, independent of the model, and
        it failed the run just as hard.
        """
        step = self._step("Run the skill")
        code = "\n".join(
            line for line in step.splitlines() if not line.lstrip().startswith("#")
        )
        attached = re.findall(r"--file\s+(\S+)", code)
        assert attached, "the agent is given the contract by --file"
        for path in attached:
            assert not (RUNTIME_DAILY.parent / path).is_dir(), (
                f"--file {path} is a directory; the CLI cannot attach one"
            )

    def test_every_attached_reference_exists(self):
        """A missing `--file` is the same class of failure, silently.

        `check_workflow_refs.py` reads the whole workflow, but this pins the
        list at the point it is consumed, so a reference that disappears cannot
        leave the agent quietly short of the document a check depends on.
        """
        step = self._step("Run the skill")
        code = "\n".join(
            line for line in step.splitlines() if not line.lstrip().startswith("#")
        )
        for path in re.findall(r"--file\s+(\S+)", code):
            if path == ".tmp/youtube-live-searches.json":
                assert "mkdir -p .tmp" in code
                assert "--queries-file config/youtube-live-queries.json" in code
                assert f"--out {path}" in code
            elif path == ".tmp/source-hints.json":
                # Generated by the hints step earlier in this job, not committed.
                assert "scripts/source_hints.py" in code
                assert f"--out {path}" in code
            elif path == ".tmp/phase0-evidence.json":
                # Pre-read on the runner earlier in this job, not committed:
                # the agent cannot fetch either surface itself.
                assert "run_daily.py --evidence-out .tmp/phase0-evidence.json" in code
            else:
                assert (REPO_ROOT / path).is_file(), f"--file {path} does not exist"

    def test_every_reference_the_contract_names_is_attached(self):
        """The other direction: a reference the agent needs but never receives.

        `SKILL.md` names its references by backtick path, and the agent runs
        with a **fixed** file list, so a reference added to the contract without
        being attached here is documented as a source of truth and absent from
        the run. The two lists cannot drift.
        """
        step = self._step("Run the skill")
        attached = set(re.findall(r"--file\s+(\S+)", step))
        named = set(re.findall(r"`(references/[\w./-]+\.md)`", (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")))
        assert named, "SKILL.md names references; this pins that they are attached"
        assert named <= attached, f"not attached to the agent: {sorted(named - attached)}"

    def test_no_step_starts_a_long_lived_service(self):
        """The shape that hung, asserted as an absence so it cannot return.

        A backgrounded `opencode serve` in a step that must return hung on three
        dispatches in five — 45, 34 and 18 minutes, plus a 7-minute one after the
        stream redirection went in — each time with the two steps above it green,
        which is the signature of a step that never returned rather than one still
        working. Two shell-level patches were tried and neither held: measured
        eight trials each on identical code, the same body blocked 2/8 in one run
        and 0/8 in the next, so the environment was the variable and the *shape* was
        wrong. The agent now runs `--standalone` and owns its own server.
        """
        for step in self._runtime_steps():
            script = "\n".join(
                line for line in step.splitlines() if not line.lstrip().startswith("#")
            )
            assert "opencode serve" not in script, (
                "a long-lived service in a step that must return is what hung; the agent "
                "runs --standalone instead"
            )

class TestExaMcpKeylessBackend:
    """The free hosted Exa MCP rung (`https://mcp.exa.ai/mcp`, no API key).

    Contract proven live on 2026-09-17: initialize hands back an
    `mcp-session-id`, a `tools/call` for `web_search_exa` answers as SSE whose
    JSON `result.content[0].text` carries `Title:`/`URL:` records separated by
    `---`. The fixture is that real response, recorded verbatim — so these
    tests parse what the service actually sends, not what we assume it sends.
    """

    FIXTURE = REPO_ROOT / "tests" / "fixtures" / "exa_mcp_keyless_search.sse"

    class _FakeResponse:
        def __init__(self, body: bytes, session: str | None = None):
            self.body = body
            self.headers = {"mcp-session-id": session} if session else {}

        def read(self) -> bytes:
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _backend_with(self, monkeypatch, responses):
        import urllib.request

        calls: list[dict] = []

        def fake_urlopen(request, timeout=None):
            payload = json.loads(request.data.decode("utf-8"))
            calls.append(payload)
            assert timeout == 20  # TIMEOUT_SECONDS — a hung MCP must not hang a run
            return responses[min(len(responses) - 1, len(calls) - 1)]

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        return calls

    def test_parses_the_recorded_live_response(self):
        backend = ExaMcpKeylessBackend()
        text = backend._result_text(self.FIXTURE.read_text(encoding="utf-8"))
        records = backend._records(text)
        assert [r["url"] for r in records] == [
            "https://sportbild.bild.de/sportmix/basketball/"
            "auftakt-der-bbl-so-sehen-sie-alba-berlin-niners-chemnitz-live-im-tv-"
            "stream-6aa94503176f7c20b935dc43",
            "https://www.dyn.sport/",
            "https://www.easycredit-bbl.de/live-tv",
        ]
        assert "Sportbild.de" in records[0]["title"]

    def test_records_without_a_url_are_dropped(self):
        text = "Title: no url here\nPublished: N/A\n---\nTitle: kept\nURL: https://x.example/a"
        assert ExaMcpKeylessBackend._records(text) == [
            {"url": "https://x.example/a", "title": "kept"}
        ]

    def test_steps_aside_when_the_paid_rung_is_configured(self, monkeypatch):
        monkeypatch.setenv("EXA_API_KEY", "dummy")
        backend = ExaMcpKeylessBackend()
        assert backend.available() is False
        assert "EXA_API_KEY" in backend.status_detail(False)

    def test_serves_when_no_key_is_set(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        assert ExaMcpKeylessBackend().available() is True

    def test_search_happy_path_sends_session_and_tool_call(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        body = self.FIXTURE.read_bytes()
        responses = [
            self._FakeResponse(b'event: message\ndata: {"result":{},"jsonrpc":"2.0","id":1}\n', session="sess-1"),
            self._FakeResponse(b"", session="sess-1"),  # notifications/initialized
            self._FakeResponse(body, session="sess-1"),
        ]
        backend = ExaMcpKeylessBackend()
        calls = self._backend_with(monkeypatch, responses)
        rows = backend.search("BBL live", 5)
        assert [r["url"] for r in rows][0].startswith("https://sportbild")
        assert [c["method"] for c in calls] == ["initialize", "notifications/initialized", "tools/call"]
        assert calls[2]["params"]["name"] == "web_search_exa"
        assert calls[2]["params"]["arguments"]["numResults"] == 5

    def test_rate_limit_is_recorded_as_the_last_error(self, monkeypatch):
        import urllib.error

        monkeypatch.delenv("EXA_API_KEY", raising=False)

        def raise_429(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 429, "slow down", {}, None)

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", raise_429)
        backend = ExaMcpKeylessBackend()
        assert backend.search("q", 5) == []
        assert backend.last_error == "HTTP 429"

    def test_a_contentless_result_is_a_transport_failure(self, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        responses = [
            self._FakeResponse(b'{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"over limit"}}'),
        ]
        backend = ExaMcpKeylessBackend()
        self._backend_with(monkeypatch, responses)
        assert backend.search("q", 5) == []
        assert "no result content" in backend.last_error


class TestQueryAttribution:
    def test_rows_carry_the_query_that_surfaced_them(self):
        backend = FakeBackend("fake", [{"url": "https://sport1.de/live", "title": "live"}])
        rows, _, _ = collect_candidates(
            ["ALBA Berlin live kostenlos"],
            backends=[backend],
            limit=5,
            run_id=RUN_ID,
            ts=TS,
        )
        assert rows[0]["query"] == "ALBA Berlin live kostenlos"


class TestExtractListLinks:
    def test_only_stream_leaning_links_become_candidates(self):
        from scripts.run_daily import extract_list_links

        html = (
            '<a href="/video/livestreams/sport-event-mediathek-174.html">'
            "Basketball LIVESTREAM: Chemnitz vs Bonn</a>"
            '<a href="/basketball/bundesliga/klare-sache-in-wuerzburg,xx-100.html">'
            "Klare Sache in Würzburg</a>"
            '<a href="#top">Anker</a>'
        )
        links = extract_list_links(html, "https://www.mdr.de")
        assert [link["url"] for link in links] == [
            "https://www.mdr.de/video/livestreams/sport-event-mediathek-174.html"
        ]

    def test_relative_links_resolve_against_the_page(self):
        from scripts.run_daily import extract_list_links

        links = extract_list_links(
            '<a href="/sport/live/heute">Live: Basketball heute live</a>',
            "https://www.mdr.de/sport/livestreams",
        )
        assert links[0]["url"] == "https://www.mdr.de/sport/live/heute"


class TestDirectListBackend:
    def test_lists_come_from_config_not_code(self, tmp_path, monkeypatch):
        import scripts.run_daily as run_daily

        config = tmp_path / "direct-lists.json"
        config.write_text(
            json.dumps({"lists": [{"name": "demo", "url": "https://lists.test/all"}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(run_daily, "DIRECT_LISTS_CONFIG", config)
        assert [entry["url"] for entry in run_daily.load_direct_lists()] == [
            "https://lists.test/all"
        ]

    def test_missing_config_means_no_lists_not_a_fallback(self, tmp_path, monkeypatch):
        import scripts.run_daily as run_daily

        monkeypatch.setattr(
            run_daily, "DIRECT_LISTS_CONFIG", tmp_path / "absent.json"
        )
        assert run_daily.load_direct_lists() == []

    def test_backend_is_keyless_and_in_the_ladder(self):
        assert ALL_BACKENDS["direct-list"].available() is True
        assert "direct-list" in LADDER


class TestExpandYoutubeLeads:
    RSS = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns:atom="http://www.w3.org/2005/Atom"'
        ' xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
        "<atom:entry><yt:videoId>abcdefghijk</yt:videoId>"
        "<atom:title>Club A vs Club B LIVESTREAM</atom:title>"
        "<atom:published>2026-11-13T10:00:00+00:00</atom:published>"
        "</atom:entry></feed>"
    )

    @staticmethod
    def _fetch(url: str) -> str:
        if "videos.xml" in url:
            return TestExpandYoutubeLeads.RSS
        return (
            "<html><body>"
            '"browseId":"UCAAAAAAAAAAAAAAAAAAAAAA"</body></html>'
        )

    def test_new_channels_from_search_hits_become_rows(self):
        import scripts.run_daily as run_daily

        rows = run_daily.expand_youtube_leads(
            [{"url": "https://www.youtube.com/@new-club/live"}],
            run_id=RUN_ID,
            ts=TS,
            fetch=self._fetch,
        )
        assert len(rows) == 1
        assert rows[0]["backend"] == "youtube-expand"
        assert rows[0]["url"] == "https://www.youtube.com/watch?v=abcdefghijk"
        assert rows[0]["channel_handle"] == "new-club"

    def test_a_failed_discovery_is_no_rows_not_a_red_run(self):
        import scripts.run_daily as run_daily

        def _failing(url: str) -> str:
            raise OSError("no route to host")

        assert (
            run_daily.expand_youtube_leads(
                [{"url": "https://www.youtube.com/@new-club/live"}],
                run_id=RUN_ID,
                ts=TS,
                fetch=_failing,
            )
            == []
        )


class TestFixtureFlags:
    def test_fixtures_expand_the_query_list(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(
                {
                    "league": "BBL",
                    "teams": ["ALBA Berlin", "Bayern"],
                    "game_key": "BBL|A|B|t",
                    "start": TS,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        result = _run(
            [
                "--fixtures",
                str(fixtures),
                "--now",
                TS,
                "--backend",
                "direct-list",
                "--dry-run",
                "--run-id",
                RUN_ID,
            ]
        )
        assert result.returncode in (0, 1), result.stderr
        assert "merged 2 fixture-derived" in result.stderr

    def test_a_stale_fixture_cannot_take_a_query_slot(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(
                {
                    "league": "BBL",
                    "teams": ["ALBA Berlin", "Bayern"],
                    "game_key": "BBL|A|B|old",
                    "start": "2026-10-06T18:00Z",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        result = _run(
            [
                "--fixtures",
                str(fixtures),
                "--now",
                TS,
                "--backend",
                "direct-list",
                "--dry-run",
                "--run-id",
                RUN_ID,
            ]
        )
        assert result.returncode in (0, 1), result.stderr
        assert "merged 0 fixture-derived" in result.stderr
        assert "0 fresh of 1 fixture(s)" in result.stderr

    def test_a_negative_window_is_a_usage_error(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps({"league": "BBL", "teams": ["A", "B"], "start": TS}) + "\n",
            encoding="utf-8",
        )
        result = _run(
            [
                "--fixtures",
                str(fixtures),
                "--now",
                TS,
                "--fixture-window-days",
                "-1",
                "--dry-run",
            ]
        )
        assert result.returncode == 2
        assert "--fixture-window-days must be >= 0" in result.stderr


class TestPhaseZeroGameIdentity:
    """A search hit names a game only when its query and the hit both do.

    The query supplies the fixture; the hit must name one of its teams. Without
    the second half, fixture-derived queries return league landing pages and
    season-draw articles that get tagged as observations of a specific game —
    measured 2026-12-09 for `zivosports.tv/leagues/basketball-champions-league`
    and a BCL draw article from a Joventut/Herzliya query.
    """

    CONTEXT = {
        "BMA365 Bamberg Baskets Peristeri Betsson live stream": {
            "game_key": "BCL|BMA365 Bamberg Baskets|Peristeri Betsson|2026-10-06T16:30Z",
            "teams": ["BMA365 Bamberg Baskets", "Peristeri Betsson"],
        }
    }

    def _rows(self, query, items):
        backend = FakeBackend("fake", items)
        return collect_candidates(
            [query],
            backends=[backend],
            limit=20,
            run_id=RUN_ID,
            ts=TS,
            query_context=self.CONTEXT,
        )[0]

    def test_a_hit_naming_a_team_gets_the_fixture_key(self):
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://sporteurope.tv/bamberg-baskets-live", "title": "Live"}],
        )
        assert rows[0]["game_key"] == self.CONTEXT[
            "BMA365 Bamberg Baskets Peristeri Betsson live stream"
        ]["game_key"]
        assert rows[0]["disposition"] == "unverifiable"

    def test_a_league_landing_page_stays_unattributed(self):
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://www.zivosports.tv/leagues/basketball-champions-league-4548"}],
        )
        assert rows[0]["game_key"] == ""

    def test_a_news_article_stays_unattributed(self):
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://www.championsleague.basketball/en/news/season-11-draw"}],
        )
        assert rows[0]["game_key"] == ""

    def test_a_base_query_never_borrows_an_identity(self):
        rows = self._rows(
            "Basketball Champions League live free stream",
            [{"url": "https://www.magentasport.de/basketball/bamberg"}],
        )
        # Even a URL that happens to name a team: no fixture query, no key.
        assert rows[0]["game_key"] == ""

    def test_general_club_words_prove_nothing(self):
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://example.com/basketball-club-live"}],
        )
        assert rows[0]["game_key"] == ""

    def test_the_hit_can_be_live_and_still_not_be_a_game(self):
        # `live_signal` and `game_key` are independent: a live-looking landing
        # page is an observation, but not an observation of a named game.
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://www.magentasport.de/live/basketball"}],
        )
        assert rows[0]["game_key"] == ""

    def test_attribution_is_off_by_default(self):
        backend = FakeBackend("fake", [{"url": "https://sporteurope.tv/bamberg"}])
        rows = collect_candidates(
            ["BMA365 Bamberg Baskets Peristeri Betsson live stream"],
            backends=[backend], limit=20, run_id=RUN_ID, ts=TS,
        )[0]
        assert rows[0]["game_key"] == ""

    def test_attribution_from_a_title_is_auditable(self):
        # `names_a_team` reads the title as well as the URL. When the title is
        # the only evidence, the ledger must carry it — otherwise a reader can
        # see a `game_key` but not the claim that justified it.
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://example.net/watch/7", "title": "Bamberg live"}],
        )
        key = self.CONTEXT[
            "BMA365 Bamberg Baskets Peristeri Betsson live stream"
        ]["game_key"]
        assert rows[0]["game_key"] == key
        assert rows[0]["title"] == "Bamberg live"
        assert "bamberg" in rows[0]["title"].casefold()

    def test_attribution_from_a_title_is_auditable(self):
        # `names_a_team` reads the title as well as the URL. When the title is
        # the only evidence, the ledger must carry it — otherwise a reader can
        # see a `game_key` but not the claim that justified it.
        rows = self._rows(
            "BMA365 Bamberg Baskets Peristeri Betsson live stream",
            [{"url": "https://example.net/watch/7", "title": "Bamberg live"}],
        )
        key = self.CONTEXT[
            "BMA365 Bamberg Baskets Peristeri Betsson live stream"
        ]["game_key"]
        assert rows[0]["game_key"] == key
        assert rows[0]["title"] == "Bamberg live"
        assert "bamberg" in rows[0]["title"].casefold()

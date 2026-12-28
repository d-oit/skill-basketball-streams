"""Tests for scripts/league_watch.py — the in-day league-channel discovery pass.

The defect these pin. `runtime-daily.yml` runs once a day at 08:30 UTC, and the
two approved league channels publish late: measured 2026-12-10, `@legabasket`
created the Varese vs Maxima Roma broadcast (tip 2026-12-13 11:30 CET) at
**16:34 UTC**, eight hours after that morning's pass. Nothing looked again until
the next morning, by which point the live-only gate rejects a played game
permanently — so the event could never be created (issue #122).

Three things are worth testing, and they fail in different ways:

1. **The comparison.** A pass that reports "new" for an unchanged placeholder
   dispatches a full runtime run every time it looks, which is expensive and
   noisy; a pass that reports "nothing new" for a real broadcast is the defect
   itself. So the diff is pinned on both sides.
2. **The quiet-day trap.** `youtube_tab.discover()` answers `videos == []` for a
   channel that published nothing *and* for a channel whose fetches all failed.
   A pass that records the second as "nothing new" is the vacuous green
   `AGENTS.md` keeps warning about, so the surfaces report is pinned too.
3. **The wiring.** A dispatch nobody listens to is a dead end, and a recorded
   poll leaking into production would silently stop all fetching. The workflow
   is read as text here, the way the `write_mode` tests read theirs.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

import scripts.league_watch as league_watch
from scripts.league_watch import (
    BACKEND,
    MAX_DISPATCH_ATTEMPTS,
    STATE_VERSION,
    LeagueWatchError,
    actionable,
    diff,
    dispatch_outcome,
    is_basketball_nba_title,
    ledger_rows,
    load_state,
    load_watch_channels,
    merge_state,
    poll,
    retryable_rows,
    video_rows,
    watch_title_filter,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "league_watch.py"
CONFIG = REPO_ROOT / "config" / "youtube-live-queries.json"
SOURCES = REPO_ROOT / "config" / "sources.json"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "league-watch.yml"
RUNTIME_DAILY = WORKFLOWS / "runtime-daily.yml"
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "league-watch"

NOW = datetime(2026, 12, 10, 16, 40, tzinfo=timezone.utc)


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd or REPO_ROOT),
    )


def _outputs(proc: subprocess.CompletedProcess) -> dict[str, str]:
    """The `$GITHUB_OUTPUT` payload: every stdout line must be `key=value`."""
    pairs: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        assert "=" in line, f"stdout line is not a GITHUB_OUTPUT pair: {line!r}"
        key, _, value = line.partition("=")
        pairs[key] = value
    return pairs


def _write_runs(path: Path, runs: list[dict]) -> Path:
    path.write_text(
        json.dumps({"total_count": len(runs), "workflow_runs": runs}),
        encoding="utf-8",
    )
    return path


def _run_record(**changes) -> dict:
    row = {
        "id": 1001,
        "event": "repository_dispatch",
        "status": "completed",
        "conclusion": "success",
        "created_at": (NOW + timedelta(seconds=30)).isoformat(),
    }
    row.update(changes)
    return row


RSS = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <entry>
    <yt:videoId>_g5_ahbDul0</yt:videoId>
    <title>Varese vs Maxima Roma | 11a Giornata</title>
    <published>2026-12-10T16:34:00+00:00</published>
  </entry>
</feed>
"""
TAB = '<script>var ytInitialData = {"videoId":"_g5_ahbDul0"};</script>'
WATCH = (
    '{"videoDetails": {"videoId": "_g5_ahbDul0", "title": "Varese vs Maxima Roma"},'
    ' "liveBroadcastDetails": {"isLiveNow": false,'
    ' "startTimestamp": "2026-12-13T10:30:00Z"}}'
)


def _fetch_map(mapping: dict[str, str]):
    def _fetch(url: str) -> str:
        for fragment, body in mapping.items():
            if fragment in url:
                return body
        raise OSError(f"no recorded response for {url}")

    return _fetch


def _failing_fetch(url: str) -> str:
    raise OSError(f"connection refused: {url}")


class TestWatchConfig:
    def test_the_league_channels_and_sky_sport_de_are_watched(self):
        """The flag is on the channel entry, and Sky Sport is filtered to basketball.

        `config/youtube-live-queries.json` is the one registry of handles and
        channel ids; a second list would drift. This pins the flag's location as
        much as its contents.
        """
        watched = load_watch_channels(CONFIG)
        assert [entry["handle"] for entry in watched] == [
            "legabasket",
            "basketliga",
            "dynbasketball",
            "aycorpsports",
            "skysportde",
        ]
        assert all(entry["channel_id"].startswith("UC") for entry in watched)
        by_handle = {entry["handle"]: entry for entry in watched}
        assert by_handle["skysportde"]["watch_filter"] == "basketball_nba"
        assert by_handle["legabasket"].get("watch_filter") is None
        assert by_handle["basketliga"].get("watch_filter") is None
        assert by_handle["dynbasketball"].get("watch_filter") is None
        assert by_handle["aycorpsports"]["watch_filter"] == "basketball_nba"

    def test_an_unknown_watch_filter_is_a_config_fault(self, tmp_path: Path):
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps(
                {
                    "channels": [
                        {
                            "handle": "skysportde",
                            "channel_id": "UCuOwl-VgqBHOzR8hWnonBcA",
                            "watch": True,
                            "watch_filter": "football",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(LeagueWatchError, match="unknown watch_filter"):
            load_watch_channels(config)

    def test_an_unknown_filter_name_is_a_fault_for_the_poll_seam(self):
        with pytest.raises(LeagueWatchError, match="unknown watch_filter"):
            watch_title_filter("football")

    def test_every_watched_channel_is_an_approved_source(self):
        """A watched channel must be approved, not merely listed.

        Otherwise the pass spends its fetches on a handle Check 3 would reject.
        """
        sources = json.loads(SOURCES.read_text(encoding="utf-8"))
        approved = {
            str(handle).rsplit("@", 1)[-1].lower()
            for source in sources.get("sources") or []
            for handle in source.get("handles") or []
            if "@" in str(handle)
        }
        for entry in load_watch_channels(CONFIG):
            assert entry["handle"] in approved

    def test_a_config_that_flags_nothing_is_a_fault(self, tmp_path: Path):
        """Watching no channel would look exactly like a quiet day."""
        config = tmp_path / "config.json"
        config.write_text(
            json.dumps({"channels": [{"handle": "fiba", "channel_id": "UCx"}]}),
            encoding="utf-8",
        )
        with pytest.raises(LeagueWatchError, match="flags no channel"):
            load_watch_channels(config)

    def test_the_cli_exits_1_on_an_unflagged_config(self, tmp_path: Path):
        config = tmp_path / "config.json"
        config.write_text(json.dumps({"channels": []}), encoding="utf-8")
        proc = _run("--config", str(config), "--now", NOW.isoformat())
        assert proc.returncode == 1
        assert "flags no channel" in proc.stderr
        assert proc.stdout == ""


class TestBasketballNbaFilter:
    @pytest.mark.parametrize(
        "title",
        [
            "LIVE 🔴 NBA Christmas Game 🏀🎄 San Antonio Spurs @ New York Knicks",
            "Basketball live: ALBA Berlin vs Bayern München",
            "LIVE: Lakers vs Celtics",
            "EasyCredit BBL: ALBA Berlin vs NINERS Chemnitz",
            "EuroLeague: Real Madrid vs Panathinaikos",
            "LIVE 🏀 Berlin vs Hamburg",
        ],
    )
    def test_basketball_and_nba_titles_pass(self, title):
        assert is_basketball_nba_title(title) is True

    @pytest.mark.parametrize(
        "title",
        [
            "LIVE: FC Bayern München vs Borussia Dortmund",
            "Premier League Konferenz: Arsenal vs Chelsea",
            "Sky Sport Bundesliga live",
            "Tennis: Zverev im Halbfinale",
            "Formel 1 Rennen live",
            "Handball: Füchse Berlin vs THW Kiel",
        ],
    )
    def test_other_sky_sports_are_filtered(self, title):
        """Football is the trap: relevance.py knows `bayern`, the Sky filter must not."""
        assert is_basketball_nba_title(title) is False

    def test_an_empty_title_fails_open(self):
        assert is_basketball_nba_title("") is True


class TestPoll:
    def test_a_healthy_poll_records_the_surfaces_and_enriches_from_watch_pages(self):
        """`surfaces_ok` must reflect what answered, not what was returned."""
        report = poll(
            [{"handle": "legabasket", "channel_id": "UCKuhExlRMWgfcaD__HtN1yw"}],
            fetch=_fetch_map({"feeds/videos.xml": RSS, "/streams": TAB, "watch?v=": WATCH}),
            max_watch=6,
        )
        assert report["surfaces_ok"] is True
        channel = report["channels"][0]
        assert channel["surfaces"] == {"rss": True, "tab": True}
        video = channel["videos"][0]
        assert video["scheduled_start"] == "2026-12-13T10:30:00Z"
        assert "Varese" in video["title"]

    def test_every_failed_fetch_is_not_a_quiet_day(self):
        """The trap: `discover` swallows the error, so `videos: []` alone lies.

        2026-12-10's pass would have reported "nothing new" for a timed-out
        network exactly as it would for a league that published nothing — and
        the state file would have been advanced, hiding the row for good.
        """
        report = poll(
            [{"handle": "legabasket", "channel_id": "UCKuhExlRMWgfcaD__HtN1yw"}],
            fetch=_failing_fetch,
        )
        assert report["channels"][0]["videos"] == []
        assert report["channels"][0]["surfaces"] == {"rss": False, "tab": False}
        assert report["surfaces_ok"] is False

    def test_sky_sport_poll_keeps_basketball_and_skips_other_sports_watch_fetches(self):
        """The filter runs before enrichment, so Sky football costs no watch page."""
        rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <entry>
    <yt:videoId>football001</yt:videoId>
    <title>LIVE: FC Bayern München vs Borussia Dortmund</title>
    <published>2026-12-25T14:00:00+00:00</published>
  </entry>
  <entry>
    <yt:videoId>nbagame0001</yt:videoId>
    <title>LIVE 🔴 NBA Christmas Game 🏀🎄 San Antonio Spurs @ New York Knicks</title>
    <published>2026-12-25T13:00:00+00:00</published>
  </entry>
</feed>
"""
        watch = (
            '{"videoDetails": {"videoId": "nbagame0001", "title": '
            '"LIVE 🔴 NBA Christmas Game 🏀🎄 San Antonio Spurs @ New York Knicks"},'
            ' "liveBroadcastDetails": {"isLiveNow": false,'
            ' "startTimestamp": "2026-12-25T16:55:00Z"}}'
        )
        requested: list[str] = []

        def fetch(url: str) -> str:
            requested.append(url)
            if "feeds/videos.xml" in url:
                return rss
            if "/streams" in url:
                return "<html></html>"
            if "watch?v=nbagame0001" in url:
                return watch
            raise AssertionError(f"unexpected fetch: {url}")

        report = poll(
            [
                {
                    "handle": "skysportde",
                    "channel_id": "UCuOwl-VgqBHOzR8hWnonBcA",
                    "watch_filter": "basketball_nba",
                }
            ],
            fetch=fetch,
        )
        assert report["surfaces_ok"] is True
        assert [v["video_id"] for v in report["channels"][0]["videos"]] == ["nbagame0001"]
        assert report["channels"][0]["videos"][0]["scheduled_start"] == "2026-12-25T16:55:00Z"
        assert not any("football001" in url for url in requested)

    def test_sky_sport_poll_with_only_football_is_a_quiet_day(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <entry>
    <yt:videoId>football001</yt:videoId>
    <title>Sky Sport Bundesliga live</title>
  </entry>
</feed>
"""
        report = poll(
            [
                {
                    "handle": "skysportde",
                    "channel_id": "UCuOwl-VgqBHOzR8hWnonBcA",
                    "watch_filter": "basketball_nba",
                }
            ],
            fetch=_fetch_map({"feeds/videos.xml": rss, "/streams": "<html></html>"}),
        )
        assert report["surfaces_ok"] is True
        assert report["channels"][0]["videos"] == []

    def test_a_channel_that_answers_with_nothing_is_a_quiet_day(self):
        """The other half: an RSS feed with no entries *is* an answer."""
        report = poll(
            [{"handle": "basketliga", "channel_id": "UCT3PGkIHb_jd6Nr8dmQGUMQ"}],
            fetch=_fetch_map(
                {
                    "feeds/videos.xml": (
                        '<feed xmlns="http://www.w3.org/2005/Atom" '
                        'xmlns:yt="http://www.youtube.com/xml/schemas/2015"/>'
                    ),
                    "/streams": "<html><body>nothing scheduled</body></html>",
                }
            ),
        )
        assert report["surfaces_ok"] is True
        assert report["channels"][0]["videos"] == []

    def test_video_rows_skip_entries_without_an_identity(self):
        rows = video_rows(
            {
                "channels": [
                    {
                        "handle": "@legabasket",
                        "videos": [
                            {"video_id": "", "url": "https://x", "title": "no id"},
                            {"video_id": "_g5_ahbDul0", "url": "", "title": "no url"},
                            {
                                "video_id": "_g5_ahbDul0",
                                "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
                                "title": "Varese vs Maxima Roma",
                                "scheduled_start": None,
                                "is_live_now": True,
                            },
                        ],
                    }
                ]
            }
        )
        assert [row["key"] for row in rows] == ["legabasket/_g5_ahbDul0"]
        assert rows[0]["is_live_now"] is True


class TestDiff:
    def _row(self, **changes) -> dict:
        row = {
            "handle": "legabasket",
            "video_id": "_g5_ahbDul0",
            "key": "legabasket/_g5_ahbDul0",
            "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
            "title": "Pallacanestro Varese vs Maxima Roma",
            "scheduled_start": "2026-12-13T10:30:00+00:00",
            "is_live_now": False,
        }
        row.update(changes)
        return row

    def _state(self, row: dict, **changes) -> dict:
        stored = {key: row[key] for key in ("handle", "video_id", "url", "title",
                                            "scheduled_start", "is_live_now")}
        stored.update(changes)
        return {"version": STATE_VERSION, "videos": {row["key"]: stored}}

    def test_an_unseen_video_is_new(self):
        assert diff({"videos": {}}, [self._row()]) == [self._row()]

    def test_the_same_evidence_is_not_new(self):
        row = self._row()
        assert diff(self._state(row), [row]) == []

    def test_a_placeholder_that_gains_a_scheduled_start_is_new(self):
        """The LBA case: the row existed, the broadcast time did not."""
        row = self._row()
        assert diff(self._state(row, scheduled_start=None), [row]) == [row]

    def test_a_broadcast_that_goes_live_is_new(self):
        row = self._row(is_live_now=True)
        assert diff(self._state(row, is_live_now=False), [row]) == [row]

    def test_a_retitled_video_is_not_new(self):
        """Otherwise title churn dispatches a full run and spends quota."""
        row = self._row(title="Pallacanestro Varese vs Maxima Roma [LIVE]")
        assert diff(self._state(row, title="Pallacanestro Varese vs Maxima Roma"), [row]) == []

    def test_a_changed_start_time_is_new(self):
        """A rescheduled tip is news: the calendar holds the old time."""
        row = self._row(scheduled_start="2026-12-13T19:30:00+00:00")
        assert diff(self._state(row, scheduled_start="2026-12-13T10:30:00+00:00"), [row]) == [row]


class TestActionable:
    """Which new rows may spend a full runtime run — the cost gate."""

    def _row(self, **changes) -> dict:
        row = {
            "handle": "basketliga",
            "video_id": "sbdy8zsDp1Y",
            "key": "basketliga/sbdy8zsDp1Y",
            "url": "https://www.youtube.com/watch?v=sbdy8zsDp1Y",
            "title": "Skrót: Legia Warszawa - Trefl Sopot",
            "scheduled_start": None,
            "is_live_now": False,
        }
        row.update(changes)
        return row

    def test_a_plain_upload_is_not_worth_a_run(self):
        """`@basketliga` posts a VOD after every round; each would cost a run."""
        assert actionable([self._row()]) == []

    def test_a_placeholder_with_a_scheduled_start_is_worth_a_run(self):
        row = self._row(scheduled_start="2026-12-13T10:30:00+00:00")
        assert actionable([row]) == [row]

    def test_a_broadcast_that_is_live_now_is_worth_a_run(self):
        row = self._row(is_live_now=True)
        assert actionable([row]) == [row]

    def test_a_press_conference_with_a_start_is_not_worth_a_run(self):
        """`@basketliga` schedules press conferences beside its games.

        They carry a real `scheduled_start` but are never a calendar event;
        the game-content pre-filter is the same one the runtime gate uses.
        """
        row = self._row(
            title="Konferencja prasowa: PGE Start Lublin - Górnik Zamek Książ Wałbrzych",
            scheduled_start="2026-12-26T12:00:00+00:00",
        )
        assert actionable([row]) == []


class TestMergeState:
    def _row(self, video_id: str = "_g5_ahbDul0", **changes) -> dict:
        row = {
            "handle": "legabasket",
            "video_id": video_id,
            "key": f"legabasket/{video_id}",
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "title": "Pallacanestro Varese vs Maxima Roma",
            "scheduled_start": None,
            "is_live_now": False,
        }
        row.update(changes)
        return row

    def test_first_seen_survives_and_last_seen_moves(self):
        previous = merge_state(
            {"videos": {}}, [self._row()], now=NOW - __import__("datetime").timedelta(days=2)
        )
        updated = merge_state(previous, [self._row()], now=NOW)
        entry = updated["videos"]["legabasket/_g5_ahbDul0"]
        assert entry["first_seen"] == (NOW - __import__("datetime").timedelta(days=2)).isoformat()
        assert entry["last_seen"] == NOW.isoformat()

    def test_entries_unseen_before_the_retention_window_are_pruned(self):
        """The state lives on the telemetry branch; it must not grow forever."""
        old = merge_state(
            {"videos": {}},
            [self._row("oldvideo01")],
            now=NOW - __import__("datetime").timedelta(days=30),
            retention_days=14,
        )
        updated = merge_state(old, [self._row()], now=NOW, retention_days=14)
        assert "legabasket/oldvideo01" not in updated["videos"]
        assert "legabasket/_g5_ahbDul0" in updated["videos"]

    def test_entries_inside_the_retention_window_are_kept(self):
        recent = merge_state(
            {"videos": {}},
            [self._row("recentvid01")],
            now=NOW - __import__("datetime").timedelta(days=2),
            retention_days=14,
        )
        updated = merge_state(recent, [self._row()], now=NOW, retention_days=14)
        assert "legabasket/recentvid01" in updated["videos"]

    def test_a_missing_state_is_a_first_run_and_a_broken_one_is_a_fault(self, tmp_path: Path):
        assert load_state(tmp_path / "absent.json")["videos"] == {}
        broken = tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        with pytest.raises(LeagueWatchError, match="refusing to treat a broken baseline"):
            load_state(broken)


class TestLedgerRows:
    def test_rows_are_unverifiable_and_carry_their_provenance(self):
        """A channel tab proves a broadcast exists, not that it is free and live."""
        rows = ledger_rows(
            [
                {
                    "handle": "legabasket",
                    "video_id": "_g5_ahbDul0",
                    "key": "legabasket/_g5_ahbDul0",
                    "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
                    "title": "Pallacanestro Varese vs Maxima Roma",
                    "scheduled_start": None,
                    "is_live_now": False,
                }
            ],
            run_id="league-watch-2026-12-10T16:40Z",
            ts=NOW.isoformat(),
        )
        assert len(rows) == 1
        assert rows[0]["backend"] == BACKEND
        assert rows[0]["disposition"] == "unverifiable"
        assert rows[0]["state"] == "scheduled"
        assert rows[0]["first_seen_run"] == "league-watch-2026-12-10T16:40Z"


class TestCliAgainstTheRecordedPoll:
    """The offline, subprocess path — the same code CI runs, on a recorded poll."""

    def test_the_measured_morning_to_afternoon_gap_yields_one_new_row(self, tmp_path: Path):
        """2026-12-10: the broadcast appeared after the morning pass, so it is new."""
        state = tmp_path / "state.json"
        state.write_text(
            (FIXTURES / "state-before-afternoon-pass.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        ledger = tmp_path / "candidates.jsonl"
        report = tmp_path / "report.json"
        proc = _run(
            "--poll-json", str(FIXTURES / "poll-afternoon.json"),
            "--state", str(state),
            "--out", str(state),
            "--ledger", str(ledger),
            "--report", str(report),
            "--now", NOW.isoformat(),
        )
        assert proc.returncode == 0, proc.stderr
        assert _outputs(proc)["new_rows"] == "1"
        assert "OK: league_watch" in proc.stderr

        updated = json.loads(state.read_text(encoding="utf-8"))
        assert "legabasket/_g5_ahbDul0" in updated["videos"]
        assert updated["videos"]["legabasket/oh4HpiwOPsQ"]["last_seen"] == NOW.isoformat()

        rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
        assert [row["backend"] for row in rows] == [BACKEND]
        assert rows[0]["url"] == "https://www.youtube.com/watch?v=_g5_ahbDul0"

        detail = json.loads(report.read_text(encoding="utf-8"))
        assert detail["new_rows"] == 1
        assert detail["videos"] == 2
        assert detail["channels"][0]["surfaces"] == {"rss": True, "tab": True}

    def test_the_same_poll_twice_dispatches_nothing_the_second_time(self, tmp_path: Path):
        """No new evidence, no new ledger rows — this is the quiet pass."""
        state = tmp_path / "state.json"
        state.write_text(
            (FIXTURES / "state-before-afternoon-pass.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        ledger = tmp_path / "candidates.jsonl"
        args = (
            "--poll-json", str(FIXTURES / "poll-afternoon.json"),
            "--state", str(state),
            "--out", str(state),
            "--ledger", str(ledger),
            "--now", NOW.isoformat(),
        )
        first = _run(*args)
        assert first.returncode == 0, first.stderr
        assert _outputs(first)["new_rows"] == "1"
        written = len(ledger.read_text(encoding="utf-8").splitlines())

        runs = _write_runs(tmp_path / "runs.json", [_run_record()])
        second = _run(*args, "--runtime-runs", str(runs))
        assert second.returncode == 0, second.stderr
        assert _outputs(second)["new_rows"] == "0"
        assert _outputs(second)["retried_rows"] == "0"
        assert len(ledger.read_text(encoding="utf-8").splitlines()) == written
        assert "pending_dispatches" not in json.loads(state.read_text(encoding="utf-8"))

    def test_an_upload_without_a_start_is_recorded_but_does_not_dispatch(self, tmp_path: Path):
        """The cost gate at the CLI boundary: `new_rows` gates the dispatch.

        A pass that dispatched on any new upload would spend a full model call
        per highlight reel — `@basketliga` posts one after every round.
        """
        poll_file = tmp_path / "poll.json"
        poll_file.write_text(
            json.dumps(
                {
                    "surfaces_ok": True,
                    "errors": [],
                    "channels": [
                        {
                            "handle": "basketliga",
                            "channel_id": "UCT3PGkIHb_jd6Nr8dmQGUMQ",
                            "surfaces": {"rss": True, "tab": True},
                            "videos": [
                                {
                                    "url": "https://www.youtube.com/watch?v=sbdy8zsDp1Y",
                                    "video_id": "sbdy8zsDp1Y",
                                    "title": "Skrót: Legia Warszawa - Trefl Sopot",
                                    "published": "2026-12-10T22:10:00+00:00",
                                    "scheduled_start": None,
                                    "is_live_now": False,
                                }
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        state = tmp_path / "state.json"
        ledger = tmp_path / "candidates.jsonl"
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--ledger", str(ledger),
            "--now", NOW.isoformat(),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "0"
        assert outputs["observations"] == "1"
        # Recorded, so the next pass does not re-observe it as new.
        assert "basketliga/sbdy8zsDp1Y" in json.loads(state.read_text(encoding="utf-8"))["videos"]
        assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1

    def test_a_dead_pass_fails_and_does_not_advance_the_baseline(self, tmp_path: Path):
        """A fault must not be recorded as "seen", or the row is lost for good."""
        poll_file = tmp_path / "poll.json"
        payload = json.loads((FIXTURES / "poll-afternoon.json").read_text(encoding="utf-8"))
        payload["surfaces_ok"] = False
        payload["errors"] = ["legabasket: URLError: <urlopen error timed out>"]
        poll_file.write_text(json.dumps(payload), encoding="utf-8")

        state = tmp_path / "state.json"
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", NOW.isoformat(),
        )
        assert proc.returncode == 1
        assert "refusing to report that as 'nothing new'" in proc.stderr
        assert not state.exists()

    def test_a_broken_state_file_is_a_fault_not_an_empty_baseline(self, tmp_path: Path):
        state = tmp_path / "state.json"
        state.write_text("{broken", encoding="utf-8")
        proc = _run(
            "--poll-json", str(FIXTURES / "poll-afternoon.json"),
            "--state", str(state),
            "--now", NOW.isoformat(),
        )
        assert proc.returncode == 1
        assert "cannot be parsed" in proc.stderr

    def test_dry_run_writes_nothing(self, tmp_path: Path):
        state = tmp_path / "state.json"
        state.write_text(
            (FIXTURES / "state-before-afternoon-pass.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        before = state.read_text(encoding="utf-8")
        ledger = tmp_path / "candidates.jsonl"
        proc = _run(
            "--poll-json", str(FIXTURES / "poll-afternoon.json"),
            "--state", str(state),
            "--out", str(state),
            "--ledger", str(ledger),
            "--now", NOW.isoformat(),
            "--dry-run",
        )
        assert proc.returncode == 0, proc.stderr
        assert _outputs(proc)["new_rows"] == "1"
        assert state.read_text(encoding="utf-8") == before
        assert not ledger.exists()


class TestDispatchOutcome:
    """Did the runtime run dispatched by the previous pass succeed?"""

    def _batch(self, **changes) -> dict:
        batch = {"dispatched_at": NOW.isoformat(), "attempts": 1, "rows": {}}
        batch.update(changes)
        return batch

    def test_no_pending_batch_needs_no_check(self):
        assert dispatch_outcome(None, [], now=NOW) == "none"

    def test_a_successful_run_after_the_dispatch_resolves_the_batch(self):
        assert dispatch_outcome(
            self._batch(), [_run_record()], now=NOW + timedelta(hours=1)
        ) == "success"

    def test_a_failed_run_after_the_dispatch_asks_for_a_retry(self):
        assert dispatch_outcome(
            self._batch(),
            [_run_record(conclusion="failure")],
            now=NOW + timedelta(hours=1),
        ) == "failed"

    def test_a_cancelled_run_is_a_failure_too(self):
        assert dispatch_outcome(
            self._batch(),
            [_run_record(conclusion="cancelled")],
            now=NOW + timedelta(hours=1),
        ) == "failed"

    def test_a_run_still_in_progress_is_not_retried_yet(self):
        assert dispatch_outcome(
            self._batch(),
            [_run_record(status="in_progress", conclusion=None)],
            now=NOW + timedelta(hours=1),
        ) == "pending"

    def test_a_run_created_before_the_dispatch_is_not_ours(self):
        old = _run_record(
            conclusion="failure", created_at=(NOW - timedelta(minutes=10)).isoformat()
        )
        assert dispatch_outcome(
            self._batch(), [old], now=NOW + timedelta(minutes=5)
        ) == "pending"
        assert dispatch_outcome(
            self._batch(), [old], now=NOW + timedelta(hours=1)
        ) == "failed"

    def test_a_missing_run_is_given_a_grace_window_then_retried(self):
        assert dispatch_outcome(
            self._batch(), [], now=NOW + timedelta(minutes=5)
        ) == "pending"
        assert dispatch_outcome(
            self._batch(), [], now=NOW + timedelta(hours=1)
        ) == "failed"

    def test_a_scheduled_daily_run_is_not_mistaken_for_the_dispatch(self):
        daily = _run_record(event="schedule", conclusion="failure")
        assert dispatch_outcome(
            self._batch(), [daily], now=NOW + timedelta(minutes=5)
        ) == "pending"

    def test_one_green_run_resolves_the_batch_even_beside_a_failed_one(self):
        runs = [
            _run_record(conclusion="success"),
            _run_record(
                id=1002,
                conclusion="failure",
                created_at=(NOW + timedelta(minutes=2)).isoformat(),
            ),
        ]
        assert dispatch_outcome(
            self._batch(), runs, now=NOW + timedelta(hours=1)
        ) == "success"


class TestRetryableRows:
    """Only rows that can still become an event are offered again."""

    def _row(self, **changes) -> dict:
        row = {
            "handle": "legabasket",
            "video_id": "_g5_ahbDul0",
            "key": "legabasket/_g5_ahbDul0",
            "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
            "title": "Pallacanestro Varese vs Maxima Roma",
            "scheduled_start": "2026-12-13T10:30:00+00:00",
            "is_live_now": False,
        }
        row.update(changes)
        return row

    def _batch(self, rows: list[dict]) -> dict:
        return {
            "dispatched_at": NOW.isoformat(),
            "attempts": 1,
            "rows": {row["key"]: row for row in rows},
        }

    def test_a_still_listed_actionable_row_is_retried(self):
        row = self._row()
        assert retryable_rows(self._batch([row]), [row], now=NOW) == [row]

    def test_a_row_that_left_the_listing_with_a_future_start_is_still_retried(self):
        row = self._row()
        assert retryable_rows(self._batch([row]), [], now=NOW) == [row]

    def test_a_finished_row_that_left_the_listing_is_not_retried(self):
        row = self._row(scheduled_start="2026-12-10T10:00:00+00:00", is_live_now=False)
        assert retryable_rows(self._batch([row]), [], now=NOW) == []

    def test_a_live_now_row_past_its_start_is_retried_while_still_live(self):
        live = self._row(scheduled_start="2026-12-10T15:00:00+00:00", is_live_now=True)
        assert retryable_rows(self._batch([live]), [live], now=NOW) == [live]

    def test_a_press_conference_is_not_retried(self):
        row = self._row(
            title="Konferencja prasowa: PGE Start Lublin - Górnik Zamek Książ Wałbrzych"
        )
        assert retryable_rows(self._batch([row]), [row], now=NOW) == []


class TestCliRetry:
    """A failed dispatched run must not mark the broadcast as seen forever."""

    def _first_pass(self, tmp_path: Path):
        state = tmp_path / "state.json"
        state.write_text(
            (FIXTURES / "state-before-afternoon-pass.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        ledger = tmp_path / "candidates.jsonl"
        runs = _write_runs(tmp_path / "runs.json", [])
        args = (
            "--poll-json", str(FIXTURES / "poll-afternoon.json"),
            "--state", str(state),
            "--out", str(state),
            "--ledger", str(ledger),
            "--now", NOW.isoformat(),
        )
        proc = _run(*args, "--runtime-runs", str(runs))
        assert proc.returncode == 0, proc.stderr
        assert _outputs(proc)["new_rows"] == "1"
        return state, ledger, args

    def test_a_failed_dispatch_is_retried_on_the_next_pass(self, tmp_path: Path):
        state, ledger, args = self._first_pass(tmp_path)
        updated = json.loads(state.read_text(encoding="utf-8"))
        assert len(updated["pending_dispatches"]) == 1
        batch = updated["pending_dispatches"][0]
        assert batch["attempts"] == 1
        assert "legabasket/_g5_ahbDul0" in batch["rows"]

        later = NOW + timedelta(hours=1)
        runs = _write_runs(tmp_path / "runs.json", [_run_record(conclusion="failure")])
        proc = _run(
            *args[:-2], "--now", later.isoformat(), "--runtime-runs", str(runs)
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "1"
        assert outputs["retried_rows"] == "1"
        assert outputs["observations"] == "0"
        assert "retried after a failed dispatch" in proc.stderr
        updated = json.loads(state.read_text(encoding="utf-8"))
        batch = updated["pending_dispatches"][0]
        assert batch["attempts"] == 2
        assert batch["dispatched_at"] == later.isoformat()
        # The observation is not new: no second ledger row.
        assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1

    def test_a_successful_run_clears_the_pending_batch(self, tmp_path: Path):
        state, _, args = self._first_pass(tmp_path)
        runs = _write_runs(tmp_path / "runs.json", [_run_record(conclusion="success")])
        proc = _run(
            *args[:-2],
            "--now", (NOW + timedelta(hours=1)).isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "0"
        assert outputs["retried_rows"] == "0"
        assert "pending_dispatches" not in json.loads(state.read_text(encoding="utf-8"))

    def test_an_in_progress_run_keeps_the_batch_pending_without_redispatch(self, tmp_path: Path):
        state, _, args = self._first_pass(tmp_path)
        runs = _write_runs(
            tmp_path / "runs.json",
            [_run_record(status="in_progress", conclusion=None)],
        )
        proc = _run(
            *args[:-2],
            "--now", (NOW + timedelta(hours=1)).isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "0"
        assert outputs["retried_rows"] == "0"
        batch = json.loads(state.read_text(encoding="utf-8"))["pending_dispatches"][0]
        assert batch["attempts"] == 1

    def test_a_failed_dispatch_with_nothing_left_to_retry_is_dropped(self, tmp_path: Path):
        state = tmp_path / "state.json"
        dispatched = NOW - timedelta(hours=2)
        batch = {
            "dispatched_at": dispatched.isoformat(),
            "attempts": 1,
            "rows": {
                "legabasket/gone": {
                    "handle": "legabasket",
                    "video_id": "gone",
                    "key": "legabasket/gone",
                    "url": "https://www.youtube.com/watch?v=gone",
                    "title": "Pallacanestro Varese vs Maxima Roma",
                    "scheduled_start": (NOW - timedelta(hours=3)).isoformat(),
                    "is_live_now": False,
                }
            },
        }
        state.write_text(
            json.dumps(
                {"version": STATE_VERSION, "videos": {}, "pending_dispatches": [batch]}
            ),
            encoding="utf-8",
        )
        poll_file = tmp_path / "poll.json"
        poll_file.write_text(
            json.dumps(
                {
                    "surfaces_ok": True,
                    "errors": [],
                    "channels": [
                        {
                            "handle": "basketliga",
                            "channel_id": "UCx",
                            "surfaces": {"rss": True, "tab": True},
                            "videos": [],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        runs = _write_runs(
            tmp_path / "runs.json",
            [_run_record(conclusion="failure", created_at=(dispatched + timedelta(seconds=30)).isoformat())],
        )
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", NOW.isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        assert _outputs(proc)["new_rows"] == "0"
        assert "pending_dispatches" not in json.loads(state.read_text(encoding="utf-8"))

    def test_a_pending_batch_without_run_data_is_a_fault_not_a_quiet_day(self, tmp_path: Path):
        state, _, args = self._first_pass(tmp_path)
        before = state.read_text(encoding="utf-8")
        proc = _run(
            *args[:-2], "--now", (NOW + timedelta(hours=1)).isoformat()
        )
        assert proc.returncode == 1
        assert "--runtime-runs" in proc.stderr
        assert proc.stdout == ""
        assert state.read_text(encoding="utf-8") == before

    def _state_with_pending_batch(self, tmp_path: Path, attempts: int) -> tuple[Path, Path, Path]:
        """A state whose one pending batch has already been dispatched N times.

        The row is still listed by the poll (so `retryable_rows` would offer it)
        and its scheduled start is still in the future — everything that would
        normally earn a retry. Only the attempt count stands in the way.
        """
        state = tmp_path / "state.json"
        row = {
            "handle": "legabasket",
            "video_id": "_g5_ahbDul0",
            "key": "legabasket/_g5_ahbDul0",
            "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
            "title": "Pallacanestro Varese vs Maxima Roma",
            "scheduled_start": (NOW + timedelta(days=2)).isoformat(),
            "is_live_now": False,
        }
        batch = {
            "dispatched_at": (NOW - timedelta(hours=2)).isoformat(),
            "attempts": attempts,
            "rows": {row["key"]: row},
        }
        state.write_text(
            json.dumps(
                {
                    "version": STATE_VERSION,
                    "videos": {row["key"]: {**row, "first_seen": NOW.isoformat(), "last_seen": NOW.isoformat()}},
                    "pending_dispatches": [batch],
                }
            ),
            encoding="utf-8",
        )
        poll_file = tmp_path / "poll.json"
        poll_file.write_text(
            json.dumps(
                {
                    "surfaces_ok": True,
                    "errors": [],
                    "channels": [
                        {
                            "handle": "legabasket",
                            "channel_id": "UCx",
                            "surfaces": {"rss": True, "tab": True},
                            "videos": [
                                {
                                    "url": row["url"],
                                    "video_id": row["video_id"],
                                    "title": row["title"],
                                    "scheduled_start": row["scheduled_start"],
                                    "is_live_now": False,
                                }
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        runs = _write_runs(
            tmp_path / "runs.json",
            [_run_record(conclusion="failure")],
        )
        return state, poll_file, runs

    def test_a_batch_at_the_retry_ceiling_is_dropped_not_retried(self, tmp_path: Path):
        """The 2026-12-24…26 defect: every pass re-dispatched the same rows while
        the runtime timed out eight consecutive times. At the ceiling the batch
        is dropped — no dispatch, no retry — and the rows stay recorded in
        `videos` so they are not re-dispatched as 'new' either."""
        state, poll_file, runs = self._state_with_pending_batch(
            tmp_path, attempts=MAX_DISPATCH_ATTEMPTS
        )
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", NOW.isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "0"
        assert outputs["retried_rows"] == "0"
        assert outputs["dropped_rows"] == "1"
        assert "retry ceiling" in proc.stderr
        updated = json.loads(state.read_text(encoding="utf-8"))
        assert "pending_dispatches" not in updated
        # The row is still recorded — dropping the batch must not make it
        # look like a brand-new observation on the next pass.
        assert "legabasket/_g5_ahbDul0" in updated["videos"]

    def test_a_batch_below_the_ceiling_is_still_retried(self, tmp_path: Path):
        """The ceiling must not suppress legitimate retries: one below the cap
        still dispatches and increments the attempt counter."""
        state, poll_file, runs = self._state_with_pending_batch(
            tmp_path, attempts=MAX_DISPATCH_ATTEMPTS - 1
        )
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", NOW.isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "1"
        assert outputs["retried_rows"] == "1"
        assert outputs["dropped_rows"] == "0"
        updated = json.loads(state.read_text(encoding="utf-8"))
        batch = updated["pending_dispatches"][0]
        assert batch["attempts"] == MAX_DISPATCH_ATTEMPTS

    def test_a_dropped_row_is_not_redispatched_as_new_on_the_next_pass(self, tmp_path: Path):
        """After the drop, the next pass sees the same video with the same
        evidence — `diff` must not treat it as new, or the ceiling would be
        bypassed by simply waiting one pass."""
        state, poll_file, runs = self._state_with_pending_batch(
            tmp_path, attempts=MAX_DISPATCH_ATTEMPTS
        )
        # First pass: drops the batch.
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", NOW.isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        assert _outputs(proc)["dropped_rows"] == "1"
        # Second pass: same poll, same evidence — nothing new, nothing pending.
        later = NOW + timedelta(hours=4)
        proc = _run(
            "--poll-json", str(poll_file),
            "--state", str(state),
            "--out", str(state),
            "--now", later.isoformat(),
            "--runtime-runs", str(runs),
        )
        assert proc.returncode == 0, proc.stderr
        outputs = _outputs(proc)
        assert outputs["new_rows"] == "0"
        assert outputs["retried_rows"] == "0"
        assert outputs["dropped_rows"] == "0"
        assert "pending_dispatches" not in json.loads(state.read_text(encoding="utf-8"))


class TestWorkflowWiring:
    """A reader is not a producer: the dispatch must reach a real listener."""

    def _workflow(self) -> dict:
        return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))

    def _script(self) -> str:
        steps = self._workflow()["jobs"]["league-watch"]["steps"]
        poll_step = next(step for step in steps if step.get("id") == "watch")
        return poll_step["run"]

    def test_the_poll_runs_the_script_against_the_telemetry_state(self):
        script = self._script()
        assert "scripts/league_watch.py" in script
        assert "--state .tmp/telemetry/league-watch-state.json" in script
        assert "--out .tmp/telemetry/league-watch-state.json" in script
        assert "--ledger .tmp/telemetry/candidates.jsonl" in script
        assert "--config config/youtube-live-queries.json" in script

    def test_the_recorded_poll_seam_never_reaches_the_workflow(self):
        """`--poll-json` bypasses fetching; wiring it would freeze the pass."""
        assert "--poll-json" not in self._script()

    def test_the_poll_is_not_swallowed(self):
        """`|| true` would make a dead network indistinguishable from a quiet day."""
        assert "|| true" not in self._script()

    def test_the_dispatch_is_gated_on_the_resolved_output_and_listened_to(self):
        steps = self._workflow()["jobs"]["league-watch"]["steps"]
        dispatch = next(
            step for step in steps if "dispatches" in str(step.get("run", ""))
        )
        condition = str(dispatch.get("if", ""))
        assert "steps.watch.outputs.new_rows" in condition
        assert "!= ''" in condition, "an unresolved output must not dispatch"
        assert "event_type=streams-refresh" in dispatch["run"]
        # The listener, not the sender, is what makes this a feature.
        runtime = yaml.safe_load(RUNTIME_DAILY.read_text(encoding="utf-8"))
        triggers = runtime[True] if True in runtime else runtime.get("on")
        assert "streams-refresh" in triggers["repository_dispatch"]["types"]

    def test_the_state_is_committed_after_the_dispatch(self):
        """A failed dispatch must not leave the row marked as seen."""
        steps = self._workflow()["jobs"]["league-watch"]["steps"]
        names = [step.get("name", "") for step in steps]
        dispatch = next(i for i, name in enumerate(names) if "Dispatch" in name)
        commit = next(i for i, name in enumerate(names) if "Commit telemetry" in name)
        assert dispatch < commit

    def test_the_poll_reads_recent_runtime_runs_for_the_retry_check(self):
        steps = self._workflow()["jobs"]["league-watch"]["steps"]
        poll = next(step for step in steps if step.get("id") == "watch")
        assert "--runtime-runs .tmp/runtime-runs.json" in poll["run"]
        fetch = next(
            step
            for step in steps
            if "runtime-daily.yml/runs" in str(step.get("run", ""))
        )
        assert "event=repository_dispatch" in fetch["run"]
        assert fetch["env"]["GH_TOKEN"]
        names = [step.get("name", "") for step in steps]
        assert names.index(fetch["name"]) < names.index(poll["name"])

    def test_the_watch_job_may_read_workflow_runs(self):
        workflow = self._workflow()
        assert workflow["permissions"]["actions"] == "read"
        assert workflow["jobs"]["league-watch"]["permissions"]["actions"] == "read"

    def test_the_pass_is_serialised_against_the_other_telemetry_writers(self):
        """Two pushes to one branch is a non-fast-forward rejection."""
        job = self._workflow()["jobs"]["league-watch"]
        assert job["concurrency"]["group"] == "telemetry-branch"
        assert job["concurrency"]["queue"] == "max"

    def test_the_cadence_leaves_no_gap_longer_than_six_hours_in_the_day(self):
        """Issue #122: a placeholder must reach the agent within ~6 hours.

        The 08:30 daily run plus these passes. Overnight is deliberately
        uncovered — a dispatch before the Pacific quota reset would spend the
        previous day's quota.
        """
        triggers = self._workflow()[True] if True in self._workflow() else self._workflow()["on"]
        cron = triggers["schedule"][0]["cron"]
        assert cron == "30 12,16,20 * * *"
        hours = [8, 12, 16, 20]
        assert all(b - a <= 6 for a, b in zip(hours, hours[1:]))

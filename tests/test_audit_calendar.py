"""Tests for scripts/audit_calendar.py — the read-only duplicate audit.

The audit must only read. It takes an events export or calls the list tool,
filters to the same forward window as the planner, and groups similar stored
entries with their state, time and stream links. Nothing here writes calendar
entries; a live path test asserts the only tool slug reached is `EVENTS_LIST`.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts import audit_calendar, calendar_io
from scripts.audit_calendar import (
    build_audit,
    entries_similar,
    find_similar_groups,
    load_events,
    main,
    normalise_event,
    render_markdown,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "audit_calendar.py"
NOW = "2026-12-23T12:00:00Z"


def _api_event(**overrides) -> dict:
    raw = {
        "id": "evt-1",
        "summary": "BBL: ALBA Berlin vs FC Bayern Muenchen",
        "start": {"dateTime": "2026-12-24T19:00:00+01:00"},
        "end": {"dateTime": "2026-12-24T21:30:00+01:00"},
        "description": (
            "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
            "FREE STREAM LINKS:\n- https://stream.example/alba-bayern\n"
        ),
    }
    raw.update(overrides)
    return raw


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


class TestNormalisationAndInput:
    def test_accepts_events_items_and_bare_list(self, tmp_path):
        for payload in (
            {"events": [_api_event()]},
            {"items": [_api_event()]},
            [_api_event()],
        ):
            path = tmp_path / "events.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            rows = load_events(path)
            assert len(rows) == 1

    def test_missing_or_malformed_file_is_a_usage_error(self, tmp_path):
        missing = tmp_path / "missing.json"
        with pytest.raises(ValueError, match="file not found"):
            load_events(missing)
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with pytest.raises(ValueError, match="unreadable"):
            load_events(bad)

    def test_a_normalised_row_keeps_state_teams_and_links(self):
        event = normalise_event(
            {
                "event_id": "evt-1",
                "summary": "BBL: ALBA Berlin vs FC Bayern Muenchen",
                "state": "UNVERIFIED",
                "start": "2026-12-24T19:00:00+01:00",
                "teams": ["ALBA Berlin", "FC Bayern Muenchen"],
                "league": "BBL",
                "links": [
                    {"source": "youtube", "url": "https://youtube.com/live/1"}
                ],
            }
        )
        assert event is not None
        assert event["state"] == "UNVERIFIED"
        assert event["teams"] == ["ALBA Berlin", "FC Bayern Muenchen"]
        assert event["links"] == [
            {"source": "youtube", "url": "https://youtube.com/live/1"}
        ]

    def test_non_dict_rows_are_ignored(self, tmp_path):
        path = tmp_path / "events.json"
        path.write_text(json.dumps({"events": ["junk", _api_event()]}), encoding="utf-8")
        assert len(load_events(path)) == 1


class TestSimilarity:
    def test_same_game_key_matches_even_with_different_names(self):
        left = _api_event(extendedProperties={"private": {"game_key": "key-1"}})
        right = _api_event(
            id="evt-2",
            summary="easyCredit BBL: ALBA vs Bayern Munich",
            start={"dateTime": "2026-12-25T15:00:00+01:00"},
            description="League: easyCredit BBL\nTeams: ALBA vs Bayern Munich\n",
            extendedProperties={"private": {"game_key": "key-1"}},
        )
        assert entries_similar(normalise_event(left), normalise_event(right))

    def test_dash_pairing_in_a_legacy_title_is_understood(self):
        legacy = normalise_event(
            {
                "id": "legacy-dash",
                "summary": "ALBA Berlin - FC Bayern Muenchen",
                "start": {"dateTime": "2026-12-24T19:00:00+01:00"},
                "description": "",
            }
        )
        current = normalise_event(_api_event(id="current"))
        assert entries_similar(legacy, current)

    def test_translated_names_and_title_fallback_group_legacy_entry(self):
        legacy = normalise_event(
            {
                "id": "legacy",
                "summary": "ALBA BERLIN vs. FC Bayern Muenchen",
                "start": {"dateTime": "2026-12-24T19:00:00+01:00"},
                "description": "",
            }
        )
        translated = normalise_event(
            _api_event(
                id="new",
                summary="[UNVERIFIED] BBL: ALBA vs Bayern Munich",
                start={"dateTime": "2026-12-24T20:00:00+01:00"},
                description="League: BBL\nTeams: ALBA vs Bayern Munich\n",
            )
        )
        assert entries_similar(legacy, translated)

    def test_one_shared_club_is_not_a_group(self):
        left = normalise_event(_api_event())
        right = normalise_event(
            _api_event(
                id="evt-2",
                summary="BBL: ALBA Berlin vs Telekom Baskets Bonn",
                description="League: BBL\nTeams: ALBA Berlin vs Telekom Baskets Bonn\n",
            )
        )
        assert not entries_similar(left, right)

    def test_different_league_or_day_is_not_a_group(self):
        left = normalise_event(_api_event())
        other_league = normalise_event(
            _api_event(
                id="evt-2",
                description="League: EuroLeague\nTeams: ALBA Berlin vs FC Bayern Muenchen\n",
            )
        )
        other_day = normalise_event(
            _api_event(
                id="evt-3",
                start={"dateTime": "2026-12-25T19:00:00+01:00"},
                end={"dateTime": "2026-12-25T21:30:00+01:00"},
            )
        )
        assert not entries_similar(left, other_league)
        assert not entries_similar(left, other_day)

    def test_two_entries_without_any_pairing_are_not_grouped(self):
        left = normalise_event(
            {
                "id": "a",
                "summary": "Training session",
                "start": {"dateTime": "2026-12-24T19:00:00+01:00"},
            }
        )
        right = normalise_event(
            {
                "id": "b",
                "summary": "Team meeting",
                "start": {"dateTime": "2026-12-24T19:00:00+01:00"},
            }
        )
        assert not entries_similar(left, right)


class TestBuildAudit:
    def test_groups_similar_entries_with_state_time_and_links(self):
        first = normalise_event(
            _api_event(
                id="evt-verified",
                extendedProperties={"private": {"game_key": "same-game"}},
            )
        )
        second = normalise_event(
            _api_event(
                id="evt-unverified",
                summary="[UNVERIFIED] BBL: ALBA Berlin vs FC Bayern Muenchen",
                start={"dateTime": "2026-12-24T20:00:00+01:00"},
                end={"dateTime": "2026-12-24T22:00:00+01:00"},
                description=(
                    "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
                    "FREE STREAM LINKS:\n- https://stream.example/second\n"
                ),
                extendedProperties={"private": {"game_key": "same-game"}},
            )
        )
        payload = build_audit(
            [first, second], now=datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        )
        assert payload["read_only"] is True
        assert payload["events_in_window"] == 2
        assert payload["groups_found"] == 1
        group = payload["groups"][0]
        assert group["states"] == ["VERIFIED", "UNVERIFIED"]
        assert [event["state"] for event in group["events"]] == ["VERIFIED", "UNVERIFIED"]
        assert group["times"] == [
            "2026-12-24T19:00:00+01:00",
            "2026-12-24T20:00:00+01:00",
        ]
        assert [link["url"] for link in group["stream_links"]] == [
            "https://stream.example/alba-bayern",
            "https://stream.example/second",
        ]
        assert group["events"][1]["stream_links"] == [
            {"source": "", "url": "https://stream.example/second"}
        ]

    def test_filters_events_to_the_next_ten_days(self):
        inside = normalise_event(_api_event(id="inside"))
        too_far = normalise_event(
            _api_event(
                id="far",
                start={"dateTime": "2027-01-03T00:00:00+00:00"},
                description="League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n",
            )
        )
        past = normalise_event(
            _api_event(
                id="past",
                start={"dateTime": "2026-12-22T19:00:00+01:00"},
            )
        )
        payload = build_audit(
            [inside, too_far, past],
            now=datetime(2026, 12, 23, 12, tzinfo=timezone.utc),
        )
        assert payload["events_scanned"] == 3
        assert payload["events_in_window"] == 1
        assert payload["groups"] == []

    def test_singletons_are_left_out_and_groups_are_stable(self):
        rows = [
            normalise_event(_api_event(id="a")),
            normalise_event(
                _api_event(
                    id="b",
                    start={"dateTime": "2026-12-24T19:10:00+01:00"},
                    description="League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n",
                )
            ),
            normalise_event(
                _api_event(
                    id="c",
                    summary="BBL: Bonn vs Ulm",
                    description="League: BBL\nTeams: Bonn vs Ulm\n",
                )
            ),
        ]
        groups = find_similar_groups(rows)
        assert len(groups) == 1
        assert [event["event_id"] for event in groups[0]] == ["a", "b"]

    def test_two_similar_candidates_in_one_group_do_not_repeat_shared_links(self):
        rows = [
            normalise_event(_api_event(id="a")),
            normalise_event(
                _api_event(
                    id="b",
                    start={"dateTime": "2026-12-24T19:15:00+01:00"},
                    description=(
                        "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
                        "FREE STREAM LINKS:\n- https://stream.example/alba-bayern\n"
                    ),
                )
            ),
        ]
        payload = build_audit(rows, now=datetime(2026, 12, 23, 12, tzinfo=timezone.utc))
        assert payload["groups"][0]["stream_links"] == [
            {"source": "", "url": "https://stream.example/alba-bayern"}
        ]


class TestReadOnly:
    @staticmethod
    def _transport_module():
        """The module holding `_execute_tool` that `audit_calendar.list_events` uses.

        The script supports both direct-script imports and package imports; in a
        full pytest run another test can have loaded the top-level `calendar_io`
        module first, so patch the module the imported function actually belongs
        to rather than assuming `scripts.calendar_io` is the same object.
        """
        return sys.modules[audit_calendar.list_events.__module__]

    def test_live_path_only_calls_events_list(self, monkeypatch):
        calls: list[dict] = []
        transport = self._transport_module()

        def fake(slug, arguments, *, api_key, scope, timeout=30):
            calls.append({"slug": slug, "arguments": arguments})
            return {"items": [_api_event()]}

        monkeypatch.setattr(transport, "_execute_tool", fake)
        result = main(
            [
                "--calendar-id",
                "cal@example.com",
                "--api-key",
                "k",
                "--user-id",
                "u",
                "--now",
                NOW,
                "--json",
            ]
        )
        assert result == 0
        assert [call["slug"] for call in calls] == [transport.TOOL_EVENTS_LIST]
        assert transport.TOOL_CREATE_EVENT not in [call["slug"] for call in calls]
        assert transport.TOOL_PATCH_EVENT not in [call["slug"] for call in calls]

    def test_offline_path_does_not_touch_the_calendar_transport(
        self, monkeypatch, tmp_path
    ):
        path = tmp_path / "events.json"
        path.write_text(json.dumps({"events": [_api_event()]}), encoding="utf-8")

        def boom(*args, **kwargs):
            raise AssertionError("offline audit must not call the calendar")

        monkeypatch.setattr(self._transport_module(), "_execute_tool", boom)
        assert main(["--events", str(path), "--now", NOW, "--json"]) == 0

    def test_live_path_rejects_missing_credentials(self, monkeypatch, capsys):
        monkeypatch.delenv("COMPOSIO_API_KEY", raising=False)
        monkeypatch.delenv("COMPOSIO_USER_ID", raising=False)
        monkeypatch.delenv("COMPOSIO_CONNECTED_ACCOUNT_ID", raising=False)
        monkeypatch.delenv("BASKETBALL_CALENDAR_ID", raising=False)
        result = main(["--calendar-id", "cal@example.com", "--now", NOW])
        assert result == 2
        assert "no Composio API key" in capsys.readouterr().err

    def test_live_path_rejects_both_scopes(self, monkeypatch, capsys):
        monkeypatch.setenv("COMPOSIO_API_KEY", "k")
        monkeypatch.delenv("COMPOSIO_USER_ID", raising=False)
        monkeypatch.delenv("COMPOSIO_CONNECTED_ACCOUNT_ID", raising=False)
        monkeypatch.delenv("BASKETBALL_CALENDAR_ID", raising=False)
        result = main(
            [
                "--calendar-id",
                "cal@example.com",
                "--user-id",
                "u",
                "--connected-account-id",
                "ca_1",
                "--now",
                NOW,
            ]
        )
        assert result == 2
        assert "not both" in capsys.readouterr().err


class TestCli:
    def test_json_output_is_parseable_and_out_matches(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(
            json.dumps(
                {
                    "events": [
                        _api_event(id="a"),
                        _api_event(
                            id="b",
                            start={"dateTime": "2026-12-24T19:10:00+01:00"},
                            description=(
                                "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
                                "FREE STREAM LINKS:\n- https://stream.example/b\n"
                            ),
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        out = tmp_path / "audit.json"
        result = _run(
            [
                "--events",
                str(events),
                "--now",
                NOW,
                "--json",
                "--out",
                str(out),
            ]
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["groups_found"] == 1
        assert payload["read_only"] is True
        assert json.loads(out.read_text(encoding="utf-8")) == payload
        assert "wrote" in result.stderr

    def test_dry_run_does_not_write_out(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(json.dumps({"events": [_api_event()]}), encoding="utf-8")
        out = tmp_path / "audit.json"
        result = _run(
            [
                "--events",
                str(events),
                "--now",
                NOW,
                "--out",
                str(out),
                "--dry-run",
            ]
        )
        assert result.returncode == 0, result.stderr
        assert not out.exists()
        assert "read-only" in result.stdout

    def test_human_output_names_state_time_and_links(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(
            json.dumps(
                {
                    "events": [
                        _api_event(id="a"),
                        _api_event(
                            id="b",
                            summary="[UNVERIFIED] BBL: ALBA Berlin vs FC Bayern Muenchen",
                            start={"dateTime": "2026-12-24T19:15:00+01:00"},
                            description=(
                                "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
                                "FREE STREAM LINKS:\n- https://stream.example/b\n"
                            ),
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        result = _run(["--events", str(events), "--now", NOW])
        assert result.returncode == 0, result.stderr
        assert "GROUP 1" in result.stdout
        assert "VERIFIED" in result.stdout
        assert "UNVERIFIED" in result.stdout
        assert "2026-12-24T19:15:00+01:00" in result.stdout
        assert "https://stream.example/b" in result.stdout
        assert "read-only" in result.stdout

    def test_no_similar_entries_is_a_healthy_zero_exit(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(json.dumps({"events": [_api_event()]}), encoding="utf-8")
        result = _run(["--events", str(events), "--now", NOW])
        assert result.returncode == 0, result.stderr
        assert "0 similar group(s)" in result.stdout

    def test_bad_now_and_days_are_usage_errors(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(json.dumps({"events": []}), encoding="utf-8")
        assert _run(["--events", str(events), "--now", "soon"]).returncode == 2
        assert _run(["--events", str(events), "--days", "0", "--now", NOW]).returncode == 2

    def test_missing_file_is_a_usage_error(self):
        result = _run(["--events", "/does/not/exist.json", "--now", NOW])
        assert result.returncode == 2
        assert "file not found" in result.stderr


class TestMarkdownReport:
    def _payload(self, rows: list[dict]) -> dict:
        return build_audit(
            rows, now=datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        )

    def test_lists_groups_with_state_time_links_and_read_only_notice(self):
        rows = [
            _api_event(id="a"),
            _api_event(
                id="b",
                summary="[UNVERIFIED] BBL: ALBA Berlin vs FC Bayern Muenchen",
                start={"dateTime": "2026-12-24T19:15:00+01:00"},
                description=(
                    "League: BBL\nTeams: ALBA Berlin vs FC Bayern Muenchen\n\n"
                    "FREE STREAM LINKS:\n- https://stream.example/b\n"
                ),
            ),
        ]
        markdown = render_markdown(self._payload(rows))
        assert "## Similar existing calendar entries (read-only audit)" in markdown
        assert "**1** similar group(s)" in markdown
        assert "### Group 1 — 2 similar entries" in markdown
        assert "States: VERIFIED, UNVERIFIED" in markdown
        assert "2026-12-24T19:15:00+01:00" in markdown
        assert "https://stream.example/alba-bayern" in markdown
        assert "https://stream.example/b" in markdown
        assert "ALBA Berlin vs FC Bayern Muenchen" in markdown
        assert "`b`" in markdown
        assert "No calendar entries were changed." in markdown

    def test_zero_groups_are_explicit(self):
        markdown = render_markdown(self._payload([_api_event()]))
        assert "**0** similar group(s)" in markdown
        assert "No similar existing entries found." in markdown
        assert "No calendar entries were changed." in markdown

    def test_markdown_cli_keeps_stdout_for_markdown_and_out_for_json(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(
            json.dumps(
                {
                    "events": [
                        _api_event(id="a"),
                        _api_event(
                            id="b",
                            start={"dateTime": "2026-12-24T19:10:00+01:00"},
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        out = tmp_path / "audit.json"
        result = _run(
            [
                "--events",
                str(events),
                "--now",
                NOW,
                "--out",
                str(out),
                "--markdown",
            ]
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith("## Similar existing calendar entries")
        assert "### Group 1" in result.stdout
        assert "wrote" in result.stderr
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["groups_found"] == 1
        assert payload["read_only"] is True

    def test_json_and_markdown_are_mutually_exclusive(self, tmp_path):
        events = tmp_path / "events.json"
        events.write_text(json.dumps({"events": []}), encoding="utf-8")
        result = _run(
            ["--events", str(events), "--now", NOW, "--json", "--markdown"]
        )
        assert result.returncode == 2

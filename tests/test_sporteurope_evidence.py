"""Offline tests for Sporteurope discovery + Scrim-declared evidence."""
from __future__ import annotations

import datetime as dt
import json

import scripts.sporteurope_evidence as evidence

NOW = dt.datetime(2026, 12, 28, 8, 0, tzinfo=dt.timezone.utc)


def _item(**overrides):
    item = {
        "id": "event-1",
        "name": "Team A vs Team B",
        "slug": "team-a-vs-team-b",
        "content_start_date": "2027-01-02T14:45:00.000000Z",
        "monetizations": [],
        "display_tags": [{"name": "Basketball"}, {"name": "BARMER 2. Basketball Bundesliga - ProB Süd"}],
        "profile": {
            "slug": "team-a",
            "sport_type": {"slug": "basketball", "name": "Basketball"},
            "league": {"name": "BARMER 2. Basketball Bundesliga - ProB Süd"},
        },
    }
    item.update(overrides)
    return item


def test_free_basketball_uses_the_two_listing_predicates():
    assert evidence.is_free_basketball(_item()) is True
    assert evidence.is_free_basketball(_item(monetizations=[{"type": "pay"}])) is False
    assert evidence.is_free_basketball(
        _item(profile={"slug": "x", "sport_type": {"slug": "handball"}}, display_tags=[])
    ) is False


def test_select_events_keeps_only_upcoming_free_basketball_in_the_window():
    pages = [
        {
            "data": [
                _item(),
                _item(slug="later", name="Later", content_start_date="2027-02-02T14:45:00Z"),
                _item(slug="paid", monetizations=[{"type": "pay"}]),
                _item(slug="handball", display_tags=[], profile={"slug": "h", "sport_type": {"slug": "handball"}}),
            ],
            "meta": {"last_page": 1},
        }
    ]
    events = evidence.select_events(pages, now=NOW, window_days=10)
    assert [event["url"] for event in events] == [
        "https://sporteurope.tv/team-a/team-a-vs-team-b"
    ]
    assert events[0]["free"] is True
    assert events[0]["sourceReference"] == events[0]["url"]
    assert events[0]["listingReference"] == evidence.LISTING_URL
    assert events[0]["league"].startswith("BARMER")


def test_fetch_pages_stops_at_last_page_and_rejects_a_short_read(monkeypatch):
    pages = {
        1: {"data": [], "meta": {"last_page": 2}},
        2: {"data": [], "meta": {"last_page": 2}},
    }
    assert len(evidence.fetch_pages(fetch=lambda page: pages[page], now=NOW)) == 2
    monkeypatch.setattr(evidence, "MAX_PAGES", 2)
    try:
        evidence.fetch_pages(fetch=lambda page: {"data": [], "meta": {"last_page": 3}}, now=NOW)
    except ValueError as exc:
        assert "reported 3" in str(exc)
    else:
        raise AssertionError("a short page read must not look complete")


def test_verify_events_requires_the_event_title_and_basketball_marker(monkeypatch):
    events = [
        {
            "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
            "title": "Team A vs Team B",
            "start": "2027-01-02T14:45:00+00:00",
            "league": "ProB Süd",
            "free": True,
            "access": "Gratis",
            "sourceReference": "https://sporteurope.tv/team-a/team-a-vs-team-b",
            "listingReference": evidence.LISTING_URL,
            "sport": "Basketball",
        }
    ]

    class Row:
        url = events[0]["url"]
        ok = True
        title = "Team A vs Team B live – Übertragung im Stream"
        basketball_marker = True
        stream_marker = True
        event_start = "2027-01-02T14:45:00.000000Z"
        event_status = "UPCOMING"
        navigation_failed = False
        error = ""
        html_bytes = 1234

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [Row()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert len(verified) == 1 and not failures
    assert verified[0]["page_verified"] is True
    assert verified[0]["video_livestream_marker"] is True
    assert verified[0]["page_status"] == "upcoming"
    assert verified[0]["page_start"] == "2027-01-02T14:45:00.000000Z"

    class WrongStatus(Row):
        event_status = "HIGHLIGHTS"

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [WrongStatus()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert not verified and failures
    assert "does not show UPCOMING or LIVE" in failures[0]["error"]

    class WrongStart(Row):
        event_start = "2027-01-03T14:45:00.000000Z"

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [WrongStart()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert not verified and failures
    assert "start does not match" in failures[0]["error"]

    class Wrong(Row):
        title = "Some other game live"

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [Wrong()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert not verified and failures
    assert failures[0]["page_title"] == "Some other game live"
    assert "visible title does not name the event" in failures[0]["error"]

    class ExpandedClubName(Row):
        title = "Team A e. V. vs Team B live – Übertragung im Stream"

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [ExpandedClubName()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert len(verified) == 1 and not failures

    class NoMedia(Row):
        stream_marker = False

    monkeypatch.setattr(evidence, "fetch_many", lambda *args, **kwargs: [NoMedia()])
    verified, failures = evidence.verify_events(
        events, scrim="/bin/false", work_dir=evidence.Path("/tmp/unused"),
        timeout=1, concurrency=1,
    )
    assert not verified and failures
    assert "media marker missing" in failures[0]["error"]


def test_build_payload_records_the_ui_filter_and_discovery_scope():
    pages = [{"data": [_item()], "meta": {"last_page": 1}}]
    event = {
        "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
        "title": "Team A vs Team B",
        "start": "2027-01-02T14:45:00+00:00",
        "league": "ProB Süd",
        "free": True,
        "access": "Gratis",
        "sourceReference": "https://sporteurope.tv/team-a/team-a-vs-team-b",
        "listingReference": evidence.LISTING_URL,
        "sport": "Basketball",
    }
    payload = evidence.build_payload(
        pages=pages, verified=[event], failures=[], now=NOW, window_days=10
    )
    assert payload["filters"] == {"access": "Nur Gratis", "sport": "Basketball"}
    assert payload["events"][0]["sourceReference"] == "https://sporteurope.tv/team-a/team-a-vs-team-b"
    assert payload["events"][0]["listingReference"] == evidence.LISTING_URL
    assert "not a playable media stream" in payload["note"]
    json.dumps(payload)


def test_main_exits_zero_when_the_window_has_no_free_basketball(
    monkeypatch, tmp_path
):
    import sys

    out = tmp_path / "evidence.json"
    pages = [{"data": [], "meta": {"last_page": 1}}]
    monkeypatch.setattr(evidence, "fetch_pages", lambda **kwargs: pages)
    monkeypatch.setattr(evidence, "select_events", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sporteurope_evidence.py",
            "--scrim", "/bin/false",
            "--out", str(out),
            "--work-dir", str(tmp_path / "work"),
        ],
    )
    assert evidence.main() == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["events"] == [] and payload["failures"] == []


def test_main_allow_failures_keeps_only_the_verified_subset(
    monkeypatch, tmp_path, capsys
):
    import sys

    out = tmp_path / "evidence.json"
    good = {
        "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
        "title": "Team A vs Team B",
        "start": "2027-01-02T14:45:00+00:00",
        "league": "ProB Süd",
        "free": True,
        "access": "Gratis",
        "sourceReference": "https://sporteurope.tv/team-a/team-a-vs-team-b",
        "listingReference": evidence.LISTING_URL,
        "sport": "Basketball",
        "page_verified": True,
    }
    bad = dict(good, url="https://sporteurope.tv/team-c/team-c-vs-team-d")
    monkeypatch.setattr(
        evidence, "fetch_pages",
        lambda **kwargs: [{"data": [], "meta": {"last_page": 1}}],
    )
    monkeypatch.setattr(evidence, "select_events", lambda *args, **kwargs: [good, bad])
    monkeypatch.setattr(
        evidence, "verify_events",
        lambda *args, **kwargs: ([good], [{**bad, "error": "media marker missing"}]),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sporteurope_evidence.py",
            "--scrim", "/bin/false",
            "--out", str(out),
            "--work-dir", str(tmp_path / "work"),
            "--allow-failures",
        ],
    )
    assert evidence.main() == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert [row["url"] for row in payload["events"]] == [good["url"]]
    assert [row["url"] for row in payload["failures"]] == [bad["url"]]
    err = capsys.readouterr().err
    assert "WARN: sporteurope_evidence" in err
    assert bad["url"] in err and "media marker missing" in err


def _phase0_evidence() -> dict:
    return {
        "recorded_at": "2026-12-28T08:00:00+00:00",
        "sporteurope": {
            "url": "https://sporteurope.tv/livestreams",
            "filters": {"access": "free", "sport": "basketball"},
            "games": [
                {
                    "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                    "title": "Team A vs Team B",
                    "scheduled_start": "2027-01-02T14:45:00.000000Z",
                    "is_live_now": False,
                    "access": "free",
                    "league": "ProB Süd",
                }
            ],
        },
    }


def test_games_from_evidence_preserves_the_phase0_shape():
    rows = evidence.games_from_evidence(_phase0_evidence())
    assert rows == [
        {
            "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
            "title": "Team A vs Team B",
            "scheduled_start": "2027-01-02T14:45:00.000000Z",
            "is_live_now": False,
            "access": "free",
            "league": "ProB Süd",
            "sourceReference": "https://sporteurope.tv/team-a/team-a-vs-team-b",
            "listingReference": evidence.LISTING_URL,
            "sport": "Basketball",
        }
    ]


def test_update_evidence_replaces_games_and_records_the_verification():
    phase0 = _phase0_evidence()
    verified = [
        {
            **evidence.games_from_evidence(phase0)[0],
            "page_title": "Team A vs Team B live",
            "page_verified": True,
            "basketball_marker": True,
            "video_livestream_marker": True,
        }
    ]
    updated = evidence.update_evidence(phase0, verified, [], now=NOW)
    assert updated["sporteurope"]["games"] == verified
    assert updated["sporteurope"]["verification"] == {
        "renderer": "scrim",
        "verified_at": "2026-12-28T08:00:00+00:00",
        "verified": 1,
        "failed": 0,
    }


def test_main_evidence_mode_updates_the_input_file(monkeypatch, tmp_path):
    import sys

    phase0 = _phase0_evidence()
    source = tmp_path / "phase0.json"
    source.write_text(json.dumps(phase0), encoding="utf-8")
    out = tmp_path / "verification.json"
    verified = [
        {
            **evidence.games_from_evidence(phase0)[0],
            "page_title": "Team A vs Team B live",
            "page_verified": True,
            "basketball_marker": True,
            "video_livestream_marker": True,
        }
    ]
    monkeypatch.setattr(evidence, "verify_events", lambda *args, **kwargs: (verified, []))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sporteurope_evidence.py",
            "--scrim", "/bin/false",
            "--out", str(out),
            "--evidence", str(source),
            "--update-evidence",
            "--work-dir", str(tmp_path / "work"),
        ],
    )
    assert evidence.main() == 0
    updated = json.loads(source.read_text(encoding="utf-8"))
    assert updated["sporteurope"]["games"] == verified
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["games"] == verified
    assert payload["listing_url"] == evidence.LISTING_URL

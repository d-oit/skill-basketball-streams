"""Sporteurope.tv free-basketball listing, pinned to its public API shape.

The /livestreams filters Zugang 'Nur gratis' and Sportart 'Basketball' are
client-side state: they never appear in the page URL. The site fetches the
paginated `next-livestreams` JSON and keeps rows whose
`profile.sport_type.slug == "basketball"` and whose `monetizations` list is
empty. These tests pin that exact selection, pagination and the evidence
pre-read the daily agent receives.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from scripts.run_daily import (
    DirectListBackend,
    build_phase0_evidence,
    collect_candidates,
    extract_sporteurope_events,
    fetch_sporteurope_free_basketball,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sporteurope_next_livestreams.json"
NOW = datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc)


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _payload(start: str, *, free: bool = True, sport: str = "basketball") -> dict:
    return {
        "data": [
            {
                "id": f"id-{start}",
                "name": f"Team A vs. Team B {start}",
                "slug": f"team-a-vs-team-b-{start[:10]}",
                "content_start_date": start,
                "currently_live": False,
                "monetizations": [] if free else ["PAY_PER_VIEW"],
                "price_in_cents": None if free else 599,
                "profile": {
                    "name": "Team A",
                    "slug": "team-a",
                    "sport_type": {"name": sport.title(), "slug": sport},
                },
            }
        ],
        "meta": {"current_page": 1, "last_page": 1, "per_page": 50, "total": 1},
    }


class TestExtractSporteuropeEvents:
    def test_keeps_only_free_basketball(self):
        rows = extract_sporteurope_events(_fixture())
        assert [row["title"] for row in rows] == [
            "Porsche BBA Ludwigsburg vs. FC Bayern Basketball II",
            "JBBL: Science City Jena vs. Nürnberg Falcons",
            "Far-future basketball game",
        ]
        assert all(row["access"] == "free" for row in rows)

    def test_builds_the_event_url_the_site_links_to(self):
        rows = extract_sporteurope_events(_fixture())
        assert rows[0]["url"] == (
            "https://sporteurope.tv/porsche-bba-ludwigsburg/"
            "porsche-bba-ludwigsburg-vs-fc-bayern-basketball-ii"
        )
        assert rows[0]["scheduled_start"] == "2027-01-02T14:45:00.000000Z"
        assert rows[0]["live_signal"] is True

    def test_league_name_comes_from_the_api_profile(self):
        rows = extract_sporteurope_events(_fixture())
        assert rows[0]["league"] == "BARMER 2. Basketball Bundesliga - ProB Süd"
        assert rows[1]["league"] == ""

    def test_paid_basketball_is_excluded_even_when_a_price_is_missing(self):
        payload = _payload("2027-01-02T18:15:00Z", free=False)
        payload["data"][0]["price_in_cents"] = None
        assert extract_sporteurope_events(payload) == []

    def test_free_filter_matches_the_site_empty_monetizations_rule(self):
        payload = _payload("2027-01-02T18:15:00Z")
        payload["data"][0]["price_in_cents"] = 599
        rows = extract_sporteurope_events(payload)
        assert len(rows) == 1
        assert rows[0]["access"] == "free"


class TestFetchSporteurope:
    def test_paginates_until_the_filter_matches(self):
        calls: list[str] = []
        pages = {
            1: {"data": [_fixture()["data"][0]], "meta": {"last_page": 2}},
            2: _payload("2027-01-02T14:45:00Z"),
        }

        def fetch(url: str) -> str:
            calls.append(url)
            page = 1 if "page=1" in url else 2
            return json.dumps(pages[page])

        rows = fetch_sporteurope_free_basketball(
            fetch=fetch, now=NOW, horizon_days=10
        )
        assert len(rows) == 1
        assert len(calls) == 2
        assert "page=1" in calls[0] and "per_page=50" in calls[0]
        assert "page=2" in calls[1]

    def test_stops_when_the_page_moves_beyond_the_ten_day_window(self):
        calls: list[str] = []
        pages = {
            1: _payload("2027-01-02T14:45:00Z"),
            2: _payload("2027-01-20T18:00:00Z"),
            3: _payload("2027-01-21T18:00:00Z"),
        }

        def fetch(url: str) -> str:
            calls.append(url)
            match = re.search(r"[?&]page=(\d+)", url)
            page = int(match.group(1)) if match else 1
            payload = pages[page]
            payload["meta"]["last_page"] = 3
            return json.dumps(payload)

        rows = fetch_sporteurope_free_basketball(
            fetch=fetch, now=NOW, horizon_days=10
        )
        assert len(rows) == 1
        assert len(calls) == 2, "must not fetch pages after the horizon is passed"

    def test_max_rows_stops_the_listing_rung_early(self):
        calls: list[str] = []

        def fetch(url: str) -> str:
            calls.append(url)
            payload = _payload("2027-01-02T14:45:00Z")
            payload["meta"]["last_page"] = 20
            return json.dumps(payload)

        rows = fetch_sporteurope_free_basketball(fetch=fetch, max_rows=1)
        assert len(rows) == 1
        assert len(calls) == 1

    def test_bare_api_url_gets_page_parameters(self):
        calls: list[str] = []

        def fetch(url: str) -> str:
            calls.append(url)
            return json.dumps({"data": [], "meta": {"last_page": 1}})

        fetch_sporteurope_free_basketball(
            api_url="https://api.sporteurope.tv/api/web/public/next-livestreams",
            fetch=fetch,
        )
        assert "page=1" in calls[0]
        assert "per_page=50" in calls[0]
        assert "lang=de" in calls[0]


class TestSporteuropeDirectList:
    def test_backend_returns_api_rows_and_caches_the_fetch(self, tmp_path, monkeypatch):
        import scripts.run_daily as run_daily

        config = tmp_path / "direct-lists.json"
        config.write_text(
            json.dumps(
                {
                    "lists": [
                        {
                            "name": "sporteurope-basketball-free",
                            "url": "https://sporteurope.tv/livestreams",
                            "api_url": "https://api.sporteurope.tv/api/web/public/next-livestreams?page={page}&per_page=50&lang=de",
                            "sport": "basketball",
                            "access": "free",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        calls: list[str] = []

        def fetch(url: str) -> str:
            calls.append(url)
            return FIXTURE.read_text(encoding="utf-8")

        monkeypatch.setattr(run_daily, "DIRECT_LISTS_CONFIG", config)
        monkeypatch.setattr(run_daily, "_fetch_sporteurope_text", fetch)
        backend = DirectListBackend()
        first = backend.search("q1", 20)
        second = backend.search("q2", 20)
        assert first == second
        assert len(calls) == 1
        assert any(
            row["url"]
            == "https://sporteurope.tv/porsche-bba-ludwigsburg/porsche-bba-ludwigsburg-vs-fc-bayern-basketball-ii"
            for row in first
        )
        assert all(row["live_signal"] for row in first)

    def test_backend_failure_is_recorded_not_raised(self, tmp_path, monkeypatch):
        import scripts.run_daily as run_daily

        config = tmp_path / "direct-lists.json"
        config.write_text(
            json.dumps(
                {
                    "lists": [
                        {
                            "name": "sporteurope-basketball-free",
                            "url": "https://sporteurope.tv/livestreams",
                            "api_url": "https://api.sporteurope.tv/api/web/public/next-livestreams?page={page}",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

        def fail(url: str) -> str:
            raise OSError("no route to host")

        monkeypatch.setattr(run_daily, "DIRECT_LISTS_CONFIG", config)
        monkeypatch.setattr(run_daily, "_fetch_sporteurope_text", fail)
        backend = DirectListBackend()
        assert backend.search("q", 20) == []
        assert "OSError" in backend.last_error

    def test_collect_candidates_trusts_the_backend_live_signal(self):
        from scripts.run_daily import Backend

        class Listing(Backend):
            name = "listing"

            def search(self, query, limit):
                return [
                    {
                        "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                        "title": "Team A vs. Team B",
                        "live_signal": True,
                    }
                ]

        rows, _, _ = collect_candidates(
            ["q"],
            backends=[Listing()],
            limit=5,
            run_id="run",
            ts="2027-01-01T08:00:00+00:00",
        )
        assert rows[0]["live_signal"] is True


class TestSporteuropeEvidence:
    def _build(self, monkeypatch, fetch):
        import scripts.run_daily as run_daily

        monkeypatch.setattr(
            run_daily, "_discover_youtube_tabs", lambda *, max_watch=0, fetch=None: []
        )
        return build_phase0_evidence(
            render=lambda url: ("", "", "no renderer in this test"),
            fetch=fetch,
            now=NOW,
        )

    def test_evidence_contains_only_free_basketball_inside_the_window(self, monkeypatch):
        calls: list[str] = []

        def fetch(url: str) -> str:
            calls.append(url)
            return FIXTURE.read_text(encoding="utf-8")

        evidence = self._build(monkeypatch, fetch)
        section = evidence["sporteurope"]
        assert section["url"] == "https://sporteurope.tv/livestreams"
        assert section["filters"] == {"access": "free", "sport": "basketball"}
        assert section["fetched_at"] == "2027-01-01T08:00:00+00:00"
        assert "error" not in section
        assert len(calls) == 1
        assert "api.sporteurope.tv/api/web/public/next-livestreams" in calls[0]
        titles = [game["title"] for game in section["games"]]
        assert titles == [
            "Porsche BBA Ludwigsburg vs. FC Bayern Basketball II",
            "JBBL: Science City Jena vs. Nürnberg Falcons",
        ]
        assert all(game["access"] == "free" for game in section["games"])
        assert all(game["url"].startswith("https://sporteurope.tv/") for game in section["games"])
        assert section["games"][0]["league"] == (
            "BARMER 2. Basketball Bundesliga - ProB Süd"
        )
        assert section["games"][1]["league"] == ""

    def test_a_failed_feed_is_a_named_error_not_an_empty_evidence_file(self, monkeypatch):
        def fail(url: str) -> str:
            raise OSError("connection refused")

        evidence = self._build(monkeypatch, fail)
        section = evidence["sporteurope"]
        assert section["games"] == []
        assert section["fetched_at"] is None
        assert "OSError: connection refused" in section["error"]

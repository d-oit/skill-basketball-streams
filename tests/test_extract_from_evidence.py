"""Tests for deterministic candidate extraction from phase-0 evidence (issue #147).

The runtime previously depended on the OpenCode agent returning one correctly
fenced JSON block. These tests prove that a valid scheduled YouTube game in
phase-0 evidence becomes a candidate without invoking OpenCode, and that
invalid/replay/highlight/unapproved videos are rejected with explicit reason
codes.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.extract_from_evidence import (
    REASON_CHANNEL_NOT_APPROVED,
    REASON_NO_LEAGUE,
    REASON_NO_START,
    REASON_NO_TEAMS,
    REASON_NOT_A_GAME,
    REASON_NOT_LIVE,
    REASON_PROA_EXCLUDED,
    REASON_SPORTEUROPE_UNVERIFIED,
    REASON_START_PAST,
    extract_from_evidence,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

NOW = datetime(2026, 11, 12, 7, 45, tzinfo=timezone.utc)
RECORDED_AT = "2026-11-12T07:45:00+00:00"


def _evidence(channels: list[dict], sporteurope_games: list[dict] | None = None) -> dict:
    games = []
    for game in sporteurope_games or []:
        row = dict(game)
        row.setdefault("page_verified", True)
        row.setdefault("basketball_marker", True)
        row.setdefault("video_livestream_marker", True)
        row.setdefault("page_status", "upcoming")
        row.setdefault("page_title", f"{row.get('title', '')} live")
        row.setdefault("sourceReference", row.get("url", ""))
        row.setdefault("listingReference", "https://sporteurope.tv/livestreams")
        games.append(row)
    return {
        "recorded_at": RECORDED_AT,
        "youtube": {"channels": channels},
        "magenta_arena": {"url": "https://www.magenta.tv/sport", "games": []},
        "sporteurope": {
            "url": "https://sporteurope.tv/livestreams",
            "games": games,
            "verification": {
                "renderer": "scrim",
                "verified_at": RECORDED_AT,
                "verified": len(games),
                "failed": 0,
            },
        },
    }


def _channel(handle: str, channel_id: str, videos: list[dict]) -> dict:
    return {"handle": handle, "channel_id": channel_id, "videos": videos}


def _video(
    video_id: str,
    title: str,
    scheduled_start: str | None,
    is_live_now: bool = False,
) -> dict:
    return {
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "video_id": video_id,
        "title": title,
        "published": "2026-11-09T08:00:00+00:00",
        "scheduled_start": scheduled_start,
        "is_live_now": is_live_now,
    }


class TestValidCandidateExtraction:
    def test_scheduled_game_on_approved_channel_becomes_candidate(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video(
                    "4DBGImaLVE0",
                    "TalTech/ALEXELA v BC Spartak Pleven",
                    "2026-11-13T16:30:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["league"] == "ENBL"
        assert len(candidate["teams"]) == 2
        assert candidate["state"] == "UNVERIFIED"
        assert candidate["evidence"]["free_confirmed"] is True
        assert candidate["evidence"]["live_confirmed"] is True
        assert candidate["access"] == "free"
        assert candidate["extraction_source"] == "deterministic_phase0"
        assert candidate["directLink"] == "https://www.youtube.com/watch?v=4DBGImaLVE0"
        assert result["rejected"] == []

    def test_live_now_game_becomes_candidate(self):
        evidence = _evidence([
            _channel("euroleague", "UCGr3nR_XH9r6E5b09ZJAT9w", [
                _video(
                    "liveGame0001",
                    "Real Madrid vs ALBA Berlin",
                    "2026-11-12T07:00:00+00:00",
                    is_live_now=True,
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        assert result["candidates"][0].get("is_live_now") is True

    def test_duplicate_games_are_deduped_by_game_key(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("vid1", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
                _video("vid2", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1

    def test_dyn_hyphen_pairing_becomes_candidate(self):
        evidence = _evidence([
            _channel("dynbasketball", "UCCZUPWzG8DALMNwAVy5OEZQ", [
                _video(
                    "r2wQfdY7Bxs",
                    "Rutronik Stars Keltern - Herner TC "
                    "(Toyota Damen Basketball Bundesliga 2026/27)",
                    "2026-11-13T17:15:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["league"] == "DBBL"
        assert candidate["teams"] == ["Rutronik Stars Keltern", "Herner TC"]

    def test_legabasket_live_title_becomes_candidate(self):
        evidence = _evidence([
            _channel("legabasket", "UCKuhExlRMWgfcaD__HtN1yw", [
                _video(
                    "8EYQqMxvzsM",
                    "🔴 LIVE | Napoli Basket - Virtus Bologna | "
                    "14ª Giornata SerieA SisalClub 26/27",
                    "2027-01-03T10:30:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(
            evidence,
            now=datetime(2027, 1, 1, 13, 40, tzinfo=timezone.utc),
            root=REPO_ROOT,
        )
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["league"] == "Lega Basket Serie A"
        assert candidate["teams"] == ["Napoli Basket", "Virtus Bologna"]
        assert candidate["directLink"] == (
            "https://www.youtube.com/watch?v=8EYQqMxvzsM"
        )
        assert candidate["state"] == "UNVERIFIED"
        assert candidate["evidence"] == {
            "free_confirmed": True,
            "live_confirmed": True,
        }
        assert result["rejected"] == []

    def test_legabasket_live_title_with_three_parts_is_not_a_pairing(self):
        evidence = _evidence([
            _channel("legabasket", "UCKuhExlRMWgfcaD__HtN1yw", [
                _video(
                    "notAPairing1",
                    "🔴 LIVE | Pre-partita - Napoli Basket - Virtus Bologna | "
                    "14ª Giornata SerieA SisalClub 26/27",
                    "2027-01-03T10:30:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(
            evidence,
            now=datetime(2027, 1, 1, 13, 40, tzinfo=timezone.utc),
            root=REPO_ROOT,
        )
        assert result["candidates"] == []
        assert result["rejected"][0]["reason_code"] == REASON_NO_TEAMS

    def test_b_league_international_title_becomes_candidate(self):
        evidence = _evidence([
            _channel("b.leagueinternational", "UCx4M7pOU3Yhq9VAxmEbe1Vg", [
                _video(
                    "bLeagueGame1",
                    "[International sound] KYOTO HANNARYZ vs SAGA BALLOONERS "
                    "| 2026-11-13",
                    "2026-11-13T05:00:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["league"] == "B.League"
        assert candidate["teams"] == ["KYOTO HANNARYZ", "SAGA BALLOONERS"]
        assert candidate["directLink"] == (
            "https://www.youtube.com/watch?v=bLeagueGame1"
        )

    @pytest.mark.parametrize(
        "handle,channel_id,title",
        [
            (
                "teamehingenurspring",
                "UCKIo14vkTCVedOfRhmawW-A",
                "TEAM EHINGEN URSPRUNG vs. PKF Titans Stuttgart",
            ),
            (
                "romania.basketball",
                "UCZDhK7aWMpa7SC5VufduE2Q",
                "Liga Nationala de Baschet Masculin BCR 26/27 - "
                "CSM CSU Oradea vs CSM Targu Mures",
            ),
            (
                "weltvideotv",
                "UCZMsvbAhhRblVGXmEXW8TSA",
                "ALBA Berlin vs. FC Bayern Muenchen | BBL",
            ),
        ],
    )
    def test_club_and_multi_sport_channels_do_not_guess_a_league(
        self, handle, channel_id, title
    ):
        evidence = _evidence([
            _channel(handle, channel_id, [
                _video("video000001", title, "2026-11-13T18:00:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert result["rejected"][0]["reason_code"] == REASON_NO_LEAGUE

    def test_aycorp_individual_game_drops_channel_suffix(self):
        evidence = _evidence([
            _channel("aycorpsports", "UCpJXOJYrJhXzgGcjL9Qdeiw", [
                _video(
                    "aycorpGame1",
                    "JACKSON vs. DEXTER - Basketball 2026/27 - AYCORP SPORTS",
                    "2026-11-13T18:00:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["league"] == "High School Basketball"
        assert candidate["teams"] == ["JACKSON", "DEXTER"]

    def test_aycorp_tournament_block_is_not_a_single_game(self):
        evidence = _evidence([
            _channel("aycorpsports", "UCpJXOJYrJhXzgGcjL9Qdeiw", [
                _video(
                    "aycorpBlock",
                    "BLOOMFIELD CHRISTMAS TOURNAMENT 2026 DAY 2 (Games 1-4) "
                    " - Basketball 2026 - AYCORP SPORTS",
                    "2026-11-13T18:00:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert result["rejected"][0]["reason_code"] == REASON_NO_TEAMS

    def test_sporteurope_free_game_becomes_candidate(self):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/livestream/12345",
                    "title": "NBBL Team A vs Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        assert result["candidates"][0]["league"] == "Sporteurope"
        assert result["candidates"][0]["state"] == "VERIFIED"
        assert result["candidates"][0]["page_status"] == "upcoming"
        assert (
            result["candidates"][0]["sourceReference"]
            == "https://sporteurope.tv/livestream/12345"
        )

    def test_sporteurope_page_without_upcoming_status_is_rejected(self):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/livestream/12345",
                    "title": "NBBL Team A vs Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                    "page_status": "",
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert result["rejected"][0]["reason_code"] == REASON_SPORTEUROPE_UNVERIFIED


class TestSporteuropeLeaguePolicy:
    @pytest.mark.parametrize(
        "league",
        [
            "BARMER 2. Basketball Bundesliga - ProB Süd",
            "BARMER 2. Basketball Bundesliga - ProB Nord",
            "Pro B",
        ],
    )
    def test_free_prob_with_scrim_verification_becomes_candidate(self, league):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                    "title": "Team A vs. Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                    "access": "free",
                    "league": league,
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        assert result["candidates"][0]["page_verified"] is True
        assert result["candidates"][0]["competition"] == league
        assert result["rejected"] == []

    def test_sporteurope_row_without_scrim_verification_is_rejected(self):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                    "title": "Team A vs. Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                    "access": "free",
                    "league": "JBBL",
                    "page_verified": False,
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert len(result["rejected"]) == 1
        assert result["rejected"][0]["reason_code"] == REASON_SPORTEUROPE_UNVERIFIED

    def test_proa_is_rejected_even_with_verification(self):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                    "title": "Team A vs. Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                    "access": "free",
                    "league": "BARMER 2. Basketball Bundesliga - ProA",
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert len(result["rejected"]) == 1
        assert result["rejected"][0]["reason_code"] == REASON_PROA_EXCLUDED

    def test_non_proa_league_still_becomes_candidate(self):
        evidence = _evidence(
            [],
            sporteurope_games=[
                {
                    "url": "https://sporteurope.tv/team-a/team-a-vs-team-b",
                    "title": "JBBL: Team A vs. Team B",
                    "scheduled_start": "2026-11-13T18:00:00+00:00",
                    "is_live_now": False,
                    "access": "free",
                    "league": "JBBL",
                },
            ],
        )
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 1
        assert result["rejected"] == []


class TestRejectionReasonCodes:
    def test_press_conference_rejected_as_not_a_game(self):
        evidence = _evidence([
            _channel("basketballcl", "UCZUkv6tSC5OfX54gLgjV9aw", [
                _video(
                    "pressConf01",
                    "LIVE - Igokea m:tel v ALBA BERLIN - Press Conference",
                    "2026-11-13T16:30:00+00:00",
                ),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        assert len(result["rejected"]) == 1
        assert result["rejected"][0]["reason_code"] == REASON_NOT_A_GAME

    def test_highlights_rejected_as_not_a_game(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("highlights1", "Highlights: Riga v Voluntari", None),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_NOT_A_GAME in codes or REASON_NO_START in codes

    def test_past_start_rejected(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("oldGame001", "Team A v Team B", "2026-11-10T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_START_PAST in codes

    def test_no_scheduled_start_rejected(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("noStart001", "Team A v Team B", None),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_NO_START in codes or REASON_NOT_LIVE in codes

    def test_unapproved_channel_rejected(self):
        evidence = _evidence([
            _channel("randomchannel", "UCXXXXXXXXXXXXXXXXXXXXXX", [
                _video("someVideo01", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_CHANNEL_NOT_APPROVED in codes

    def test_unapproved_channel_produces_source_lead(self):
        evidence = _evidence([
            _channel("newleague", "UCNEWLEAGUE123456789012", [
                _video("someVideo01", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["source_leads"]) == 1
        lead = result["source_leads"][0]
        assert lead["channel_handle"] == "@newleague"
        assert lead["channel_id"] == "UCNEWLEAGUE123456789012"
        assert lead["state"] == "DISCOVERED"

    def test_multi_league_channel_rejected_no_league(self):
        # tampa2films is approved but multi-league; league cannot be determined.
        evidence = _evidence([
            _channel("tampa2films", "UCDH9pTsSYS2zJDd_Rr9xbWg", [
                _video("game00000001", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_NO_LEAGUE in codes

    def test_title_without_two_teams_rejected(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("singleTeam1", "ALBA Berlin Training Session", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["candidates"]) == 0
        codes = [r["reason_code"] for r in result["rejected"]]
        assert REASON_NO_TEAMS in codes or REASON_NOT_A_GAME in codes


class TestSourceLeadDeduplication:
    def test_same_channel_id_no_duplicate_leads(self):
        evidence = _evidence([
            _channel("newleague", "UCNEWLEAGUE123456789012", [
                _video("vid1", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
                _video("vid2", "Team C v Team D", "2026-11-14T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["source_leads"]) == 1

    def test_renamed_handle_same_channel_id_no_duplicate(self):
        evidence = _evidence([
            _channel("oldname", "UCSAMEID12345678901234", []),
            _channel("newname", "UCSAMEID12345678901234", []),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert len(result["source_leads"]) == 1, (
            "dedup is by stable channel ID, not handle spelling"
        )


class TestEmptyEvidence:
    def test_empty_evidence_produces_clear_no_candidate_result(self):
        evidence = _evidence([])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        assert result["candidates"] == []
        assert result["rejected"] == []
        assert result["source_leads"] == []
        assert result["counts"]["videos_discovered"] == 0
        assert result["counts"]["candidates_extracted"] == 0

    def test_counts_are_accurate(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("goodVideo1", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
                _video("badVideo01", "Highlights: Team C v Team D", None),
                _video("pastVideo1", "Team E v Team F", "2026-11-10T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        counts = result["counts"]
        assert counts["videos_discovered"] == 3
        assert counts["candidates_extracted"] == 1
        assert counts["rejected"] == 2
        assert sum(counts["rejected_by_reason"].values()) == 2


class TestProvenanceTracking:
    def test_rejected_records_carry_source_provenance(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("badVideo01", "Highlights: Team C v Team D", None),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        rejection = result["rejected"][0]
        assert rejection["video_id"] == "badVideo01"
        assert rejection["channel_handle"] == "enbleague"
        assert rejection["channel_id"] == "UC4nW9T_6d6e4DKa4A9_3Ouw"
        assert rejection["url"] == "https://www.youtube.com/watch?v=badVideo01"

    def test_candidate_carries_extraction_provenance(self):
        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("goodVideo1", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        result = extract_from_evidence(evidence, now=NOW, root=REPO_ROOT)
        candidate = result["candidates"][0]
        assert candidate["extraction_source"] == "deterministic_phase0"
        assert candidate["channel_id"] == "UC4nW9T_6d6e4DKa4A9_3Ouw"
        assert RECORDED_AT in candidate["validationNotes"]


class TestCLI:
    def test_cli_reads_evidence_and_writes_output(self, tmp_path):
        import subprocess
        import sys

        evidence = _evidence([
            _channel("enbleague", "UC4nW9T_6d6e4DKa4A9_3Ouw", [
                _video("goodVideo1", "Team A v Team B", "2026-11-13T16:30:00+00:00"),
            ]),
        ])
        evidence_path = tmp_path / "evidence.json"
        evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
        out_path = tmp_path / "candidates.json"

        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "extract_from_evidence.py"),
                "--evidence", str(evidence_path),
                "--out", str(out_path),
                "--root", str(REPO_ROOT),
                "--now", "2026-11-12T07:45:00+00:00",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        output = json.loads(out_path.read_text(encoding="utf-8"))
        assert len(output["candidates"]) == 1
        assert output["candidates"][0]["league"] == "ENBL"

    def test_cli_missing_file_exits_2(self, tmp_path):
        import subprocess
        import sys

        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "extract_from_evidence.py"),
                "--evidence", str(tmp_path / "nonexistent.json"),
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2

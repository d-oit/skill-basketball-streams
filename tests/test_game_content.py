"""Tests for `scripts/game_content.py` — the non-game format pre-filter.

The defect this module closes was observed, not imagined: on 2026-12-06 the
official Basketball Champions League channel published six *live* press
conferences, and a sampled one (`lU3BtJGI5EI`) has `liveBroadcastDetails` and
`lengthSeconds: 0` — the exact payload the live gate promotes. Every one of the
seven checks then passes, because none of them asks whether a game is being
played. Two teams can be read out of the title, so the planner accepts it.

So the tests carry two burdens. They must prove the filter catches the formats
that actually appear, and they must prove it does **not** catch a real game: a
false rejection is invisible, and an invisible rejection is the one failure this
module cannot be allowed to have.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scripts.game_content import REASON_PREFIX, not_a_game_reason
from scripts.youtube_live import DECISION_REJECT, classify_stream

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)


class TestFormatsThatAreNeverAGame:
    @pytest.mark.parametrize(
        "title",
        [
            # The observed case, verbatim from the BCL channel's RSS feed.
            "LIVE - Igokea m:tel v ALBA BERLIN - Press Conference | #BasketballCL 2026-27",
            "LIVE - SK Slavia Praha ERA NBK v Surne Bilbao  - Press Conference | #BasketballCL 2026-27",
            "Pressekonferenz vor dem Pokal-Achtelfinale",
            "Medienkonferenz vor dem Spiel",
            "Press Conference: ALBA Berlin vs Bayern",
            # Observed on `@basketliga` on 2026-12-25, title verbatim.
            "Konferencja prasowa: PGE Start Lublin - Górnik Zamek Książ Wałbrzych",
            "Konferencje prasowe przed 15. kolejką",
            # Draws and ceremonies, which the DBBL channel publishes between games.
            "Auslosung DBBL Pokal Viertelfinale",
            "Draw ceremony: EuroLeague quarter-finals",
            "Opening ceremony | Final Four",
            # Talk and build-up.
            "Interview mit dem Trainer",
            "Dyn Timeout Spezial: Der Podcast",
            "Vorschau auf den Spieltag",
            "Countdown to tip-off",
            "Watch-along: ALBA vs Bayern",
            # Practice and edited packages.
            "Training: die Woche vor dem Derby",
            "Highlights: FC Bayern München Basketball - Telekom Baskets Bonn",
            "Spielzusammenfassung: Ulm vs Bonn",
            "Top 10 Plays der Woche",
        ],
    )
    def test_the_format_is_rejected(self, title):
        reason = not_a_game_reason(title)
        assert reason.startswith(REASON_PREFIX), title

    def test_the_reason_names_what_matched(self):
        """A reason a reader cannot act on is a reason nobody can audit."""
        reason = not_a_game_reason("LIVE - A v B - Press Conference")
        assert "Press Conference" in reason


class TestRealGamesPass:
    @pytest.mark.parametrize(
        "title",
        [
            # Sampled live broadcasts from the two channels this change adds.
            "ALBA Berlin - Herner TC (DBBL Pokal 2026/27 | Achtelfinale)",
            "4. Pokalrunde: WINGS Leverkusen vs. TK Hannover Luchse",
            "9. Spieltag: New Basket 92 Oberhausen vs. VfL VIACTIV-AstroLadies Bochum",
            # The vocabulary a real game uses, including words that look close.
            "LIVE: Real Madrid vs ALBA Berlin | EuroLeague Round 15",
            "easyCredit BBL: FC Bayern München vs Telekom Baskets Bonn",
            "Basketball Champions League: Igokea m:tel v ALBA BERLIN",
            "NBBL: ALBA Berlin vs Bayern München",
            "Regionalliga Nord: Berlin Dreams vs Eisbären Bremerhaven 2",
            "Halbfinale: ratiopharm ulm vs NINERS Chemnitz",
            "Finale: Panathinaikos vs Olympiakos",
            # Observed on `@basketliga` on 2026-12-25, title verbatim.
            "OBEJRZYJ NA ŻYWO 🔥 Enea Łaciate Astoria Bydgoszcz - Dziki Warszawa",
        ],
    )
    def test_the_game_is_not_rejected(self, title):
        assert not_a_game_reason(title) == ""


class TestItFailsOpen:
    @pytest.mark.parametrize("value", [None, "", "   ", 42, ["not", "a", "string"]])
    def test_unjudgeable_input_passes(self, value):
        """Absence of a title is not evidence of a press conference."""
        assert not_a_game_reason(value) == ""


class TestTheGateIsWiredIntoTheLiveGate:
    def test_a_live_press_conference_is_rejected_before_the_pipeline(self):
        """The regression: an approved channel does not make a format a game.

        This candidate is the sampled real payload. Before this gate it returned
        `SCHEDULED`, which is how a press conference reaches the calendar.
        """
        decision, reason = classify_stream(
            {
                "url": "https://www.youtube.com/@BasketballCL/live",
                "title": "LIVE - Igokea m:tel v ALBA BERLIN - Press Conference | #BasketballCL 2026-27",
                "channel": "@BasketballCL",
                "live_broadcast_content": "upcoming",
                "scheduled_start": "2026-12-08T10:00:00+01:00",
            },
            now=NOW,
        )
        assert decision == DECISION_REJECT
        assert reason.startswith(REASON_PREFIX)

    def test_a_real_scheduled_game_still_passes(self):
        decision, _ = classify_stream(
            {
                "url": "https://www.youtube.com/@dbblbasketball/live",
                "title": "ALBA Berlin - Herner TC (DBBL Pokal 2026/27 | Achtelfinale)",
                "channel": "@dbblbasketball",
                "live_broadcast_content": "upcoming",
                "scheduled_start": "2026-12-09T19:00:00+01:00",
            },
            now=NOW,
        )
        assert decision == "SCHEDULED"

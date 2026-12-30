"""Tests for scripts/upsert_events.py.

Phase 2 writes to a **public** calendar, so the acceptance criteria in
`live-stream-runtime-spec.md` §16 are tested literally:

* a game with confirmed free access is created `VERIFIED` / colour `6`;
* runtime eligibility skips candidates missing explicit free/live proof or
  source provenance; state-colour behavior is tested separately by the pure
  reconciliation cases below;
* a re-run over the same window plans **zero** creates;
* verified events are left byte-identical (the plan carries empty title/colour,
  so a writer has nothing to send).

Everything is pure: `plan_upsert` never touches a network or a credential.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.upsert_events import (
    ACTION_CREATE,
    ACTION_SKIP,
    ACTION_UNCHANGED,
    ACTION_UPDATE,
    MATCH_WINDOW,
    STATE_WRONG,
    _leagues_compatible,
    _load_fixtures,
    _team_matches,
    anchor_to_fixtures,
    events_match,
    game_key,
    load_verdicts,
    parse_dt,
    plan_upsert,
    same_day_collision,
    summarise,
    verdict_wrong,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "upsert_events.py"


def _candidate(**overrides) -> dict:
    row = {
        "league": "BBL",
        "teams": ["ALBA Berlin", "FC Bayern Muenchen"],
        "start": "2026-09-16T19:00:00+02:00",
        "state": "UNVERIFIED",
        "summary": "BBL: ALBA Berlin vs FC Bayern Muenchen",
        "directLink": "https://stream.example/live/game",
        "sourceReference": "https://official.example/schedule/game",
        "access": "Free",
        "validationTimestamp": "2026-09-14T08:00:00Z",
        "validationNotes": "Official event page confirms free live viewing.",
        "evidence": {"free_confirmed": True, "live_confirmed": True},
    }
    row.update(overrides)
    return row


def _existing(**overrides) -> dict:
    row = {
        "event_id": "evt-1",
        "league": "BBL",
        "teams": ["ALBA Berlin", "FC Bayern Muenchen"],
        "start": "2026-09-16T17:00:00+00:00",
        "state": "UNVERIFIED",
        "summary": "BBL: ALBA Berlin vs FC Bayern Muenchen",
    }
    row.update(overrides)
    return row


# A stored entry that records no teams — the shape 78 of 102 live calendar events
# had on 2026-09-15, most of them predating the description writer.
def _teams_less(**overrides) -> dict:
    row = {
        "event_id": "evt-live",
        "league": "",
        "teams": [],
        "start": "2026-09-16T19:00:00+02:00",
        "state": "VERIFIED",
        "summary": "ALBA BERLIN vs. NINERS Chemnitz (easyCredit BBL)",
    }
    row.update(overrides)
    return row


class TestParseDt:
    def test_parses_z_and_offset_forms(self):
        assert parse_dt("2026-09-16T17:00:00Z") == datetime(
            2026, 9, 16, 17, tzinfo=timezone.utc
        )
        assert parse_dt("2026-09-16T19:00:00+02:00").astimezone(timezone.utc) == (
            datetime(2026, 9, 16, 17, tzinfo=timezone.utc)
        )

    def test_naive_input_is_assumed_utc(self):
        assert parse_dt("2026-09-16T17:00:00").tzinfo is timezone.utc

    @pytest.mark.parametrize("value", [None, "", "   ", "not-a-date", 12345])
    def test_bad_input_returns_none(self, value):
        assert parse_dt(value) is None


class TestGameKey:
    def test_team_order_does_not_change_the_key(self):
        forward = game_key("BBL", ["ALBA", "Bayern"], "2026-09-16T19:00:00+02:00")
        reverse = game_key("BBL", ["Bayern", "ALBA"], "2026-09-16T19:00:00+02:00")
        assert forward == reverse

    def test_two_games_share_a_key_across_timezones(self):
        cest = game_key("BBL", ["ALBA", "Bayern"], "2026-09-16T19:00:00+02:00")
        utc = game_key("BBL", ["ALBA", "Bayern"], "2026-09-16T17:00:00Z")
        assert cest == utc

    def test_different_games_get_different_keys(self):
        first = game_key("BBL", ["ALBA", "Bayern"], "2026-09-16T19:00:00+02:00")
        second = game_key("BBL", ["ALBA", "Bonn"], "2026-09-16T19:00:00+02:00")
        assert first != second

    def test_vs_string_form_is_accepted(self):
        assert game_key("BBL", "ALBA vs Bayern", "2026-09-16T19:00:00Z") == game_key(
            "BBL", ["Bayern", "ALBA"], "2026-09-16T19:00:00Z"
        )


class TestEventsMatch:
    def test_same_slot_same_teams_matches(self):
        assert events_match(_existing(), _candidate())

    def test_outside_the_window_does_not_match(self):
        late = _candidate(start="2026-09-16T21:00:00+02:00")
        assert not events_match(_existing(), late)

    def test_exactly_on_the_window_edge_matches(self):
        edge = parse_dt("2026-09-16T17:00:00Z") + MATCH_WINDOW
        assert events_match(
            _existing(), _candidate(start=edge.isoformat())
        )

    def test_different_teams_do_not_match(self):
        assert not events_match(_existing(), _candidate(teams=["ALBA", "Bonn"]))

    def test_only_one_shared_team_does_not_match(self):
        # Two different games can share one team name on a double-header day.
        assert not events_match(
            _existing(teams=["ALBA", "Bayern"]), _candidate(teams=["ALBA", "Ulm"])
        )

    def test_different_leagues_do_not_match(self):
        assert not events_match(_existing(), _candidate(league="EuroLeague"))

    def test_missing_start_never_matches(self):
        assert not events_match(_existing(start=None), _candidate())
        assert not events_match(_existing(), _candidate(start=None))

    def test_alternative_key_names_are_accepted(self):
        assert events_match(
            {"startTime": "2026-09-16T17:00:00Z", "teams": ["ALBA", "Bayern"]},
            _candidate(),
        )

    @pytest.mark.parametrize(
        ("short", "long"),
        [
            ("ALBA", "ALBA Berlin"),
            ("Bayern", "FC Bayern Muenchen"),
            ("Bonn", "Telekom Baskets Bonn"),
            ("FC Bayern Basketball", "FC Bayern"),
        ],
    )
    def test_short_and_long_club_names_are_the_same_club(self, short, long):
        # The §17 requirement is *zero* duplicate events: one source writing the
        # short name and another the full name must not create two events.
        assert _team_matches(short, long)
        assert _team_matches(long, short)

    def test_shared_city_alone_does_not_merge_two_clubs(self):
        # Nested tokens are allowed, but "Berlin" is not ALBA Berlin's identity
        # anyway — this asserts the *pair* rule still guards the match.
        assert not events_match(
            _existing(teams=["ALBA Berlin", "Bamberg"]),
            _candidate(teams=["ALBA Berlin", "Bonn"]),
        )

    def test_a_translated_city_spelling_still_matches_the_same_club(self):
        """A similar entry: "Bayern Munich" is "FC Bayern Muenchen".

        Two sources naming one club in two languages must not create two
        calendar entries for the same game.
        """
        assert events_match(
            _existing(teams=["ALBA Berlin", "FC Bayern Muenchen"]),
            _candidate(teams=["ALBA", "Bayern Munich"]),
        )
        assert _team_matches("FC Bayern München", "Bayern Munich")
        assert _team_matches("Telekom Baskets Bonn", "Bonn")

    def test_an_exact_game_key_matches_even_when_the_sources_spell_clubs_differently(self):
        """The stored identity outranks the ±30-minute/teams heuristic.

        A second source may call the same club "Bayern" and give a start outside
        the slot window; the event this system wrote carries the exact game key,
        so it is the same game rather than a duplicate.
        """
        key = "BBL|ALBA Berlin|FC Bayern Muenchen|2026-09-16T17:00Z"
        assert events_match(
            _existing(game_key=key, teams=["ALBA", "Bayern"]),
            _candidate(
                game_key=key,
                teams=["ALBA Berlin", "FC Bayern Basketball"],
                start="2026-09-16T20:10:00+02:00",
            ),
        )

    def test_a_different_game_key_falls_back_to_the_teams_rule(self):
        """A differing key is not proof of a different game.

        Two sources may compute a key from different spellings. Falling through
        to the existing rule keeps the alias cases matching instead of creating a
        duplicate merely because the key text differs.
        """
        assert events_match(
            _existing(game_key="BBL|ALBA Berlin|Bayern|2026-09-16T17:00Z"),
            _candidate(game_key="BBL|ALBA|Bayern Muenchen|2026-09-16T17:00Z"),
        )
        assert not events_match(
            _existing(game_key="a"),
            _candidate(game_key="b", teams=["ALBA Berlin", "Bonn"]),
        )


class TestLeagueWordOrder:
    """The 2026-11-13 dry-run defect: the same competition in a different word
    order ("Qualifiers 2027" vs "2027 Qualifiers") read as two competitions,
    so neither the matcher nor the same-day guard fired and the planner
    planned a duplicate. League comparison is token-subset, not substring.
    """

    @pytest.mark.parametrize(
        ("stored", "read"),
        [
            (
                "FIBA Women's EuroBasket 2027 Qualifiers",
                "FIBA Women's EuroBasket Qualifiers 2027",
            ),
            ("BBL", "BBL Pokal"),
            ("FIBA", "FIBA Women's EuroBasket 2027 Qualifiers"),
        ],
    )
    def test_reordered_or_shortened_labels_still_name_the_same_competition(
        self, stored, read
    ):
        assert _leagues_compatible(read, stored)
        assert _leagues_compatible(stored, read)

    def test_disjoint_labels_never_match(self):
        assert not _leagues_compatible("BBL", "EuroLeague")
        assert not _leagues_compatible("EuroLeague", "EuroCup")

    def test_an_empty_label_constrains_nothing(self):
        assert _leagues_compatible("", "BBL")
        assert _leagues_compatible("BBL", "")

    def test_the_drifted_re_reading_matches_the_stored_event(self):
        """The exact 2026-11-13 shape: same pairing, same tip, league words
        reordered — the matcher must see one game, not two."""
        stored = _existing(
            league="FIBA Women's EuroBasket 2027 Qualifiers",
            teams=["Deutschland", "Dänemark"],
            start="2026-11-14T15:00:00+01:00",
        )
        reread = _candidate(
            league="FIBA Women's EuroBasket Qualifiers 2027",
            teams=["Deutschland", "Dänemark"],
            start="2026-11-14T15:00:00+01:00",
        )
        assert events_match(stored, reread)

    def test_the_same_day_guard_fires_across_word_order(self):
        """The guard shares `_leagues_compatible`, so the drifted re-reading
        at a drifted time is a skip, not a create."""
        stored = _existing(
            league="FIBA Women's EuroBasket 2027 Qualifiers",
            teams=["Deutschland", "Dänemark"],
            start="2026-11-14T15:00:00+01:00",
        )
        drifted = _candidate(
            league="FIBA Women's EuroBasket Qualifiers 2027",
            teams=["Deutschland", "Dänemark"],
            start="2026-11-14T13:50:00+01:00",
        )
        assert same_day_collision([stored], drifted) is stored


class TestMailandMilanoDuplicate:
    """The 2026-12-28 defect: the same EuroLeague game re-read as "Mailand".

    A VERIFIED event already held "Armani Olimpia Milano" at 19:30Z. The agent
    read the same game as "Armani Olimpia Mailand" at 18:15Z (75 minutes
    earlier), so the ±30-minute slot missed it — and the same-day guard missed
    it too, because the German exonym did not match the stored club. The plan
    created a duplicate instead of skipping the verified game.
    """

    STORED = {
        "event_id": "8i4fkfivovflhnggrjojq4l52c",
        "league": "EuroLeague",
        "teams": ["Armani Olimpia Milano", "Virtus Bologna"],
        "start": "2026-12-30T19:30:00Z",
        "state": "VERIFIED",
        "summary": "EuroLeague: Virtus Bologna vs Armani Olimpia Milano",
    }

    def _mailand(self, **overrides) -> dict:
        row = _candidate(
            league="EuroLeague",
            teams=["Virtus Bologna", "Armani Olimpia Mailand"],
            start="2026-12-30T19:30:00Z",
            state="VERIFIED",
            summary="EuroLeague: Virtus Bologna vs Armani Olimpia Mailand",
        )
        row.update(overrides)
        return row

    def test_same_slot_matches_the_stored_milano_event(self):
        assert events_match(self.STORED, self._mailand())
        assert _team_matches("Armani Olimpia Mailand", "Armani Olimpia Milano")

    def test_a_drifted_mailand_reading_skips_instead_of_creating(self):
        drifted = self._mailand(start="2026-12-30T18:15:00Z")
        assert same_day_collision([self.STORED], drifted) is self.STORED
        plan = plan_upsert(
            [self.STORED], [drifted], now=parse_dt("2026-12-30T10:00:00Z")
        )
        assert [row["action"] for row in plan] == [ACTION_SKIP]
        assert "same-day pairing already on the calendar" in plan[0]["reason"]

    def test_the_same_slot_mailand_reading_skips_as_verified(self):
        plan = plan_upsert(
            [self.STORED], [self._mailand()], now=parse_dt("2026-12-30T10:00:00Z")
        )
        assert [row["action"] for row in plan] == [ACTION_SKIP]
        assert "verified event exists" in plan[0]["reason"]


class TestATeamslessEventIsNotAWildcard:
    """The defect, as measured on the live calendar on 2026-09-15.

    Of 102 events, **78 carried no `Teams:` line** — most predate the description
    writer. `events_match` skipped the teams check entirely whenever either side
    was empty, so the 30-minute window was the only gate, and the league check
    only applied when the stored event happened to carry a `League:` line too
    (11 of the 78 had neither, so nothing stood between a candidate and a
    match). Every one of the 78 is `VERIFIED`, and a `VERIFIED` match is a
    **skip** — so the effect was not a duplicate but a **silently dropped game**.

    These tests are the shape of that measurement, shrunk to a fixture.
    """

    def _alba_chemnitz(self, **overrides) -> dict:
        """A candidate for the game `_teams_less`'s title actually names."""
        row = _candidate(
            league="",
            teams=["ALBA Berlin", "NINERS Chemnitz"],
            summary="BBL: ALBA Berlin vs NINERS Chemnitz",
        )
        row.update(overrides)
        return row

    def test_an_entry_that_names_the_game_still_matches_it(self):
        assert events_match(_teams_less(), self._alba_chemnitz())

    def test_a_different_game_in_the_same_slot_no_longer_matches(self):
        """The whole point: this used to match, and the candidate was dropped."""
        other = _candidate(
            league="", teams=["Bonn", "Ulm"], summary="Bonn vs Ulm"
        )
        assert not events_match(_teams_less(), other)

    def test_a_tournament_day_entry_no_longer_swallows_a_fixture(self):
        """67 of the 78 live entries look like this and cover a whole day."""
        day = _teams_less(
            summary="FIBA U20 Women's EuroBasket 2026 - Day 1 - FREE Live Stream",
            league="FIBA U20 Women's EuroBasket 2026",
        )
        assert not events_match(day, _candidate(league="FIBA U20 Women's EuroBasket 2026"))

    def test_a_dash_pairing_is_read_like_any_other(self):
        """Four live entries write the pairing `A - B`. A `vs`-only rule would
        have made those games unmatchable and created real duplicates."""
        entry = _teams_less(summary="Nagasaki Velca - Telekom Baskets Bonn (Game 2)")
        assert events_match(
            entry,
            _candidate(league="", teams=["Nagasaki Velca", "Telekom Baskets Bonn"]),
        )

    def test_short_and_long_spellings_still_match_with_no_teams_line(self):
        entry = _teams_less(summary="ALBA BERLIN vs. NINERS Chemnitz (easyCredit BBL)")
        assert events_match(entry, self._alba_chemnitz(teams=["ALBA", "Chemnitz"]))

    def test_the_description_is_read_as_well_as_the_summary(self):
        """Either side may be the only one present, so both are consulted."""
        entry = _teams_less(
            summary="A fixture with no club names",
            description="Watch ALBA Berlin vs NINERS Chemnitz live",
        )
        assert events_match(entry, self._alba_chemnitz())

    def test_a_candidate_with_no_teams_is_unchanged(self):
        """Nothing to check it against — `extract_candidates.py` refuses these
        before they reach the planner, so the temporal gate is all that applies."""
        assert events_match(_teams_less(), _candidate(league="", teams=[], summary=""))

    def test_a_teams_line_on_both_sides_still_wins_over_the_text(self):
        """The recorded Teams line is the primary identity, not the summary."""
        entry = _teams_less(
            teams=["Bonn", "Ulm"],
            summary="ALBA BERLIN vs. NINERS Chemnitz",
        )
        assert not events_match(entry, self._alba_chemnitz())

    def test_the_leagues_still_have_to_agree(self):
        entry = _teams_less(
            teams=["ALBA Berlin", "NINERS Chemnitz"],
            league="BBL",
        )
        assert not events_match(entry, self._alba_chemnitz(league="EuroLeague"))

    def test_a_verified_entry_that_names_a_different_game_plans_a_create(self):
        """The product-level consequence, not just the predicate.

        Before this change the plan row was `skip` — "verified event exists" — and
        the fixture never reached the calendar.
        """
        plan = plan_upsert(
            [_teams_less()],
            [_candidate(league="", teams=["Bonn", "Ulm"], summary="Bonn vs Ulm")],
        )
        assert plan[0]["action"] == ACTION_CREATE
        assert plan[0]["state"] == "UNVERIFIED"

    def test_a_verified_entry_that_names_the_same_game_still_skips(self):
        """The half that must not regress: a confirmed game is never rewritten."""
        plan = plan_upsert([_teams_less()], [self._alba_chemnitz()])
        assert plan[0]["action"] == ACTION_SKIP
        assert "verified" in plan[0]["reason"]


class TestPlanUpsert:
    def test_empty_calendar_creates(self):
        plan = plan_upsert([], [_candidate(state="VERIFIED")])
        assert [row["action"] for row in plan] == [ACTION_CREATE]
        assert plan[0]["color_id"] == "6"
        assert plan[0]["title"] == "BBL: ALBA Berlin vs FC Bayern Muenchen"

    def test_unconfirmed_free_access_is_labelled_not_dropped(self):
        plan = plan_upsert([], [_candidate(state="UNVERIFIED")])
        assert plan[0]["action"] == ACTION_CREATE
        assert plan[0]["color_id"] == "5"
        assert plan[0]["title"].startswith("[UNVERIFIED] ")

    def test_verified_event_is_never_touched(self):
        plan = plan_upsert([_existing(state="VERIFIED")], [_candidate()])
        assert plan[0]["action"] == ACTION_SKIP
        # Empty title/colour is what makes "never touched" enforceable: a writer
        # given these values has nothing to send.
        assert plan[0]["title"] == ""
        assert plan[0]["color_id"] == ""

    def test_wrong_verdict_survives_a_fresh_candidate(self):
        plan = plan_upsert([_existing(state="WRONG")], [_candidate()])
        assert plan[0]["action"] == ACTION_SKIP
        assert "WRONG" in plan[0]["reason"]

    def test_unverified_is_promoted_when_access_is_confirmed(self):
        plan = plan_upsert(
            [_existing(state="UNVERIFIED")], [_candidate(state="VERIFIED")]
        )
        assert plan[0]["action"] == ACTION_UPDATE
        assert plan[0]["state"] == "VERIFIED"
        assert plan[0]["color_id"] == "6"
        assert not plan[0]["title"].startswith("[")
        assert "promoted" in plan[0]["reason"]

    def test_unverified_is_refreshed_without_promotion(self):
        plan = plan_upsert([_existing()], [_candidate()])
        assert plan[0]["action"] == ACTION_UPDATE
        assert plan[0]["color_id"] == "5"

    def test_unverified_is_replaced_but_never_demoted_from_wrong(self):
        plan = plan_upsert([_existing(state="WRONG")], [_candidate(state="WRONG")])
        assert plan[0]["action"] == ACTION_SKIP

    def test_league_colour_override_survives_promotion(self):
        plan = plan_upsert(
            [],
            [
                _candidate(
                    state="VERIFIED",
                    league="EuroLeague",
                    league_color_id="11",
                    summary="EuroLeague Final: Real vs Olympiacos",
                )
            ],
        )
        assert plan[0]["color_id"] == "11"

    def test_uncertain_state_overrides_the_league_colour(self):
        plan = plan_upsert(
            [],
            [
                _candidate(
                    state="UNVERIFIED",
                    league="EuroLeague",
                    league_color_id="11",
                )
            ],
        )
        assert plan[0]["color_id"] == "5"

    def test_the_league_colour_is_carried_alongside_the_state_colour(self):
        """`color_id` alone cannot be reversed: Banana is the state, not the league.

        A later `VERIFIED` promotion has to restore the league colour, so the
        plan row carries it separately for `scripts/event_ledger.py` to record.
        """
        plan = plan_upsert(
            [], [_candidate(state="UNVERIFIED", league="EuroLeague", league_color_id="11")]
        )
        assert plan[0]["color_id"] == "5"
        assert plan[0]["league_color_id"] == "11"

    def test_the_league_colour_defaults_only_when_absent(self):
        assert plan_upsert([], [_candidate()])[0]["league_color_id"] == "6"

    def test_evidence_is_carried_on_the_plan_row(self):
        """The ledger records it from the plan, so it must survive planning."""
        plan = plan_upsert(
            [],
            [_candidate(evidence={"live_confirmed": True, "free_confirmed": True})],
        )
        assert plan[0]["evidence"] == {
            "live_confirmed": True,
            "free_confirmed": True,
        }

    def test_a_candidate_with_no_evidence_puts_no_key_on_the_plan(self):
        assert "evidence" not in plan_upsert([], [_candidate(evidence={})])[0]

    def test_a_promotion_keeps_the_new_evidence(self):
        """The promotion is the moment the evidence is worth recording."""
        plan = plan_upsert(
            [_existing(state="UNVERIFIED")],
            [
                _candidate(
                    state="VERIFIED",
                    evidence={"live_confirmed": True, "free_confirmed": True},
                )
            ],
        )
        assert plan[0]["action"] == ACTION_UPDATE
        assert plan[0]["evidence"]["free_confirmed"] is True

    def test_non_dict_candidates_are_skipped(self):
        assert plan_upsert([], ["nonsense", None]) == []

    def test_rerun_over_the_applied_plan_plans_zero_creates(self):
        """The Phase 2 acceptance test: no duplicate events on a re-run."""
        candidates = [
            _candidate(),
            _candidate(league="EuroLeague", summary="EuroLeague: Real vs Olympiacos"),
        ]
        calendar: list[dict] = []
        first = plan_upsert(calendar, candidates)
        assert [row["action"] for row in first] == [ACTION_CREATE, ACTION_CREATE]

        # Apply the plan the way a writer would: the written event carries the
        # planned state and keeps the candidate's identity fields.
        for row, candidate in zip(first, candidates):
            calendar.append(
                {**candidate, "state": row["state"], "event_id": row["game_key"]}
            )

        second = plan_upsert(calendar, candidates)
        assert all(row["action"] != ACTION_CREATE for row in second)
        assert [row["action"] for row in second] == [ACTION_UPDATE, ACTION_UPDATE]

    def test_verified_event_is_stable_across_repeated_runs(self):
        calendar = [_existing(state="VERIFIED", summary="stable")]
        for _ in range(3):
            plan = plan_upsert(calendar, [_candidate(state="VERIFIED")])
            assert plan[0]["action"] == ACTION_SKIP
            assert (plan[0]["title"], plan[0]["color_id"]) == ("", "")


class TestLiveNow:
    """A live-now stream started before the planner runs.

    The YouTube gate already promotes an `isLiveNow=true` broadcast with a past
    start; the planner used to reject the same candidate with "start is not
    after now", so a stream discovered while live could never be written.
    """

    NOW = parse_dt("2026-09-16T17:45:00Z")

    def _live(self, **overrides) -> dict:
        row = _candidate(
            start="2026-09-16T17:00:00Z",
            state="VERIFIED",
            is_live_now=True,
        )
        row.update(overrides)
        return row

    def test_a_live_now_candidate_with_a_past_start_is_created(self):
        plan = plan_upsert([], [self._live()], now=self.NOW)
        assert [row["action"] for row in plan] == [ACTION_CREATE]
        assert plan[0]["start"] == "2026-09-16T17:00:00Z"

    def test_the_same_past_start_without_the_flag_is_still_skipped(self):
        candidate = self._live()
        candidate.pop("is_live_now")
        plan = plan_upsert([], [candidate], now=self.NOW)
        assert plan[0]["action"] == ACTION_SKIP
        assert "not after now" in plan[0]["reason"]

    def test_a_live_now_start_up_to_six_hours_old_is_accepted(self):
        plan = plan_upsert(
            [], [self._live(start="2026-09-16T11:45:00Z")], now=self.NOW
        )
        assert plan[0]["action"] == ACTION_CREATE

    def test_a_live_now_start_older_than_six_hours_is_skipped(self):
        plan = plan_upsert(
            [], [self._live(start="2026-09-16T11:44:00Z")], now=self.NOW
        )
        assert plan[0]["action"] == ACTION_SKIP
        assert "is_live_now" in plan[0]["reason"]
        assert "6 hours" in plan[0]["reason"]

    def test_live_now_still_needs_the_free_and_live_evidence(self):
        plan = plan_upsert(
            [], [self._live(evidence={"free_confirmed": True})], now=self.NOW
        )
        assert plan[0]["action"] == ACTION_SKIP
        assert "live-stream status is not explicitly confirmed" in plan[0]["reason"]

    def test_live_now_with_a_future_start_is_still_a_normal_create(self):
        plan = plan_upsert(
            [], [self._live(start="2026-09-16T18:00:00Z")], now=self.NOW
        )
        assert plan[0]["action"] == ACTION_CREATE


def _verdict(event_id: str = "evt-1", **overrides) -> dict:
    row = {
        "ts": "2026-09-18T08:31:00+00:00",
        "run_id": "2026-09-17T08:30Z",
        "event_id": event_id,
        "verdict": "WRONG",
        "reason": "audit found paid access, not a free stream",
        "actionable": True,
        "new_state": "WRONG",
        "new_color_id": "7",
    }
    row.update(overrides)
    return row


class TestVerdictWarnings:
    """The §17 hard requirement, enforced from the record rather than a prefix.

    `plan_upsert` reads a stored `WRONG` off the calendar, and the calendar
    recovers it from the `[WRONG] ` title prefix — which nothing writes.
    `audit_events` computes that title and puts it in `audit.jsonl`, and no
    component applied it, so the `WRONG` rows in the policy table were
    unreachable on the real path: an event the audit had proved was paid stayed
    on the calendar looking like a game awaiting confirmation, and the next
    run's fresh guess was free to promote it to `VERIFIED`.
    """

    def test_without_a_verdict_a_promotion_still_happens(self):
        """The control: this is the behaviour the ledger exists to stop."""
        plan = plan_upsert(
            [_existing()], [_candidate(state="VERIFIED")], verdicts={}
        )
        assert plan[0]["action"] == ACTION_UPDATE
        assert plan[0]["state"] == "VERIFIED"

    def test_a_wrong_verdict_holds_the_event(self):
        plan = plan_upsert(
            [_existing()],
            [_candidate(state="VERIFIED")],
            verdicts={"evt-1": _verdict()},
        )
        assert plan[0]["action"] == ACTION_SKIP
        assert plan[0]["state"] == STATE_WRONG

    def test_the_skip_carries_nothing_a_writer_could_send(self):
        """A skip row is inert: empty title and colour, so it cannot relabel."""
        plan = plan_upsert(
            [_existing()], [_candidate()], verdicts={"evt-1": _verdict()}
        )
        assert plan[0]["title"] == ""
        assert plan[0]["color_id"] == ""

    def test_the_reason_names_when_the_verdict_was_recorded(self):
        """A human has to be able to find the audit row that decided this."""
        plan = plan_upsert(
            [_existing()], [_candidate()], verdicts={"evt-1": _verdict()}
        )
        assert "WRONG" in plan[0]["reason"]
        assert "2026-09-18T08:31:00+00:00" in plan[0]["reason"]

    def test_it_outranks_the_calendars_own_verified_label(self):
        """The audit condemned it; the calendar's label is what was wrong."""
        plan = plan_upsert(
            [_existing(state="VERIFIED")],
            [_candidate(state="VERIFIED")],
            verdicts={"evt-1": _verdict()},
        )
        assert plan[0]["action"] == ACTION_SKIP

    @pytest.mark.parametrize(
        "verdict", ["INCONCLUSIVE", "VERIFIED", "", None]
    )
    def test_only_wrong_holds_an_event(self, verdict):
        plan = plan_upsert(
            [_existing()],
            [_candidate(state="VERIFIED")],
            verdicts={"evt-1": _verdict(verdict=verdict)},
        )
        assert plan[0]["action"] == ACTION_UPDATE

    def test_a_verdict_for_another_event_is_not_applied(self):
        plan = plan_upsert(
            [_existing()],
            [_candidate(state="VERIFIED")],
            verdicts={"evt-other": _verdict(event_id="evt-other")},
        )
        assert plan[0]["action"] == ACTION_UPDATE

    def test_a_verdict_cannot_block_a_create(self):
        """No match means no event_id, so no verdict can be joined to it."""
        plan = plan_upsert(
            [], [_candidate()], verdicts={"evt-1": _verdict()}
        )
        assert plan[0]["action"] == ACTION_CREATE

    def test_case_does_not_matter(self):
        assert verdict_wrong({"verdict": "wrong"}) is True
        assert verdict_wrong({"verdict": " Wrong "}) is True
        assert verdict_wrong({}) is False
        assert verdict_wrong(None) is False

    def test_the_decision_is_made_per_event(self):
        """One condemned event must not hold the others in the same plan."""
        plan = plan_upsert(
            [_existing(), _existing(event_id="evt-2", teams=["A", "B"])],
            [_candidate(state="VERIFIED"), _candidate(state="VERIFIED", teams=["A", "B"])],
            verdicts={"evt-1": _verdict()},
        )
        assert [row["action"] for row in plan] == [ACTION_SKIP, ACTION_UPDATE]


class TestLoadVerdicts:
    def _ledger(self, tmp_path: Path, rows: list[dict]) -> Path:
        path = tmp_path / "audit.jsonl"
        path.write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
        )
        return path

    def test_jsonl_is_read(self, tmp_path):
        path = self._ledger(tmp_path, [_verdict()])
        assert set(load_verdicts(path)) == {"evt-1"}

    def test_a_single_row_ledger_is_read_as_a_row_not_a_wrapper(self, tmp_path):
        """One row is valid JSON, so it must not be read as `{"verdicts": ...}`.

        Getting this wrong yields *no* verdicts, which is precisely the state in
        which a condemned event gets promoted: a silent empty, not a cosmetic
        one.
        """
        path = self._ledger(tmp_path, [_verdict()])
        loaded = load_verdicts(path)
        assert loaded["evt-1"]["verdict"] == "WRONG"
        plan = plan_upsert(
            [_existing()], [_candidate(state="VERIFIED")], verdicts=loaded
        )
        assert plan[0]["action"] == ACTION_SKIP

    def test_the_last_row_for_an_event_wins(self, tmp_path):
        path = self._ledger(
            tmp_path,
            [
                _verdict(verdict="WRONG"),
                _verdict(verdict="INCONCLUSIVE", ts="2026-09-19T08:31:00+00:00"),
            ],
        )
        loaded = load_verdicts(path)
        assert loaded["evt-1"]["verdict"] == "INCONCLUSIVE"
        # And the planner therefore does not hold the event.
        plan = plan_upsert(
            [_existing()], [_candidate(state="VERIFIED")], verdicts=loaded
        )
        assert plan[0]["action"] == ACTION_UPDATE

    def test_a_json_document_is_accepted(self, tmp_path):
        path = tmp_path / "audit.json"
        path.write_text(json.dumps({"verdicts": [_verdict()]}), encoding="utf-8")
        assert set(load_verdicts(path)) == {"evt-1"}

    def test_rows_without_an_event_id_are_dropped(self, tmp_path):
        path = self._ledger(tmp_path, [_verdict(event_id=""), _verdict()])
        assert set(load_verdicts(path)) == {"evt-1"}

    def test_a_missing_ledger_is_a_usage_error(self, tmp_path):
        with pytest.raises(SystemExit) as exc:
            load_verdicts(tmp_path / "nope.jsonl")
        assert exc.value.code == 2

    def test_a_corrupt_line_is_a_usage_error(self, tmp_path):
        path = tmp_path / "audit.jsonl"
        path.write_text("{not json}\n", encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            load_verdicts(path)
        assert exc.value.code == 2


class TestSummarise:
    def test_counts_each_action(self):
        plan = [
            {"action": ACTION_CREATE},
            {"action": ACTION_UPDATE},
            {"action": ACTION_SKIP},
            {"action": ACTION_SKIP},
        ]
        assert summarise(plan) == {
            ACTION_CREATE: 1,
            ACTION_UPDATE: 1,
            ACTION_UNCHANGED: 0,
            ACTION_SKIP: 2,
        }

    def test_empty_plan_is_all_zero(self):
        assert summarise([]) == {
            ACTION_CREATE: 0,
            ACTION_UPDATE: 0,
            ACTION_UNCHANGED: 0,
            ACTION_SKIP: 0,
        }


def _run(args: list[str]) -> subprocess.CompletedProcess:
    # The CLI requires an injected clock so fixture tests never depend on the
    # day they happen to run. Tests for the production clock pass it explicitly.
    if "--now" not in args:
        args = [*args, "--now", "2026-09-14T09:00:00Z"]
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True
    )


class TestCli:
    def _write(self, tmp_path, existing, candidates):
        existing_file = tmp_path / "existing.json"
        candidate_file = tmp_path / "candidates.json"
        existing_file.write_text(json.dumps({"events": existing}), encoding="utf-8")
        candidate_file.write_text(
            json.dumps({"candidates": candidates}), encoding="utf-8"
        )
        return existing_file, candidate_file

    def test_plan_is_reported_without_applying(self, tmp_path):
        existing_file, candidate_file = self._write(tmp_path, [], [_candidate()])
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file)]
        )
        assert result.returncode == 0
        assert "create=1" in result.stdout
        assert "SKIP" not in result.stdout

    def test_json_mode_emits_the_plan(self, tmp_path):
        existing_file, candidate_file = self._write(
            tmp_path, [_existing(state="VERIFIED")], [_candidate()]
        )
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file),
             "--json"]
        )
        assert result.returncode == 0
        payload = json.loads(result.stdout)
        assert payload["summary"]["skip"] == 1

    def test_the_verdict_ledger_changes_the_plan(self, tmp_path):
        existing_file, candidate_file = self._write(
            tmp_path, [_existing()], [_candidate(state="VERIFIED")]
        )
        ledger = tmp_path / "audit.jsonl"
        ledger.write_text(json.dumps(_verdict()) + "\n", encoding="utf-8")
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--verdicts", str(ledger),
            ]
        )
        assert result.returncode == 0
        assert "audit verdict WRONG stands" in result.stdout
        assert "skip=1" in result.stdout

    def test_missing_verdict_ledger_is_a_usage_error(self, tmp_path):
        existing_file, candidate_file = self._write(tmp_path, [], [_candidate()])
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--verdicts", str(tmp_path / "nope.jsonl"),
            ]
        )
        assert result.returncode == 2
        assert "not found" in result.stderr

    def test_no_candidates_is_a_quiet_day(self, tmp_path):
        """The runtime's explicit empty block must reach the planner.

        An empty candidate list is the contract's "no games today", not a
        broken pipeline. A malformed candidates file is still exit 2 (pinned
        below), so this branch only sees a well-formed empty list.
        """
        existing_file, candidate_file = self._write(tmp_path, [], [])
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file)]
        )
        assert result.returncode == 0, result.stderr
        assert "no candidates this run" in result.stdout

    def test_an_empty_candidates_object_still_emits_a_plan_summary(self, tmp_path):
        existing_file, candidate_file = self._write(tmp_path, [], [])
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--json",
            ]
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["plan"] == []
        assert payload["summary"]["create"] == 0

    def test_a_candidates_object_without_the_key_is_a_usage_error(self, tmp_path):
        """`{}` is malformed, not a quiet day.

        Before this check the missing key defaulted to `[]`, so a producer typo
        produced the same document as a real empty result and could green a run
        that never loaded a single candidate.
        """
        existing_file, _ = self._write(tmp_path, [], [])
        candidate_file = tmp_path / "candidates.json"
        candidate_file.write_text(json.dumps({"rows": []}), encoding="utf-8")
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file)]
        )
        assert result.returncode == 2
        assert 'expected "candidates"' in result.stderr

    def test_missing_file_is_a_usage_error(self, tmp_path):
        _, candidate_file = self._write(tmp_path, [], [_candidate()])
        result = _run(
            ["--existing", str(tmp_path / "nope.json"),
             "--candidates", str(candidate_file)]
        )
        assert result.returncode == 2

    def test_malformed_json_is_a_usage_error(self, tmp_path):
        existing_file, candidate_file = self._write(tmp_path, [], [_candidate()])
        existing_file.write_text("{not json", encoding="utf-8")
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file)]
        )
        assert result.returncode == 2

    def test_bare_list_payload_is_accepted(self, tmp_path):
        existing_file = tmp_path / "existing.json"
        candidate_file = tmp_path / "candidates.json"
        existing_file.write_text("[]", encoding="utf-8")
        candidate_file.write_text(json.dumps([_candidate()]), encoding="utf-8")
        result = _run(
            ["--existing", str(existing_file), "--candidates", str(candidate_file)]
        )
        assert result.returncode == 0

    def test_runtime_plan_allows_free_prob_and_skips_dates_outside_the_next_seven_days(self, tmp_path):
        now = "2026-10-13T19:00:00Z"
        candidates = [
            _candidate(
                league="ProB",
                start="2026-10-13T20:00:00Z",
                state="VERIFIED",
                summary="ProB: Team North vs Team South",
                directLink="https://sporteurope.tv/prob/team-north-vs-team-south",
                sourceReference="https://sporteurope.tv/prob/team-north-vs-team-south",
                page_verified=True,
                evidence={"free_confirmed": True, "live_confirmed": True},
            ),
            _candidate(start="2026-10-13T18:59:59Z"),
            _candidate(start=now),
            _candidate(start="not-a-date"),
            _candidate(
                league="NBBL",
                start="2026-10-13T20:00:00Z",
                summary="NBBL: Berlin vs Hamburg",
            ),
            _candidate(start="2026-10-20T19:00:00Z"),
            _candidate(start="2026-10-20T19:00:01Z"),
        ]
        existing_file, candidate_file = self._write(tmp_path, [], candidates)
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--now", now,
                "--window-days", "7",
                "--json",
            ]
        )

        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["summary"] == {
            "create": 3,
            "update": 0,
            "unchanged": 0,
            "skip": 4,
        }
        plan = payload["plan"]
        assert plan[0]["action"] == ACTION_CREATE  # ProB is free on the official filter
        assert plan[1]["action"] == ACTION_SKIP
        assert "not after now" in plan[1]["reason"]
        assert plan[2]["action"] == ACTION_SKIP
        assert "not after now" in plan[2]["reason"]
        assert plan[3]["action"] == ACTION_SKIP
        assert "not a valid ISO-8601" in plan[3]["reason"]
        assert plan[4]["action"] == ACTION_CREATE
        assert plan[5]["action"] == ACTION_CREATE  # the seven-day endpoint is inclusive
        assert plan[6]["action"] == ACTION_SKIP
        assert "beyond the next 7 days" in plan[6]["reason"]

    @pytest.mark.parametrize(
        "overrides",
        [
            {
                "league": "ProB",
                "summary": "ProB: Team North vs Team South",
                "sourceReference": "https://basketball-streams.example/prob/team-north-team-south",
                "page_verified": False,
            },
            {
                "league": "Sporteurope",
                "summary": "Sporteurope: ProB Team North vs Team South",
                "sourceReference": "https://basketball-streams.example/prob/team-north-team-south",
                "page_verified": True,
            },
        ],
    )
    def test_free_prob_without_the_official_scrim_marker_is_skipped(
        self, tmp_path, overrides
    ):
        now = "2026-10-13T19:00:00Z"
        candidate = _candidate(
            start="2026-10-13T20:00:00Z",
            **overrides,
        )
        existing_file, candidate_file = self._write(tmp_path, [], [candidate])
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--now", now,
                "--json",
            ]
        )
        assert result.returncode == 0, result.stderr
        plan = json.loads(result.stdout)["plan"]
        assert plan[0]["action"] == ACTION_SKIP
        assert "official Sporteurope free selection" in plan[0]["reason"]

    def test_paid_prob_is_still_skipped_by_the_access_field(self, tmp_path):
        now = "2026-10-13T19:00:00Z"
        candidate = _candidate(
            league="ProB",
            start="2026-10-13T20:00:00Z",
            access="Kostenpflichtig",
            summary="ProB: Team North vs Team South",
        )
        existing_file, candidate_file = self._write(tmp_path, [], [candidate])
        result = _run(
            [
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
                "--now", now,
                "--json",
            ]
        )
        assert result.returncode == 0, result.stderr
        plan = json.loads(result.stdout)["plan"]
        assert plan[0]["action"] == ACTION_SKIP
        assert "access field indicates paid" in plan[0]["reason"]

    def test_runtime_plan_requires_a_current_time(self, tmp_path):
        existing_file, candidate_file = self._write(tmp_path, [], [_candidate()])
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--existing", str(existing_file),
                "--candidates", str(candidate_file),
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "--now" in result.stderr


class TestFixtureAnchor:
    """Tip times are pinned to the fixture feed before planning.

    The 2026-11-13 dry run: the agent read 13:50 off an announcement page for
    a 15:00 game — 70 minutes past the match window — so dedupe missed the
    VERIFIED event already holding it and planned a duplicate create.
    """

    def _fixture(self, **overrides) -> dict:
        row = {
            "league": "BBL",
            "teams": ["ALBA Berlin", "FC Bayern Muenchen"],
            "start": "2026-09-16T19:00:00+02:00",
            "game_key": "BBL|ALBA Berlin|FC Bayern Muenchen|2026-09-16T17:00Z",
            "source": "bbl",
        }
        row.update(overrides)
        return row

    def test_a_drifted_reading_meets_the_event_it_names(self):
        stored = _existing(state="VERIFIED")
        drifted = _candidate(start="2026-09-16T17:50:00+02:00")
        # Without the feed the backstop still holds: a same-day skip, not a
        # duplicate — but it cannot name the authoritative tip.
        bare = plan_upsert([stored], [drifted])
        assert bare[0]["action"] == ACTION_SKIP
        assert "same-day pairing already on the calendar" in bare[0]["reason"]
        plan = plan_upsert([stored], [drifted], fixtures=[self._fixture()])
        assert plan[0]["action"] == ACTION_SKIP
        assert "verified event exists" in plan[0]["reason"]
        assert "anchored to fixture" in plan[0]["reason"]

    def test_an_anchored_create_carries_the_fixture_time(self):
        drifted = _candidate(start="2026-09-16T17:50:00+02:00")
        plan = plan_upsert([], [drifted], fixtures=[self._fixture()])
        assert plan[0]["action"] == ACTION_CREATE
        assert plan[0]["game_key"].endswith("2026-09-16T17:00Z")
        assert plan[0]["start"] == "2026-09-16T19:00:00+02:00"

    def test_the_anchor_is_unambiguous_only(self):
        # Two fixtures name the same pairing on the same day: a double-header
        # the planner must not guess between, so the agent's reading stands.
        drifted = _candidate(start="2026-09-16T17:50:00+02:00")
        pair = [
            self._fixture(start="2026-09-16T19:00:00+02:00"),
            self._fixture(start="2026-09-16T21:00:00+02:00"),
        ]
        anchored, notes = anchor_to_fixtures([drifted], pair)
        assert anchored[0]["start"] == "2026-09-16T17:50:00+02:00"
        assert notes == {}

    def test_no_fixture_coverage_keeps_the_agents_reading(self):
        drifted = _candidate(start="2026-09-16T17:50:00+02:00")
        other = self._fixture(teams=["Bonn", "Ulm"])
        anchored, notes = anchor_to_fixtures([drifted], [other])
        assert anchored[0]["start"] == "2026-09-16T17:50:00+02:00"
        assert notes == {}

    def test_a_supplied_end_shifts_by_the_same_delta(self):
        drifted = _candidate(
            start="2026-09-16T17:50:00+02:00", end="2026-09-16T19:50:00+02:00"
        )
        anchored, _ = anchor_to_fixtures([drifted], [self._fixture()])
        assert anchored[0]["end"] == "2026-09-16T21:00:00+02:00"

    def test_the_anchor_never_mutates_the_callers_list(self):
        drifted = _candidate(start="2026-09-16T17:50:00+02:00")
        anchor_to_fixtures([drifted], [self._fixture()])
        assert drifted["start"] == "2026-09-16T17:50:00+02:00"

    def test_fixture_loader_reads_jsonl_arrays_and_wrappers(self, tmp_path):
        rows = [self._fixture(), self._fixture(league="EuroLeague")]
        as_jsonl = tmp_path / "a.jsonl"
        as_jsonl.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        assert _load_fixtures(as_jsonl) == rows
        as_array = tmp_path / "b.json"
        as_array.write_text(json.dumps(rows))
        assert _load_fixtures(as_array) == rows
        as_wrapped = tmp_path / "c.json"
        as_wrapped.write_text(json.dumps({"fixtures": rows}))
        assert _load_fixtures(as_wrapped) == rows

    def test_fixture_loader_refuses_garbage(self, tmp_path, capsys):
        bad = tmp_path / "bad.jsonl"
        bad.write_text('{"league": "BBL"\nnot json\n')
        with pytest.raises(SystemExit) as exc:
            _load_fixtures(bad)
        assert exc.value.code == 2


class TestSameDayGuard:
    """The backstop for games the fixture feed does not cover.

    DBB national-team games have no feed source, so the anchor cannot fire for
    them. The 2026-11-13 shape: stored VERIFIED at 14:00Z, candidate at 12:50Z
    — same pairing, compatible league, same date, 70 minutes apart.
    """

    def _dbb_stored(self, **overrides) -> dict:
        row = {
            "event_id": "evt-dbb",
            "league": "FIBA Women's EuroBasket 2027 Qualifiers",
            "teams": ["Deutschland", "Dänemark"],
            "start": "2026-11-14T14:00:00Z",
            "state": "VERIFIED",
            "summary": "FIBA Women's EuroBasket 2027 Qualifiers: Dänemark vs Deutschland",
        }
        row.update(overrides)
        return row

    def _dbb_candidate(self, **overrides) -> dict:
        row = _candidate(
            league="FIBA",
            teams=["Dänemark", "Deutschland"],
            start="2026-11-14T12:50:00Z",
            state="VERIFIED",
            summary="FIBA: Dänemark vs Deutschland",
        )
        row.update(overrides)
        return row

    def test_a_drifted_rereading_does_not_duplicate_a_verified_game(self):
        plan = plan_upsert([self._dbb_stored()], [self._dbb_candidate()])
        assert plan[0]["action"] == ACTION_SKIP
        assert "same-day pairing already on the calendar" in plan[0]["reason"]
        assert same_day_collision([self._dbb_stored()], self._dbb_candidate())

    def test_a_genuinely_different_game_still_creates(self):
        other = self._dbb_candidate(teams=["Portugal", "Deutschland"])
        plan = plan_upsert([self._dbb_stored()], [other])
        assert plan[0]["action"] == ACTION_CREATE

    def test_a_single_shared_club_is_not_a_pairing(self):
        # Same-day double-headers share one club; both clubs must match.
        other = self._dbb_candidate(teams=["Dänemark", "Portugal"])
        plan = plan_upsert([self._dbb_stored()], [other])
        assert plan[0]["action"] == ACTION_CREATE

    def test_an_unverified_collision_is_promoted_in_place_not_duplicated(self):
        """A similar UNVERIFIED entry is the same game, not a second one.

        Creating beside it left two events for one fixture (and kept the old
        unconfirmed one). Matching it keeps the promotion path and avoids the
        duplicate: the existing event is updated to VERIFIED.
        """
        stored = self._dbb_stored(state="UNVERIFIED")
        plan = plan_upsert([stored], [self._dbb_candidate()])
        assert plan[0]["action"] == ACTION_UPDATE
        assert plan[0]["event_id"] == "evt-dbb"
        assert plan[0]["state"] == "VERIFIED"
        assert not plan[0]["title"].startswith("[")

    def test_an_unverified_collision_at_a_drifted_time_is_not_created_again(self):
        stored = self._dbb_stored(state="UNVERIFIED")
        candidate = self._dbb_candidate(state="UNVERIFIED")
        plan = plan_upsert([stored], [candidate])
        assert plan[0]["action"] != ACTION_CREATE
        assert plan[0]["event_id"] == "evt-dbb"

    def test_a_second_candidate_for_a_planned_create_does_not_create_twice(self):
        """Two sources naming one game in one run produce one create row.

        The second candidate is a similar entry that does not exist on the
        calendar yet — it only exists in this plan. Its stream link is merged
        into the first create, and it gets a skip row instead of a create.
        """
        first = _candidate(
            start="2026-09-16T19:00:00+02:00",
            directLink="https://stream.example/live/first",
        )
        second = _candidate(
            start="2026-09-16T20:10:00+02:00",
            teams=["ALBA", "Bayern Munich"],
            directLink="https://stream.example/live/second",
        )
        plan = plan_upsert([], [first, second])
        assert [row["action"] for row in plan] == [ACTION_CREATE, ACTION_SKIP]
        urls = [entry["url"] for entry in plan[0]["direct_links"]]
        assert urls == [
            "https://stream.example/live/first",
            "https://stream.example/live/second",
        ]
        assert "already planned" in plan[1]["reason"]

    def test_a_verified_second_candidate_promotes_the_planned_create(self):
        first = _candidate(state="UNVERIFIED")
        second = _candidate(state="VERIFIED", start="2026-09-16T19:10:00+02:00")
        plan = plan_upsert([], [first, second])
        assert [row["action"] for row in plan] == [ACTION_CREATE, ACTION_SKIP]
        assert plan[0]["state"] == "VERIFIED"
        assert plan[0]["title"] == "BBL: ALBA Berlin vs FC Bayern Muenchen"
        assert plan[0]["color_id"] == "6"

    def test_a_teamless_stored_entry_must_name_the_clubs(self):
        naming = _teams_less(
            start="2026-09-16T19:00:00+02:00",
            summary="ALBA BERLIN vs. NINERS Chemnitz",
        )
        same_day = _candidate(
            start="2026-09-16T17:50:00+02:00",
            teams=["ALBA Berlin", "NINERS Chemnitz"],
            summary="BBL: ALBA Berlin vs NINERS Chemnitz",
        )
        assert same_day_collision([naming], same_day)
        stranger = _candidate(
            start="2026-09-16T17:50:00+02:00",
            teams=["Bonn", "Ulm"],
            summary="Bonn vs Ulm",
        )
        assert same_day_collision([naming], stranger) is None


def test_runtime_workflow_passes_its_resolved_clock_to_the_calendar_gate():
    workflow = (REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml").read_text(
        encoding="utf-8"
    )
    plan_step = workflow.split("- name: Plan the calendar writes (no API calls)", 1)[1]
    plan_step = plan_step.split("- name: Apply the plan", 1)[0]
    assert 'RUN_NOW="$(date -u +' in plan_step
    assert '--now "$RUN_NOW" --window-days 10' in plan_step


def test_runtime_workflow_pins_tip_times_to_the_fixture_feed():
    workflow = (REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml").read_text(
        encoding="utf-8"
    )
    assert "- name: Read the league fixture feed" in workflow
    plan_step = workflow.split("- name: Plan the calendar writes (no API calls)", 1)[1]
    plan_step = plan_step.split("- name: Apply the plan", 1)[0]
    assert '"$FIXTURES_READY" = "true"' in plan_step
    assert '"$@" --fixtures .tmp/fixtures.jsonl' in plan_step

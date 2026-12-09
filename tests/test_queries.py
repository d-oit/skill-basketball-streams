"""test_queries.py — fixture-driven query expansion and missed-game suggestions.

`scripts/queries.py` is the recall loop search cannot close itself: generic
queries ask the index what it ranks, fixtures name games that exist. These
tests pin the merge (base first, deduped, capped) and the suggest join
(fixtures no ledger row covers), all offline.
"""
import collections
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from queries import expand_queries, suggest_for_unseen

ROOT = Path(__file__).resolve().parent.parent


def _fixture(teams, league="BBL", key="K"):
    return {"league": league, "teams": list(teams), "game_key": key}


class TestExpandQueries:
    def test_base_queries_come_first_in_order(self):
        out = expand_queries(
            ["generic stream"], [_fixture(["A", "B"])], cap=10
        )
        assert out[0] == "generic stream"
        assert len(out) == 3

    def test_fixture_query_names_the_pairing(self):
        out = expand_queries([], [_fixture(["ALBA Berlin", "Bayern"], "EuroLeague")])
        assert out[0] == "ALBA Berlin Bayern basketball livestream kostenlos"
        assert out[1] == "EuroLeague ALBA Berlin Bayern live stream"

    def test_dedupe_is_case_insensitive(self):
        out = expand_queries(
            ["ALBA Berlin Bayern basketball LIVESTREAM kostenlos"],
            [_fixture(["ALBA Berlin", "Bayern"])],
            cap=10,
        )
        # The base spelling wins; the fixture twin is dropped.
        assert out[0] == "ALBA Berlin Bayern basketball LIVESTREAM kostenlos"
        assert sum(1 for q in out if q.casefold() == out[0].casefold()) == 1

    def test_cap_counts_fixture_queries_only(self):
        fixtures = [_fixture([f"H{i}", f"A{i}"], key=f"K{i}") for i in range(10)]
        out = expand_queries(["base"], fixtures, cap=3)
        assert out[0] == "base"
        assert len(out) == 4

    def test_malformed_fixtures_are_skipped(self):
        out = expand_queries(
            [],
            [
                {"league": "BBL", "teams": ["Only one"], "game_key": "K1"},
                {"league": "BBL", "teams": "not-a-list", "game_key": "K2"},
                {"league": "BBL", "game_key": "K3"},
                "not-a-dict",
                _fixture(["X", "Y"], key="K4"),
            ],
            cap=10,
        )
        assert len(out) == 2
        assert "X Y basketball livestream kostenlos" in out

    def test_zero_cap_means_base_only(self):
        out = expand_queries(["base"], [_fixture(["A", "B"])], cap=0)
        assert out == ["base"]


class TestSuggestForUnseen:
    def test_covered_fixtures_produce_nothing(self):
        fixtures = [_fixture(["A", "B"], key="K1")]
        assert suggest_for_unseen(fixtures, {"K1"}) == []

    def test_uncovered_fixture_proposes_a_query(self):
        suggestions = suggest_for_unseen([_fixture(["A", "B"], key="K1")], set())
        assert len(suggestions) == 1
        assert suggestions[0]["game_key"] == "K1"
        assert suggestions[0]["queries"] == [
            "A B basketball livestream kostenlos"
        ]

    def test_keyless_fixtures_are_skipped(self):
        assert suggest_for_unseen([{"league": "BBL", "teams": ["A", "B"]}], set()) == []

    def test_cap_bounds_suggestions(self):
        fixtures = [_fixture(["A", f"B{i}"], key=f"K{i}") for i in range(10)]
        assert len(suggest_for_unseen(fixtures, set(), cap=3)) == 3


class TestQueriesCli:
    def test_expand_cli_lists_queries_on_stdout(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(_fixture(["A", "B"], key="K1")) + "\n", encoding="utf-8"
        )
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "queries.py"),
             "--fixtures", str(fixtures)],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        assert result.returncode == 0, result.stderr
        assert "A B basketball livestream kostenlos" in result.stdout
        # Payload on stdout must stay parseable: JSON mode is exact.
        as_json = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "queries.py"),
             "--fixtures", str(fixtures), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        assert json.loads(as_json.stdout)["queries"]

    def test_suggest_cli_needs_a_ledger(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(_fixture(["A", "B"], key="K1")) + "\n", encoding="utf-8"
        )
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "queries.py"),
             "--suggest", "--fixtures", str(fixtures)],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        assert result.returncode == 2
        assert "--ledger" in result.stderr


class TestQueryIdentity:
    """The fixture a query was built from is data, not an implementation detail.

    Without this, a search hit is a bare URL and no fixture-derived result can
    ever be joined back to the game it was asking about. Measured 2026-12-09:
    zero of 38,264 live-signal rows carried a `game_key`, and all 168 keyed rows
    came from the agent — so 84 BCL fixtures looked unseen despite 496 hits.
    """

    def test_each_derived_query_carries_its_fixture(self):
        from queries import expand_queries_tagged

        queries, context = expand_queries_tagged(
            [], [_fixture(["ALBA Berlin", "Bayern"], key="K1")]
        )
        assert len(context) == 2
        for query in queries:
            assert context[query]["game_key"] == "K1"
            assert context[query]["teams"] == ["ALBA Berlin", "Bayern"]

    def test_base_queries_carry_no_identity(self):
        from queries import expand_queries_tagged

        queries, context = expand_queries_tagged(
            ["generic stream"], [_fixture(["A", "B"], key="K1")]
        )
        assert "generic stream" not in context
        assert len(context) == 2

    def test_two_fixtures_claiming_one_query_claim_nothing(self):
        # Same teams, different dates: the query text cannot distinguish them,
        # so attributing a hit to either would be a coin flip dressed as data.
        # This is the same rule `game_buckets` uses for an ambiguous URL.
        from queries import expand_queries_tagged

        queries, context = expand_queries_tagged(
            [],
            [
                _fixture(["A", "B"], key="K1"),
                _fixture(["A", "B"], "BBL", key="K2"),
            ],
        )
        assert len(queries) == 2
        assert context == {}

    def test_a_base_collision_does_not_lose_the_identity(self):
        # The base spelling wins in the query list (existing contract), but the
        # query still names that fixture's teams, so it still names the game.
        from queries import expand_queries_tagged

        queries, context = expand_queries_tagged(
            ["A B basketball LIVESTREAM kostenlos"],
            [_fixture(["A", "B"], key="K1")],
        )
        assert len(queries) == 2  # base spelling + the league spelling
        assert context[queries[0]]["game_key"] == "K1"

    def test_a_fixture_without_a_key_produces_no_identity(self):
        from queries import expand_queries_tagged

        queries, context = expand_queries_tagged(
            [], [{"league": "BBL", "teams": ["A", "B"]}]
        )
        assert len(queries) == 2
        assert context == {}

    def test_the_cli_publishes_the_identity_map(self, tmp_path):
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(_fixture(["A", "B"], key="K1")) + "\n", encoding="utf-8"
        )
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "queries.py"),
             "--fixtures", str(fixtures), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["queries"]
        assert all(
            item["game_key"] == "K1" for item in payload["query_context"].values()
        )


class TestTheCapDoesNotStarveASource:
    """A fixtures file is grouped by source, so file position must not decide
    which league is measurable. Measured 2026-12-09: 84 BCL rows precede 83
    BBL rows, and a cap of 12 covered six BCL games and zero BBL games.
    """

    def test_a_source_does_not_monopolise_the_cap(self):
        from queries import expand_queries_tagged

        fixtures = [
            dict(_fixture([f"CH{i}H", f"CH{i}A"], "BCL", f"BCL|t{i}"), source="bcl")
            for i in range(6)
        ] + [
            dict(_fixture([f"BL{i}H", f"BL{i}A"], "BBL", f"BBL|t{i}"), source="bbl")
            for i in range(6)
        ]
        queries, context = expand_queries_tagged([], fixtures, cap=12)
        assert len(queries) == 12
        leagues = collections.Counter(
            key.split("|")[0]
            for key in {v["game_key"] for v in context.values()}
        )
        # 12 queries / 2 patterns each / 2 sources -> three games a side.
        assert leagues == {"BCL": 3, "BBL": 3}

    def test_fixtures_without_a_source_keep_their_order(self):
        from queries import expand_queries_tagged

        fixtures = [_fixture([f"H{i}", f"A{i}"], key=f"K{i}") for i in range(3)]
        queries, _ = expand_queries_tagged([], fixtures, cap=4)
        # Two patterns per game, in fixture order, as before the round-robin.
        assert queries[0].startswith("H0 A0")
        assert queries[2].startswith("H1 A1")

    def test_round_robin_never_drops_a_fixture_group(self):
        from queries import expand_queries_tagged

        fixtures = [
            dict(_fixture(["A", "B"], key="K1"), source="small"),
        ] + [
            dict(_fixture([f"H{i}", f"A{i}"], key=f"M{i}"), source="large")
            for i in range(5)
        ]
        _, context = expand_queries_tagged([], fixtures, cap=12)
        assert "K1" in {item["game_key"] for item in context.values()}

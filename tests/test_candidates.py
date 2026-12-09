"""Tests for scripts/candidates.py — the recall denominator."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.candidates import (
    append_rows,
    distinct_fixtures,
    fixture_line,
    fixture_recall,
    game_buckets,
    normalise_row,
    outcome_rows,
    read_ledger,
    recall_metrics,
    select_retry,
    unseen_keys,
    valid_disposition,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "candidates.py"


def _row(game_key="BBL|A|B|2026-09-16T19:00+02:00", **overrides):
    row = {
        "ts": "2026-09-14T08:30:00+00:00",
        "run_id": "2026-09-14T08:30Z",
        "url": "https://example.com/live",
        "backend": "exa-mcp",
        "game_key": game_key,
        "live_signal": True,
        "disposition": "unverifiable",
    }
    row.update(overrides)
    return row


class TestValidDisposition:
    @pytest.mark.parametrize(
        "value",
        ["created", "skipped_duplicate", "unverifiable", "rejected_freeAccess",
         "rejected_directStreamVerification"],
    )
    def test_accepted(self, value):
        assert valid_disposition(value) is True

    @pytest.mark.parametrize("value", ["", "creatd", "skip", None, 7])
    def test_rejected(self, value):
        assert valid_disposition(value) is False


class TestNormaliseRow:
    def test_fills_required_fields(self):
        row = normalise_row({"url": "https://x.test/live", "disposition": "created"})
        assert row["url"] == "https://x.test/live"
        assert row["run_id"] == ""
        assert row["live_signal"] is False
        assert row["ts"]

    def test_game_key_only_is_enough(self):
        row = normalise_row({"game_key": "BBL|A|B|t", "disposition": "created"})
        assert row["game_key"] == "BBL|A|B|t"

    def test_missing_url_and_game_key_raises(self):
        with pytest.raises(ValueError, match="at least one of"):
            normalise_row({"disposition": "created"})

    def test_bad_disposition_raises(self):
        with pytest.raises(ValueError, match="invalid disposition"):
            normalise_row({"url": "https://x.test", "disposition": "nope"})

    def test_non_dict_raises(self):
        with pytest.raises(ValueError, match="must be an object"):
            normalise_row("not-a-row")  # type: ignore[arg-type]

    def test_explicit_ts_wins_over_payload(self):
        row = normalise_row(
            {"url": "https://x.test", "disposition": "created",
             "ts": "1999-01-01T00:00:00+00:00"},
            ts="2026-09-14T08:30:00+00:00",
        )
        assert row["ts"] == "2026-09-14T08:30:00+00:00"


class TestRecallMetrics:
    def test_created_over_eligible(self):
        rows = [
            _row(disposition="created"),
            _row(game_key="BBL|C|D|t"),
            _row(game_key="BBL|E|F|t", disposition="created"),
            _row(game_key="BBL|G|H|t"),
        ]
        metrics = recall_metrics(rows)
        assert (metrics["eligible"], metrics["captured"]) == (4, 2)
        assert metrics["recall"] == 0.5
        assert metrics["missed"] == 2

    def test_rows_without_live_signal_are_never_eligible(self):
        rows = [_row(live_signal=False), _row(game_key="BBL|C|D|t", live_signal=False)]
        metrics = recall_metrics(rows)
        assert metrics["eligible"] == 0
        assert metrics["recall"] is None

    def test_same_game_from_many_backends_counts_once(self):
        rows = [
            _row(backend="exa-mcp", disposition="created"),
            _row(backend="tinyfish", disposition="created"),
            _row(backend="firecrawl", disposition="created"),
        ]
        metrics = recall_metrics(rows)
        assert (metrics["rows"], metrics["unique_games"], metrics["captured"]) == (3, 1, 1)
        assert metrics["recall"] == 1.0

    def test_one_created_row_captures_the_whole_game(self):
        rows = [_row(disposition="unverifiable"), _row(disposition="created")]
        assert recall_metrics(rows)["captured"] == 1

    def test_unverifiable_counts_only_when_not_captured(self):
        rows = [
            _row(game_key="A", disposition="unverifiable"),
            _row(game_key="B", disposition="unverifiable"),
            _row(game_key="B", disposition="created"),
        ]
        metrics = recall_metrics(rows)
        assert metrics["unverifiable"] == 1
        assert metrics["unverifiable_keys"] == ["A"]

    def test_empty_ledger(self):
        metrics = recall_metrics([])
        assert metrics["eligible"] == 0 and metrics["recall"] is None

    def test_a_capture_named_game_is_flagged_as_biased(self):
        # The historical ledger's games were named only by the agent that
        # captured them. Recall over that sample is flattering by construction,
        # so it must say so rather than report 0.882 as an improvement.
        rows = [
            _row(url="https://pluto.tv/x", game_key=""),
            _row(url="https://pluto.tv/x", game_key="G", disposition="created"),
        ]
        metrics = recall_metrics(rows)
        assert metrics["recall"] == 1.0
        assert metrics["observation_named"] == 0
        assert metrics["outcome_only_named"] == 1

    def test_an_observation_named_game_is_not_biased(self):
        rows = [_row(game_key="G", disposition="unverifiable")]
        metrics = recall_metrics(rows)
        assert metrics["observation_named"] == 1
        assert metrics["outcome_only_named"] == 0


class TestSelectRetry:
    def test_retries_unverifiable_uncaptured_games_only(self):
        rows = [
            _row(game_key="A", disposition="unverifiable"),
            _row(game_key="B", disposition="created"),
            _row(game_key="C", disposition="rejected_freeAccess"),
        ]
        retry = select_retry(rows)
        assert [item["game_key"] for item in retry] == ["A"]
        assert retry[0]["attempts"] == 1

    def test_game_captured_later_is_not_retried(self):
        rows = [
            _row(game_key="A", disposition="unverifiable"),
            _row(game_key="A", disposition="created"),
        ]
        assert select_retry(rows) == []

    def test_before_run_excludes_current_run_rows(self):
        rows = [
            _row(game_key="A", disposition="unverifiable",
                 first_seen_run="2026-09-14T08:30Z"),
            _row(game_key="B", disposition="unverifiable",
                 first_seen_run="2026-09-10T08:30Z"),
        ]
        retry = select_retry(rows, before_run="2026-09-14T08:30Z")
        assert [item["game_key"] for item in retry] == ["B"]

    def test_no_live_signal_is_not_retried(self):
        rows = [_row(game_key="A", disposition="unverifiable", live_signal=False)]
        assert select_retry(rows) == []


class TestIO:
    def test_append_then_read_roundtrip(self, tmp_path):
        ledger = tmp_path / "candidates.jsonl"
        written = append_rows([_row(), _row(game_key="X")], ledger)
        assert written == 2
        assert len(read_ledger(ledger)) == 2

    def test_read_skips_malformed_lines(self, tmp_path):
        ledger = tmp_path / "candidates.jsonl"
        ledger.write_text('{"a": 1}\n\nnot json\n[1,2]\n', encoding="utf-8")
        assert len(read_ledger(ledger)) == 1

    def test_read_missing_file_is_empty(self, tmp_path):
        assert read_ledger(tmp_path / "nope.jsonl") == []


def _fixture(game_key="BBL|A|B|2026-09-16T19:00Z", **overrides):
    fixture = {
        "league": "BBL",
        "teams": ["A", "B"],
        "start": "2026-09-16T19:00:00+02:00",
        "game_key": game_key,
        "source": "bbl",
        # Defaults to `free` so the pre-existing ratio tests keep measuring the
        # ratio they were written for; the eligibility behaviour has its own
        # class (`TestTheEligibleDenominator`).
        "free_access": "free",
    }
    fixture.update(overrides)
    return fixture


class TestUnseenKeys:
    """Phase 5: the games no backend surfaced at all."""

    def test_a_fixture_absent_from_the_ledger_is_unseen(self):
        rows = [_row(game_key="G1")]
        fixtures = [_fixture(game_key="G1"), _fixture(game_key="G2")]
        assert unseen_keys(rows, fixtures) == ["G2"]

    def test_a_fixture_that_only_was_rejected_is_still_seen(self):
        # `seen` means "a backend surfaced it", not "we captured it". Those are
        # different questions, and conflating them would hide the harder one.
        rows = [_row(game_key="G1", disposition="rejected_freeAccess")]
        assert unseen_keys(rows, [_fixture(game_key="G1")]) == []

    def test_results_are_sorted_for_stable_diffing(self):
        rows: list[dict] = []
        fixtures = [_fixture(game_key="Z"), _fixture(game_key="A")]
        assert unseen_keys(rows, fixtures) == ["A", "Z"]

    def test_a_fixture_without_a_game_key_is_not_unseen(self):
        # A fixture that failed to normalise is a parsing problem. Counting it
        # here would report a phantom missed game and deflate recall.
        assert unseen_keys([], [_fixture(game_key=""), {"game_key": None}]) == []

    def test_non_dict_rows_and_fixtures_are_ignored(self):
        assert unseen_keys(["junk", None], [_fixture()]) == ["BBL|A|B|2026-09-16T19:00Z"]
        assert unseen_keys([], ["junk", None]) == []  # type: ignore[list-item]

    def test_empty_ledger_means_every_fixture_is_unseen(self):
        assert len(unseen_keys([], [_fixture(game_key="A"), _fixture(game_key="B")])) == 2


class TestFixtureRecall:
    def test_counts_and_ratio(self):
        report = fixture_recall(
            [_row(game_key="G1")],
            [_fixture(game_key="G1"), _fixture(game_key="G2")],
        )
        assert report["fixtures"] == 2
        assert report["surfaced"] == 1
        assert report["unseen"] == 1
        assert report["fixture_recall"] == 0.5
        assert report["unseen_keys"] == ["G2"]

    def test_no_fixtures_gives_a_null_ratio_not_zero(self):
        # 0.0 would read as "we found nothing"; null reads as "we did not look".
        report = fixture_recall([], [])
        assert report["fixtures"] == 0
        assert report["fixture_recall"] is None

    def test_perfect_coverage(self):
        report = fixture_recall([_row(game_key="G1")], [_fixture(game_key="G1")])
        assert report["fixture_recall"] == 1.0
        assert report["unseen_keys"] == []

    def test_repeated_observations_do_not_inflate_the_denominator(self):
        # The telemetry job re-observes the same 10-day window every day. If the
        # denominator counted rows instead of distinct games, the metric would
        # depend on how long the file happened to be rather than on coverage.
        once = fixture_recall([_row(game_key="G1")], [_fixture(game_key="G1")])
        thrice = fixture_recall(
            [_row(game_key="G1")],
            [_fixture(game_key="G1"), _fixture(game_key="G1"), _fixture(game_key="G1")],
        )
        assert thrice["fixtures"] == once["fixtures"] == 1
        assert thrice["fixture_recall"] == once["fixture_recall"] == 1.0

    def test_duplicates_and_parse_failures_are_reported_separately(self):
        # They mean opposite things: a duplicate is a re-observation (harmless),
        # a missing game_key is a parser regression (alarming).
        report = fixture_recall(
            [_row(game_key="G1")],
            [
                _fixture(game_key="G1"),
                _fixture(game_key="G1"),   # duplicate
                _fixture(game_key=""),     # parse failure
                _fixture(game_key="G2"),
            ],
        )
        assert report["rows"] == 4
        assert report["fixtures"] == 2   # G1, G2
        assert report["dropped"] == 1    # the empty game_key
        assert report["duplicates"] == 1 # the repeated G1
        assert report["fixture_recall"] == 0.5

class TestTheEligibleDenominator:
    """`fixture_recall` is measured over free fixtures only.

    The defect this class exists to prevent, measured 2026-12-09: `0.006`
    (29/4497) over every fixture, in a repo whose two fixture leagues both
    stream *selected* games only. Most of that denominator could never have a
    stream, so the number said "the pipeline is blind" when what it actually
    measured was "the pipeline was asked to find free streams for games that do
    not have one".
    """

    def test_a_paid_fixture_is_not_a_miss(self):
        report = fixture_recall(
            [_row(game_key="G1")],
            [
                _fixture(game_key="G1", free_access="free"),
                _fixture(game_key="G2", free_access="paid"),
            ],
        )
        # The paid game is still counted as a fixture nobody surfaced...
        assert report["fixtures"] == 2
        assert report["unseen"] == 1
        # ...but it is not in the denominator, and it is not a recall failure.
        assert report["eligible"] == 1
        assert report["paid"] == 1
        assert report["fixture_recall"] == 1.0

    def test_an_unknown_fixture_is_neither_missed_nor_excluded(self):
        # The middle case, and the one that would otherwise be silently
        # miscounted in either direction.
        report = fixture_recall(
            [],
            [
                _fixture(game_key="G1", free_access="free"),
                _fixture(game_key="G2", free_access="unknown"),
            ],
        )
        assert report["eligible"] == 1
        assert report["paid"] == 0
        assert report["unknown_access"] == 1
        assert report["fixture_recall"] == 0.0  # the free one was not surfaced
        # `unseen` still counts every fixture: a paid game nobody surfaced is
        # not a recall failure, but it is not a success either.
        assert report["unseen"] == 2

    def test_no_free_fixture_gives_null_not_zero(self):
        # The state this repo is actually in. `0.0` would claim we measured a
        # total failure; the truth is that nothing in the list states access.
        report = fixture_recall(
            [_row(game_key="G1")],
            [_fixture(game_key="G1", free_access="unknown")],
        )
        assert report["eligible"] == 0
        assert report["fixture_recall"] is None
        assert report["surfaced"] == 1

    def test_a_fixture_without_the_field_is_unknown_not_free(self):
        # A fixtures file written before this field existed must not have its
        # games quietly promoted into the denominator.
        bare = {"game_key": "G1", "league": "BBL", "source": "bbl"}
        report = fixture_recall([_row(game_key="G1")], [bare])
        assert report["unknown_access"] == 1
        assert report["eligible"] == 0
        assert report["fixture_recall"] is None

    @pytest.mark.parametrize("value", ["FREE", "", None, "yes", 1, True])
    def test_an_unrecognised_value_is_unknown(self, value):
        # A typo must not become an eligibility claim in either direction.
        report = fixture_recall([], [_fixture(game_key="G1", free_access=value)])
        assert report["eligible"] == 0
        assert report["paid"] == 0
        assert report["unknown_access"] == 1

    def test_the_vocabulary_matches_the_parser(self):
        # `candidates` mirrors these three strings instead of importing them
        # (the import would be a cycle). This is what keeps the mirror honest.
        from scripts import candidates, fixtures

        assert candidates.FREE_ACCESS_VALUES == fixtures.FREE_ACCESS_VALUES

    def test_duplicates_still_do_not_inflate_a_free_denominator(self):
        once = fixture_recall([], [_fixture(game_key="G1", free_access="free")])
        thrice = fixture_recall(
            [],
            [_fixture(game_key="G1", free_access="free")] * 3,
        )
        assert thrice["eligible"] == once["eligible"] == 1


class TestTheFixtureSummaryLine:
    """The one line a human reads has to say why a ratio is missing."""

    def test_an_eligible_denominator_names_what_it_covers(self):
        report = fixture_recall(
            [_row(game_key="G1")],
            [
                _fixture(game_key="G1", free_access="free"),
                _fixture(game_key="G2", free_access="free"),
                _fixture(game_key="G3", free_access="unknown"),
            ],
        )
        line = fixture_line(report)
        assert "fixture_recall=0.5" in line
        assert "(1/2 free fixtures" in line
        assert "1 with unknown access excluded" in line

    def test_no_access_data_says_so_instead_of_printing_n_a(self):
        report = fixture_recall([], [_fixture(game_key="G1", free_access="unknown")])
        line = fixture_line(report)
        assert "fixture_recall=n/a" in line
        assert "no fixture states free access" in line
        # Never the bare `n/a`, which reads as a broken metric.
        assert line.strip().endswith("unknown)")

    def test_all_paid_is_a_different_sentence_from_all_unknown(self):
        report = fixture_recall([], [_fixture(game_key="G1", free_access="paid")])
        line = fixture_line(report)
        assert "1 known-paid fixture(s) excluded" in line
        assert "no fixture states free access" not in line


    def test_distinct_fixtures_keeps_first_occurrence_in_order(self):
        fixtures = [
            _fixture(game_key="B"),
            _fixture(game_key="A"),
            _fixture(game_key="B"),
        ]
        assert [f["game_key"] for f in distinct_fixtures(fixtures)] == ["B", "A"]

    def test_distinct_fixtures_drops_junk(self):
        assert distinct_fixtures(["junk", None, {"game_key": None}]) == []  # type: ignore[list-item]


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True
    )


class TestCli:
    def test_append_and_recall(self, tmp_path):
        rows_file = tmp_path / "rows.json"
        rows_file.write_text(
            json.dumps(
                [
                    {"url": "https://a.test/live", "game_key": "G1",
                     "live_signal": True, "disposition": "created"},
                    {"url": "https://b.test/live", "game_key": "G2",
                     "live_signal": True, "disposition": "unverifiable"},
                ]
            ),
            encoding="utf-8",
        )
        ledger = tmp_path / "candidates.jsonl"
        result = _run(["append", "--rows", str(rows_file), "--ledger", str(ledger)])
        assert result.returncode == 0
        assert "appended 2 rows" in result.stdout

        recall = _run(["recall", "--ledger", str(ledger)])
        assert recall.returncode == 0
        assert "recall=0.5" in recall.stdout
        assert "missed=1" in recall.stdout

    def test_empty_ledger_recall_exits_one(self, tmp_path):
        result = _run(["recall", "--ledger", str(tmp_path / "empty.jsonl")])
        assert result.returncode == 1
        assert "denominator is empty" in result.stderr

    def test_invalid_row_exits_usage(self, tmp_path):
        rows_file = tmp_path / "rows.json"
        rows_file.write_text(json.dumps([{"disposition": "created"}]), encoding="utf-8")
        result = _run(
            ["append", "--rows", str(rows_file),
             "--ledger", str(tmp_path / "c.jsonl")]
        )
        assert result.returncode == 2

    def test_allow_invalid_skips_bad_rows(self, tmp_path):
        rows_file = tmp_path / "rows.json"
        rows_file.write_text(
            json.dumps(
                [
                    {"url": "https://a.test", "disposition": "created"},
                    {"url": "https://b.test", "disposition": "bogus"},
                ]
            ),
            encoding="utf-8",
        )
        result = _run(
            ["append", "--rows", str(rows_file), "--allow-invalid",
             "--ledger", str(tmp_path / "c.jsonl")]
        )
        assert result.returncode == 0
        assert "skipped 1" in result.stdout

    def test_dry_run_writes_nothing(self, tmp_path):
        rows_file = tmp_path / "rows.json"
        rows_file.write_text(
            json.dumps([{"url": "https://a.test", "disposition": "created"}]),
            encoding="utf-8",
        )
        ledger = tmp_path / "c.jsonl"
        result = _run(
            ["append", "--rows", str(rows_file), "--ledger", str(ledger), "--dry-run"]
        )
        assert result.returncode == 0
        assert "dry-run" in result.stdout
        assert not ledger.exists()

    def test_retry_lists_and_exits_one_when_empty(self, tmp_path):
        ledger = tmp_path / "c.jsonl"
        append_rows([_row(game_key="A", disposition="unverifiable")], ledger)
        listed = _run(["retry", "--ledger", str(ledger)])
        assert listed.returncode == 0
        assert "retry A" in listed.stdout

        empty = tmp_path / "empty.jsonl"
        assert _run(["retry", "--ledger", str(empty)]).returncode == 1

    def test_missing_rows_file_is_usage_error(self, tmp_path):
        result = _run(
            ["append", "--rows", str(tmp_path / "nope.json"), "--ledger", "x.jsonl"]
        )
        assert result.returncode == 2

    def test_unseen_mode_reports_the_gap(self, tmp_path):
        ledger = tmp_path / "c.jsonl"
        append_rows([_row(game_key="G1")], ledger)
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(_fixture(game_key="G1"))
            + "\n"
            + json.dumps(_fixture(game_key="G2"))
            + "\n",
            encoding="utf-8",
        )
        result = _run(
            ["unseen", "--ledger", str(ledger), "--fixtures", str(fixtures)]
        )
        assert result.returncode == 0
        assert "UNSEEN G2" in result.stdout
        assert "unseen=1" in result.stdout
        assert "fixture_recall=0.5" in result.stdout

    def test_unseen_mode_without_fixtures_exits_one(self, tmp_path):
        ledger = tmp_path / "c.jsonl"
        append_rows([_row()], ledger)
        empty = tmp_path / "empty.jsonl"
        empty.write_text("", encoding="utf-8")
        result = _run(
            ["unseen", "--ledger", str(ledger), "--fixtures", str(empty)]
        )
        assert result.returncode == 1
        assert "nothing to measure against" in result.stderr

    def test_recall_with_fixtures_adds_the_fixture_line(self, tmp_path):
        ledger = tmp_path / "c.jsonl"
        append_rows([_row(game_key="G1", disposition="created")], ledger)
        fixtures = tmp_path / "fixtures.jsonl"
        fixtures.write_text(
            json.dumps(_fixture(game_key="G1"))
            + "\n"
            + json.dumps(_fixture(game_key="G2"))
            + "\n",
            encoding="utf-8",
        )
        result = _run(
            ["recall", "--ledger", str(ledger), "--fixtures", str(fixtures)]
        )
        assert result.returncode == 0
        assert "recall=1.0" in result.stdout
        assert "fixture_recall=0.5" in result.stdout
        assert "unseen=1" in result.stdout

    def test_recall_without_fixtures_is_unchanged(self, tmp_path):
        ledger = tmp_path / "c.jsonl"
        append_rows([_row(game_key="G1", disposition="created")], ledger)
        result = _run(["recall", "--ledger", str(ledger)])
        assert result.returncode == 0
        assert "fixture_recall" not in result.stdout


class TestGameBuckets:
    """One bucket per *game*, whatever identity each row happens to carry.

    Phase 0 rows name only a URL and Phase 1/2 rows usually name only a
    `game_key`, so bucketing on either alone splits a game in two. That is not
    a cosmetic difference: the outcome row for a game Phase 0 already recorded
    would open a second bucket, moving the denominator as well as the
    numerator, and `recall` would stay ~0 while looking like progress.
    """

    def test_a_game_key_outcome_joins_a_url_only_phase_zero_row(self):
        rows = [
            _row(url="https://pluto.tv/x", game_key="", disposition="unverifiable"),
            _row(url="https://pluto.tv/x", game_key="BBL|A|B|t", disposition="created"),
        ]
        metrics = recall_metrics(rows)
        assert metrics["unique_games"] == 1
        assert metrics["captured"] == 1
        assert metrics["recall"] == 1.0

    def test_the_denominator_does_not_move_when_an_outcome_is_recorded(self):
        # The normal case: the Phase 0 row already names the game (its query
        # came from a fixture), so recording the outcome adds no denominator.
        before = recall_metrics([_row(url="https://pluto.tv/x")])
        after = recall_metrics(
            [
                _row(url="https://pluto.tv/x"),
                _row(
                    url="https://pluto.tv/x",
                    disposition="created",
                ),
            ]
        )
        assert after["eligible"] == before["eligible"] == 1
        assert after["unique_games"] == before["unique_games"]
        assert after["captured"] == before["captured"] + 1

    def test_a_url_only_row_becomes_eligible_only_when_a_game_is_named(self):
        # Base queries carry no fixture identity, so their hits are real
        # observations but not games. The agent naming one is what promotes it
        # into the denominator — not the recording itself inflating anything.
        row = _row(url="https://pluto.tv/x", game_key="")
        before = recall_metrics([row])
        assert before["eligible"] == 0
        assert before["unattributed_urls"] == 1
        assert before["recall"] is None
        after = recall_metrics(
            [row, _row(url="https://pluto.tv/x", game_key="G", disposition="created")]
        )
        assert after["eligible"] == 1
        assert after["unattributed_urls"] == 0
        assert after["recall"] == 1.0

    def test_one_url_backing_two_games_does_not_merge_them(self):
        """The Dyn free-games case, and the reason a URL is only a hint.

        One pluto.tv channel page carried two different games in a single run.
        Unioning on it would merge them, and the first game's `created` would
        mark the second captured — recall would report a success nobody achieved.
        """
        shared = "https://pluto.tv/gsa/live-tv/6866525c8a412a0e95c438b4"
        rows = [
            _row(url=shared, game_key="G1", disposition="created"),
            _row(url=shared, game_key="G2", disposition="unverifiable"),
        ]
        assert len(game_buckets(rows)) == 2
        metrics = recall_metrics(rows)
        assert metrics["captured"] == 1
        assert metrics["eligible"] == 2

    def test_buckets_are_keyed_by_the_game_not_the_internal_tag(self):
        buckets = game_buckets([_row(url="https://pluto.tv/x", game_key="")])
        assert list(buckets) == ["https://pluto.tv/x"]


class TestOutcomeRows:
    """The writer `recall`'s numerator never had.

    Without it `captured` is 0 on every run and the metric reports a measured
    total failure rather than a field nothing writes.
    """

    def test_create_and_update_are_created(self):
        plan = [
            {"action": "create", "game_key": "G1"},
            {"action": "update", "game_key": "G2"},
        ]
        assert [r["disposition"] for r in outcome_rows(plan, [])] == [
            "created",
            "created",
        ]

    def test_a_duplicate_skip_is_not_a_miss_and_leaves_the_retry_queue(self):
        plan = [{"action": "skip", "game_key": "G1", "reason": "verified event exists — never modified"}]
        rows = outcome_rows(plan, [{"game_key": "G1", "url": "https://x/y"}])
        assert rows[0]["disposition"] == "skipped_duplicate"
        assert select_retry(rows) == []

    def test_an_audit_wrong_hold_is_not_scored_a_duplicate(self):
        """A condemned game reached a calendar and was found wrong.

        Recording it as a duplicate would score it as a success, which is the
        one thing §17's hard requirement forbids.
        """
        plan = [
            {
                "action": "skip",
                "game_key": "G1",
                "reason": "audit verdict WRONG stands (recorded ts) — a fresh "
                "guess does not overwrite it",
            }
        ]
        rows = outcome_rows(plan, [{"game_key": "G1", "url": "https://x/y"}])
        assert rows[0]["disposition"] == "rejected_auditWrong"
        assert recall_metrics(rows)["captured"] == 0

    def test_a_dry_run_records_nothing(self):
        """No event was written, so a `created` row would be a false claim."""
        plan = [{"action": "create", "game_key": "G1"}]
        assert outcome_rows(plan, [], applied={"dry_run": True}) == []

    def test_the_url_is_joined_even_when_the_planner_rewrote_the_key(self):
        """`upsert_events` replaces an update's key with the existing event's.

        A `game_key`-only match then found nothing and the row became a second
        game: recall read 0.5 on a run that captured the only game there was.
        """
        candidates = [
            {
                "url": "https://pluto.tv/x",
                "game_key": "BBL|Agent Spelling|Two|t",
                "teams": ["A", "B"],
                "start": "2026-09-27T16:30:00+02:00",
            }
        ]
        plan = [
            {
                "action": "update",
                "game_key": "BBL|Existing Key|Spelling|t",
                "teams": ["A", "B"],
                "start": "2026-09-27T16:30:00+02:00",
            }
        ]
        rows = outcome_rows(plan, candidates)
        assert rows[0]["url"] == "https://pluto.tv/x"
        joined = recall_metrics(
            [
                _row(url="https://pluto.tv/x", game_key="", disposition="unverifiable"),
                *rows,
            ]
        )
        assert joined["recall"] == 1.0
        assert joined["unique_games"] == 1

    def test_a_row_with_no_game_key_is_refused(self):
        assert outcome_rows([{"action": "create"}], []) == []

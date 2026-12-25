"""Tests for scripts/extract_candidates.py.

This is the seam between the model-driven half of the runtime and the
deterministic half, and it is a security-relevant one: the runtime agent has no
`edit` and no `bash`, so the transcript is the only way it can put anything on
the calendar. The tests pin the two rules that keep that boundary honest:

1. **A candidate the model proposes is validated, never trusted.** Exactly two
   teams, a parseable start, and a proposable state.
2. **`WRONG` is not proposable.** It is an audit verdict. A run that could assert
   it would be overwriting the one label a human is meant to trust.

The envelope is a third-party format, so the extractor is also tested against
several shapes — an envelope change must not silently produce zero candidates,
because that looks exactly like "no games today".
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.extract_candidates import (
    candidate_objects,
    extract,
    extract_source_leads,
    json_blocks,
    model_text_chunks,
    normalise_candidate,
    text_chunks,
    transcript_blocks,
    transcript_text,
)
from scripts.upsert_events import ACTION_CREATE, ACTION_SKIP, plan_upsert

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "extract_candidates.py"

CANDIDATE = {
    "league": "BBL",
    "teams": ["ALBA Berlin", "FC Bayern Muenchen"],
    "start": "2026-09-16T19:00:00+02:00",
    "state": "UNVERIFIED",
    "summary": "BBL: ALBA Berlin vs FC Bayern Muenchen",
}


def _transcript(text: str) -> dict:
    return {"transcripts": [{"id": 1, "output": text}]}


class TestTheRealTranscriptShape:
    """The file the runtime actually produces, which no fixture covered.

    `runtime-daily.yml` runs `opencode run --format json` and `tee`s its stdout
    verbatim to `.tmp/transcript.json`. That is a **JSONL event stream** — one
    JSON object per line — and every fixture in this file is a single JSON
    *document*. So the only shape the pipeline ever hands the extractor was
    untested, and it failed:

    ```
    FAIL: extract_candidates: no usable candidates (0 rejected)
    ```

    on a run whose agent emitted a perfect `{"candidates": [...]}`. The escapes
    inside each event's `text` field survive into the fenced block, the block
    reaches `json.loads` with literal backslashes, and it is dropped — a run that
    did the whole job correctly reported *no games today*.
    """

    FIXTURE = REPO_ROOT / "tests" / "fixtures" / "agent_transcript_jsonl.txt"

    def test_a_jsonl_event_stream_yields_its_candidates(self):
        accepted, rejected = extract(self.FIXTURE.read_text(encoding="utf-8"))
        assert rejected == [], f"the block was dropped: {rejected}"
        assert len(accepted) == 1, accepted
        assert accepted[0]["state"] == "VERIFIED"
        assert accepted[0]["url"] == "https://pluto.tv/gsa/live-tv/abc"

    def test_the_block_is_not_read_with_its_escapes_intact(self):
        """The mechanism, so the fix is not mistaken for a formatting change.

        Undecoded, the collector's text still *contains* the fence — so any test
        that only asserted "```json is in the text" passed while the run failed.
        """
        text = transcript_text(self.FIXTURE.read_text(encoding="utf-8"))
        assert "```json" in text
        assert '"candidates"' in text, (
            "the block's quotes must be unescaped; escaped quotes are what the "
            "parser silently dropped"
        )

    def test_a_single_document_transcript_is_unaffected(self):
        """The other shape, so the fix cannot trade one failure for another."""
        accepted, _ = extract(json.dumps({"candidates": [CANDIDATE]}))
        assert len(accepted) == 1

    def test_plain_prose_is_still_read(self):
        """Not JSON in either shape: the text path, unchanged."""
        accepted, _ = extract("```json\n" + json.dumps([CANDIDATE]) + "\n```")
        assert len(accepted) == 1

    def test_a_partly_valid_stream_is_not_half_decoded(self):
        """Every line must parse, or the file is a different document.

        Half-decoding would yield a *shorter* candidate list that looks complete
        — the quietest possible version of this bug.
        """
        lines = self.FIXTURE.read_text(encoding="utf-8").splitlines()
        mixed = lines[0] + "\nnot json at all\n"
        assert transcript_text(mixed) == mixed

    def test_a_line_separator_inside_a_tool_result_does_not_split_the_stream(self):
        """U+2028 is legal inside a JSON string; `splitlines()` is not a decoder.

        The 2026-10-13 transcript contains 15 of these inside `webfetch` output.
        `splitlines()` split there, every fragment after the first failed to
        parse, and the stream fell back to raw text — so the model's correct
        `{"candidates": []}` could not be read. `raw_decode` walks values, not
        lines.
        """
        raw = "\n".join(
            [
                json.dumps(
                    {
                        "type": "tool_use",
                        "part": {
                            "type": "tool",
                            "state": {"output": "before\u2028after"},
                        },
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "type": "text",
                        "part": {
                            "type": "text",
                            "text": "```json\n" + json.dumps([CANDIDATE]) + "\n```",
                        },
                    }
                ),
            ]
        )
        assert "\u2028" in raw
        # The shape that broke it: more pieces than there are events.
        assert len(raw.splitlines()) > 2
        accepted, rejected = extract(raw)
        assert rejected == [], rejected
        assert len(accepted) == 1, accepted


class TestAFenceInAToolResult:
    """A page quoted in a tool result must not swallow the model's answer.

    The 2026-10-18 daily run: a `webfetch` output contained a bare ` ``` `
    opener, the model's own answer contained a complete ` ```json ` block, and
    `transcript_text` joined both into one string. The tool's opener paired with
    the model's closing fence, the "block" between them was 47 KB of page
    source, and extraction reported `no-block` — on a run whose answer was
    correct. The fixture is reduced from that transcript; the first assertion
    pins the old path so the regression is visible rather than asserted.
    """

    FIXTURE = REPO_ROOT / "tests" / "fixtures" / "agent_transcript_stray_fence.jsonl"

    def test_the_models_block_survives_a_stray_fence(self):
        raw = self.FIXTURE.read_text(encoding="utf-8")
        accepted, rejected = extract(raw)
        assert rejected == [], rejected
        assert len(accepted) == 1, accepted
        assert accepted[0]["league"] == "BBL"

    def test_the_joined_text_is_what_used_to_break_it(self):
        """The mechanism, not just the outcome.

        If `json_blocks(transcript_text(...))` ever starts finding this block,
        the fixture has stopped exercising the cross-chunk pairing and should be
        rebuilt — otherwise the passing test above proves nothing.
        """
        raw = self.FIXTURE.read_text(encoding="utf-8")
        assert json_blocks(transcript_text(raw)) == []
        assert len(transcript_blocks(raw)) == 1

    def test_the_block_is_read_one_chunk_at_a_time(self):
        raw = self.FIXTURE.read_text(encoding="utf-8")
        kinds = [
            part.get("type")
            for event in (json.loads(line) for line in raw.splitlines() if line.strip())
            for part in [event.get("part")]
            if isinstance(part, dict)
        ]
        assert "tool" in kinds and "text" in kinds, kinds
        assert any("```json" in chunk for chunk in model_text_chunks(raw))
        assert not any("```json" in chunk for chunk in text_chunks(raw)[:1])


class TestLiveNowFlag:
    """The planner needs `is_live_now` to allow a start that already passed."""

    def _raw(self, **changes) -> dict:
        row = {
            "league": "LBA Serie A",
            "teams": ["Pallacanestro Varese", "Maxima Roma"],
            "start": "2026-12-13T10:30:00+00:00",
            "state": "VERIFIED",
            "url": "https://www.youtube.com/watch?v=_g5_ahbDul0",
            "directLink": "https://www.youtube.com/watch?v=_g5_ahbDul0",
            "sourceReference": "https://www.legabasket.it/",
            "access": "Free",
            "validationTimestamp": "2026-12-13T12:00:00+00:00",
            "validationNotes": "phase0-evidence recorded is_live_now=true, start 10:30Z",
            "evidence": {"free_confirmed": True, "live_confirmed": True},
            "is_live_now": True,
        }
        row.update(changes)
        return row

    def test_an_explicit_true_is_carried_through_extraction(self):
        candidate = normalise_candidate(self._raw())
        assert candidate["is_live_now"] is True

    def test_an_absent_or_unclear_flag_is_not_carried(self):
        for value in (False, "maybe", None):
            raw = self._raw()
            if value is None:
                raw.pop("is_live_now")
            else:
                raw["is_live_now"] = value
            assert "is_live_now" not in normalise_candidate(raw)

    def test_a_live_now_candidate_with_a_past_start_plans_a_create(self):
        candidate = normalise_candidate(self._raw())
        now = datetime(2026, 12, 13, 12, 10, tzinfo=timezone.utc)
        plan = plan_upsert([], [candidate], now=now)
        assert [row["action"] for row in plan] == [ACTION_CREATE]


class TestTranscriptText:
    def test_rich_shape(self):
        assert "hello" in transcript_text(_transcript("hello"))

    def test_flat_shape(self):
        assert "hello" in transcript_text({"1": "hello"})

    def test_plain_string_payload(self):
        assert transcript_text("hello") == "hello"

    def test_falls_back_to_every_string_leaf(self):
        # An envelope change must not silently yield no candidates: that failure
        # is indistinguishable from "no games today".
        assert "hello" in transcript_text({"unknown": {"deep": ["hello"]}})

    def test_event_stream_with_parts(self):
        payload = {"events": [{"parts": [{"text": "block"}]}], "type": "message"}
        assert "block" in transcript_text(payload)

    def test_empty_payload(self):
        assert transcript_text({}) == ""


class TestJsonBlocks:
    def test_fenced_json_block(self):
        text = 'before\n```json\n[{"a": 1}]\n```\nafter'
        assert json_blocks(text) == [[{"a": 1}]]

    def test_fenced_without_a_language_tag(self):
        assert json_blocks("```\n[1]\n```") == [[1]]

    def test_malformed_block_is_skipped(self):
        assert json_blocks("```json\n{not json}\n```") == []

    def test_bare_json_document(self):
        assert json_blocks('[{"a": 1}]') == [[{"a": 1}]]

    def test_no_json_at_all(self):
        assert json_blocks("nothing here") == []

    def test_several_blocks(self):
        assert len(json_blocks("```json\n[1]\n```\n```json\n[2]\n```")) == 2


class TestCandidateObjects:
    def test_list_payload(self):
        assert candidate_objects([CANDIDATE]) == [CANDIDATE]

    @pytest.mark.parametrize("key", ["candidates", "streams", "games", "rows"])
    def test_envelope_keys(self, key):
        assert candidate_objects({key: [CANDIDATE]}) == [CANDIDATE]

    def test_single_bare_candidate(self):
        assert candidate_objects(CANDIDATE) == [CANDIDATE]

    def test_non_dict_items_are_dropped(self):
        assert candidate_objects(["junk", CANDIDATE]) == [CANDIDATE]

    def test_unrelated_dict_is_not_a_candidate(self):
        assert candidate_objects({"status": "ok"}) == []


class TestNormaliseCandidate:
    def test_full_candidate(self):
        candidate = normalise_candidate(CANDIDATE)
        assert candidate["league"] == "BBL"
        assert candidate["game_key"] == "BBL|ALBA Berlin|FC Bayern Muenchen|2026-09-16T17:00Z"

    def test_vs_string_teams(self):
        candidate = normalise_candidate(
            {"league": "BBL", "teams": "A vs B", "start": "2026-09-16T19:00:00+02:00"}
        )
        assert candidate["teams"] == ["A", "B"]

    def test_default_state_is_unverified(self):
        # Never VERIFIED by default: an unproven stream must not be presented as
        # confirmed merely because the model omitted the field.
        candidate = normalise_candidate(
            {"league": "BBL", "teams": ["A", "B"], "start": "2026-09-16T19:00:00+02:00"}
        )
        assert candidate["state"] == "UNVERIFIED"

    def test_summary_is_derived_when_absent(self):
        candidate = normalise_candidate(
            {"league": "BBL", "teams": ["A", "B"], "start": "2026-09-16T19:00:00+02:00"}
        )
        assert candidate["summary"] == "BBL: A vs B"

    @pytest.mark.parametrize(
        "raw,reason",
        [
            ({"teams": ["A", "B"], "start": "2026-09-16T19:00:00Z"}, "league"),
            ({"league": "BBL", "start": "2026-09-16T19:00:00Z"}, "two teams"),
            ({"league": "BBL", "teams": ["A"], "start": "2026-09-16T19:00:00Z"}, "two teams"),
            ({"league": "BBL", "teams": ["A", "B"], "start": "soon"}, "unparseable"),
            ({"league": "BBL", "teams": ["A", "B"], "start": ""}, "unparseable"),
        ],
    )
    def test_invalid_candidates_are_refused_with_a_reason(self, raw, reason):
        with pytest.raises(ValueError, match=reason):
            normalise_candidate(raw)

    def test_wrong_state_is_not_proposable(self):
        # An audit verdict, not something a run may assert about a game it is
        # proposing. Allowing it would overwrite the label a human trusts.
        with pytest.raises(ValueError, match="not proposable"):
            normalise_candidate({**CANDIDATE, "state": "WRONG"})

    def test_state_is_case_insensitive(self):
        assert normalise_candidate({**CANDIDATE, "state": "verified"})["state"] == (
            "VERIFIED"
        )

    def test_optional_fields_only_appear_when_supplied(self):
        candidate = normalise_candidate(CANDIDATE)
        assert "end" not in candidate
        assert "league_color_id" not in candidate

    def test_optional_fields_are_carried_when_supplied(self):
        candidate = normalise_candidate(
            {
                **CANDIDATE,
                "end": "2026-09-16T21:30:00+02:00",
                "league_color_id": "11",
                "url": "https://x.test/live",
                "backend": "exa-mcp",
            }
        )
        assert candidate["end"] == "2026-09-16T21:30:00+02:00"
        assert candidate["league_color_id"] == "11"
        assert candidate["backend"] == "exa-mcp"

    def test_evidence_flags_are_carried_through(self):
        """Phase 3 audits against these; this whitelist used to drop them.

        With them dropped the audit could never get past "no evidence recorded",
        so the whole Phase 3 loop was dead regardless of what the agent observed.
        """
        candidate = normalise_candidate(
            {
                **CANDIDATE,
                "evidence": {"live_confirmed": True, "free_confirmed": True},
            }
        )
        assert candidate["evidence"] == {
            "live_confirmed": True,
            "free_confirmed": True,
        }

    def test_a_candidate_with_no_evidence_gains_no_evidence_key(self):
        """An absent key is INCONCLUSIVE; a defaulted one would be a verdict."""
        assert "evidence" not in normalise_candidate(CANDIDATE)

    def test_an_unclear_evidence_value_is_dropped_not_defaulted(self):
        candidate = normalise_candidate(
            {**CANDIDATE, "evidence": {"live_confirmed": "unknown"}}
        )
        assert "evidence" not in candidate

    def test_a_flat_evidence_flag_is_read_too(self):
        candidate = normalise_candidate({**CANDIDATE, "paid": "yes"})
        assert candidate["evidence"] == {"paid": True}

    def test_extracted_stream_proof_reaches_the_final_write_gate(self):
        now = "2026-10-13T19:00:00Z"
        raw = {
            **CANDIDATE,
            "start": "2026-10-13T20:00:00Z",
            "directLink": "https://stream.example/live/game",
            "sourceReference": "https://official.example/schedule/game",
            "access": "Free",
            "validationTimestamp": "2026-10-13T18:00:00Z",
            "validationNotes": "Official event page confirms free live viewing.",
            "evidence": {"free_confirmed": True, "live_confirmed": True},
        }

        extracted = normalise_candidate(raw)
        assert extracted["direct_links"] == [
            {"source": "", "url": "https://stream.example/live/game"}
        ]
        assert extracted["source_reference"] == "https://official.example/schedule/game"
        assert extracted["access"] == "Free"
        assert extracted["validated_at"] == "2026-10-13T18:00:00Z"
        plan = plan_upsert(
            [],
            [extracted],
            now=datetime.fromisoformat(now.replace("Z", "+00:00")),
        )
        assert plan[0]["action"] == ACTION_CREATE

    def test_boolean_claims_without_source_proof_are_skipped_by_the_planner(self):
        extracted = normalise_candidate(
            {
                **CANDIDATE,
                "start": "2026-10-13T20:00:00Z",
                "evidence": {"free_confirmed": True, "live_confirmed": True},
            }
        )
        plan = plan_upsert(
            [],
            [extracted],
            now=datetime.fromisoformat("2026-10-13T19:00:00+00:00"),
        )
        assert plan[0]["action"] == ACTION_SKIP
        assert "direct stream URL" in plan[0]["reason"]


class TestExtract:
    def _wrap(self, body: str) -> dict:
        return _transcript(f"Here you go:\n\n```json\n{body}\n```\n")

    def test_extracts_from_a_fenced_block(self):
        accepted, rejected = extract(self._wrap(json.dumps([CANDIDATE])))
        assert len(accepted) == 1
        assert rejected == []

    def test_dedupes_by_game_key(self):
        accepted, _ = extract(self._wrap(json.dumps([CANDIDATE, CANDIDATE])))
        assert len(accepted) == 1

    def test_rejections_are_reported_with_their_position(self):
        accepted, rejected = extract(
            self._wrap(json.dumps([CANDIDATE, {"league": "BBL"}]))
        )
        assert len(accepted) == 1
        assert len(rejected) == 1
        assert "block 0 item 1" in rejected[0]

    def test_a_transcript_with_no_json_yields_nothing(self):
        accepted, rejected = extract(_transcript("I found no games today."))
        assert accepted == []
        assert rejected == []

    def test_bare_json_transcript(self):
        accepted, _ = extract(json.dumps({"candidates": [CANDIDATE]}))
        assert len(accepted) == 1

    def test_extracts_distinct_http_source_leads_from_the_candidate_block(self):
        payload = self._wrap(
            json.dumps(
                {
                    "candidates": [CANDIDATE],
                    "source_leads": [
                        {"url": "https://www.youtube.com/@regionalliga-live/live", "reason": "official club channel"},
                        {"url": "https://www.youtube.com/@regionalliga-live/live", "reason": "duplicate"},
                        {"url": "javascript:alert(1)", "reason": "invalid"},
                    ],
                }
            )
        )
        leads = extract_source_leads(payload)
        assert leads == [
            {
                "url": "https://www.youtube.com/@regionalliga-live/live",
                "reason": "official club channel",
            }
        ]


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True
    )


class TestCli:
    def _write(self, tmp_path, body: str) -> Path:
        path = tmp_path / "transcript.json"
        path.write_text(
            json.dumps(_transcript(f"```json\n{body}\n```")), encoding="utf-8"
        )
        return path

    def test_writes_the_candidates_file(self, tmp_path):
        transcript = self._write(tmp_path, json.dumps([CANDIDATE]))
        out = tmp_path / "candidates.json"
        result = _run(["--transcript", str(transcript), "--out", str(out)])
        assert result.returncode == 0, result.stderr
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert len(payload["candidates"]) == 1

    def test_source_leads_only_writes_even_when_no_games_were_found(self, tmp_path):
        transcript = self._write(
            tmp_path,
            json.dumps(
                {
                    "candidates": [],
                    "source_leads": [
                        {"url": "https://www.youtube.com/@regionalliga-live/live"}
                    ],
                }
            ),
        )
        out = tmp_path / "source-leads.json"
        result = _run(
            [
                "--transcript",
                str(transcript),
                "--source-leads-out",
                str(out),
                "--source-leads-only",
            ]
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(out.read_text(encoding="utf-8"))["leads"] == [
            {"url": "https://www.youtube.com/@regionalliga-live/live"}
        ]

    def test_json_mode_is_parseable(self, tmp_path):
        transcript = self._write(tmp_path, json.dumps([CANDIDATE]))
        result = _run(["--transcript", str(transcript), "--json"])
        assert result.returncode == 0
        assert json.loads(result.stdout.split("\n", 1)[1])["candidates"]

    def test_no_candidates_exits_one(self, tmp_path):
        transcript = tmp_path / "transcript.json"
        transcript.write_text(
            json.dumps(_transcript("nothing to report")), encoding="utf-8"
        )
        result = _run(["--transcript", str(transcript)])
        assert result.returncode == 1
        assert "no usable candidates" in result.stderr

    def test_an_explicit_empty_block_is_a_quiet_day_not_a_failure(self, tmp_path):
        """The prompt's `{"candidates": []}` means "no games", not "broken run".

        The 2026-10-13 runtime emitted exactly that and the step exited 1, so a
        legitimate quiet day never reached the planner. An explicit block is an
        answer; a missing block is still the failure the diagnosis names.
        """
        transcript = self._write(
            tmp_path, json.dumps({"candidates": [], "source_leads": []})
        )
        out = tmp_path / "candidates.json"
        result = _run(["--transcript", str(transcript), "--out", str(out)])
        assert result.returncode == 0, result.stderr
        assert "explicit empty block" in result.stdout
        assert json.loads(out.read_text(encoding="utf-8")) == {"candidates": []}

    def test_a_block_of_only_rejected_candidates_still_fails(self, tmp_path):
        """An explicit empty list is a quiet day; a malformed one is not."""
        transcript = self._write(tmp_path, json.dumps([{"league": "BBL"}]))
        result = _run(["--transcript", str(transcript)])
        assert result.returncode == 1
        assert "rejected" in result.stderr

    def test_rejections_warn_on_stderr_but_still_succeed(self, tmp_path):
        transcript = self._write(
            tmp_path, json.dumps([CANDIDATE, {"league": "BBL"}])
        )
        result = _run(["--transcript", str(transcript)])
        assert result.returncode == 0
        assert "rejected" in result.stderr

    def test_plain_text_transcript_is_accepted(self, tmp_path):
        transcript = tmp_path / "transcript.txt"
        transcript.write_text(
            f"Findings:\n```json\n{json.dumps([CANDIDATE])}\n```\n", encoding="utf-8"
        )
        assert _run(["--transcript", str(transcript)]).returncode == 0

    def test_missing_transcript_is_a_usage_error(self, tmp_path):
        result = _run(["--transcript", str(tmp_path / "nope.json")])
        assert result.returncode == 2

    def test_transcript_is_required(self):
        assert _run([]).returncode == 2

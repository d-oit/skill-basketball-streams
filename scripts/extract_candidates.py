#!/usr/bin/env python3
"""extract_candidates.py — turn an agent transcript into planner input.

Phase 1 of `live-stream-runtime-spec.md`. This is the seam between the
model-driven half of the runtime and the deterministic half.

Why the seam exists at all: the runtime agent is deliberately denied `edit` and
`bash` (`self-improve.yml` and `runtime-daily.yml` both rely on that), so it
**cannot write `.tmp/candidates.json` itself**. The transcript is the only
channel it has, which makes the extraction contract a security-relevant
boundary rather than a parsing convenience. It is therefore enforced here, in
code with tests, instead of being assumed of the model.

Contract, deliberately narrow:

* The transcript may be the rich shape `{"transcripts": [{"output": "..."}]}`,
  the flat `{"<id>": "..."}` shape, an `opencode run --format json` event
  stream, or plain text. Text is collected by walking the document, so a change
  in the event envelope does not silently produce zero candidates.
* Candidates arrive in a fenced ```` ```json ```` block containing either a list
  of objects or an object with a `candidates` list.
* Optional `source_leads` URLs in that same block are written to a separate
  artifact; they are source-learning input and never calendar candidates.
* A candidate is accepted only with a non-empty `league`, exactly two `teams`
  (a list, or an `"A vs B"` string) and a parseable `start`. Link, access and
  validation metadata is preserved for the planner's final eligibility gate;
  extraction never turns missing proof into a claim. Anything malformed is
  reported by index, so a bad emission is diagnosable rather than silent.

The output feeds `scripts/upsert_events.py`, which checks the carried evidence,
does the dedupe and assigns the state label. This script validates but never
decides whether missing evidence should count as free or live.

Usage:
    python3 scripts/extract_candidates.py --transcript .tmp/transcript.json --out .tmp/candidates.json
    python3 scripts/extract_candidates.py --transcript run.json --json

Exit codes:
    0  PASS — at least one usable candidate, or an explicit empty block
       (`{"candidates": []}`, the contract's "no games today")
    1  FAIL — no candidates and no explicit empty block (reported with the
       reason, never silent)
    2  USAGE — bad arguments or unreadable input
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

try:  # direct CLI execution: `python3 scripts/extract_candidates.py`
    from evidence import coerce_evidence, coerce_flag
    from source_evidence import normalise_handle, video_url
    from stream_links import normalise_links
    from upsert_events import game_key as build_game_key, parse_dt
except ImportError:  # imported as a package module, e.g. scripts.extract_candidates
    from scripts.evidence import coerce_evidence, coerce_flag  # type: ignore
    from scripts.source_evidence import normalise_handle, video_url  # type: ignore
    from scripts.stream_links import normalise_links  # type: ignore
    from scripts.upsert_events import game_key as build_game_key, parse_dt  # type: ignore

FENCED_BLOCK = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)
# Envelope keys that hold model output. Everything else is walked structurally.
TEXT_KEYS = ("output", "text", "content", "message", "result", "reasoning")
STATE_VERIFIED = "VERIFIED"
STATE_UNVERIFIED = "UNVERIFIED"


def _collect(node: object, into: list[str], *, only_text_keys: bool) -> None:
    """Walk a transcript, collecting model output.

    In `only_text_keys` mode only values under a known output key count. In
    fallback mode *every* string counts — including envelope noise such as an
    event's `"type": "message"`. That noise is harmless because a candidate
    still has to survive `normalise_candidate`, and because returning nothing is
    the failure mode that looks like "no games today".
    """
    if isinstance(node, str):
        if not only_text_keys:
            into.append(node)
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if key in TEXT_KEYS and isinstance(value, str):
                into.append(value)
            else:
                # **Descend either way.** The `elif not only_text_keys` this
                # replaces meant a non-`TEXT_KEYS` key was never walked in
                # `only_text_keys` mode — so the real opencode envelope
                # (`{"part": {"text": …}}`) yielded *nothing*, and extraction
                # only ever worked because the caller then fell back to
                # "every string leaf". That fallback is why 73,425 characters of
                # envelope noise were being scored as if they were the model's
                # answer. Measured on the degenerate transcript: model text
                # 0.986 unique tokens, whole envelope 0.638 — the same file.
                #
                # Recursing unconditionally is also *correct* rather than merely
                # broader: an output key can sit at any depth, and refusing to
                # look for it is what turned a fixable shape into noise.
                _collect(value, into, only_text_keys=only_text_keys)
        return
    if isinstance(node, list):
        for item in node:
            _collect(item, into, only_text_keys=only_text_keys)


def _decode_values(text: str) -> list[object] | None:
    """Decode one or more JSON values separated by whitespace.

    This replaces a `text.splitlines()` loop, and the replacement is not
    cosmetic: Python's `splitlines()` splits on more than `\\n`, including
    U+2028 LINE SEPARATOR. JSON allows that character *inside a string*, and the
    2026-10-13 `opencode` transcript contains 15 of them inside `webfetch`
    results. Line splitting therefore cut valid events in half, every line
    after the first fragment failed to parse, and the whole stream fell back to
    raw text — so a correct `{"candidates": []}` answer was unreadable.
    `JSONDecoder.raw_decode` walks the values themselves and does not care what
    whitespace separates them.

    Every non-whitespace character must belong to a value. A file that merely
    starts with valid JSON and then becomes prose still returns `None`, so a
    partial decode cannot look like a complete candidate list.
    """
    decoder = json.JSONDecoder()
    values: list[object] = []
    pos = 0
    length = len(text)
    while pos < length:
        while pos < length and text[pos] in " \t\r\n":
            pos += 1
        if pos >= length:
            break
        try:
            value, end = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            return None
        values.append(value)
        pos = end
    return values or None


def _decode_jsonl(text: str) -> object | None:
    """`text` decoded as JSON — one document, else one or more values.

    Returns the **document**, not a list wrapper, and `None` when the text is not
    JSON in either shape. `json_blocks` already knows how to read a bare
    top-level document, so wrapping a single-document transcript in a list hands
    the collector a one-element list and flattens its candidate objects to bare
    strings — the same zero-candidate outcome, from the other direction.

    The whole document is tried **first**, because a single-document transcript
    is also "text". The multi-value case is delegated to `_decode_values`; see
    there for why `splitlines()` was the wrong separator.
    """
    stripped = text.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    return _decode_values(stripped)




def transcript_text(payload: object) -> str:
    """All model-output text in a transcript, in document order.

    Prefers known output keys, then falls back to every string leaf. The fallback
    exists because the envelope is a third-party format that can change without
    notice, and returning nothing is a silent zero-candidate run — the failure
    mode most likely to look like "no games today".

    **A JSONL event stream is decoded before anything else.** `opencode run
    --format json` writes one JSON event per line, and the pipeline `tee`s that
    stdout verbatim to `.tmp/transcript.json`. Handed the raw text, the escape
    sequences inside each event's `text` field survive into the fenced block, so
    the agent's own `{"candidates": …}` reached `json.loads` with literal
    backslashes and the block was dropped — a run that emitted exactly the right
    answer reported *no usable candidates*.

    So the *shape* of the file, not its content, decided whether the planner
    worked at all. The line-by-line parse is tried first and falls back to the
    previous behaviour, so a single-document transcript is unaffected.
    """
    if isinstance(payload, str):
        # A *single* JSON document is already the answer, and `json_blocks`
        # reads it directly. Walking it would flatten each candidate object to
        # its bare string leaves and leave nothing to parse, so it is
        # re-serialised untouched.
        stripped = payload.strip()
        if stripped.startswith(("{", "[")):
            try:
                return json.dumps(json.loads(stripped), ensure_ascii=False)
            except json.JSONDecodeError:
                pass
        decoded = _decode_jsonl(payload)
        if decoded is not None:
            # An event stream. Recurse so the collector reads the `text` leaves,
            # which is where the fenced block lives — re-serialising *this*
            # would bury the block inside escaped JSON and lose it again.
            return transcript_text(decoded)
        return payload
    chunks: list[str] = []
    _collect(payload, chunks, only_text_keys=True)
    if not chunks:
        _collect(payload, chunks, only_text_keys=False)
    return "\n".join(chunk for chunk in chunks if chunk)


def text_chunks(payload: object) -> list[str]:
    """Every chunk of transcript text **separately**, in document order.

    `transcript_text` joins the chunks, which is right for a human-readable
    summary and wrong for parsing: a fenced block that *opens* in one chunk and
    *closes* in another is not a block the model wrote. The real daily run hit
    exactly that — a `webfetch` result quoted page source containing a bare
    ` ``` ` opener, and the model's own ` ```json ` block supplied the closing
    fence. The concatenated text therefore held one fence spanning 47 KB of page
    source, the block was swallowed, and a correct run reported "no-block".

    Chunks are parsed one at a time so a fence cannot pair across a boundary.
    The shapes that worked before are preserved: a single JSON document is one
    chunk (splitting it would defeat the bare-document path in `json_blocks`),
    and a plain-text transcript is one chunk.
    """
    if isinstance(payload, str):
        stripped = payload.strip()
        if stripped.startswith(("{", "[")):
            try:
                json.loads(stripped)
                return [payload]
            except json.JSONDecodeError:
                pass
        decoded = _decode_jsonl(payload)
        if decoded is None:
            return [payload] if payload else []
        return text_chunks(decoded)
    chunks: list[str] = []
    _collect(payload, chunks, only_text_keys=True)
    if not chunks:
        _collect(payload, chunks, only_text_keys=False)
    return [chunk for chunk in chunks if chunk]


def model_text_chunks(payload: object) -> list[str]:
    """The model's own `part.text` messages, one chunk each.

    A `tool_use` part's `output` is the *tool's* answer — the harness reporting
    back — and is deliberately excluded. Only a `text`-type part is where the
    model speaks, which is also the only place its Step 7 block can legitimately
    appear.
    """
    decoded = _decode_jsonl(payload) if isinstance(payload, str) else payload
    if decoded is None:
        return []
    parts: list[object] = decoded if isinstance(decoded, list) else [decoded]
    chunks: list[str] = []
    for node in parts:
        if not isinstance(node, dict):
            continue
        part = node.get("part")
        if not isinstance(part, dict) or part.get("type") != "text":
            continue
        value = part.get("text")
        if isinstance(value, str) and value:
            chunks.append(value)
    return chunks


def transcript_blocks(payload: object) -> list[object]:
    """Fenced/bare JSON blocks, with the model's own text tried first.

    Two guards, both learned from real runs:

    * **Model text before everything else.** A tool result may quote arbitrary
      page source, including fences; only the model can *answer*. If its own
      text yields a block, that is the answer.
    * **One chunk at a time.** See `text_chunks`: joining lets a stray opening
      fence in a tool result swallow the model's real block.

    Falls back to the joined transcript so the shapes that worked before — a
    single document, a bare fence, a flat `{"transcripts": ...}` envelope — keep
    working.
    """
    for chunks in (model_text_chunks(payload), text_chunks(payload)):
        parsed: list[object] = []
        for chunk in chunks:
            parsed.extend(json_blocks(chunk))
        if parsed:
            return parsed
    return json_blocks(transcript_text(payload))


def json_blocks(text: str) -> list[object]:
    """Parse every fenced JSON block, plus a bare top-level JSON document."""
    parsed: list[object] = []
    for match in FENCED_BLOCK.finditer(text or ""):
        body = match.group(1).strip()
        if not body:
            continue
        try:
            parsed.append(json.loads(body))
        except json.JSONDecodeError:
            continue
    if not parsed and (text or "").strip():
        try:
            parsed.append(json.loads(text.strip()))
        except json.JSONDecodeError:
            pass
    return parsed


def candidate_objects(payload: object) -> list[dict]:
    """Pull candidate objects out of a parsed JSON block."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("candidates", "streams", "games", "rows"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        # A single candidate emitted on its own is still a candidate.
        if payload.get("league") and payload.get("start"):
            return [payload]
    return []


def publisher_handle(row: dict) -> str | None:
    """Carry the declared YouTube identity to source approval, unchanged.

    This binding is a necessary *claim*, never proof of ownership. The provider
    must subsequently identify this handle and its pinned channel ID for this
    exact video. An unidentified watch URL stays unbound; a title or a channel
    URL's author field cannot stand in for the explicit handle. Conflicting
    structured handles are rejected rather than choosing a convenient one.
    """
    target = video_url(row.get("directLink") or row.get("url"))
    if target is None:
        return None
    def parsed(value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            return ""
        return normalise_handle(value) if normalise_handle(value) else "invalid"
    stated = {value for value in (
        parsed(row.get("channel_handle")), parsed(row.get("channelHandle")),
        parsed(row.get("youtube_handle")),
    ) if value}
    if "invalid" in stated or len(stated) != 1:
        return None
    handle = next(iter(stated), "")
    return handle if handle and (target[0] == "video" or handle == target[1]) else None


def extract_source_leads(payload: object) -> list[dict]:
    """Read proposed source URLs from the model block for later quarantine.

    Source leads are deliberately separate from calendar candidates: their only
    downstream use is the append-only source-learning log, where unapproved
    domains and YouTube channels remain quarantined.
    """
    leads: list[dict] = []
    seen: set[str] = set()
    for block in transcript_blocks(payload):
        if not isinstance(block, dict):
            continue
        rows = block.get("source_leads")
        if not isinstance(rows, list):
            continue
        for raw in rows:
            if isinstance(raw, str):
                raw = {"url": raw}
            if not isinstance(raw, dict):
                continue
            url = str(raw.get("url") or "").strip()
            try:
                parsed = urlparse(url)
            except ValueError:
                continue
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                continue
            if url in seen:
                continue
            seen.add(url)
            lead = {"url": url}
            for key in ("name", "league", "reason"):
                value = str(raw.get(key) or "").strip()
                if value:
                    lead[key] = value
            handle = publisher_handle(raw)
            if handle:
                lead["channel_handle"] = handle
            leads.append(lead)
    return leads


def has_explicit_empty_result(payload: object) -> bool:
    """True when the model emitted a block that says "no games today".

    The runtime prompt requires exactly `{"candidates": [], "source_leads": []}`
    when nothing was found, and says why: "a missing block is what a failed run
    looks like". The extractor nevertheless exited 1 for the explicit empty
    block, so the 2026-10-13 run — which had done exactly what it was told —
    reddened the whole job and never reached the planner. An explicit empty list
    is an answer; a transcript with no block at all is still a failure, and a
    block whose candidates were all *rejected* is still a failure (the rejection
    lines name why).
    """
    for block in transcript_blocks(payload):
        if isinstance(block, dict) and block.get("candidates") == []:
            return True
        if isinstance(block, list) and not block:
            return True
    return False


def normalise_candidate(raw: dict) -> dict:
    """Validate and normalise one candidate. Raises ValueError with the reason."""
    league = str(raw.get("league") or "").strip()
    if not league:
        raise ValueError("missing 'league'")

    teams = raw.get("teams")
    if isinstance(teams, str):
        teams = [part.strip() for part in teams.split(" vs ") if part.strip()]
    if isinstance(teams, list):
        teams = [str(part).strip() for part in teams if str(part).strip()]
    else:
        teams = []
    if len(teams) != 2:
        raise ValueError(
            f"expected exactly two teams, got {teams or raw.get('teams')!r}"
        )

    start = str(raw.get("start") or raw.get("startTime") or "").strip()
    if parse_dt(start) is None:
        raise ValueError(f"unparseable start {start!r}")

    state = str(raw.get("state") or STATE_UNVERIFIED).strip().upper()
    if state not in (STATE_VERIFIED, STATE_UNVERIFIED):
        # `WRONG` is an audit verdict, never something a run may assert about a
        # game it is proposing. A model emitting it would be overwriting the one
        # label a human is supposed to trust.
        raise ValueError(
            f"state {state!r} is not proposable (only VERIFIED/UNVERIFIED)"
        )

    summary = str(raw.get("summary") or "").strip()
    if not summary:
        summary = f"{league}: {' vs '.join(teams)}"

    candidate = {
        "league": league,
        "teams": teams,
        "start": start,
        "state": state,
        "summary": summary,
        "game_key": str(raw.get("game_key") or "") or build_game_key(league, teams, start),
        "url": str(raw.get("url") or ""),
        "backend": str(raw.get("backend") or ""),
    }
    end = str(raw.get("end") or raw.get("endTime") or "").strip()
    if end:
        candidate["end"] = end
    if raw.get("league_color_id"):
        candidate["league_color_id"] = str(raw["league_color_id"])
    # Carried through, never invented. Phase 3 audits against these: a missing
    # flag means INCONCLUSIVE and an explicit `false` means WRONG, so a default
    # here would be a verdict about a broadcast nobody observed. This whitelist
    # used to drop them, which is why the audit could never get past "no
    # evidence recorded" no matter what the agent emitted.
    evidence = coerce_evidence(raw)
    if evidence:
        candidate["evidence"] = evidence
    # These are the exact fields the write planner requires for eligibility.
    # The old allowlist retained only booleans, silently dropping the URL and
    # source evidence needed to check those booleans before a calendar write.
    candidate.update(normalise_links(raw))
    # Source approval later requires this exact-video identity binding. It was
    # dropped here, so even a correctly supplied handle could reach neither the
    # German observer nor the approver. Preserve the claim without promoting it
    # to ownership: only the fetched public player can establish the publisher.
    handle = publisher_handle(raw)
    if handle:
        candidate["channel_handle"] = handle
    # Live-now proof: the agent's Step 7 block sets `is_live_now: true` for a
    # broadcast that is on air at validation time. The planner uses it to allow
    # a start that is already in the past, so it must survive extraction like
    # the evidence flags do. Only an explicit true is carried; an absent, false
    # or unclear value never becomes a claim.
    if coerce_flag(raw.get("is_live_now")) is True:
        candidate["is_live_now"] = True
    return candidate


def extract(payload: object) -> tuple[list[dict], list[str]]:
    """Returns (accepted candidates, rejection reasons). Deduped by game_key."""
    accepted: list[dict] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for index, block in enumerate(transcript_blocks(payload)):
        for offset, raw in enumerate(candidate_objects(block)):
            label = f"block {index} item {offset}"
            try:
                candidate = normalise_candidate(raw)
            except ValueError as exc:
                rejected.append(f"{label}: {exc}")
                continue
            if candidate["game_key"] in seen:
                continue
            seen.add(candidate["game_key"])
            accepted.append(candidate)
    return accepted, rejected


# Thresholds for the degeneration signal, measured against real output — see
# `_token_diversity` for why they are where they are. Reported beside the verdict
# rather than instead of it, so a reader can disagree with the call.
DEGENERATION_DIVERSITY = 0.93  # near-unique tokens: random, not language
MIN_TOKENS_FOR_SIGNAL = 200
# Below this, there is no answer to judge: a run that emitted a word is not a run
# that emitted a contract miss, and the two need different responses.
MIN_ANSWER_CHARS = 200


def _token_diversity(text: str) -> float | None:
    """Share of tokens that are unique — the degeneration signal.

    The intuitive measure is the **opposite** one, and finding that out cost a
    round of wrong code. I assumed a collapsed model repeats itself, so I scored
    repeated 12-grams — and measured the real degenerate transcript at **0.6%**,
    because `reat` alternates with other fragments and no 12-gram repeats. A
    healthy markdown answer scored **83%**: tables genuinely *are* repetitive,
    with `|` and `---` everywhere.

    So the signal is not repetition but **randomness**. A model that has collapsed
    emits near-unique tokens, because what it produces is not language any more:

    | output | unique-token share | measured on |
    |---|---|---|
    | degenerate run | **0.986** | 39,289 chars of the 2026-09-29 transcript |
    | healthy answer | **0.787** | `tests/fixtures/agent_transcript_jsonl.txt` |
    | degenerate run | 0.006 repeated 12-grams | — the measure that failed |

    `None` for too-short output, because a short answer is not a random one and
    must not be judged on a statistic with no sample.
    """
    tokens = text.split()
    if len(tokens) < MIN_TOKENS_FOR_SIGNAL:
        return None
    return round(len(set(tokens)) / len(tokens), 3)



def _model_text(payload: object) -> str:
    """Only the model's **own prose**, with everything else removed.

    `transcript_text` deliberately returns every string leaf, because returning
    nothing is the failure mode that looks like "no games today". That is the
    right trade for *extraction* and the wrong one for *diagnosis*: the same walk
    also yields tool output, `part.id`, session ids and state hashes, and every
    token of a JSON tool result is unique. Measured on the degenerate transcript,
    diversity is **0.986** over the model's text and **0.646** over the collected
    envelope — the same file, so a diagnostic scored on the envelope reports
    "ordinary" for output that is nothing of the kind.

    So this takes only `part.text` of a `text`-type part, which is the one place
    the model speaks. A `tool_use` part's `output` is the *tool's* answer — the
    harness reporting back — and is excluded.

    The payload is decoded first, exactly as `transcript_text` does, so a raw
    string transcript reaches this as events rather than as one leaf.
    """
    chunks = model_text_chunks(payload)
    if chunks:
        return "\n".join(chunks)
    decoded = _decode_jsonl(payload) if isinstance(payload, str) else payload
    if decoded is None:
        return payload if isinstance(payload, str) else ""
    # A transcript with no `part` shape at all — the hand-written fixtures use
    # the flat `{"text": …}` form — falls back to the collector rather than
    # reporting "the model said nothing".
    fallback: list[str] = []
    _collect(decoded, fallback, only_text_keys=True)
    return "\n".join(chunk for chunk in fallback if chunk)

def diagnose(payload: object, *, text: str | None = None) -> dict[str, Any]:
    """What the agent actually did, in terms a human can act on.

    The failure this replaces reported one message for three different faults:

    * a **degenerate model** — tens of thousands of characters of near-random
      tokens and no answer. Blaming the output contract for this sends you to
      edit a contract the model never read, which is what happened here.
    * a **contract miss** — a normal, sensible answer with no fenced block. The
      contract *is* the thing to look at.
    * **a run that stopped early** — almost no output, which is neither of the
      above; there is nothing to extract and nothing to diagnose.

    Telling them apart costs one pass over the text and turns a mystery into a
    decision. Each verdict carries the evidence that produced it, so a reader does
    not have to take the classification on trust — the numbers are printed beside
    it, and `diversity` is the statistic the call rests on.
    """
    # Scored on the model's **own** text, never on the collected envelope. The
    # collector also returns `part.id`, session ids and state hashes — machine
    # tokens that are *all* unique, so including them dragged the real degenerate
    # transcript from 0.986 down to 0.638 and hid the signal entirely. Measured
    # both: model text 0.986, whole envelope 0.638, same file.
    model_text = _model_text(payload)
    stripped = (text if text is not None else transcript_text(payload)).strip()
    # The verdict is about what the *model* did, so the fence and the size come
    # from its own prose when there is any. The envelope contains tool results
    # too, and a quoted page can open a fence the model never wrote: scoring that
    # reported "no-block" for a run whose answer carried a complete block (the
    # 2026-10-18 daily run). When the payload has no `part` shape, the supplied
    # or collected text is all there is.
    evidence_text = model_text.strip() or stripped
    diversity = _token_diversity(model_text)
    has_fence = bool(FENCED_BLOCK.search(evidence_text))
    length = len(evidence_text)
    degenerate = diversity is not None and diversity >= DEGENERATION_DIVERSITY
    if degenerate:
        verdict = "degenerate"
        reason = (
            f"{diversity:.1%} of the model's tokens are unique - near-random, so "
            "it collapsed rather than answering and the contract was never "
            "reached. This is a MODEL fault, not a contract fault: see "
            "`python3 scripts/free_models.py --pinned` and change the pinned "
            "model in scripts/llm_model.py"
        )
    elif length < MIN_ANSWER_CHARS:
        verdict = "empty"
        reason = (
            f"the agent produced only {length} character(s) of output, so there "
            "is nothing to extract and nothing to diagnose. The run stopped "
            "before it answered"
        )
    elif has_fence:
        # A fence is present but yielded no candidate — a *shape* fault, and the
        # rejection lines above already name which rule refused it.
        verdict = "malformed-block"
        reason = (
            "a fenced block was present but produced no usable candidate; the "
            "rejection lines above say which rule refused it"
        )
    else:
        verdict = "no-block"
        reason = (
            f"the agent wrote {length} characters of ordinary prose and no fenced "
            "json block, so the contract in SKILL.md Step 7 was not followed"
        )
    return {
        "verdict": verdict,
        "reason": reason,
        "chars": length,
        "fence": has_fence,
        "diversity": diversity,
        # Enough to recognise the output without downloading the artifact. The
        # transcript is uploaded separately; a reader who needs all of it should
        # have to go and get it.
        "head": evidence_text[:200],
        "tail": evidence_text[-200:],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract candidate games from an agent transcript.",
    )
    parser.add_argument("--transcript", required=True, help="transcript JSON")
    parser.add_argument("--out", help="write {\"candidates\": [...]} here")
    parser.add_argument(
        "--source-leads-out",
        help="write model-reported source leads to this quarantine input file",
    )
    parser.add_argument(
        "--source-leads-only",
        action="store_true",
        help="extract source leads without requiring any calendar candidates",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    path = Path(args.transcript)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"FAIL: extract_candidates: {path}: file not found", file=sys.stderr)
        sys.exit(2)
    except OSError as exc:
        print(f"FAIL: extract_candidates: {path}: unreadable ({exc})", file=sys.stderr)
        sys.exit(2)

    try:
        payload: object = json.loads(text)
    except json.JSONDecodeError:
        # Plain-text transcripts are legitimate: `--format json` is an option,
        # not a guarantee.
        payload = text

    leads = extract_source_leads(payload)
    if args.source_leads_out:
        target = Path(args.source_leads_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"leads": leads}, indent=2) + "\n", encoding="utf-8"
        )
        print(f"OK: extract_candidates: wrote {len(leads)} source leads to {target}")
    if args.source_leads_only:
        if not args.source_leads_out:
            parser.error("--source-leads-only requires --source-leads-out")
        return

    candidates, rejected = extract(payload)

    for reason in rejected:
        print(f"WARN: extract_candidates: rejected {reason}", file=sys.stderr)

    if not candidates:
        # An explicit empty block is the contract's "no games today", not a
        # failure. It only passes when nothing was *rejected*: a block full of
        # malformed candidates must still red, and the rejection lines say why.
        if not rejected and has_explicit_empty_result(payload):
            if args.out:
                target = Path(args.out)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    json.dumps({"candidates": []}, indent=2) + "\n", encoding="utf-8"
                )
            print("OK: extract_candidates: explicit empty block - no games this run")
            if args.json:
                print(json.dumps({"candidates": [], "rejected": rejected}, indent=2))
            return
        # One message for three different faults sent every investigation to
        # the wrong place: a degenerate model was reported as a contract miss,
        # and the response was to edit a contract the model never read. So the
        # failure now says what the agent actually did, and names where the fault
        # is.
        report = diagnose(payload)
        print(
            f"FAIL: extract_candidates: no usable candidates "
            f"({len(rejected)} rejected) — {report['verdict']}",
            file=sys.stderr,
        )
        print(f"  {report['reason']}", file=sys.stderr)
        print(
            f"  observed: {report['chars']} chars, "
            f"fenced block: {'yes' if report['fence'] else 'no'}, "
            f"unique tokens: {report['diversity']}",
            file=sys.stderr,
        )
        if args.json:
            print(
                json.dumps(
                    {"candidates": [], "rejected": rejected, "diagnosis": report},
                    indent=2,
                )
            )
        else:
            print(f"  head: {report['head'][:160]!r}", file=sys.stderr)
            print(f"  tail: {report['tail'][-160:]!r}", file=sys.stderr)
        sys.exit(1)

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"candidates": candidates}, indent=2) + "\n", encoding="utf-8"
        )
        print(f"OK: extract_candidates: wrote {len(candidates)} candidates to {target}")
    else:
        print(
            f"OK: extract_candidates: {len(candidates)} candidates "
            f"({len(rejected)} rejected)"
        )

    if args.json:
        print(json.dumps({"candidates": candidates, "rejected": rejected}, indent=2))


if __name__ == "__main__":
    main()

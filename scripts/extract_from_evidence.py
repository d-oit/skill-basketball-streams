#!/usr/bin/env python3
"""extract_from_evidence.py — deterministic candidate extraction from phase-0 evidence.

Issue #147: the runtime previously depended on the OpenCode agent returning one
correctly fenced JSON block in its final transcript. If the agent timed out,
was cancelled, or returned prose without that exact block, no candidates were
extracted and the calendar pipeline could not proceed — even though phase-0
evidence had already been collected and persisted.

This module is the deterministic adapter. It reads `.tmp/phase0-evidence.json`
(the bot-blocked-surface pre-read recorded by `run_daily.py --evidence-out`)
and emits candidate-shaped records without invoking any LLM. The LLM may still
enrich or resolve ambiguous records, but its failure cannot discard candidates
already extracted here.

Strict eligibility rules preserved (never weakened):
  * exactly two teams, parsed from the video title — never guessed;
  * a parseable ISO-8601 start that is in the future (or is_live_now);
  * the title must not name a non-game format (press conference, highlights,
    draw, etc. — `scripts/game_content.py`);
  * the channel must be on the approved YouTube allow-list;
  * the URL must be an accepted YouTube live shape.

Ambiguous or incomplete records are emitted as rejected entries with stable
machine-readable reason codes. Nothing is guessed: no teams, no dates, no free
access claims, no stream URLs are invented.

For YouTube videos on approved channels, free access is grounded in the
platform itself (YouTube is free, no paywall) and the channel's approved
status, so those candidates stay UNVERIFIED and rely on the planner's
eligibility gate (`scripts/upsert_events.py`) for duplicate detection,
time-window validation, and future-timestamp checks. A Sporteurope row is
different: the official `Nur Gratis` + `Basketball` listing, the Scrim-rendered
event page, its exact start, and its rendered `UPCOMING`/`LIVE` status together
confirm free access and the live stream, so that candidate is VERIFIED.

Usage:
    python3 scripts/extract_from_evidence.py --evidence .tmp/phase0-evidence.json --out .tmp/candidates-deterministic.json
    python3 scripts/extract_from_evidence.py --evidence .tmp/phase0-evidence.json --json

Exit codes:
    0  PASS — extraction ran (zero candidates is a valid outcome)
    2  USAGE — bad arguments or unreadable input
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

try:  # direct CLI execution: `python3 scripts/extract_from_evidence.py`
    from game_content import not_a_game_reason
    from team_tokens import split_teams
    from youtube_live import (
        handle_of,
        is_allowed_handle,
        is_youtube_live_url,
        load_allowed_handles,
        parse_iso,
    )
    from upsert_events import game_key as build_game_key
except ImportError:  # imported as a package module, e.g. scripts.extract_from_evidence
    from scripts.game_content import not_a_game_reason  # type: ignore
    from scripts.team_tokens import split_teams  # type: ignore
    from scripts.youtube_live import (  # type: ignore
        handle_of,
        is_allowed_handle,
        is_youtube_live_url,
        load_allowed_handles,
        parse_iso,
    )
    from scripts.upsert_events import game_key as build_game_key  # type: ignore

# Stable machine-readable rejection reason codes (issue #147/#149).
REASON_NO_TEAMS = "rejected_no_two_teams"
REASON_NOT_A_GAME = "rejected_not_a_game"
REASON_NO_START = "rejected_no_scheduled_start"
REASON_START_PAST = "rejected_start_not_future"
REASON_NOT_LIVE = "rejected_not_live_broadcast"
REASON_CHANNEL_NOT_APPROVED = "rejected_channel_not_approved"
REASON_BAD_URL = "rejected_bad_url_shape"
REASON_NO_LEAGUE = "rejected_no_league"
REASON_SPORTEUROPE_UNVERIFIED = "rejected_sporteurope_unverified"
REASON_PROA_EXCLUDED = "rejected_proa_excluded"

# ProA 2026/27 is paid by policy; the Sporteurope free filter does not override
# it. ProB is different: it is admissible when the official Nur gratis filter
# lists that exact game and Scrim verified its event page.
PROA_LABEL_RE = re.compile(r"\bpro[\s-]*a\b", re.IGNORECASE)


# League inference from approved channel handles. A channel dedicated to one
# league is deterministic evidence of that league; a multi-league channel is
# not, and its videos are rejected with REASON_NO_LEAGUE rather than guessed.
HANDLE_LEAGUE_MAP = {
    "fiba": "FIBA",
    "basketballbundesliga": "BBL",
    "euroleague": "EuroLeague",
    "euroleaguewomen": "EuroLeague Women",
    "fiba3x3": "FIBA 3x3",
    "b.leagueinternational": "B.League",
    "superleaguebasketballm": "Super League Basketball",
    "wnbl": "WNBL",
    "romania.basketball": "LNBF",
    "basketballcl": "Basketball Champions League",
    "enbleague": "ENBL",
    "legabasket": "Lega Basket Serie A",
    "basketliga": "PGE Basket Liga",
    "eastasiasuperleague": "East Asia Super League",
    "dbblbasketball": "DBBL",
    "dynbasketball": "DBBL",
    "aycorpsports": "High School Basketball",
    "tampa2films": "",
    "skysportde": "",
}

# Some approved channels write a pairing without `vs`/`v`/`gegen`. Dyn's DBBL
# titles are `Team A - Team B (competition)`, and AYCORP suffixes its titles
# with `- Basketball 2026/27 - AYCORP SPORTS`. Both are channel-specific:
# splitting every ` - ` in every title would turn prose and highlight labels
# into fake pairings, so the normalization is keyed by handle and still
# requires exactly two non-empty halves.
HYPHEN_PAIRING_HANDLES = {"dynbasketball"}
AYCORP_SUFFIX_RE = re.compile(r"\s+-\s+Basketball\b.*$", re.IGNORECASE)
TRAILING_PAREN_RE = re.compile(r"\s*\([^()]*\)\s*$")
# `@legabasket` prefixes scheduled broadcasts with `🔴 LIVE |` and appends the
# round/sponsor block after another pipe:
# `🔴 LIVE | Napoli Basket - Virtus Bologna | 14ª Giornata SerieA SisalClub 26/27`.
# The wrapper is channel-specific; after removing it, only an exact two-half
# dash pairing is accepted, the same strict rule used for Dyn's titles.
LEGABASKET_LIVE_PREFIX_RE = re.compile(r"^\s*(?:🔴\s*)?LIVE\s*\|\s*", re.IGNORECASE)
# `@b.leagueinternational` marks each broadcast language or audio feed in a
# leading bracket: `[International sound] ALVARK TOKYO vs GUNMA CRANE THUNDERS`.
# The bracket is metadata, not part of the first club name.
B_LEAGUE_PREFIX_RE = re.compile(r"^\s*(?:\[[^\]]+\]\s*)+", re.IGNORECASE)


def teams_from_title(title: object, handle: str) -> list[str]:
    """Extract the two teams, honouring known channel title conventions.

    `split_teams` deliberately splits only explicit pairing words. These two
    approved channels use formats it cannot parse, so normalize those formats
    first and then apply the same exactly-two-teams rule. A tournament block
    such as `DAY 2 (Games 1-4)` has no team names and remains rejected.
    """
    text = str(title or "").strip()
    if handle == "aycorpsports":
        text = AYCORP_SUFFIX_RE.sub("", text).strip()
        return split_teams(text)
    if handle == "b.leagueinternational":
        text = B_LEAGUE_PREFIX_RE.sub("", text).strip()
        return split_teams(text)
    if handle == "legabasket":
        text = LEGABASKET_LIVE_PREFIX_RE.sub("", text).strip()
        pairing = text.split("|", 1)[0].strip()
        teams = split_teams(pairing)
        if len(teams) == 1:
            parts = [part.strip() for part in pairing.split(" - ") if part.strip()]
            if len(parts) == 2:
                return parts
        return teams

    teams = split_teams(text)
    if len(teams) == 1 and handle in HYPHEN_PAIRING_HANDLES:
        base = TRAILING_PAREN_RE.sub("", text).strip()
        parts = [part.strip() for part in base.split(" - ") if part.strip()]
        if len(parts) == 2:
            return parts
    return teams


def _reject(reason_code: str, detail: str, *, video: dict, channel: dict) -> dict:
    """A structured rejection record with provenance back to the source video."""
    return {
        "reason_code": reason_code,
        "reason": detail,
        "video_id": video.get("video_id", ""),
        "url": video.get("url", ""),
        "title": video.get("title", ""),
        "channel_handle": channel.get("handle", ""),
        "channel_id": channel.get("channel_id", ""),
    }


def _extract_youtube_video(
    video: dict,
    channel: dict,
    *,
    now: datetime,
    recorded_at: str,
    allowed_handles: tuple[str, ...],
) -> tuple[dict | None, dict | None]:
    """Returns (candidate, rejection). Exactly one is non-None.

    The gates are implemented directly rather than via `classify_stream`
    because phase-0 evidence uses `watch?v=` URLs (which carry no handle), and
    `classify_stream` applies a relevance check to handle-less URLs that
    rejects titles without an explicit basketball term. Phase-0 evidence
    already establishes channel approval — the video was discovered on an
    approved channel's own `/streams` tab — so the relevance question is
    settled by the channel, not the title.
    """
    url = str(video.get("url") or "").strip()
    title = str(video.get("title") or "").strip()
    handle = str(channel.get("handle") or "").strip().lstrip("@").lower()
    scheduled_start = video.get("scheduled_start")
    is_live_now = bool(video.get("is_live_now", False))

    # Gate 1: URL shape.
    if not is_youtube_live_url(url):
        return None, _reject(
            REASON_BAD_URL,
            "not a YouTube live URL (accepted: /@handle/live, /live/<id>, /watch?v=<id>)",
            video=video,
            channel=channel,
        )

    # Gate 2: approved channel. The phase-0 evidence records which channel
    # each video was discovered on, so this is checked against the channel's
    # handle, not the URL (watch?v= URLs carry no handle).
    if handle and not is_allowed_handle(f"https://www.youtube.com/@{handle}/live", allowed_handles):
        return None, _reject(
            REASON_CHANNEL_NOT_APPROVED,
            f"channel @{handle} is not on the approved YouTube allow-list",
            video=video,
            channel=channel,
        )

    # Gate 3: format — the title must not name a non-game format.
    not_game = not_a_game_reason(title)
    if not_game:
        return None, _reject(REASON_NOT_A_GAME, not_game, video=video, channel=channel)

    # Gate 4: live/upcoming status. A video with no scheduled start and not
    # live now is a regular upload, not a live broadcast.
    start_dt = parse_iso(scheduled_start)
    if not is_live_now and start_dt is None:
        return None, _reject(
            REASON_NO_START,
            "no scheduled start time and not live now — cannot prove future broadcast",
            video=video,
            channel=channel,
        )

    # Gate 5: the start must be in the future (or live now).
    if not is_live_now and start_dt is not None and start_dt <= now:
        return None, _reject(
            REASON_START_PAST,
            f"scheduled start {start_dt.isoformat()} is not greater than now {now.isoformat()}",
            video=video,
            channel=channel,
        )

    # Gate 6: exactly two teams from the title. Never guessed.
    teams = teams_from_title(title, handle)
    cleaned_teams: list[str] = []
    for team in teams:
        cleaned = team.split("|")[0].strip().rstrip(" |-–")
        if cleaned:
            cleaned_teams.append(cleaned)
    if len(cleaned_teams) != 2:
        return None, _reject(
            REASON_NO_TEAMS,
            f"expected exactly two teams parsed from title, got {cleaned_teams or title!r}",
            video=video,
            channel=channel,
        )

    # Gate 7: league inference from the channel handle.
    league = HANDLE_LEAGUE_MAP.get(handle, "")
    if not league:
        return None, _reject(
            REASON_NO_LEAGUE,
            f"channel @{handle} is multi-league; league cannot be determined deterministically",
            video=video,
            channel=channel,
        )

    # All gates passed. Build the candidate.
    start = scheduled_start or ""
    if is_live_now and not start:
        start = recorded_at
    game_key = build_game_key(league, cleaned_teams, start)
    channel_url = f"https://www.youtube.com/@{handle}" if handle else url

    candidate = {
        "league": league,
        "teams": cleaned_teams,
        "start": start,
        "state": "UNVERIFIED",
        "summary": f"{league}: {' vs '.join(cleaned_teams)}",
        "game_key": game_key,
        "directLink": url,
        "url": url,
        "sourceReference": channel_url,
        "access": "free",
        "validationTimestamp": recorded_at,
        "validationNotes": (
            f"Deterministic extraction from phase-0 evidence (recorded_at={recorded_at}). "
            f"YouTube video {video.get('video_id', '')!r} on approved channel @{handle}: "
            f"title={title!r}, scheduled_start={scheduled_start}, is_live_now={is_live_now}. "
            f"Free access grounded in YouTube platform + approved channel status. "
            f"Per-game free-access and territory checks still apply at the planner gate."
        ),
        "evidence": {
            "free_confirmed": True,
            "live_confirmed": True,
        },
        "channel_handle": f"@{handle}" if handle else "",
        "channel_id": str(channel.get("channel_id") or ""),
        "extraction_source": "deterministic_phase0",
    }
    if is_live_now:
        candidate["is_live_now"] = True
    return candidate, None


def extract_from_evidence(
    evidence: dict,
    *,
    now: datetime | None = None,
    root: Path | str | None = None,
) -> dict:
    """Extract candidates and rejections from a phase-0 evidence document.

    Returns a dict with:
      candidates: list of candidate records (planner input shape)
      rejected: list of structured rejection records
      source_leads: list of discovered-but-unapproved channel leads
      counts: summary counts for the decision report
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    recorded_at = str(evidence.get("recorded_at") or now.isoformat())
    allowed_handles = load_allowed_handles(root)

    candidates: list[dict] = []
    rejected: list[dict] = []
    source_leads: list[dict] = []
    seen_game_keys: set[str] = set()
    seen_channel_ids: set[str] = set()

    youtube = evidence.get("youtube") or {}
    channels = youtube.get("channels") or []

    for channel in channels:
        if not isinstance(channel, dict):
            continue
        handle = str(channel.get("handle") or "").strip().lstrip("@").lower()
        channel_id = str(channel.get("channel_id") or "").strip()
        videos = channel.get("videos") or []

        # Source lead detection: a channel not on the approved list is a
        # structured lead, deduplicated by stable channel ID (issue #149).
        if handle and not is_allowed_handle(f"https://www.youtube.com/@{handle}/live", allowed_handles):
            dedup_key = channel_id or handle
            if dedup_key not in seen_channel_ids:
                seen_channel_ids.add(dedup_key)
                source_leads.append({
                    "url": f"https://www.youtube.com/@{handle}",
                    "channel_handle": f"@{handle}",
                    "channel_id": channel_id,
                    "reason": "discovered in phase-0 evidence but not on approved allow-list",
                    "state": "DISCOVERED",
                })
            # Videos from unapproved channels are still processed for
            # rejection tracking, but cannot become candidates.

        for video in videos:
            if not isinstance(video, dict):
                continue
            candidate, rejection = _extract_youtube_video(
                video, channel, now=now, recorded_at=recorded_at,
                allowed_handles=allowed_handles,
            )
            if rejection is not None:
                rejected.append(rejection)
            elif candidate is not None:
                if candidate["game_key"] in seen_game_keys:
                    continue
                seen_game_keys.add(candidate["game_key"])
                candidates.append(candidate)

    # Sporteurope evidence: deterministic extraction for free basketball games.
    sporteurope = evidence.get("sporteurope") or {}
    for game in sporteurope.get("games") or []:
        if not isinstance(game, dict):
            continue
        title = str(game.get("title") or "").strip()
        url = str(game.get("url") or "").strip()
        scheduled_start = game.get("scheduled_start")
        is_live_now = bool(game.get("is_live_now", False))
        api_league = str(game.get("league") or "").strip()
        verification = sporteurope.get("verification") or {}
        verified_at = verification.get("verified_at") or recorded_at

        # Scrim is the free-access/page evidence for this row. A raw API row
        # without it is not a candidate, no matter what the filter said. The
        # page must also declare the exact event as UPCOMING or LIVE: a
        # rendered page alone does not prove the broadcast is still ahead.
        page_status = str(game.get("page_status") or "").strip().lower()
        if not (
            game.get("page_verified") is True
            and game.get("basketball_marker") is True
            and game.get("video_livestream_marker") is True
            and page_status in {"upcoming", "live"}
        ):
            rejected.append({
                "reason_code": REASON_SPORTEUROPE_UNVERIFIED,
                "reason": (
                    "Sporteurope row has no Scrim page verification for an "
                    "UPCOMING/LIVE event "
                    "(page_verified/basketball_marker/video_livestream_marker/"
                    "page_status)"
                ),
                "url": url,
                "title": title,
                "league": api_league,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue

        # ProA 2026/27 is paid by policy. This is a deliberate guard even
        # though the official free filter should not return a paid ProA game.
        if PROA_LABEL_RE.search(api_league):
            rejected.append({
                "reason_code": REASON_PROA_EXCLUDED,
                "reason": (
                    f"Sporteurope league {api_league!r} is ProA; ProA is paid "
                    "by the calendar's access policy"
                ),
                "url": url,
                "title": title,
                "league": api_league,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue

        not_game = not_a_game_reason(title)
        if not_game:
            rejected.append({
                "reason_code": REASON_NOT_A_GAME,
                "reason": not_game,
                "url": url,
                "title": title,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue

        teams = [t.split("|")[0].strip().rstrip(" |-–") for t in split_teams(title)]
        teams = [t for t in teams if t]
        if len(teams) != 2:
            rejected.append({
                "reason_code": REASON_NO_TEAMS,
                "reason": f"expected exactly two teams, got {teams or title!r}",
                "url": url,
                "title": title,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue

        start_dt = parse_iso(scheduled_start)
        if start_dt is None and not is_live_now:
            rejected.append({
                "reason_code": REASON_NO_START,
                "reason": "no parseable scheduled_start and not live now",
                "url": url,
                "title": title,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue
        if start_dt is not None and start_dt <= now and not is_live_now:
            rejected.append({
                "reason_code": REASON_START_PAST,
                "reason": f"scheduled start {start_dt.isoformat()} is not after now {now.isoformat()}",
                "url": url,
                "title": title,
                "channel_handle": "",
                "channel_id": "",
                "video_id": "",
            })
            continue

        start = scheduled_start or recorded_at
        league = "Sporteurope"
        game_key = build_game_key(league, teams, start)
        if game_key in seen_game_keys:
            continue
        seen_game_keys.add(game_key)
        candidates.append({
            "league": league,
            # The canonical title league stays "Sporteurope"; this machine field
            # preserves the API competition so the planner's ProB gate can see
            # the row without parsing validationNotes.
            "competition": api_league,
            "teams": teams,
            "start": start,
            "state": "VERIFIED",
            "summary": f"{league}: {' vs '.join(teams)}",
            "game_key": game_key,
            "directLink": url,
            "url": url,
            "sourceReference": game.get("sourceReference") or url,
            "access": "free",
            "validationTimestamp": recorded_at,
            "validationNotes": (
                f"Deterministic extraction from phase-0 Sporteurope evidence "
                f"(recorded_at={recorded_at}). Title={title!r}, "
                f"API league={api_league!r}, scheduled_start={scheduled_start}, "
                f"is_live_now={is_live_now}. Free access grounded in the "
                f"Sporteurope 'Nur gratis' filter; Scrim verified the event page "
                f"at {verified_at} with page_title="
                f"{game.get('page_title', '')!r}, Basketball and media markers, "
                f"and page_status={page_status!r} for the exact start. "
                f"Listing: {game.get('listingReference') or 'https://sporteurope.tv/livestreams'}."
            ),
            "evidence": {"free_confirmed": True, "live_confirmed": True},
            # Machine-readable Scrim markers, not prose: upsert_events requires
            # page_verified plus a sporteurope.tv sourceReference for any ProB
            # candidate, and page_status proves the exact event is still ahead.
            "page_verified": True,
            "page_status": page_status,
            "extraction_source": "deterministic_phase0",
        })
        if is_live_now:
            candidates[-1]["is_live_now"] = True

    return {
        "candidates": candidates,
        "rejected": rejected,
        "source_leads": source_leads,
        "counts": {
            "videos_discovered": sum(
                len(ch.get("videos") or []) for ch in channels if isinstance(ch, dict)
            ) + len(sporteurope.get("games") or []),
            "candidates_extracted": len(candidates),
            "rejected": len(rejected),
            "source_leads": len(source_leads),
            "rejected_by_reason": _count_by_reason(rejected),
        },
    }


def _count_by_reason(rejected: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rejected:
        code = str(row.get("reason_code") or "unknown")
        counts[code] = counts.get(code, 0) + 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic candidate extraction from phase-0 evidence.",
    )
    parser.add_argument("--evidence", required=True, help="phase-0 evidence JSON")
    parser.add_argument("--out", help="write {\"candidates\": [...], \"rejected\": [...]} here")
    parser.add_argument("--root", default=".", help="repo root for config/sources.json")
    parser.add_argument("--now", help="ISO-8601 override (for tests)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    path = Path(args.evidence)
    try:
        evidence = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"FAIL: extract_from_evidence: {path}: file not found", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: extract_from_evidence: {path}: {exc}", file=sys.stderr)
        return 2

    now = None
    if args.now:
        now = parse_iso(args.now)
        if now is None:
            print(f"FAIL: extract_from_evidence: --now {args.now!r} is not ISO-8601", file=sys.stderr)
            return 2

    result = extract_from_evidence(evidence, now=now, root=args.root)

    for row in result["rejected"]:
        print(
            f"WARN: extract_from_evidence: rejected {row['reason_code']}: "
            f"{row.get('title', '')!r} — {row['reason']}",
            file=sys.stderr,
        )

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({
                "candidates": result["candidates"],
                "rejected": result["rejected"],
                "source_leads": result["source_leads"],
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"OK: extract_from_evidence: wrote {len(result['candidates'])} candidates, "
            f"{len(result['rejected'])} rejected, {len(result['source_leads'])} source leads to {target}"
        )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        counts = result["counts"]
        print(
            f"OK: extract_from_evidence: {counts['videos_discovered']} discovered, "
            f"{counts['candidates_extracted']} candidates, "
            f"{counts['rejected']} rejected, "
            f"{counts['source_leads']} source leads"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

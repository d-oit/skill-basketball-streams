#!/usr/bin/env python3
"""league_watch.py — a cheap in-day discovery pass for the approved late channels.

Why this exists. The runtime runs **once** a day (`30 8 * * *`), and several
approved channels publish their scheduled broadcasts late: `@legabasket`
(LBA Serie A) and `@basketliga` (PGE Basket Liga) typically create the broadcast
placeholder 1–3 days before tip, but the time of day varies, while
`@dynbasketball` and `@aycorpsports` can announce a live game only hours before
it starts. Measured
2026-12-10: `@legabasket` published the playlist entry for Pallacanestro Varese
vs Maxima Roma (tip 2026-12-13 11:30 CET) at **16:34 UTC** — eight hours after
that morning's run. The next run was ~16 hours later, and an Italian Sunday game
tips at 11:30 CET, so the window closed before anything looked again. The event
could then never be created: once the game has been played, the live-only gate
rejects the placeholder permanently.

So this script is the second (and third) pair of eyes. It polls only the
channels flagged `"watch": true` in `config/youtube-live-queries.json` —
`@legabasket`, `@basketliga`, `@dynbasketball`, `@aycorpsports`, and
`@SkySportDE` through the `"basketball_nba"` title filter because Sky's channel
also carries football and other sports. It makes `urllib` fetches of RSS, `/streams` and up to
`--max-watch` watch pages per handle, no search API and no model call — and
answers one question:

    did anything appear since the state file was last written?

The workflow (`.github/workflows/league-watch.yml`) dispatches the full runtime
(`repository_dispatch: streams-refresh`, which `runtime-daily.yml` already
listens for) **only** when the answer is yes. A pass that finds nothing spends
two HTTP requests per handle and no LLM quota at all.

Two design rules, both learned in this repository:

1. **A poll that reached nothing is a failure, not a quiet day.** `discover()`
   swallows a fetch error and returns an empty video list, which is
   indistinguishable from "the channel published nothing" — the vacuous-green
   trap. `youtube_tab.discover(report=...)` records which surfaces actually
   answered, and this script fails when **no** channel answered on **any**
   surface. The state file is not written in that case either, so a transient
   network fault cannot become the new baseline and swallow the real row.
2. **New means the evidence changed, not the wording.** A row is new when the
   identity (`handle/video_id`) was never seen, when `scheduled_start` differs
   from what the state recorded, or when `is_live_now` flips. A retitled video
   is not news, and dispatching a full run for it would spend quota on nothing.
3. **A new upload is not a new broadcast.** These channels post highlights,
   interviews and full-game VODs, and `@basketliga` does it after every round.
   Only a row carrying `scheduled_start` or `is_live_now` can become a calendar
   event — the runtime's live-only gate rejects the rest before Check 1 — so
   only those rows are *actionable* and only they dispatch. Everything observed
   is still recorded (state + ledger); it just does not buy a model call. Without
   this split the pass would dispatch a full run per highlight reel, which is the
   expensive way to be thorough.
4. **A dispatched row stays pending until its runtime run succeeds.** The
   workflow reads recent `runtime-daily` `repository_dispatch` runs and passes
   them in (`--runtime-runs`). When the run for the last dispatch failed,
   cancelled, or never appeared, the still-actionable rows of that batch are
   offered again (`retried_rows`), so a failed runtime run does not leave a
   broadcast marked as seen forever. **The retry is bounded**: a batch that has
   already been dispatched `MAX_DISPATCH_ATTEMPTS` times is dropped instead of
   retried — an unbounded retry loop spends a full run's quota per pass to fail
   identically (measured 2026-12-24…26, eight consecutive timeouts).
5. **A multi-sport channel is filtered before it costs anything.**
   `@SkySportDE` carries football, tennis and other Sky sports beside its free
   basketball/NBA games; `@aycorpsports` also posts football and volleyball. A
   channel with `"watch_filter": "basketball_nba"`
   keeps only titles naming basketball, the NBA or an NBA team before watch-page
   enrichment and before the state/diff, so other sports neither spend the
   watch-page budget nor dispatch the runtime.

Usage:
    python3 scripts/league_watch.py \\
        --state .tmp/telemetry/league-watch-state.json \\
        --out .tmp/telemetry/league-watch-state.json \\
        --ledger .tmp/telemetry/candidates.jsonl \\
        --report .tmp/league-watch-report.json \\
        >> "$GITHUB_OUTPUT"

    # the decision against a recorded poll, without touching the network
    python3 scripts/league_watch.py --poll-json tests/fixtures/league-watch/poll.json \\
        --state baseline.json --out /tmp/state.json --dry-run

Streams:
    stdout  the `GITHUB_OUTPUT` payload and nothing else (`key=value` lines:
            `new_rows` — actionable rows to dispatch (new rows plus rows retried
            after a failed dispatch), the dispatch gate;
            `retried_rows` — how many of those came from a failed dispatch;
            `dropped_rows` — rows in batches dropped at the MAX_DISPATCH_ATTEMPTS
            retry ceiling (not dispatched, not re-offered);
            `observations` — new rows of any kind, recorded but not dispatched on;
            `videos` — every video the poll saw; `reason`).
            It is redirected with `>> "$GITHUB_OUTPUT"`, and GitHub's parser
            rejects a line without `=`, so a stray human line here would fail the
            step.
    stderr  the human-readable result (`OK: league_watch: …` / `FAIL: …`).

Exit codes:
    0  PASS — the channels were polled and the comparison produced an answer
       (`new_rows=0` is an answer, not a failure)
    1  FAIL — no watched channel answered on any surface, the config declares no
       watched channel, the state file exists but cannot be parsed, or a pending
       dispatch cannot be checked because `--runtime-runs` is missing. All three
       would otherwise read as "nothing new"
    2  USAGE — bad arguments
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # `python3 scripts/league_watch.py`
    from candidates import append_rows, normalise_row
    from game_content import not_a_game_reason
    from youtube_tab import discover
except ImportError:  # imported as a package module, e.g. scripts.league_watch
    from scripts.candidates import append_rows, normalise_row  # type: ignore[no-redef]
    from scripts.game_content import not_a_game_reason  # type: ignore[no-redef]
    from scripts.youtube_tab import discover  # type: ignore[no-redef]

DEFAULT_CONFIG = "config/youtube-live-queries.json"
# Upcoming/live `/streams` entries are enriched first; twelve covers a full
# round of `@basketliga` placeholders (11 upcoming at 2026-12-25) plus RSS.
DEFAULT_MAX_WATCH = 12
DEFAULT_RETENTION_DAYS = 14
STATE_VERSION = 1
# The backend name the ledger rows carry. A distinct name keeps this pass
# auditable next to `youtube-tab`/`exa` rows, so "where did this observation
# come from?" never needs the job log.
BACKEND = "league-watch"
# A dispatched run gets this long to appear before a missing run counts as a
# failed dispatch. GitHub normally creates the run within seconds.
DISPATCH_GRACE = timedelta(minutes=15)
# Slack between the pass timestamp and a run's created_at: the script's "now"
# is captured before the dispatch API call, and both clocks can round.
DISPATCH_MATCH_SLACK = timedelta(seconds=120)
# Maximum number of times one batch of rows is dispatched before it is dropped.
# Measured 2026-12-24…26: the runtime's "Run the skill" step timed out at the
# old 25-minute bound on eight consecutive runs, and every league-watch pass
# re-dispatched the same rows — each retry spending another 25+ minutes of LLM
# quota to fail the same way. Three attempts roughly covers one day of passes
# (12:30, 16:30, 20:30 UTC); after that the rows stay in the state's `videos`
# (so they are not re-dispatched as "new") but no further run is bought for
# them. A genuinely new evidence change — a different scheduled_start, a
# live-now flip — still dispatches as a fresh row through the normal diff.
MAX_DISPATCH_ATTEMPTS = 3
_PENDING_FIELDS = (
    "handle",
    "video_id",
    "key",
    "url",
    "title",
    "scheduled_start",
    "is_live_now",
)

# Title filter for a watched channel that carries several sports (Sky Sport,
# AYCORP Sports). It is deliberately narrower than `relevance.py`: Sky carries
# football, and relevance's club vocabulary includes Bayern, Barcelona, Madrid
# and Milano, which would let football titles through. Basketball/NBA words and
# NBA team names are enough for these channels; other sports drop before watch
# fetches.
BASKETBALL_NBA_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"[a-zäöüß]*basketball|basket|hoops|nba|🏀|"
    r"euro\s*-?\s*league|euro\s*-?\s*cup|fiba|ncaa|easycredit|dbbl|bbl|"
    r"hawks|celtics|nets|knicks|76ers|sixers|raptors|bulls|cavaliers|cavs|"
    r"pistons|pacers|bucks|hornets|heat|magic|wizards|nuggets|timberwolves|wolves|"
    r"thunder|trail\s*-?\s*blazers|blazers|jazz|warriors|clippers|lakers|suns|"
    r"kings|mavericks|mavs|rockets|grizzlies|pelicans|spurs"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)


class LeagueWatchError(RuntimeError):
    """A fault that must not be reported as "nothing new"."""


def is_basketball_nba_title(title: object) -> bool:
    """True when a title names basketball, the NBA or an NBA team.

    Empty text fails open: the watch page may still carry the real title, and
    dropping an unjudgeable row would lose a game silently.
    """
    text = str(title or "").strip()
    if not text:
        return True
    return bool(BASKETBALL_NBA_RE.search(text))


WATCH_FILTERS = {"basketball_nba": is_basketball_nba_title}


def watch_title_filter(name: object = None):
    """Resolve a channel's `watch_filter` name to a title predicate, or None."""
    if name is None or name == "":
        return None
    key = str(name).strip()
    predicate = WATCH_FILTERS.get(key)
    if predicate is None:
        raise LeagueWatchError(
            f"unknown watch_filter {name!r}; known: {', '.join(sorted(WATCH_FILTERS))}"
        )
    return predicate


def _now(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    raw = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_time(value: object) -> datetime | None:
    """An ISO-8601 value as UTC, or None when absent or unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _now(value)
    except ValueError:
        return None


def load_watch_channels(config: Path) -> list[dict]:
    """The channels flagged `"watch": true`, with their ids and optional filters.

    The flag lives on the channel entry itself rather than in a second list:
    `config/youtube-live-queries.json` is already the one registry of handles and
    channel ids, and a copy would drift (a channel re-added here and forgotten
    there sits in the watch pass for weeks). An optional `watch_filter` names a
    title predicate for a mixed-sports channel; an unknown name is a config
    fault, like an unreadable config or one that flags no channel at all.
    """
    try:
        payload = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LeagueWatchError(f"cannot read {config}: {type(exc).__name__}: {exc}") from exc
    entries = payload.get("channels") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise LeagueWatchError(f"{config} has no 'channels' list")
    watched: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("watch"):
            continue
        handle = str(entry.get("handle") or "").strip().lstrip("@").lower()
        if not handle:
            raise LeagueWatchError(f"{config}: a watched channel has no 'handle'")
        raw_filter = entry.get("watch_filter")
        watch_filter = None
        if raw_filter is not None:
            if not isinstance(raw_filter, str) or raw_filter.strip() not in WATCH_FILTERS:
                raise LeagueWatchError(
                    f"{config}: unknown watch_filter {raw_filter!r} for @{handle}; "
                    f"known: {', '.join(sorted(WATCH_FILTERS))}"
                )
            watch_filter = raw_filter.strip()
        row = {
            "handle": handle,
            "channel_id": str(entry.get("channel_id") or "").strip(),
        }
        if watch_filter:
            row["watch_filter"] = watch_filter
        watched.append(row)
    if not watched:
        raise LeagueWatchError(
            f"{config} flags no channel with '\"watch\": true' — nothing would be polled"
        )
    return watched


def poll(channels: list[dict], *, fetch=None, max_watch: int = DEFAULT_MAX_WATCH) -> dict:
    """Poll every watched channel once. Returns the same shape `--poll-json` reads.

    Degraded, never fatal per channel: one channel failing while another answers
    is a partial pass, and the state is still advanced for the rows that did
    arrive. `surfaces_ok` is what tells the caller whether the pass observed
    anything at all.
    """
    report: dict = {"channels": [], "errors": []}
    resolved = [
        (channel, watch_title_filter(channel.get("watch_filter")))
        for channel in channels
    ]
    for channel, title_filter in resolved:
        handle = channel["handle"]
        surfaces: dict = {}
        try:
            result = discover(
                handle,
                channel_id=channel.get("channel_id") or None,
                fetch=fetch,
                max_watch=max(0, max_watch),
                title_filter=title_filter,
                report=surfaces,
            )
        except Exception as exc:  # noqa: BLE001 - one channel must not end the pass
            report["errors"].append(f"{handle}: {type(exc).__name__}: {exc}")
            report["channels"].append(
                {"handle": handle, "videos": [], "surfaces": {"rss": False, "tab": False}}
            )
            continue
        report["channels"].append(
            {
                "handle": handle,
                "channel_id": result.get("channel_id") or "",
                "videos": list(result.get("videos") or []),
                "surfaces": {
                    "rss": bool(surfaces.get("rss")),
                    "tab": bool(surfaces.get("tab")),
                },
            }
        )
    report["surfaces_ok"] = any(
        channel["surfaces"]["rss"] or channel["surfaces"]["tab"]
        for channel in report["channels"]
    )
    return report


def load_poll(path: Path) -> dict:
    """A recorded poll, for the offline seam and for replaying a real one.

    Same shape `poll()` returns. Validated enough that a malformed file cannot
    read as an empty poll.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LeagueWatchError(f"cannot read {path}: {type(exc).__name__}: {exc}") from exc
    channels = payload.get("channels") if isinstance(payload, dict) else None
    if not isinstance(channels, list):
        raise LeagueWatchError(f"{path} has no 'channels' list")
    for channel in channels:
        if not isinstance(channel, dict) or not str(channel.get("handle") or "").strip():
            raise LeagueWatchError(f"{path}: every channel needs a 'handle'")
        if not isinstance(channel.get("videos", []), list):
            raise LeagueWatchError(f"{path}: 'videos' must be a list")
    payload.setdefault("surfaces_ok", True)
    payload.setdefault("errors", [])
    return payload


def video_rows(report: dict) -> list[dict]:
    """Flatten a poll into `{handle, video_id, url, title, scheduled_start, is_live_now}`.

    A video without an id or a URL cannot be compared or recorded, so it is
    skipped rather than stored as an identity-free row.
    """
    rows: list[dict] = []
    for channel in report.get("channels") or []:
        handle = str(channel.get("handle") or "").strip().lstrip("@").lower()
        for video in channel.get("videos") or []:
            if not isinstance(video, dict):
                continue
            video_id = str(video.get("video_id") or "").strip()
            url = str(video.get("url") or "").strip()
            if not video_id or not url:
                continue
            rows.append(
                {
                    "handle": handle,
                    "video_id": video_id,
                    "key": f"{handle}/{video_id}",
                    "url": url,
                    "title": str(video.get("title") or ""),
                    "scheduled_start": video.get("scheduled_start") or None,
                    "is_live_now": bool(video.get("is_live_now", False)),
                }
            )
    return rows


def load_state(path: Path) -> dict:
    """The previous state, or an empty one when the file does not exist yet.

    A *missing* state is a first run (every row is new, which is the honest
    answer). A state that exists but does not parse is a fault: treating it as
    empty would silently re-dispatch every pass, and treating it as "no news"
    would silently stop the pass from ever firing again.
    """
    if not path.is_file():
        return {"version": STATE_VERSION, "updated_at": None, "videos": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LeagueWatchError(
            f"{path} exists but cannot be parsed ({type(exc).__name__}: {exc}); "
            "refusing to treat a broken baseline as either empty or unchanged"
        ) from exc
    videos = payload.get("videos") if isinstance(payload, dict) else None
    if not isinstance(videos, dict):
        raise LeagueWatchError(f"{path} has no 'videos' object")
    return payload


def load_runtime_runs(path: Path) -> list[dict]:
    """Recent `runtime-daily` runs from the GitHub Actions runs API payload.

    The workflow writes the response of
    `.../actions/workflows/runtime-daily.yml/runs?event=repository_dispatch`
    here before the poll. Keeping the API call outside this script makes the
    outcome logic testable with a recorded list.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LeagueWatchError(f"cannot read {path}: {type(exc).__name__}: {exc}") from exc
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else payload
    if not isinstance(runs, list):
        raise LeagueWatchError(f"{path} has no 'workflow_runs' list")
    return [run for run in runs if isinstance(run, dict)]


def _run_status(run: dict) -> str:
    status = str(run.get("status") or "").strip().lower()
    if status:
        return status
    return "completed" if run.get("conclusion") is not None else "queued"


def dispatch_outcome(
    batch: dict | None,
    runs: list[dict] | None,
    *,
    now: datetime,
    grace: timedelta = DISPATCH_GRACE,
    slack: timedelta = DISPATCH_MATCH_SLACK,
) -> str:
    """Whether the runtime run dispatched for ``batch`` succeeded.

    Returns one of:
      ``none``    — there was no pending batch to check;
      ``success`` — a matching run completed green, so the rows are handled;
      ``pending`` — a matching run is queued/in progress, or no run is visible
                    yet inside the grace window;
      ``failed``  — every matching run completed non-green, or no matching run
                    appeared after the grace window, so the batch is retried.
    """
    if not batch:
        return "none"
    dispatched_at = _parse_time(batch.get("dispatched_at"))
    if dispatched_at is None:
        return "failed"
    horizon = dispatched_at - slack
    relevant: list[dict] = []
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        event = run.get("event")
        if event not in (None, "", "repository_dispatch"):
            continue
        created = _parse_time(run.get("created_at"))
        if created is None or created < horizon:
            continue
        relevant.append(run)
    if any(
        str(run.get("conclusion") or "").strip().lower() == "success"
        for run in relevant
    ):
        return "success"
    if any(_run_status(run) != "completed" for run in relevant):
        return "pending"
    if relevant:
        return "failed"
    if now - dispatched_at < grace:
        return "pending"
    return "failed"


def _pending_snapshot(row: dict) -> dict:
    return {field: row.get(field) for field in _PENDING_FIELDS}


def retryable_rows(batch: dict | None, rows: list[dict], *, now: datetime) -> list[dict]:
    """Rows from a failed batch that can still buy a run.

    The current poll is authoritative when it still lists the video. A video
    that has left the listing is retried only when its recorded start is still
    in the future: a broadcast that has ended (or is no longer live) is not
    worth another runtime run.
    """
    if not batch or not isinstance(batch.get("rows"), dict):
        return []
    by_key = {row["key"]: row for row in rows}
    retry: list[dict] = []
    for key, saved in batch["rows"].items():
        current = by_key.get(key)
        if current is not None:
            if actionable([current]):
                retry.append(current)
            continue
        if not isinstance(saved, dict):
            continue
        row = _pending_snapshot(saved)
        row["key"] = str(saved.get("key") or key)
        row["is_live_now"] = bool(saved.get("is_live_now"))
        start = _parse_time(row.get("scheduled_start"))
        if start is not None and start > now and not not_a_game_reason(row.get("title")):
            retry.append(row)
    return retry


def _unique_rows(*groups: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for group in groups:
        for row in group:
            key = row.get("key")
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
    return out


def _materially_new(previous: dict | None, current: dict) -> bool:
    """Whether this observation carries evidence the state did not already hold.

    Identity first: an unseen `handle/video_id` is new whatever it says. Then the
    two fields the runtime gates on: a placeholder that gains a `scheduled_start`
    (the exact LBA case — the row existed, the broadcast time did not) and a
    broadcast that goes live. Title-only churn is deliberately not news: a
    retitled video would otherwise dispatch a full run and spend quota for
    nothing, which is how a cheap pass becomes expensive.
    """
    if previous is None:
        return True
    if (previous.get("scheduled_start") or "") != (current.get("scheduled_start") or ""):
        return True
    return bool(previous.get("is_live_now")) != bool(current.get("is_live_now"))


def diff(state: dict, rows: list[dict]) -> list[dict]:
    """Rows whose evidence is not in `state`, in poll order."""
    known = state.get("videos") or {}
    return [row for row in rows if _materially_new(known.get(row["key"]), row)]


def actionable(rows: list[dict]) -> list[dict]:
    """The subset a calendar event could be made from.

    A row earns a dispatch only when it carries `scheduled_start` or
    `is_live_now` and its title names a game. Everything else on these
    channels is a highlight, an interview, a press conference (`@basketliga`
    publishes one before every round) or an already-aired VOD: `@basketliga`
    posts one after every round, `@legabasket` posts reels all week. The
    runtime's live-only gate rejects all of them before Check 1, so dispatching
    on them spends a full model call to be told "not a live broadcast" — once
    per upload, for ever. They are still observed (state and ledger), because
    the recall denominator is about what the pipeline saw.
    """
    return [
        row
        for row in rows
        if (row.get("scheduled_start") or row.get("is_live_now"))
        and not not_a_game_reason(row.get("title"))
    ]


def merge_state(
    state: dict,
    rows: list[dict],
    *,
    now: datetime,
    retention_days: int = DEFAULT_RETENTION_DAYS,
) -> dict:
    """Fold this poll into the state, pruning entries older than the retention.

    `first_seen` is preserved: it is what tells a later reader how long a
    placeholder was visible before it became a scheduled broadcast. `last_seen`
    drives the prune, so the file stays small — it lives on the telemetry branch,
    which is append-only by accident and pruned on purpose everywhere else.
    """
    stamp = now.isoformat()
    merged: dict[str, dict] = {}
    previous = state.get("videos") or {}
    for row in rows:
        old = previous.get(row["key"]) or {}
        merged[row["key"]] = {
            "handle": row["handle"],
            "video_id": row["video_id"],
            "url": row["url"],
            "title": row["title"],
            "scheduled_start": row["scheduled_start"],
            "is_live_now": row["is_live_now"],
            "first_seen": old.get("first_seen") or stamp,
            "last_seen": stamp,
        }
    horizon = now - timedelta(days=max(0, retention_days))
    for key, entry in previous.items():
        if key in merged or not isinstance(entry, dict):
            continue
        seen = entry.get("last_seen")
        try:
            seen_at = _now(seen) if seen else None
        except ValueError:
            seen_at = None
        if seen_at is not None and seen_at >= horizon:
            merged[key] = entry
    return {
        "version": STATE_VERSION,
        "updated_at": stamp,
        "retention_days": max(0, retention_days),
        "videos": merged,
    }


def ledger_rows(rows: list[dict], *, run_id: str, ts: str) -> list[dict]:
    """Candidate-ledger rows for the observations this pass made.

    Recorded for the same reason every other discovery pass records: the recall
    denominator is the set of games the pipeline *observed*, and a row that only
    ever existed in a job log is an observation nobody can count. `disposition`
    is `unverifiable` because a channel tab proves a broadcast exists, not that
    it is free, live and the right game — that is Check 1–7's job downstream.
    """
    try:  # keeps `looks_live` in one place instead of a second guess here
        from run_daily import looks_live
    except ImportError:  # imported as a package module
        from scripts.run_daily import looks_live  # type: ignore[no-redef]

    out: list[dict] = []
    for row in rows:
        try:
            out.append(
                normalise_row(
                    {
                        "run_id": run_id,
                        "url": row["url"],
                        "title": row["title"],
                        "backend": BACKEND,
                        "query": "",
                        "live_signal": looks_live(row["url"], row["title"]),
                        "disposition": "unverifiable",
                        "state": "live" if row["is_live_now"] else "scheduled",
                        "first_seen_run": run_id,
                        "ts": ts,
                    },
                    ts=ts,
                    run_id=run_id,
                )
            )
        except ValueError:
            continue
    return out


def _output_safe(text: str) -> str:
    """A reason that survives `>> $GITHUB_OUTPUT` and a markdown table cell."""
    return " ".join(str(text).translate(str.maketrans({c: " " for c in '\n\r\t`"\'$\\|<>'})).split())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Poll the approved late channels between daily runs and "
        "report whether anything new appeared.",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG,
        help=f"channel registry with the 'watch' flags (default: {DEFAULT_CONFIG})",
    )
    parser.add_argument("--state", help="previous state JSON (absent = first run)")
    parser.add_argument("--out", help="where to write the updated state")
    parser.add_argument(
        "--ledger",
        help="candidate ledger (JSONL) to append this pass's observations to",
    )
    parser.add_argument("--report", help="write the poll report (JSON) to PATH")
    parser.add_argument(
        "--poll-json",
        help="use a recorded poll instead of the network (offline seam for tests "
        "and replays); same shape the poll produces",
    )
    parser.add_argument(
        "--runtime-runs",
        help="JSON file of recent runtime-daily runs (GitHub Actions runs API); "
        "used to decide whether a previous dispatch failed and must be retried",
    )
    parser.add_argument(
        "--max-watch",
        type=int,
        default=DEFAULT_MAX_WATCH,
        help=f"watch-page enrichments per handle, i.e. full scheduled starts "
        f"(default: {DEFAULT_MAX_WATCH})",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=DEFAULT_RETENTION_DAYS,
        help=f"drop state entries unseen for this many days "
        f"(default: {DEFAULT_RETENTION_DAYS})",
    )
    parser.add_argument("--now", help="ISO-8601 override (for tests)")
    parser.add_argument("--dry-run", action="store_true", help="do not write")
    args = parser.parse_args()

    try:
        moment = _now(args.now)
    except ValueError:
        print(f"FAIL: league_watch: --now is not ISO-8601: {args.now!r}", file=sys.stderr)
        sys.exit(2)

    try:
        if args.poll_json:
            report = load_poll(Path(args.poll_json))
        else:
            report = poll(
                load_watch_channels(Path(args.config)),
                max_watch=max(0, args.max_watch),
            )
        if not report.get("surfaces_ok"):
            causes = "; ".join(report.get("errors") or []) or "no surface answered"
            raise LeagueWatchError(
                "no watched channel answered on any surface "
                f"({causes}) — refusing to report that as 'nothing new'"
            )
        state = load_state(Path(args.state)) if args.state else {"videos": {}}
        rows = video_rows(report)
        fresh = diff(state, rows)
        fresh_triaged = actionable(fresh)
        pending_raw = state.get("pending_dispatches")
        pending = (
            [batch for batch in pending_raw if isinstance(batch, dict)]
            if isinstance(pending_raw, list)
            else []
        )
        runs: list[dict] | None = None
        if args.runtime_runs:
            runs = load_runtime_runs(Path(args.runtime_runs))
        elif pending:
            raise LeagueWatchError(
                "state has a pending dispatch, but no --runtime-runs file was "
                "given; refusing to guess whether the dispatched runtime run "
                "succeeded"
            )
        kept_pending: list[dict] = []
        retried: list[dict] = []
        retry_attempts = 0
        dropped_attempts: list[dict] = []
        for batch in pending:
            outcome = dispatch_outcome(batch, runs, now=moment)
            if outcome == "success":
                continue
            if outcome == "pending":
                kept_pending.append(batch)
                continue
            attempts = int(batch.get("attempts") or 1)
            if attempts >= MAX_DISPATCH_ATTEMPTS:
                # The retry ceiling: this batch has already bought N runs and
                # every one failed. Dropping it means the rows stay in `videos`
                # (merged by a previous pass) and are not re-dispatched — but
                # they are also not offered again, which is the point: an
                # unbounded retry loop spends quota to fail identically.
                dropped_attempts.append(batch)
                continue
            rows_to_retry = retryable_rows(batch, rows, now=moment)
            if rows_to_retry:
                retry_attempts = max(retry_attempts, attempts)
                retried.extend(rows_to_retry)
        triaged = _unique_rows(fresh_triaged, retried)
        pending_next = kept_pending
        if triaged:
            pending_next = kept_pending + [
                {
                    "dispatched_at": moment.isoformat(),
                    "attempts": retry_attempts + 1 if retry_attempts else 1,
                    "rows": {row["key"]: _pending_snapshot(row) for row in triaged},
                }
            ]
        updated = merge_state(
            state, rows, now=moment, retention_days=args.retention_days
        )
        if pending_next:
            updated["pending_dispatches"] = pending_next
    except LeagueWatchError as exc:
        print(f"FAIL: league_watch: {exc}", file=sys.stderr)
        sys.exit(1)

    run_id = f"league-watch-{moment.strftime('%Y-%m-%dT%H:%MZ')}"
    rows_for_ledger = ledger_rows(fresh, run_id=run_id, ts=moment.isoformat())
    written = 0
    if not args.dry_run:
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(updated, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        if args.ledger and rows_for_ledger:
            written = append_rows(rows_for_ledger, Path(args.ledger))

    detail = {
        "recorded_at": moment.isoformat(),
        "run_id": run_id,
        "new_rows": len(triaged),
        "retried_rows": len(retried),
        "dropped_rows": sum(
            len(batch.get("rows") or {}) for batch in dropped_attempts
        ),
        "observations": len(fresh),
        "videos": len(rows),
        "ledger_rows": written,
        "channels": [
            {
                "handle": channel.get("handle", ""),
                "videos": len(channel.get("videos") or []),
                "surfaces": channel.get("surfaces") or {},
            }
            for channel in report.get("channels") or []
        ],
        "errors": report.get("errors") or [],
        "new": [
            {
                "url": row["url"],
                "title": row["title"],
                "handle": row["handle"],
                "scheduled_start": row["scheduled_start"],
                "is_live_now": row["is_live_now"],
            }
            for row in triaged
        ],
        "pending_dispatches": [
            {
                "dispatched_at": batch.get("dispatched_at"),
                "attempts": batch.get("attempts"),
            }
            for batch in pending_next
        ],
    }
    if args.report and not args.dry_run:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(detail, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    channels = len(report.get("channels") or [])
    retry_note = (
        f" ({len(retried)} retried after a failed dispatch)" if retried else ""
    )
    drop_note = (
        f"; {len(dropped_attempts)} batch(es) dropped at the "
        f"{MAX_DISPATCH_ATTEMPTS}-attempt retry ceiling"
        if dropped_attempts
        else ""
    )
    reason = (
        f"{len(triaged)} broadcast(s) worth a run{retry_note}, "
        f"{len(fresh)} new row(s) seen, across {channels} watched channel(s); "
        f"{len(rows)} video(s) observed{drop_note}"
    )
    # stdout is the payload: exactly the lines `>> $GITHUB_OUTPUT` will consume.
    print(f"new_rows={len(triaged)}")
    print(f"retried_rows={len(retried)}")
    print(f"dropped_rows={sum(len(b.get('rows') or {}) for b in dropped_attempts)}")
    print(f"observations={len(fresh)}")
    print(f"videos={len(rows)}")
    print(f"reason={_output_safe(reason)}")
    for row in triaged:
        print(
            f"new: {row['handle']} — {row['title'] or row['url']}"
            f" (scheduled_start={row['scheduled_start'] or 'none'})",
            file=sys.stderr,
        )
    print(f"OK: league_watch: {reason}", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()

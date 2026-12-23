#!/usr/bin/env python3
"""audit_calendar.py — read-only audit of similar existing calendar entries.

List the calendar (or read a `calendar_io list` export), keep entries whose
start falls in the same forward window the planner uses (today through
today+10d), and group similar entries by the same pairing, league and time
rules as the planner. Nothing is deleted, patched or created: this script has
no calendar write path at all. A live read uses `EVENTS_LIST` only; pass
`--events` to audit an exported snapshot with no network or credentials.

For each event the report carries its state, start/end time and parsed stream
links. Each group also carries the union of its events' states, times and
links so a reader can compare two entries without opening them one by one.
`--markdown` prints the job-summary section the daily runtime appends from its
existing snapshot; `--json` and `--markdown` are mutually exclusive.

Usage:
    python3 scripts/calendar_io.py list --out .tmp/events.json
    python3 scripts/audit_calendar.py --events .tmp/events.json --now 2026-12-23T12:00:00Z
    python3 scripts/audit_calendar.py --events .tmp/events.json --json
    python3 scripts/audit_calendar.py --events .tmp/events.json --markdown
    python3 scripts/audit_calendar.py --now 2026-12-23T12:00:00Z --out .tmp/similar.json

Exit codes:
    0  PASS — a read-only report was produced (including zero similar groups)
    1  FAIL — the live calendar read failed
    2  USAGE — bad arguments or unreadable input
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:  # direct CLI execution: `python3 scripts/audit_calendar.py`
    from calendar_config import CalendarConfigError, get_calendar_id, get_window_days
    from calendar_io import (
        CalendarError,
        _window,
        list_events,
        parse_event,
        scope_arguments,
    )
    from stream_links import normalise_links
    from team_tokens import split_teams
    from upsert_events import entries_similar, parse_dt
    from verification import STATE_VERIFIED, normalise_state
except ImportError:  # imported as a package module, e.g. scripts.audit_calendar
    from scripts.calendar_config import (  # type: ignore[no-redef]
        CalendarConfigError,
        get_calendar_id,
        get_window_days,
    )
    from scripts.calendar_io import (  # type: ignore[no-redef]
        CalendarError,
        _window,
        list_events,
        parse_event,
        scope_arguments,
    )
    from scripts.stream_links import normalise_links  # type: ignore[no-redef]
    from scripts.team_tokens import split_teams  # type: ignore[no-redef]
    from scripts.upsert_events import entries_similar, parse_dt  # type: ignore[no-redef]
    from scripts.verification import (  # type: ignore[no-redef]
        STATE_VERIFIED,
        normalise_state,
    )

EVENT_KEYS = ("events", "items", "rows")


def _fail(message: str, code: int = 2) -> int:
    print(f"FAIL: audit_calendar: {message}", file=sys.stderr)
    return code


def _teams_from_raw(raw: dict) -> list[str]:
    value = raw.get("teams")
    if isinstance(value, list):
        parts = [str(part).strip() for part in value if str(part).strip()]
    elif isinstance(value, str):
        parts = split_teams(value)
    else:
        parts = []
    if len(parts) == 2:
        return parts
    team1, team2 = str(raw.get("team1") or "").strip(), str(raw.get("team2") or "").strip()
    return [team1, team2] if team1 and team2 else []


def normalise_event(raw: dict) -> dict | None:
    """`calendar_io.parse_event` plus fields an already-normalised export carries.

    `parse_event` is the single normaliser for stored events. A hand-built or
    `calendar_io list` row may carry `state`, `teams` or `links` directly without
    repeating the description block, so those fields are kept as a fallback;
    the description still wins when it has them.
    """
    if not isinstance(raw, dict):
        return None
    try:
        event = parse_event(raw)
    except ValueError:
        return None
    if not event.get("summary"):
        event["summary"] = str(raw.get("summary") or raw.get("title") or "")
    if not event.get("league"):
        event["league"] = str(raw.get("league") or raw.get("competition") or "")
    if not event.get("teams"):
        event["teams"] = _teams_from_raw(raw)
    if raw.get("state"):
        try:
            event["state"] = normalise_state(
                raw.get("state"), default=str(event.get("state") or STATE_VERIFIED)
            )
        except ValueError:
            pass
    if not event.get("links"):
        raw_links = raw.get("links") or raw.get("stream_links")
        if raw_links is None:
            raw_links = normalise_links(raw).get("direct_links")
        if raw_links:
            event["links"] = normalise_links({"direct_links": raw_links}).get(
                "direct_links"
            ) or []
    return event


def load_events(path: Path) -> list[dict]:
    """Read an events export (`events` / `items` / `rows` or a bare list)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{path}: file not found") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: unreadable ({exc})") from None
    if isinstance(payload, dict):
        for key in EVENT_KEYS:
            value = payload.get(key)
            if isinstance(value, list):
                payload = value
                break
        else:
            raise ValueError(
                f"{path}: expected a list or an object with one of "
                f"{', '.join(EVENT_KEYS)}"
            )
    if not isinstance(payload, list):
        raise ValueError(f"{path}: expected a list of events")
    return [row for row in payload if isinstance(row, dict)]


def _moment(value: object) -> datetime | None:
    moment = parse_dt(value)
    if moment is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def in_window(event: dict, start: datetime, end: datetime) -> bool:
    moment = _moment(event.get("start") or event.get("startTime"))
    return moment is not None and start <= moment < end


def _sort_key(event: dict) -> tuple:
    start = _moment(event.get("start") or event.get("startTime"))
    return (
        start or datetime.max.replace(tzinfo=timezone.utc),
        str(event.get("event_id") or event.get("id") or ""),
        str(event.get("start") or event.get("startTime") or ""),
    )


def event_view(event: dict) -> dict:
    """The report fields for one calendar entry, including its stream links."""
    links: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for entry in event.get("links") or []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url:
            continue
        source = str(entry.get("source") or "").strip()
        key = (source, url)
        if key not in seen:
            seen.add(key)
            links.append({"source": source, "url": url})
    return {
        "event_id": str(event.get("event_id") or event.get("id") or ""),
        "summary": str(event.get("summary") or ""),
        "state": str(event.get("state") or STATE_VERIFIED),
        "start": str(event.get("start") or event.get("startTime") or ""),
        "end": str(event.get("end") or event.get("endTime") or ""),
        "league": str(event.get("league") or ""),
        "teams": [str(team) for team in event.get("teams") or [] if str(team).strip()],
        "game_key": str(event.get("game_key") or ""),
        "stream_links": links,
    }


def find_similar_groups(events: list[dict]) -> list[list[dict]]:
    """Transitive groups of similar entries, in stable chronological order."""
    count = len(events)
    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left in range(count):
        for right in range(left + 1, count):
            if entries_similar(events[left], events[right]):
                left_root, right_root = find(left), find(right)
                if left_root != right_root:
                    parent[right_root] = left_root
    buckets: dict[int, list[dict]] = {}
    for index, event in enumerate(events):
        buckets.setdefault(find(index), []).append(event)
    groups = [
        sorted(rows, key=_sort_key) for rows in buckets.values() if len(rows) >= 2
    ]
    groups.sort(key=lambda rows: _sort_key(rows[0]))
    return groups


def build_audit(
    raw_events: list[dict],
    *,
    now: datetime,
    days: int = 10,
) -> dict:
    """Build the read-only report payload. Deterministic for a fixed `now`."""
    if days < 1:
        raise ValueError("days must be at least 1")
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    time_min, time_max = _window(days, now=now)
    start, end = _moment(time_min), _moment(time_max)
    assert start is not None and end is not None
    events = [
        event
        for event in (normalise_event(row) for row in raw_events)
        if event is not None
    ]
    active = sorted(
        (event for event in events if in_window(event, start, end)), key=_sort_key
    )
    groups = []
    for index, rows in enumerate(find_similar_groups(active), start=1):
        views = [event_view(event) for event in rows]
        states: list[str] = []
        stream_links: list[dict] = []
        seen_links: set[tuple[str, str]] = set()
        for view in views:
            if view["state"] not in states:
                states.append(view["state"])
            for link in view["stream_links"]:
                key = (link["source"], link["url"])
                if key not in seen_links:
                    seen_links.add(key)
                    stream_links.append(link)
        groups.append(
            {
                "group_id": index,
                "states": states,
                "times": [view["start"] for view in views],
                "stream_links": stream_links,
                "events": views,
            }
        )
    return {
        "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "read_only": True,
        "days": days,
        "time_min": time_min,
        "time_max": time_max,
        "events_scanned": len(events),
        "events_in_window": len(active),
        "groups_found": len(groups),
        "groups": groups,
    }


def _calendar_window_events(
    args: argparse.Namespace, time_min: str, time_max: str
) -> tuple[list[dict], str | None, int]:
    """Read the live calendar through the list-only tool. Never writes.

    Returns `(events, error, exit_code)`. Missing credentials and ambiguous
    scopes are usage errors (2); a failed calendar call is a read failure (1).
    """
    try:
        calendar_id = args.calendar_id or get_calendar_id()
    except CalendarConfigError as exc:
        return [], str(exc), 2
    if not calendar_id:
        return [], (
            "no calendar id (--calendar-id, BASKETBALL_CALENDAR_ID or "
            "config/calendar.json)"
        ), 2
    api_key = args.api_key or os.environ.get("COMPOSIO_API_KEY", "")
    user_id = args.user_id or os.environ.get("COMPOSIO_USER_ID", "")
    connected = args.connected_account_id or os.environ.get(
        "COMPOSIO_CONNECTED_ACCOUNT_ID", ""
    )
    if user_id and connected:
        return [], "pass --user-id or --connected-account-id, not both", 2
    if not api_key:
        return [], (
            "no Composio API key (--api-key or COMPOSIO_API_KEY); "
            "pass --events for an offline audit"
        ), 2
    if not (user_id or connected):
        return [], (
            "no account to read as (--user-id, --connected-account-id or the env vars)"
        ), 2
    try:
        events = list_events(
            api_key,
            scope_arguments(user_id, connected),
            calendar_id,
            time_min=time_min,
            time_max=time_max,
        )
    except CalendarError as exc:
        return [], str(exc), 1
    return events, None, 0


def _one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def render_markdown(payload: dict) -> str:
    """GitHub job-summary section for one audit payload."""
    lines = [
        "## Similar existing calendar entries (read-only audit)",
        "",
        (
            f"Read-only audit at `{payload.get('generated_at', '')}`: "
            f"**{payload.get('groups_found', 0)}** similar group(s) from "
            f"**{payload.get('events_in_window', 0)}** event(s) in "
            f"`[{payload.get('time_min', '')}, {payload.get('time_max', '')})`. "
            "No calendar entries were changed."
        ),
    ]
    groups = payload.get("groups") or []
    if not groups:
        lines += ["", "No similar existing entries found."]
        return "\n".join(lines) + "\n"
    for group in groups:
        events = group.get("events") or []
        lines += [
            "",
            f"### Group {group.get('group_id', '?')} — {len(events)} similar entries",
            "",
            f"- States: {', '.join(group.get('states') or []) or 'none'}",
        ]
        links = [
            str(link.get("url") or "").strip()
            for link in group.get("stream_links") or []
            if str(link.get("url") or "").strip()
        ]
        lines.append(f"- Stream links: {', '.join(links) if links else 'none'}")
        lines.append("")
        for event in events:
            event_links = [
                str(link.get("url") or "").strip()
                for link in event.get("stream_links") or []
                if str(link.get("url") or "").strip()
            ]
            summary = _one_line(event.get("summary")) or "(no summary)"
            state = _one_line(event.get("state")) or STATE_VERIFIED
            start = _one_line(event.get("start")) or "unknown time"
            event_id = _one_line(event.get("event_id")) or "unknown"
            link_text = ", ".join(event_links) if event_links else "none"
            lines.append(
                f"- **{state}** at `{start}` — {summary} "
                f"(`{event_id}`; stream links: {link_text})"
            )
    return "\n".join(lines) + "\n"


def _print_human(payload: dict) -> None:
    for group in payload["groups"]:
        print(
            f"GROUP {group['group_id']}: {len(group['events'])} similar entries "
            f"(states={', '.join(group['states'])})"
        )
        for event in group["events"]:
            links = ", ".join(link["url"] for link in event["stream_links"]) or "none"
            print(
                f"  {event['state']:10s} {event['start']} "
                f"[{event['event_id']}] {event['summary']!r} links: {links}"
            )
    print(
        f"OK: audit_calendar: {payload['groups_found']} similar group(s) from "
        f"{payload['events_in_window']} event(s) in "
        f"[{payload['time_min']}, {payload['time_max']}) — read-only, "
        "no calendar entries changed"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only audit of similar existing calendar entries."
    )
    parser.add_argument(
        "--events",
        "--existing",
        dest="events",
        type=Path,
        help="calendar_io list export; no network or credentials needed",
    )
    parser.add_argument(
        "--calendar-id",
        default=os.environ.get("BASKETBALL_CALENDAR_ID", ""),
    )
    parser.add_argument("--api-key", default=os.environ.get("COMPOSIO_API_KEY", ""))
    parser.add_argument("--user-id", default=os.environ.get("COMPOSIO_USER_ID", ""))
    parser.add_argument(
        "--connected-account-id",
        default=os.environ.get("COMPOSIO_CONNECTED_ACCOUNT_ID", ""),
    )
    parser.add_argument("--now", help="ISO-8601 timestamp override (for tests)")
    parser.add_argument(
        "--days",
        type=int,
        default=get_window_days(),
        help="forward window in days (default: 10 from config/calendar.json)",
    )
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    parser.add_argument("--dry-run", action="store_true", help="do not write --out")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print the report as JSON")
    output.add_argument(
        "--markdown", action="store_true", help="print a job-summary Markdown section"
    )
    args = parser.parse_args(argv)

    if args.days < 1:
        return _fail("--days must be at least 1")
    now = _moment(args.now) if args.now else datetime.now(timezone.utc)
    if args.now and now is None:
        return _fail(f"--now {args.now!r} is not a valid ISO-8601 timestamp")
    assert now is not None
    time_min, time_max = _window(args.days, now=now)

    if args.events is not None:
        try:
            raw_events = load_events(args.events)
        except ValueError as exc:
            return _fail(str(exc))
    else:
        raw_events, error, code = _calendar_window_events(args, time_min, time_max)
        if error is not None:
            return _fail(error, code)

    payload = build_audit(raw_events, now=now, days=args.days)
    if args.out and not args.dry_run:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        # stderr, so `--json` leaves stdout as the report payload alone.
        print(f"OK: audit_calendar: wrote {args.out}", file=sys.stderr)

    if args.json:
        print(json.dumps(payload, indent=2))
    elif args.markdown:
        print(render_markdown(payload), end="")
    else:
        _print_human(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

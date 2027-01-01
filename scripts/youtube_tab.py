#!/usr/bin/env python3
"""youtube_tab.py — keyless YouTube channel-tab discovery (stdlib only).

Why this exists: the Live-filter `results?search_query=` URLs the runtime
fetches return boilerplate to a non-JS client, so scheduled games on approved
league channels were invisible. Measured 2026-11-11: all 12 Live-filter URLs
returned boilerplate while 8 in-window ENBL games were scheduled on
`@ENBLeague` and none reached the calendar.

The channel's own surfaces ARE server-rendered, verified the same day:

* `@handle/streams` tab HTML carries every listed `"videoId":"..."` (30
  unique IDs for @ENBLeague, plain `urllib` GET, no JS) and, per lockup, the
  title and status badge (`Upcoming`, `LIVE`, or a duration for an aired VOD).
* `feeds/videos.xml?channel_id=...` (RSS) carries videoId + title + published
  for the 15 newest uploads — static XML any client can read.
* `watch?v=...` pages carry `liveBroadcastDetails` (`isLiveNow` plus an ISO
  `startTimestamp` for scheduled broadcasts) and the player title.

All three are plain GETs: no API key, no browser, stdlib only. The offline
slate's `scheduledStartTime` is a Unix epoch; the parser prefers the ISO
`startTimestamp` from `liveBroadcastDetails` and only falls back to the epoch.

What this module does NOT do: prove a game free. A discovered video is a
lead — the 7-check pipeline (and `classify_stream` in `youtube_live.py`)
still decides. Phase 0 rows built from this are `unverifiable` by
construction, like every other Phase 0 row.

Usage:
    python3 scripts/youtube_tab.py --handle enbleague --json
    python3 scripts/youtube_tab.py --all --no-watch --json
    python3 scripts/youtube_tab.py --handle legabasket --max-watch 4

Exit codes:
    0  at least one video discovered
    1  no video discovered (or every handle failed)
    2  USAGE — bad arguments
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

try:  # package-relative when imported as `scripts.youtube_tab`
    from .youtube_live import DEFAULT_ALLOWED_HANDLES, load_allowed_handles
except ImportError:  # direct execution
    from youtube_live import DEFAULT_ALLOWED_HANDLES, load_allowed_handles

USER_AGENT = "basketball-streams-runtime/1.0"
TIMEOUT_SECONDS = 20

STREAMS_URL = "https://www.youtube.com/@{handle}/streams"
RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"

# Channel IDs resolved live from each `@handle` page (`browseId`): the seven
# below on 2026-11-11, the three approved later on 2026-11-26. A handle missing
# here is resolved the same way at runtime (one extra GET); the map only saves
# that request for the handles this skill approves.
CHANNEL_IDS = {
    "fiba": "UCtInrnU3QbWqFGsdKT1GZtg",
    "basketballbundesliga": "UCg4YgrMEO4Y5hg9FJce6Jag",
    "euroleague": "UCGr3nR_XH9r6E5b09ZJAT9w",
    "basketballcl": "UCZUkv6tSC5OfX54gLgjV9aw",
    "tampa2films": "UCDH9pTsSYS2zJDd_Rr9xbWg",
    "enbleague": "UC4nW9T_6d6e4DKa4A9_3Ouw",
    "legabasket": "UCKuhExlRMWgfcaD__HtN1yw",
    "basketliga": "UCT3PGkIHb_jd6Nr8dmQGUMQ",
    "euroleaguewomen": "UChsN13M_uLLQQ8lFewoXxzA",
    "eastasiasuperleague": "UCE--r0UnH4KFVBtFVHN5jeA",
    "dynbasketball": "UCCZUPWzG8DALMNwAVy5OEZQ",
    "aycorpsports": "UCpJXOJYrJhXzgGcjL9Qdeiw",
    "skysportde": "UCuOwl-VgqBHOzR8hWnonBcA",
    "fiba3x3": "UC7LpyJP5fupiJu2CdzRQheg",
    "dbb_basketball": "UC0ujQTcvbRIYHvOegGmBW4g",
    "b.leagueinternational": "UCx4M7pOU3Yhq9VAxmEbe1Vg",
    "superleaguebasketballm": "UCAsCfBvGdjAxOzqGOcCxkzg",
    "wnbl": "UCBvJAIEjr5xjoG6uCHicGFA",
    "romania.basketball": "UCZDhK7aWMpa7SC5VufduE2Q",
    "teamehingenurspring": "UCKIo14vkTCVedOfRhmawW-A",
    "dtvbasketballkoeln": "UCTYnK1rV2CWtfyVPxJSnx_w",
    "heilbronnreds": "UC_RLwmdyALQeseX6fjz425Q",
    "pkf_titans_stuttgart": "UC3t_eyXZi5CrgEpjwzaJe4A",
    "sportbild-allesausserfussball": "UC3DNXmROomKGWEmnD6H8dwQ",
    "weltvideotv": "UCZMsvbAhhRblVGXmEXW8TSA",
}

BROWSE_ID_RE = re.compile(r'"browseId":"(UC[\w-]{22})"')
VIDEO_ID_RE = re.compile(r'"videoId":"([\w-]{11})"')
# The player title. Deliberately escape-aware: a title containing an escaped
# quote truncates under a plain `[^"]*` capture instead of failing loudly
# (the same lesson `render_ladder.py` documents for its own title pattern).
VIDEO_DETAILS_TITLE_RE = re.compile(
    r'"videoDetails"\s*:\s*\{[^}]*?"title"\s*:\s*"((?:[^"\\]|\\.)*)"'
)
LIVE_DETAILS_RE = re.compile(
    r'"liveBroadcastDetails"\s*:\s*\{\s*"isLiveNow"\s*:\s*(true|false)'
    r'(?:\s*,\s*"startTimestamp"\s*:\s*"([^"]*)")?'
)
SLATE_EPOCH_RE = re.compile(r'"scheduledStartTime"\s*:\s*"(\d{9,11})"')


def _unescape(value: str) -> str:
    return (
        value.replace('\\\\"', '"')
        .replace("\\\\/", "/")
        .replace("\\\\n", " ")
        .replace("\\\\\\\\", "\\\\")
        .strip()
    )


def fetch_text(url: str, *, timeout: float = TIMEOUT_SECONDS) -> str:
    """One plain GET. Raises — the caller names the failure, not this."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def resolve_channel_id(handle: str, *, fetch=None) -> str | None:
    """A handle's channel ID: the verified map first, the channel page after."""
    fetch = fetch_text if fetch is None else fetch
    cleaned = (handle or "").strip().lstrip("@").lower()
    if not cleaned:
        return None
    known = CHANNEL_IDS.get(cleaned)
    if known:
        return known
    try:
        page = fetch(f"https://www.youtube.com/@{cleaned}")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    match = BROWSE_ID_RE.search(page)
    return match.group(1) if match else None


def tab_video_ids(html: str) -> list[str]:
    """Every video ID the server-rendered `/streams` tab lists, in order."""
    return list(dict.fromkeys(VIDEO_ID_RE.findall(html or "")))


LOCKUP_SPLIT = '"lockupViewModel":'
LOCKUP_VIDEO_RE = re.compile(r"/vi/([\w-]{11})/")
LOCKUP_TITLE_RE = re.compile(
    r'"lockupMetadataViewModel"\s*:\s*\{\s*"title"\s*:\s*\{\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"'
)
LOCKUP_BADGE_RE = re.compile(
    r'"thumbnailBadgeViewModel"\s*:\s*\{\s*"text"\s*:\s*"([^"]*)"'
)


def _tab_status(badge: str) -> str:
    """`upcoming`, `live`, `aired` (a duration badge), or `unknown`."""
    label = (badge or "").strip().lower()
    if label == "upcoming" or label.startswith("scheduled"):
        return "upcoming"
    if label == "live" or label.startswith("live "):
        return "live"
    if re.fullmatch(r"\d+(?::\d{2}){1,2}", label):
        return "aired"
    return "unknown"


def tab_entries(html: str) -> list[dict]:
    """Each `/streams` tab entry: id, title, badge and parsed status.

    The server-rendered tab lists one `lockupViewModel` block per stream. The
    title lives in `lockupMetadataViewModel`, the status in
    `thumbnailBadgeViewModel` (`Upcoming` for a scheduled broadcast, `LIVE`
    for one on air, a duration such as `2:12:23` for an aired VOD). A page
    without lockup blocks falls back to plain `videoId`s with no metadata.
    """
    entries: list[dict] = []
    seen: set[str] = set()
    for block in (html or "").split(LOCKUP_SPLIT)[1:]:
        match = LOCKUP_VIDEO_RE.search(block)
        if not match or match.group(1) in seen:
            continue
        video_id = match.group(1)
        seen.add(video_id)
        title = LOCKUP_TITLE_RE.search(block)
        badge = LOCKUP_BADGE_RE.search(block)
        badge_text = (badge.group(1) if badge else "").strip()
        entries.append(
            {
                "video_id": video_id,
                "title": _unescape(title.group(1)) if title else "",
                "badge": badge_text,
                "status": _tab_status(badge_text),
            }
        )
    if entries:
        return entries
    return [
        {"video_id": video_id, "title": "", "badge": "", "status": "unknown"}
        for video_id in tab_video_ids(html or "")
    ]


def rss_entries(xml_text: str) -> list[dict]:
    """`(video_id, title, published)` for each RSS entry, newest first."""
    try:
        root = ET.fromstring(xml_text or "<feed/>")
    except ET.ParseError:
        return []
    namespaces = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
    }
    entries: list[dict] = []
    for entry in root.findall("atom:entry", namespaces):
        video_id = (entry.findtext("yt:videoId", namespaces=namespaces) or "").strip()
        if not video_id:
            continue
        entries.append(
            {
                "video_id": video_id,
                "title": (entry.findtext("atom:title", namespaces=namespaces) or "").strip(),
                "published": (
                    entry.findtext("atom:published", namespaces=namespaces) or ""
                ).strip(),
            }
        )
    return entries


def watch_info(html: str) -> dict:
    """Title, scheduled start and live flag from a server-rendered watch page.

    `scheduled_start` is the ISO `startTimestamp` when present, else the
    offline-slate epoch converted to UTC, else `None`. Aired VODs carry
    `isLiveNow: false` with no start — they are dated, not datable.
    """
    page = html or ""
    title = ""
    match = VIDEO_DETAILS_TITLE_RE.search(page)
    if match:
        title = _unescape(match.group(1))
    is_live_now = False
    scheduled: str | None = None
    details = LIVE_DETAILS_RE.search(page)
    if details:
        is_live_now = details.group(1) == "true"
        scheduled = details.group(2) or None
    if scheduled is None:
        epoch = SLATE_EPOCH_RE.search(page)
        if epoch:
            try:
                scheduled = datetime.fromtimestamp(
                    int(epoch.group(1)), tz=timezone.utc
                ).isoformat()
            except (ValueError, OverflowError, OSError):
                scheduled = None
    return {
        "title": title,
        "scheduled_start": scheduled,
        "is_live_now": is_live_now,
    }


def parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def discover(
    handle: str,
    *,
    channel_id: str | None = None,
    fetch=None,
    max_watch: int = 12,
    title_filter=None,
    now: datetime | None = None,
    report: dict | None = None,
) -> dict:
    """One channel's upcoming/live surface: RSS union `/streams` tab.

    The returned `videos` list keeps RSS-first order, then tab-only IDs. Watch
    enrichment is *prioritised* rather than first-come, because placeholders
    sit in the tab behind newest-upload highlights:

    1. `/streams` entries badged `Upcoming` or `LIVE` — the broadcasts a
       calendar event can come from;
    2. RSS entries (newest first) — catches a placeholder that reached the
       feed before the tab, and is the only source when the tab fetch failed;
    3. tab-only entries with no duration badge.

    Tab entries carrying a duration badge are already aired VODs: they get no
    watch fetch and stay without `scheduled_start`. Enrichment is capped at
    `max_watch` successful fetches (each costs a 1.3 MB fetch), and a failed
    enrichment keeps the ID with its RSS/tab title rather than dropping the
    lead.

    `title_filter`, when given, receives each candidate title before watch-page
    enrichment; a non-empty title it refuses removes the candidate, so a
    mixed-sports channel (Sky Sport) does not spend its watch-page budget on
    football or tennis. An empty title is kept and enriched (fail-open), so a
    broadcast whose feed title is missing can still be named by its watch page.

    `report`, when given, is filled with which surfaces actually answered
    (`{"rss": bool, "tab": bool, "channel_id": str}`). The return value cannot
    carry that distinction: a channel that published nothing and a channel whose
    fetches all failed both come back with `videos == []`, and a caller that
    reports the second as "nothing new" is the vacuous green this nuance exists
    to prevent. `league_watch.py` is that caller.
    """
    fetch = fetch_text if fetch is None else fetch
    cleaned = (handle or "").strip().lstrip("@").lower()
    resolved = channel_id or resolve_channel_id(cleaned, fetch=fetch)
    surfaces = {"rss": False, "tab": False, "channel_id": resolved or ""}

    def _emit_report() -> None:
        if report is not None:
            report.clear()
            report.update(surfaces)

    _emit_report()
    videos: list[dict] = []
    if not cleaned or not resolved:
        return {"handle": cleaned, "channel_id": resolved, "videos": videos}
    seen: set[str] = set()

    def _add(video_id: str, title: str = "", published: str = "") -> None:
        if not video_id or video_id in seen:
            return
        seen.add(video_id)
        videos.append(
            {
                "url": WATCH_URL.format(video_id=video_id),
                "video_id": video_id,
                "title": title,
                "published": published,
                "scheduled_start": None,
                "is_live_now": False,
            }
        )

    rss: list[dict] = []
    try:
        rss = rss_entries(fetch(RSS_URL.format(channel_id=resolved)))
        surfaces["rss"] = True
    except (urllib.error.URLError, OSError, ValueError):
        pass
    tab: list[dict] = []
    try:
        tab = tab_entries(fetch(STREAMS_URL.format(handle=cleaned)))
        surfaces["tab"] = True
    except (urllib.error.URLError, OSError, ValueError):
        pass

    rss_ids: set[str] = set()
    for entry in rss:
        rss_ids.add(entry["video_id"])
        _add(entry["video_id"], entry["title"], entry["published"])
    tab_by_id: dict[str, dict] = {}
    for entry in tab:
        tab_by_id.setdefault(entry["video_id"], entry)
        _add(entry["video_id"], entry["title"])
    for video in videos:
        entry = tab_by_id.get(video["video_id"])
        if entry and not video["title"]:
            video["title"] = entry["title"]

    if title_filter is not None:
        videos[:] = [
            video
            for video in videos
            if not video["title"] or title_filter(video["title"])
        ]

    queue: list[tuple[int, int, dict]] = []
    for index, video in enumerate(videos):
        entry = tab_by_id.get(video["video_id"])
        status = entry["status"] if entry else "unknown"
        if status in ("upcoming", "live"):
            queue.append((0, index, video))
        elif status == "aired":
            continue
        elif video["video_id"] in rss_ids:
            queue.append((1, index, video))
        else:
            queue.append((2, index, video))
    queue.sort(key=lambda item: (item[0], item[1]))

    enriched = 0
    for _, _, video in queue:
        if enriched >= max(0, max_watch):
            break
        try:
            info = watch_info(fetch(video["url"]))
        except (urllib.error.URLError, OSError, ValueError):
            continue
        enriched += 1
        if info["title"]:
            video["title"] = info["title"]
        video["scheduled_start"] = info["scheduled_start"]
        video["is_live_now"] = info["is_live_now"]
    _emit_report()
    return {"handle": cleaned, "channel_id": resolved, "videos": videos}


HANDLE_URL_RE = re.compile(
    r"youtube\.com/@([A-Za-z0-9_.-]+)", re.IGNORECASE
)
CHANNEL_URL_RE = re.compile(r"youtube\.com/channel/(UC[\w-]{22})", re.IGNORECASE)


def handles_from_urls(urls: list[str]) -> list[dict]:
    """Channel identities hidden in arbitrary result URLs: `@handle` paths
    and `/channel/UC...` links.

    A bare `watch?v=` URL names a video, not its channel, so it yields
    nothing here — resolving it would cost a 1.3 MB watch fetch per URL with
    no guarantee the channel is basketball. Those URLs still reach the ledger
    as leads; this only claims what the URL itself states.
    """
    found: list[dict] = []
    seen: set[str] = set()
    for url in urls or []:
        text = str(url or "")
        for handle in HANDLE_URL_RE.findall(text):
            key = f"@{handle.strip().lower()}"
            if key not in seen:
                seen.add(key)
                found.append({"handle": handle.strip().lower()})
        for channel_id in CHANNEL_URL_RE.findall(text):
            key = channel_id
            if key not in seen:
                seen.add(key)
                found.append({"channel_id": channel_id})
    return found


def discover_handles_from_urls(
    urls: list[str],
    *,
    known_handles: list[str] | None = None,
    known_ids: list[str] | None = None,
    fetch=None,
    max_watch: int = 0,
    max_new: int = 8,
) -> list[dict]:
    """Full tab+RSS discovery for channels search results merely mention.

    The approved-handle rung covers 7 channels; any other basketball channel
    (a club, a regional broadcaster, a league that rebranded) appears in
    search results only as a URL. This turns those URLs into the same video
    leads — bounded (`max_new` channels, `max_watch=0` posture like Phase 0)
    and degraded-never-fatal, because a discovery pass must not red a run.
    Approval still decides calendar use: these rows are leads until
    `approve_source.py` (live write) or a human promotes the host.
    """
    fetch = fetch_text if fetch is None else fetch
    known_h = {str(h or '').strip().lstrip('@').lower()
               for h in (known_handles or [])}
    known_c = {str(c or '').strip() for c in (known_ids or [])}
    found: list[dict] = []
    for identity in handles_from_urls(urls):
        if len(found) >= max(0, max_new):
            break
        handle = (identity.get("handle") or "").strip().lower()
        channel_id = (identity.get("channel_id") or "").strip()
        if handle and handle in known_h:
            continue
        if channel_id and channel_id in known_c:
            continue
        try:
            if handle:
                result = discover(handle, fetch=fetch, max_watch=max_watch)
            else:
                result = discover_by_id(channel_id, fetch=fetch,
                                        max_watch=max_watch)
        except (urllib.error.URLError, OSError, ValueError):
            continue
        if result["videos"]:
            found.append(result)
    return found


def discover_by_id(
    channel_id: str,
    *,
    fetch=None,
    max_watch: int = 0,
) -> dict:
    """RSS (+ watch enrichment) for a `/channel/UC...` URL with no handle.

    The `/streams` tab URL needs a handle, which such a URL does not state,
    so only the RSS feed (keyed by channel ID) is read. A failed RSS read is
    an empty result, not an error — discovery degrades, never fails.
    """
    fetch = fetch_text if fetch is None else fetch
    resolved = (channel_id or "").strip()
    videos: list[dict] = []
    if resolved:
        try:
            entries = rss_entries(fetch(RSS_URL.format(channel_id=resolved)))
        except (urllib.error.URLError, OSError, ValueError):
            entries = []
        for entry in entries:
            videos.append(
                {
                    "url": WATCH_URL.format(video_id=entry["video_id"]),
                    "video_id": entry["video_id"],
                    "title": entry["title"],
                    "published": entry["published"],
                    "scheduled_start": None,
                    "is_live_now": False,
                }
            )
        enriched = 0
        for video in videos:
            if enriched >= max(0, max_watch):
                break
            try:
                info = watch_info(fetch(video["url"]))
            except (urllib.error.URLError, OSError, ValueError):
                continue
            enriched += 1
            if info["title"]:
                video["title"] = info["title"]
            video["scheduled_start"] = info["scheduled_start"]
            video["is_live_now"] = info["is_live_now"]
    return {"handle": "", "channel_id": resolved, "videos": videos}


def discover_handles(
    handles: list[str] | None = None,
    *,
    root: Path | str | None = None,
    fetch=None,
    max_watch: int = 0,
) -> list[dict]:
    """Every approved handle's video leads. `max_watch=0` is the Phase 0
    posture: IDs plus RSS titles, no 1.3 MB watch fetches — Phase 0 rows are
    `unverifiable` by construction, so scheduled-start proof buys nothing
    there and only spends the run's request budget."""
    fetch = fetch_text if fetch is None else fetch
    if handles is None:
        handles = list(load_allowed_handles(root) or DEFAULT_ALLOWED_HANDLES)
    found: list[dict] = []
    for handle in handles:
        result = discover(handle, fetch=fetch, max_watch=max_watch)
        if result["videos"]:
            found.append(result)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Discover upcoming/live videos on approved YouTube "
        "channels via their server-rendered tabs, RSS and watch pages.",
    )
    parser.add_argument("--handle", help="channel handle without @ (e.g. enbleague)")
    parser.add_argument("--all", action="store_true", help="all approved handles")
    parser.add_argument(
        "--max-watch",
        type=int,
        default=12,
        help="watch-page enrichments per handle, upcoming/live first (0 = IDs and titles only)",
    )
    parser.add_argument("--now", help="ISO-8601 override (for tests)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if bool(args.handle) == bool(args.all):
        parser.error("exactly one of --handle or --all is required")

    now = parse_iso(args.now) if args.now else datetime.now(timezone.utc)
    if args.now is not None and now is None:
        print(
            f"FAIL: youtube_tab: --now {args.now!r} is not a valid ISO-8601 timestamp",
            file=sys.stderr,
        )
        sys.exit(2)

    handles = (
        list(load_allowed_handles() or DEFAULT_ALLOWED_HANDLES)
        if args.all
        else [args.handle]
    )
    results = [
        discover(handle, max_watch=args.max_watch) for handle in handles
    ]
    videos = [video for result in results for video in result["videos"]]
    promotable = [
        video
        for video in videos
        if video["is_live_now"]
        or (video["scheduled_start"] and parse_iso(video["scheduled_start"])
            and parse_iso(video["scheduled_start"]) > now)
    ]

    if args.json:
        print(json.dumps({"now": now.isoformat(), "channels": results}, indent=2))
    else:
        for result in results:
            print(
                f"OK: youtube_tab: @{result['handle']}: "
                f"{len(result['videos'])} videos "
                f"({result['channel_id'] or 'unresolved'})"
            )
        for video in promotable:
            state = "live now" if video["is_live_now"] else f"starts {video['scheduled_start']}"
            print(f"OK: youtube_tab: {video['url']}: {state} — {video['title'][:100]}")
    if not videos:
        print("FAIL: youtube_tab: no videos discovered", file=sys.stderr)
    sys.exit(0 if videos else 1)


if __name__ == "__main__":
    main()

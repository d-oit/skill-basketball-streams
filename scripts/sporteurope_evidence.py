#!/usr/bin/env python3
"""sporteurope_evidence.py — free Basketball events verified by Scrim.

The listing page's own observable filter is **Nur Gratis + Basketball**. Its
client-side data source is the public `next-livestreams` API, where the same
two predicates are `monetizations == []` and
`profile.sport_type.slug == "basketball"`. An agent-browser run on 2026-12-28
checked the UI mapping: 59 cards had those predicates and all 59 mapped back to
the API with empty `monetizations`.

This module turns that discovery into compact evidence for the existing
`runtime-daily` planner. It never writes a calendar event and it never calls
the site's paid endpoints. Each selected URL is rendered by the pinned Scrim
binary inside `scripts/scrim_sandbox.py`; a page is accepted only when its
visible title names the event, the page carries Basketball plus a media
marker (Video-Livestream, `<video>`, `.m3u8`, `.mpd` or schema.org
`VideoObject`), and the main asset says `UPCOMING` or `LIVE` at the same start
instant as the API row. Scrim does not play media, so this evidence is
explicitly *not* playback proof, but it is enough to mark a Sporteurope
candidate `VERIFIED` rather than `[UNVERIFIED]`.

Two modes:

* standalone API mode (below) selects and verifies the current ten-day window;
* `--evidence FILE --update-evidence` verifies the `sporteurope.games` rows that
  `run_daily.py` already selected, then replaces that list with the verified
  subset and records `sporteurope.verification`. This is the daily-runtime
  mode: the API selection stays in one place, and an unverified row cannot
  survive into deterministic extraction.

Usage:
    python3 scripts/sporteurope_evidence.py \
        --scrim .tmp/scrim/target/release/scrim \
        --out .tmp/sporteurope-evidence.json --window-days 10

    python3 scripts/sporteurope_evidence.py \
        --evidence .tmp/phase0-evidence.json --update-evidence \
        --scrim .tmp/scrim/target/release/scrim \
        --out .tmp/sporteurope-verification.json

A page failure prints `FAIL:` and exits 1 by default. `--allow-failures` turns
those lines into `WARN:`, writes the verified subset, and still exits 1 when
nothing verified; a dropped row is never repaired into a candidate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

try:
    from scrim_sandbox import fetch_many
    from team_tokens import split_teams, text_names_all
except ImportError:  # imported as a package module
    from scripts.scrim_sandbox import fetch_many  # type: ignore
    from scripts.team_tokens import split_teams, text_names_all  # type: ignore

API_ROOT = "https://api.sporteurope.tv/api/web/public/next-livestreams"
LISTING_URL = "https://sporteurope.tv/livestreams"
PER_PAGE = 50
MAX_PAGES = 25
USER_AGENT = "basketball-streams-evidence/1.0"
TAG = "Basketball"
TITLE_SUFFIX_RE = re.compile(r"\s+live\s*[–-]\s*.*$", re.IGNORECASE)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def event_url(item: dict) -> str:
    profile = item.get("profile") or {}
    slug = str(item.get("slug") or "").strip()
    profile_slug = str(profile.get("slug") or "").strip()
    if not slug or not profile_slug:
        return ""
    return f"https://sporteurope.tv/{profile_slug}/{slug}"


def event_start(item: dict) -> str:
    return str(item.get("content_start_date") or "").strip()


def event_league(item: dict) -> str:
    profile = item.get("profile") or {}
    league = profile.get("league") or {}
    if isinstance(league, dict) and league.get("name"):
        return str(league["name"])
    for tag in item.get("display_tags") or []:
        name = str((tag or {}).get("name") or "")
        if "Bundesliga" in name or "ProB" in name or "ProA" in name:
            return name
    return ""


def is_free_basketball(item: dict) -> bool:
    profile = item.get("profile") or {}
    sport = profile.get("sport_type") or {}
    tags = [str((tag or {}).get("name") or "") for tag in item.get("display_tags") or []]
    basketball = (
        str(sport.get("slug") or "").lower() == "basketball"
        or any(tag.lower() == "basketball" for tag in tags)
    )
    return basketball and item.get("monetizations") == []


def select_events(pages: list[dict], *, now: dt.datetime, window_days: int = 10) -> list[dict]:
    """Filter the API payload exactly like the listing page's two pills."""
    current = now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)
    cutoff = current + dt.timedelta(days=window_days)
    unique: dict[str, dict] = {}
    for body in pages:
        for item in body.get("data") or []:
            if not isinstance(item, dict) or not is_free_basketball(item):
                continue
            start_text = event_start(item)
            try:
                start = dt.datetime.fromisoformat(start_text.replace("Z", "+00:00"))
            except ValueError:
                continue
            if start.tzinfo is None:
                start = start.replace(tzinfo=dt.timezone.utc)
            if not (current <= start <= cutoff):
                continue
            url = event_url(item)
            if not url:
                continue
            unique[url] = {
                "url": url,
                "title": str(item.get("name") or "").strip(),
                "start": start.astimezone(dt.timezone.utc).isoformat(),
                "league": event_league(item),
                "free": True,
                "access": "Gratis",
                "sourceReference": url,
                "listingReference": LISTING_URL,
                "sport": "Basketball",
            }
    return sorted(unique.values(), key=lambda row: (row["start"], row["title"]))


def fetch_pages(*, fetch=None, now: dt.datetime | None = None) -> list[dict]:
    """Fetch every API page without trusting a short page or a stale total."""
    fetch = fetch or _fetch_json
    pages: list[dict] = []
    last_page = 1
    for page in range(1, MAX_PAGES + 1):
        body = fetch(page)
        if not isinstance(body, dict):
            raise ValueError(f"page {page}: API returned a non-object")
        pages.append(body)
        meta = body.get("meta") or {}
        try:
            last_page = int(meta.get("last_page") or last_page)
        except (TypeError, ValueError):
            raise ValueError(f"page {page}: invalid meta.last_page") from None
        if page >= last_page:
            break
    if len(pages) < last_page:
        raise ValueError(f"fetched {len(pages)} pages, API reported {last_page}")
    return pages


def _fetch_json(page: int) -> dict:
    url = f"{API_ROOT}?page={page}&per_page={PER_PAGE}&lang=de"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise RuntimeError(f"{url}: {exc}") from exc


def games_from_evidence(evidence: dict) -> list[dict]:
    """Normalize main's phase-0 `sporteurope.games` for Scrim verification.

    `run_daily.py` already owns the API selection and its filters. This function
    only maps that shape to the verifier's input, preserving the scheduled start
    and live flag that main established.
    """
    section = evidence.get("sporteurope") if isinstance(evidence, dict) else {}
    section = section if isinstance(section, dict) else {}
    games = section.get("games") or []
    rows: list[dict] = []
    seen: set[str] = set()
    for game in games:
        if not isinstance(game, dict):
            continue
        url = str(game.get("url") or "").strip()
        title = str(game.get("title") or "").strip()
        if not url or not title or url in seen:
            continue
        seen.add(url)
        rows.append(
            {
                "url": url,
                "title": title,
                "scheduled_start": game.get("scheduled_start"),
                "is_live_now": bool(game.get("is_live_now", False)),
                "access": str(game.get("access") or "free"),
                "league": str(game.get("league") or ""),
                "sourceReference": url,
                "listingReference": LISTING_URL,
                "sport": "Basketball",
            }
        )
    return rows


def build_verification_payload(
    *,
    evidence: dict,
    verified: list[dict],
    failures: list[dict],
    now: dt.datetime,
) -> dict:
    section = evidence.get("sporteurope") if isinstance(evidence, dict) else {}
    section = section if isinstance(section, dict) else {}
    return {
        "recorded_at": now.astimezone(dt.timezone.utc).isoformat(),
        "source": "sporteurope.tv",
        "listing_url": section.get("url") or LISTING_URL,
        "filters": section.get("filters") or {"access": "free", "sport": "basketball"},
        "games": verified,
        "failures": failures,
        "note": (
            "Scrim-rendered verification of the Sporteurope free-Basketball "
            "selection; each game names the event, carries Basketball plus a "
            "media marker, and shows UPCOMING/LIVE at the API start, not proof "
            "that media playback succeeds."
        ),
    }


def update_evidence(
    evidence: dict,
    verified: list[dict],
    failures: list[dict],
    *,
    now: dt.datetime,
) -> dict:
    """Replace `sporteurope.games` with the Scrim-verified subset.

    The raw API rows remain nowhere else on purpose: an unverified row must not
    be extractable just because the API filter said it was free.
    """
    section = evidence.setdefault("sporteurope", {})
    if not isinstance(section, dict):
        section = {}
        evidence["sporteurope"] = section
    section["games"] = verified
    section["verification"] = {
        "renderer": "scrim",
        "verified_at": now.astimezone(dt.timezone.utc).isoformat(),
        "verified": len(verified),
        "failed": len(failures),
    }
    if failures:
        section["verification"]["failures"] = failures
    return evidence


def _title_names_event(expected_title: object, actual_title: object) -> bool:
    """Does the rendered title name the exact event, allowing club suffixes?

    The API occasionally shortens a club name (`Hertener Löwen e.`) while the
    page spells it out (`Hertener Löwen e. V.`). Substring matching would drop
    that valid page, so fall back to the same token-aware team comparison used
    everywhere else. Both sides still have to name the clubs; a generic or
    unrelated title does not pass.
    """
    expected = normalize(str(expected_title or ""))
    actual = normalize(str(actual_title or ""))
    if expected and expected in actual:
        return True
    return text_names_all(actual_title, split_teams(expected_title))


def _same_instant(left: object, right: object) -> bool:
    """Compare a page's ISO timestamp with the API's start instant."""
    def parsed(value: object) -> dt.datetime | None:
        try:
            moment = dt.datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)

    one, two = parsed(left), parsed(right)
    if one is None or two is None:
        return False
    return abs((one - two).total_seconds()) <= 60


def verify_events(
    events: list[dict],
    *,
    scrim: str,
    work_dir: Path,
    timeout: float,
    concurrency: int,
) -> tuple[list[dict], list[dict]]:
    rows = fetch_many(
        [{"id": f"event-{index:03d}", "url": event["url"]} for index, event in enumerate(events, 1)],
        binary=scrim,
        work_dir=work_dir,
        timeout=timeout,
        concurrency=concurrency,
    )
    by_url = {row.url: row for row in rows}
    verified: list[dict] = []
    failures: list[dict] = []
    for event in events:
        row = by_url.get(event["url"])
        expected = TITLE_SUFFIX_RE.sub("", str(event.get("title") or ""))
        actual = row.title if row else ""
        missing: list[str] = []
        if row is None:
            missing.append("no Scrim result")
        else:
            if not row.ok:
                missing.append(row.error or "Scrim render failed")
            if row.navigation_failed:
                missing.append("navigation failed")
            if not expected:
                missing.append("expected title is empty")
            elif not _title_names_event(expected, actual):
                missing.append("visible title does not name the event")
            if not row.basketball_marker:
                missing.append("Basketball marker missing")
            if not row.stream_marker:
                missing.append("media marker missing (Video-Livestream, <video>, .m3u8, .mpd or VideoObject)")
            status = str(getattr(row, "event_status", "") or "").strip().upper()
            if status not in {"UPCOMING", "LIVE"}:
                missing.append("event page does not show UPCOMING or LIVE")
            page_start = str(getattr(row, "event_start", "") or "").strip()
            if not _same_instant(page_start, event.get("start") or event.get("scheduled_start")):
                missing.append("event page start does not match the API start")
        if missing:
            failures.append(
                {
                    **event,
                    "page_title": row.title if row else "",
                    "error": "; ".join(missing),
                    "navigation_failed": bool(row and row.navigation_failed),
                }
            )
            continue
        verified.append(
            {
                **event,
                "page_title": row.title,
                "page_start": page_start,
                "page_status": status.lower(),
                "page_verified": True,
                "basketball_marker": True,
                "video_livestream_marker": True,
                "html_bytes": row.html_bytes,
            }
        )
    return verified, failures


def build_payload(
    *,
    pages: list[dict],
    verified: list[dict],
    failures: list[dict],
    now: dt.datetime,
    window_days: int,
) -> dict:
    total = sum(len((page.get("data") or [])) for page in pages)
    return {
        "recorded_at": now.astimezone(dt.timezone.utc).isoformat(),
        "source": "sporteurope.tv",
        "listing_url": LISTING_URL,
        "filters": {"access": "Nur Gratis", "sport": "Basketball"},
        "api": {
            "pages": len(pages),
            "items": total,
            "free_basketball_in_window": len(verified) + len(failures),
        },
        "window_days": window_days,
        "events": verified,
        "failures": failures,
        "note": (
            "Scrim-rendered discovery evidence; it confirms the event page, its "
            "Basketball label, a Video-Livestream/VideoObject marker, and the "
            "main asset's UPCOMING/LIVE status at the API start, not a "
            "playable media stream."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scrim", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--evidence",
        default=None,
        help="verify sporteurope.games in an existing phase0-evidence.json "
             "instead of fetching the API",
    )
    parser.add_argument(
        "--update-evidence",
        action="store_true",
        help="rewrite --evidence with only the Scrim-verified games",
    )
    parser.add_argument("--window-days", type=int, default=10)
    parser.add_argument("--now", default=None, help="ISO-8601 pinned time for tests")
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--work-dir", default=None)
    parser.add_argument(
        "--allow-failures",
        action="store_true",
        help="write the verified subset and tolerate page failures when at least one page verified",
    )
    args = parser.parse_args()
    if args.window_days < 0:
        parser.error("--window-days must be >= 0")
    if args.update_evidence and not args.evidence:
        parser.error("--update-evidence requires --evidence")
    now = (
        dt.datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        if args.now
        else dt.datetime.now(dt.timezone.utc)
    )
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    if args.evidence:
        evidence_path = Path(args.evidence)
        try:
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(
                f"FAIL: sporteurope_evidence: cannot read {evidence_path}: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        if not isinstance(evidence, dict):
            print(
                f"FAIL: sporteurope_evidence: {evidence_path} is not a JSON object",
                file=sys.stderr,
            )
            return 1
        events = games_from_evidence(evidence)
        work = Path(args.work_dir or (out.parent / "sporteurope-scrim"))
        try:
            verified, failures = verify_events(
                events,
                scrim=args.scrim,
                work_dir=work,
                timeout=args.timeout,
                concurrency=args.concurrency,
            )
        except Exception as exc:  # noqa: BLE001 - CLI must name the failed stage
            print(
                f"FAIL: sporteurope_evidence: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        payload = build_verification_payload(
            evidence=evidence, verified=verified, failures=failures, now=now
        )
        out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if args.update_evidence:
            update_evidence(evidence, verified, failures, now=now)
            evidence_path.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=1) + "\n",
                encoding="utf-8",
            )
        print(
            f"OK: sporteurope_evidence: {len(verified)} verified, "
            f"{len(failures)} failed, {len(events)} selected -> {out}",
            file=sys.stderr,
        )
    else:
        try:
            pages = fetch_pages(now=now)
            events = select_events(pages, now=now, window_days=args.window_days)
            work = Path(args.work_dir or (out.parent / "sporteurope-scrim"))
            verified, failures = verify_events(
                events,
                scrim=args.scrim,
                work_dir=work,
                timeout=args.timeout,
                concurrency=args.concurrency,
            )
        except Exception as exc:  # noqa: BLE001 - CLI must name the failed stage
            print(f"FAIL: sporteurope_evidence: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        payload = build_payload(
            pages=pages, verified=verified, failures=failures, now=now,
            window_days=args.window_days,
        )
        out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"OK: sporteurope_evidence: {len(verified)} verified, "
            f"{len(failures)} failed, {len(events)} selected -> {out}",
            file=sys.stderr,
        )

    if failures:
        level = "WARN" if args.allow_failures else "FAIL"
        for failure in failures:
            print(
                f"{level}: sporteurope_evidence: {failure['url']}: "
                f"{failure['error']}",
                file=sys.stderr,
            )
        if not args.allow_failures:
            return 1
    if not events:
        print(
            "OK: sporteurope_evidence: no free Basketball events in the window",
            file=sys.stderr,
        )
        return 0
    if not verified:
        print("FAIL: sporteurope_evidence: no Scrim-verified events", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""queries.py — fixture-driven search queries and missed-game suggestions.

Generic queries (``Basketball live stream kostenlos``) surface whatever the
index happens to rank. A fixture names the actual pairing and date, so a query
built from it (``ALBA Berlin Bayern live kostenlos``) asks the index for a game
that exists — which is how broadcaster pages (sportschau, MDR, Dyn) and league
announcements are found instead of hoped for.

Two modes, both offline and stdlib-only:

* **expand** (Phase 0 input): take fixtures inside a forward time window,
  merge their queries into a base list, dedupe and cap — so an accumulated
  fixture ledger cannot spend a 12-query budget on games played months ago,
  and a 60-game window cannot buy 120 searches on a free tier.
* **suggest** (self-improvement input): for fixtures no ledger row covers,
  propose the queries that would have asked for them.

Usage:
    python3 scripts/queries.py --fixtures .tmp/fixtures.jsonl --base queries.txt
    python3 scripts/queries.py --suggest --fixtures fixtures.jsonl \\
        --ledger candidates.jsonl --json

Streams:
    stdout  payload only with `--json`, the query list otherwise
    stderr  human-readable progress

Exit codes:
    0  PASS — queries produced
    1  FAIL — no fixtures, or nothing uncovered to suggest
    2  USAGE — bad arguments or unreadable input
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_PER_GAME = 2
DEFAULT_CAP = 12
DEFAULT_FIXTURE_WINDOW_DAYS = 10


def _patterns(teams: list[str], league: str) -> list[str]:
    """Two query spellings per game: with and without the league name."""
    home, away = teams[0].strip(), teams[1].strip()
    queries = [f"{home} {away} basketball livestream kostenlos"]
    if league and league.strip():
        queries.append(f"{league.strip()} {home} {away} live stream")
    else:
        queries.append(f"{home} {away} live stream basketball")
    return queries


def _fixture_start(value: object) -> datetime | None:
    """Parse a fixture's `start` as an instant, tolerating a trailing Z."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fresh_fixtures(
    fixtures: list[dict],
    *,
    now: datetime,
    days: int = DEFAULT_FIXTURE_WINDOW_DAYS,
) -> list[dict]:
    """Fixtures that can still be played, oldest first inside the window.

    `fixtures.jsonl` is an idempotent append of every window a run has ever
    fetched, so its first rows are games from months ago. Passing it whole to
    a capped query builder spends the whole budget on finished games. Measured
    2026-12-13: the four games named by that day's fixture-derived candidates
    had all been played in October, and all three fresh runs read `recall=0.0`.

    The window is `[start of now's UTC day, start + days + 1)`. It matches
    `fixtures.py::in_window`, which is what wrote the rows in the first place.
    A fixture with no parseable `start` is dropped, never guessed, and ties are
    broken by file order so the result is deterministic.
    """
    if days < 0:
        raise ValueError(f"fixture window days must be >= 0, got {days}")
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start_of_day + timedelta(days=days + 1)
    selected: list[tuple[datetime, int, dict]] = []
    for index, fixture in enumerate(fixtures):
        if not isinstance(fixture, dict):
            continue
        start = _fixture_start(fixture.get("start"))
        if start is not None and start_of_day <= start < end:
            selected.append((start, index, fixture))
    selected.sort(key=lambda item: (item[0], item[1]))
    return [fixture for _, _, fixture in selected]


def _round_robin_by_source(fixtures: list[dict]) -> list[dict]:
    """Interleave fixtures from each source before the cap is applied.

    A fixtures file is written source by source and appended idempotently, so
    its order is an artefact of ingestion, not importance. Measured 2026-12-09:
    the branch file starts with 84 BCL rows and only then 83 BBL rows, so a cap
    of 12 queries always covered the first six BCL games and **never** a BBL
    game — one league's recall was unmeasurable for ever by file position
    alone. Round-robin gives every source a turn inside the same budget.

    Fixtures without a `source` all share one group, so callers that do not
    declare sources keep their exact previous order.
    """
    groups: dict[str, list[dict]] = {}
    for fixture in fixtures:
        source = (
            str(fixture.get("source") or "")
            if isinstance(fixture, dict)
            else ""
        )
        groups.setdefault(source, []).append(fixture)
    order = [key for key in groups if key]
    if "" in groups:
        order.append("")  # untagged fixtures last, still never dropped
    out: list[dict] = []
    index = 0
    while any(index < len(groups[key]) for key in order):
        for key in order:
            if index < len(groups[key]):
                out.append(groups[key][index])
        index += 1
    return out


def expand_queries_tagged(
    base: list[str],
    fixtures: list[dict],
    *,
    per_game: int = DEFAULT_PER_GAME,
    cap: int = DEFAULT_CAP,
) -> tuple[list[str], dict[str, dict]]:
    """Base queries first, then per-fixture queries, deduped and capped.

    Returns ``(queries, context_by_query)``, each context holding the fixture's
    ``game_key`` and ``teams``. The second value is the identity
    this module already had but was throwing away: each derived query is built
    from a named fixture, so a hit for that query is an observation of that
    *game*, not just of a URL. Without it, Phase 0 could never join a search
    result to the fixture it was asking about, and `fixture_recall` could only
    see the games the agent happened to propose — which, measured 2026-12-09,
    was zero BCL games out of 84 fixtures despite 496 BCL search hits.

    The cap counts fixture-derived queries only: the base list is the
    operator's explicit intent and is never truncated. Callers must pass
    time-relevant fixtures (see `fresh_fixtures`); this function deliberately
    does not read the clock, so a replay stays deterministic.

    **Ambiguity is never guessed.** Two fixtures can generate the same query
    text (same teams, different dates, or a capped window repeating a pairing).
    A query claimed by more than one game is dropped from the mapping entirely:
    attributing its hits to either game would be a coin flip dressed as data.
    This is the same rule `game_buckets` applies to a URL that names two games.
    """
    seen: set[str] = set()
    claims: dict[str, set[str]] = {}
    teams_by_key: dict[str, list[str]] = {}
    out: list[str] = []
    for query in base:
        cleaned = " ".join(str(query).split())
        key = cleaned.casefold()
        if not cleaned:
            continue
        claims.setdefault(key, set())
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
    added = 0
    for fixture in _round_robin_by_source(fixtures):
        if added >= max(0, cap):
            break
        if not isinstance(fixture, dict):
            continue
        teams = fixture.get("teams") or []
        if not isinstance(teams, list) or len(teams) != 2:
            continue
        if not all(isinstance(t, str) and t.strip() for t in teams):
            continue
        game_key = str(fixture.get("game_key") or "").strip()
        if game_key:
            teams_by_key[game_key] = [str(t).strip() for t in teams]
        for query in _patterns(teams, str(fixture.get("league") or ""))[
            : max(0, per_game)
        ]:
            if added >= max(0, cap):
                break
            key = query.casefold()
            if game_key:
                claims.setdefault(key, set()).add(game_key)
            if key in seen:
                continue
            seen.add(key)
            out.append(query)
            added += 1
    # Casefolded query -> game_key, only where exactly one fixture claimed it.
    # Given back keyed by the *emitted* text so callers can look up a row's
    # `query` field without normalising it themselves.
    emitted = {query.casefold(): query for query in out}
    mapping = {
        emitted[key]: {
            "game_key": next(iter(keys)),
            "teams": teams_by_key.get(next(iter(keys)), []),
        }
        for key, keys in claims.items()
        if key in emitted and len(keys) == 1
    }
    return out, mapping


def expand_queries(
    base: list[str],
    fixtures: list[dict],
    *,
    per_game: int = DEFAULT_PER_GAME,
    cap: int = DEFAULT_CAP,
) -> list[str]:
    """The query list only — the callers that do not need game identity.

    Kept as the plain-string API so `queries.py` CLI output and existing
    callers stay unchanged; `expand_queries_tagged` is the one Phase 0 uses.
    """
    return expand_queries_tagged(base, fixtures, per_game=per_game, cap=cap)[0]


def suggest_for_unseen(
    fixtures: list[dict],
    known_keys: set[str],
    *,
    per_game: int = 1,
    cap: int = DEFAULT_CAP,
) -> list[dict]:
    """One suggestion per fixture no ledger row covers: `{game_key, queries}`.

    `known_keys` are ledger `game_key`s. A fixture without a usable key is
    skipped — a suggestion that cannot be joined to the ledger is noise.
    """
    suggestions: list[dict] = []
    for fixture in fixtures:
        if len(suggestions) >= max(0, cap):
            break
        if not isinstance(fixture, dict):
            continue
        key = str(fixture.get("game_key") or "").strip()
        if not key or key in known_keys:
            continue
        teams = fixture.get("teams") or []
        if not isinstance(teams, list) or len(teams) != 2:
            continue
        if not all(isinstance(t, str) and t.strip() for t in teams):
            continue
        suggestions.append(
            {
                "game_key": key,
                "queries": _patterns(teams, str(fixture.get("league") or ""))[
                    : max(1, per_game)
                ],
            }
        )
    return suggestions


def load_fixture_rows(path: Path) -> list[dict]:
    """Fixture JSONL, tolerating a `{\"fixtures\": [...]}` wrapper per line."""
    rows: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"FAIL: queries: {path}: {exc}", file=sys.stderr)
        sys.exit(2)
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and isinstance(
            payload.get("fixtures"), list
        ):
            rows.extend(
                item for item in payload["fixtures"] if isinstance(item, dict)
            )
        elif isinstance(payload, dict):
            rows.append(payload)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fixture-driven search queries and missed-game suggestions."
    )
    parser.add_argument("--fixtures", help="fixture JSONL (scripts/fixtures.py output)")
    parser.add_argument("--base", help="base queries, one per line")
    parser.add_argument("--ledger", help="candidate ledger for --suggest")
    parser.add_argument("--suggest", action="store_true",
                        help="suggest queries for fixtures the ledger misses")
    parser.add_argument("--per-game", type=int, default=DEFAULT_PER_GAME)
    parser.add_argument("--cap", type=int, default=DEFAULT_CAP)
    parser.add_argument(
        "--fixture-window-days", type=int, default=DEFAULT_FIXTURE_WINDOW_DAYS,
        help="only fixtures starting in this forward window feed queries "
             f"(default: {DEFAULT_FIXTURE_WINDOW_DAYS}); --suggest keeps all rows",
    )
    parser.add_argument("--now", help="ISO-8601 override for the window (tests)")
    parser.add_argument("--out", help="write queries/suggestions here (default: stdout)")
    parser.add_argument("--json", action="store_true",
                        help="payload on stdout as JSON")
    args = parser.parse_args()

    if args.fixture_window_days < 0:
        print("FAIL: queries: --fixture-window-days must be >= 0", file=sys.stderr)
        sys.exit(2)
    if args.now:
        try:
            now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        except ValueError:
            print(f"FAIL: queries: --now {args.now!r} is not ISO-8601", file=sys.stderr)
            sys.exit(2)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    else:
        now = datetime.now(timezone.utc)

    if not args.fixtures:
        print("FAIL: queries: --fixtures is required", file=sys.stderr)
        sys.exit(2)
    fixtures = load_fixture_rows(Path(args.fixtures))
    if not fixtures:
        print(
            f"FAIL: queries: no fixture rows in {args.fixtures}", file=sys.stderr
        )
        sys.exit(1)

    if args.suggest:
        if not args.ledger:
            print("FAIL: queries: --suggest needs --ledger", file=sys.stderr)
            sys.exit(2)
        known: set[str] = set()
        try:
            for line in Path(args.ledger).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and str(row.get("game_key") or "").strip():
                    known.add(str(row["game_key"]).strip())
        except OSError as exc:
            print(f"FAIL: queries: {args.ledger}: {exc}", file=sys.stderr)
            sys.exit(2)
        suggestions = suggest_for_unseen(
            fixtures, known, per_game=args.per_game, cap=args.cap
        )
        if not suggestions:
            print(
                "FAIL: queries: every fixture is already covered by the ledger",
                file=sys.stderr,
            )
            sys.exit(1)
        payload = json.dumps({"suggestions": suggestions}, ensure_ascii=False, indent=1)
        if args.out:
            Path(args.out).write_text(payload + "\n", encoding="utf-8")
        elif args.json:
            print(payload)
        else:
            for item in suggestions:
                print(f"{item['game_key']}: {'; '.join(item['queries'])}")
        print(
            f"OK: queries: {len(suggestions)} suggestion(s) for "
            f"{len(fixtures)} fixture(s)",
            file=sys.stderr,
        )
        return

    base: list[str] = []
    if args.base:
        try:
            base = [
                line.strip()
                for line in Path(args.base).read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
        except OSError as exc:
            print(f"FAIL: queries: {args.base}: {exc}", file=sys.stderr)
            sys.exit(2)
    fresh = fresh_fixtures(
        fixtures, now=now, days=args.fixture_window_days
    )
    queries, query_context = expand_queries_tagged(
        base, fresh, per_game=args.per_game, cap=args.cap
    )
    if args.out:
        Path(args.out).write_text(
            "\n".join(queries) + "\n", encoding="utf-8"
        )
    elif args.json:
        # The identity map is payload, not decoration: it is what lets a Phase 0
        # row name the game its query was asking about. Kept alongside `queries`
        # so the old `--json` consumer keeps working unchanged.
        print(
            json.dumps(
                {"queries": queries, "query_context": query_context},
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        print("\n".join(queries))
    base_keys = {" ".join(str(q).split()).casefold() for q in base}
    derived = sum(1 for q in queries if q.casefold() not in base_keys)
    print(
        f"OK: queries: {len(queries)} querie(s) "
        f"({derived} fixture-derived) from {len(fresh)} fresh of "
        f"{len(fixtures)} fixture(s) in the "
        f"{args.fixture_window_days}-day window",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()

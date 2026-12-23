#!/usr/bin/env python3
"""sync_eval_counts.py — keep the stated eval-case counts equal to evals/evals.json.

`PRODUCT.md` states how many eval cases exist, and the `product-contract`
sensor (inside `pytest`) fails when that number disagrees with
`evals/evals.json` — adding a case without updating the line reds the gate.
`README.md` and `SKILL.md` carry the same count for the reader.

That is how issue #132 happened: `self-improve.yml` synthesised case 67 into
`evals/evals.json` while all three documents still said 66, so the gate refused
its own branch on bookkeeping rather than on the case. The workflow runs this
script after writing new cases, so the count travels with the case.

Each document is matched by its own wording, never by a bare number, so a new
number in the prose cannot be mistaken for the eval count. A phrase that no
longer matches fails loudly instead of silently skipping a document; nothing is
written unless every document can be updated.

Usage:
    python3 scripts/sync_eval_counts.py [--root .]
    python3 scripts/sync_eval_counts.py --check [--root .]

Exit codes:
    0  PASS — the stated counts match evals/evals.json (or were rewritten to)
    1  FAIL — a stated-count phrase is missing, a document is unreadable, or
       --check found drift
    2  USAGE — bad arguments or an unreadable evals/evals.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

EVALS_RELATIVE_PATH = "evals/evals.json"

# Each pattern has exactly one capturing group: the stated number. Everything
# else is preserved verbatim, so only the count changes.
PRODUCT_PATTERNS = (re.compile(r"(\d+)(?=\s+eval cases?\b)"),)
README_PATTERNS = (
    re.compile(r"(\d+)(?=\s+standard-schema eval cases?\b)"),
    re.compile(r"(\d+)(?=\s+standard-shape cases?\b)"),
    re.compile(r"(?<=\(currently )(\d+)(?=\))"),
)
SKILL_PATTERNS = (re.compile(r"(\d+)(?=\s+eval cases?\b)"),)

TARGETS = (
    ("PRODUCT.md", PRODUCT_PATTERNS),
    ("README.md", README_PATTERNS),
    ("SKILL.md", SKILL_PATTERNS),
)


def read_eval_count(root: Path) -> int:
    """The number of cases in `evals/evals.json`."""
    path = root / EVALS_RELATIVE_PATH
    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = payload.get("evals") if isinstance(payload, dict) else None
    if not isinstance(cases, list):
        raise ValueError(f"{EVALS_RELATIVE_PATH} has no 'evals' array")
    return len(cases)


def _replace_number(match: re.Match[str], count: int) -> str:
    """Replace only the captured number inside a match, keeping its wording."""
    text = match.group(0)
    start, end = match.span(1)
    local_start = start - match.start()
    local_end = end - match.start()
    return text[:local_start] + str(count) + text[local_end:]


def sync_text(
    text: str, count: int, patterns: tuple[re.Pattern[str], ...]
) -> tuple[str, int]:
    """Return the text with every stated count replaced, plus how many matched.

    Every pattern must match at least once. A silent skip on a reworded
    sentence is how a stale count survives, so zero matches raises ValueError.
    """
    updated = text
    total = 0
    for pattern in patterns:
        updated, replacements = pattern.subn(
            lambda match: _replace_number(match, count), updated
        )
        if replacements == 0:
            raise ValueError(f"no phrase matching {pattern.pattern!r} to update")
        total += replacements
    return updated, total


def _write_preserving_newlines(path: Path, text: str) -> None:
    """Write `text` with the file's existing line endings."""
    raw = path.read_bytes() if path.is_file() else b""
    newline = "\r\n" if b"\r\n" in raw else "\n"
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text.replace("\r\n", "\n").replace("\n", newline))


def check_or_sync(root: Path, *, check: bool) -> int:
    try:
        count = read_eval_count(root)
    except (OSError, ValueError) as error:
        print(
            f"FAIL: sync_eval_counts: {EVALS_RELATIVE_PATH}: {error}", file=sys.stderr
        )
        return 2

    failures: list[str] = []
    # path, relative name, original text, updated text
    changes: list[tuple[Path, str, str, str]] = []
    for relative, patterns in TARGETS:
        path = root / relative
        try:
            original = path.read_text(encoding="utf-8")
        except OSError as error:
            failures.append(f"{relative}: unreadable ({error})")
            continue
        try:
            updated, _replacements = sync_text(original, count, patterns)
        except ValueError as error:
            failures.append(f"{relative}: {error}")
            continue
        changes.append((path, relative, original, updated))

    if failures:
        for line in failures:
            print(f"FAIL: sync_eval_counts: {line}", file=sys.stderr)
        return 1

    if check:
        stale = [
            relative
            for _path, relative, original, updated in changes
            if original != updated
        ]
        if stale:
            for relative in stale:
                print(
                    f"FAIL: sync_eval_counts: {relative}: stated eval-case count "
                    f"does not match {EVALS_RELATIVE_PATH} ({count})",
                    file=sys.stderr,
                )
            print(
                "      Run `python3 scripts/sync_eval_counts.py` to update the "
                "stated counts.",
                file=sys.stderr,
            )
            return 1
        print(
            f"OK: sync_eval_counts: PRODUCT.md, README.md and SKILL.md all state "
            f"{count} eval case(s)"
        )
        return 0

    for path, _relative, original, updated in changes:
        if original != updated:
            _write_preserving_newlines(path, updated)
    print(
        f"OK: sync_eval_counts: {count} eval case(s) stated in PRODUCT.md, "
        "README.md and SKILL.md"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root")
    parser.add_argument(
        "--check", action="store_true", help="report drift without writing"
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"FAIL: sync_eval_counts: {root}: not a directory", file=sys.stderr)
        return 2
    return check_or_sync(root, check=args.check)


if __name__ == "__main__":
    sys.exit(main())

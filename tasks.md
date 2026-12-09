# Task board

Source of truth: `.do-harness/agent_state.db`, owned by do-harness and
gitignored — the database is authoritative and `tasks.md` is only its readable
mirror. This file is derived from the committed export `plans/tasks.json`, which
`do-harness task export` refreshes; `do-harness task import` validates that
export back against the database.

To update the board: run `do-harness task export`, then edit only the table and
the `Totals:` line below to match. `scripts/check_product_contract.py` (the
`product-contract` sensor) fails if any id, title or status disagrees with
`plans/tasks.json`, or if the totals disagree with the export's `summary`.

**Current exception (2026-12-09):** the authoritative database was reset
on 2026-10-22 and now holds zero tasks, so running `do-harness task export`
would erase the board. This snapshot was corrected by hand: tasks 1 and 2
are `done` because both shipped (`scripts/fixtures.py`, including `parse_ics`)
and are covered by `tests/test_fixtures.py` and `tests/test_ics.py`.
`exported_at` in `plans/tasks.json` remains the last *real* export.
`do-harness task import --check` will report drift until the database is
rebuilt — that failure is real and is deliberately not papered over.

Totals: pending=0 in_progress=0 done=3 failed=2

| id | title | status |
| --- | --- | --- |
| 1 | Phase 5 fixture parsing | done |
| 2 | Add an iCalendar (RFC 5545) parser so fixture ground truth can come from a feed instead of a page | done |
| 3 | schema probe | failed |
| 4 | schema probe | failed |
| 5 | Discover the official BBL iCalendar feed URL and pin it so BBL contributes fixtures | done |

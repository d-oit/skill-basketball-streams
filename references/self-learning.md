# Self-Learning, Link Revalidation, and New-Source Discovery

The skill improves between runs without ever loosening a gate by itself. Five
loops, all backed by append-only files:

| Loop | Command | Artifact | Auto-applied? |
|---|---|---|---|
| Run log | `scripts/record_run_outcomes.py record --dest .tmp/telemetry` (runtime) / `scripts/source_learning.py record …` or `record-leads …` | `telemetry/run-log.jsonl` on the `telemetry` branch | yes (append only within 40 MB bound; `compact` keeps newest rows, 2026-10-21 GH001 outage) |
| Post-hoc audit | `scripts/audit_events.py --events … --evidence …` | `logs/audit.jsonl` | yes — relabels events (§6) |
| Source scoring | `scripts/source_learning.py score --root .` | stdout / `--json` | no — informs tier order |
| New-source discovery | `scripts/source_learning.py candidates --root .` | `logs/source-candidates.json` (`"status": "quarantined"`) | only on evidence from a live write (`approve_source.py`) |
| Link revalidation | `scripts/link_inventory.py` → `scripts/link_check.py --input links.json` | `links.json` + report JSON | no — quarantine only |

`logs/` is gitignored, so the runtime does **not** write the run log there: a
file a CI job cannot see is a learning loop that cannot run. On the automated
path it is written to the telemetry worktree (`record_run_outcomes.py record
--dest .tmp/telemetry`) and committed to the `telemetry` branch, beside
`candidates.jsonl`, `fetch-attempts.jsonl`, `rung-attempts.jsonl` and the
runtime's `source-leads.json`. The latter is extracted from the agent transcript,
uploaded with the run ledger, and appended through `source_learning.py
record-leads` by the audit job. The `logs/run-log.jsonl` default remains for a
local, per-installation run.

## 1. Run log

One JSONL row per source observation, appended at the end of every run:

```json
{"ts":"2026-10-13T09:12:00+02:00","run_id":"2026-10-13T09","source":"magenta.tv","tier":4,"url":"https://www.magenta.tv/tv/live-basketball-euroleague-88213","outcome":"reject","reason":"no matching free-access announcement on the current source"}
```

The CI caller is `scripts/record_run_outcomes.py`: it derives rows from ledgers
that already exist — `candidates.jsonl` (search hits, including the backend),
`fetch-attempts.jsonl` (a blocked/gone/5xx fixture source is "an issue during
the run"), `rung-attempts.jsonl` (a failed or parked render rung) and
`events.jsonl` (what reached the calendar, charged to the stream link's host
rather than the league, which is not a source) — and appends them through
`source_learning.py`'s own `record`. Runtime-discovered source leads are added
separately with `record-leads`; they include URLs surfaced by YouTube's Live
filter and stay quarantined until manually approved. Before the writer existed,
nothing called `record`
on any automated path: `logs/run-log.jsonl` was never created by CI, `score`
exited 1 on the empty file and `candidates` read nothing.

`outcome` ∈ `create | skip | reject | blocked | error`. `ts`, `--now` and
`--dry-run` make the write deterministic for tests; without `--dry-run` the row
is appended and never rewritten. The log is the audit trail behind Step 7's
results table.

## 2. Source scoring

`score` turns the log into a hit rate per source:

```
OK: source_learning: championsleague.basketball: attempts=4 creates=3 hit_rate=0.75
OK: source_learning: magenta.tv: attempts=6 creates=1 hit_rate=0.167
```

Use it to re-tune the search order in `references/approved-sources.md`, with two
rules:

- **Never demote a source below a tier because of one bad run.** Require ≥10
  attempts before re-ordering.
- **Never promote an unapproved source no matter how high its hit rate.** That
  is what the candidate loop is for.

A `blocked`-heavy source (high 403/429 rate) gets a browser-rendering backend
attached in the fetch ladder rather than being dropped — see
`references/magenta-tv.md`.

## 3. New-source discovery (quarantine, promote only on evidence)

`candidates` extracts every domain or exact YouTube channel identity that
produced a search hit but is absent from `config/sources.json`, and writes them
quarantined. Hosts reviewed as non-sources live in
`config/non-source-domains.json` (TV guides, betting, news, stats, app stores)
and are never proposed, nor is any subdomain of one:

```json
{
  "candidates": [
    {"domain": "example-basketball.tv", "status": "quarantined",
     "hits": 3, "examples": ["https://example-basketball.tv/live/123"]},
    {"domain": "youtube.com", "channel": "youtube.com/@new-basketball-channel",
      "status": "quarantined", "hits": 1,
      "examples": ["https://youtube.com/@new-basketball-channel/live"]}
  ]
}
```

Promotion is automatic, and it is gated on evidence rather than on a reviewer.
The `approve-sources` job in `runtime-daily.yml` runs `scripts/approve_source.py`
after a **live** run, on the candidates that run exported — including the
`youtube-expand` rows, which is how a channel the ladder merely mentioned
becomes an approved `@handle`. The script re-checks
each one and adds a host or `@handle` to `config/sources.json` only when all of
these hold:

1. `evidence.free_confirmed` and `evidence.live_confirmed` are both `true`.
2. The candidate has a `validationTimestamp` and https `directLink` and
   `sourceReference`.
3. The host is not excluded, not social or evidence-only, and not in
   `config/retired-sources.json`.
4. A YouTube stream is approved by its channel handle, never by `youtube.com`.
5. A genuinely new host or handle has a fresh, exact-video German public-player
   observation. `approve_source.py --germany-evidence` replays the bounded
   provider response and rejects missing, stale, malformed, wrong-publisher or
   wrong-video evidence. A channel `/live` URL is not interchangeable with a
   particular game's watch URL, and an HTTP 200 or a candidate's own free/live
   boolean is not regional playback evidence.

### German public-player evidence

`config/source-scopes.json` assigns the adapter and independently pins each
publisher handle/channel ID. `source-evidence` cross-checks these assignments
against `config/youtube-live-queries.json`, rather than trusting a provider's
HTML to choose its own scope. A disabled or unregistered publisher, and any
protocol without an adapter, is inconclusive — not an approved source and not a
claim that the source blocks Germany.

Each channel/video lead must carry its explicit `channel_handle` through Phase
0, normalization and transcript extraction. That is a binding to verify, not
publisher proof: the provider's response still has to agree with the pinned
scope. `channelTitle` alone never supplies this identity. The live runtime
records the exact videos with

```bash
python3 scripts/source_evidence.py observe-candidates \
  --candidates .tmp/approvable-candidates.json \
  --evidence .tmp/regional-source-evidence.json \
  --socks 127.0.0.1:9050 --limit 5
```

Tor is configured with `ExitNodes {DE}` and `StrictNodes 1`. A supported public
country service must actually report `DE`; Tor transport and startup failures
are inconclusive. The probe checks public player/playability metadata, not only
HTTP reachability. It does not attempt login, subscription, membership, DRM
circumvention or a non-German endpoint. The catalogue stores a bounded,
sanitized response projection and hashes, timestamps and publisher binding;
raw pages, signed media URLs and tracking data are excluded. The provider
response may follow the candidate's UTC validation time by at most 12 hours
(covering a daily discovery-through-approval window), not an earlier week.
Records expire after 72 hours, and a new observation for the same exact URL
decides. Both the provider fetch and German-exit check must be fresh; an old
regional record is not an evergreen channel licence.
Records marked `fixture_kind` are restricted to corpus replay: they cannot
become admission evidence by changing their scope to a real publisher.

The artifact travels beside `approvable-candidates.json` in `run-ledger` and is
required by the approval job. `scripts/source_evidence.py check-fixtures`
replays the committed corpus offline. The synthetic positive/negative fixtures
are tests, not authorization to add a source. The real FIBA fixture records an
unavailable exact video through a German exit; it does not show FIBA Europe Cup
availability or imply a channel-wide verdict.

The currently configured regional scope is for observation through FIBA's
existing official YouTube publisher, whose `FIBA Europe Cup live` query already
exists — it adds no duplicate source or query. The 2. DBBL Re-live offering
remains excluded as not live and its scope is disabled. DAZN Portugal / Liga
Betclic has no supported regional adapter/public regional evidence, and is not
promoted by an announcement of access in another country.

These regional checks never waive per-game free, official, live and scheduling
evidence. An already-approved source remains subject to those checks per game;
its past admission does not establish current German availability for a new
broadcast.

The approved entry is labelled `runtime_approved` with its date and evidence, so
a later PR can review or remove it. A domain that was discovered but not
verified on a live write stays quarantined and is rejected at Check 3.

### Query learning (the recall loop search cannot close itself)

`score` reports which backends earn their keep, but a backend that answers is
not a query that asks. `scripts/queries.py --suggest` joins the fixture ground
truth against the ledger and proposes queries for the fixtures no row covers —
the games that existed and nobody asked about. The `self-improve.yml` workflow
runs it advisory-only after every run with fixtures: suggestions are printed to
the log for tomorrow's search list, never auto-applied, because a query that
was never run has no hit rate yet and auto-applying it would let the loop
spend quota on its own guesses.

Two caps keep the loop honest. `--cap` bounds fixture-derived queries per run
(default 12), so a 60-game window cannot burn a free tier; per-query hit rates
(the ledger's `query` field, recorded by `run_daily.py`) are the evidence a
suggestion graduates on — a query that repeatedly surfaces nothing is dropped
from the base list by a human, not re-suggested forever. A suggestion that names
the uncovered fixture's pairing is graded `fixtureQuery=PASS`; anything that
invents a pairing the fixture does not state is a guess, not a suggestion.

## 4. Link revalidation

Calendar links rot. Revalidate on this cadence:

| When | Action on failure | id |
|---|---|---|
| At creation (pre-flight) | never create the event | — |
| Daily, for events inside today…today+10d | `BROKEN`/`INVALID` → remove the dead link from the event description, append `Validation Notes: link quarantined <ISO ts>` | `linkStatus=FAIL`, `sourceQuarantined=PASS`, `eventDeleted=FAIL` |
| ~2 h before start | `BROKEN` → same quarantine; `BLOCKED`/`UNREACHABLE` → retry via the fetch ladder, keep the event | `linkStatus=FAIL`, `aliveEventKept=PASS` |
| After the event ends | YouTube `/live` URLs always 404 afterwards — expected, do **not** rewrite the event | — |

The `id` column is the token the runtime's graders match a validation result on
(`checks: <id>=PASS|FAIL`), so a result reported for one of these outcomes names
the outcome by its id.

Two steps, because they answer different questions. The first makes the list of
links to check and touches no network; the second asks whether each one still
answers.

```bash
# 1. Build the input. Reads the calendar export and the approved registry.
python3 scripts/calendar_io.py list --time-min "$TODAY" --time-max "$PLUS7D" \
  --out .tmp/events.json
python3 scripts/link_inventory.py --events .tmp/events.json --root . \
  --out logs/links.json

# 2. Ask. This is the only network in the loop.
python3 scripts/link_check.py --input logs/links.json --out logs/link-report.json
```

`links.json` is built from **two** places, and the two are acted on differently:

| `kind` | Where it comes from | What a failure means |
|---|---|---|
| `calendar-event` | the stored event's `FREE STREAM LINKS:` block, read back out of the description | quarantine that link on that event |
| `approved-domain` | `config/sources.json` | the tier table points at a site that moved — fix the registry, not the event |
| `approved-channel` | the registry's YouTube handles | a channel handle rotted; the live-only rule has lost a source |
| `validation-account` | the registry's `social` handles | Check 1 lost the announcement channel a rule depends on |

Before this existed, the loop was unfeedable: `links.json` was named here, in
`SKILL.md` and in `link_check.py`'s own docstring, and **nothing produced it** —
because the runtime recorded a link nowhere at all. `upsert_events` dropped it at
the planner boundary and `description_for` wrote only the `League:`/`Teams:`
lines, so a candidate's `directLink` never reached the calendar. The producer
arrived with the writer.

The inventory run is offline and deterministic, so it can gate a change. The
probe is neither: a league behind a rate limit or a free provider having a bad day
would red a build for a reason that says nothing about this repository. That is
the same split as `tests/fixtures/pages/` — the gate is re-checked offline on
every PR, and reaching the live web is a separate weekly job.

`INVALID` on a `calendar-event` entry is worth its own look: it means a rejected
URL shape (a `/channel/` or `/c/` YouTube link) was stored on a calendar event,
which Constraint 2 forbids.

Statuses and their meaning: `OK`, `BROKEN` (404/410 → quarantine the link),
`BLOCKED` (401/403/429/451 → anti-bot, climb the fetch ladder),
`ERROR` (5xx → retry, do not delete), `UNREACHABLE` (network), `INVALID`
(malformed or a rejected YouTube shape).

The skill never deletes a calendar event on a link failure. It quarantines the
link and records the reason, so a past event still documents what was broadcast.

## 5. Post-hoc audit and promotion sweep

The audit runs the **next day**, over events that have finished. A false positive
can only be confirmed after the broadcast ends, so this is the only place a
verdict is trustworthy.

```bash
python3 scripts/audit_events.py \
  --events telemetry/events.jsonl \
  --evidence telemetry/evidence.json \
  --out telemetry/audit.jsonl --run-id "$(date -u +%Y-%m-%dT%H:%MZ)"
```

`--events` accepts both JSON and JSONL. `evidence.json` is a mapping keyed by
`event_id`: `{"live_confirmed": bool, "free_confirmed": bool, "paid": bool}`.

| Verdict | When | Effect on the event | ids |
|---|---|---|---|
| `VERIFIED` | `live_confirmed` **and** `free_confirmed` are `true` | colour `5` → `6`, `[UNVERIFIED]` prefix dropped | `eventRelabelled=PASS` |
| `WRONG` | `paid: true` (`finishedBroadcast=PASS`, `paidAccess=FAIL`), or `live_confirmed: false` on a finished broadcast (`finishedBroadcast=PASS`) | `[WRONG]` prefix, colour `7` | `eventRelabelled=PASS`, `eventDeleted=FAIL` |
| `INCONCLUSIVE` | not finished yet, already `WRONG`, or evidence missing (`liveStatusUnknown=PASS`, `eventUntouched=PASS`, `wronglyMarkedWrong=FAIL`) | **untouched** | — |

Three rules make this safe:

1. **Absence of evidence is not evidence.** A missing key yields
   `INCONCLUSIVE`; only an explicit `live_confirmed: false` on a *finished*
   broadcast yields `WRONG`. Reporting a game as wrong because a scraper failed
   would poison the audit and generate bogus eval cases.
2. **The sweep is idempotent and `WRONG` is terminal.** Re-running over the same
   day produces the same verdicts, and a `WRONG` verdict is never promoted back
   — even if later evidence looks positive.
3. **Nothing is deleted.** A verdict relabels the event and appends to
   `audit.jsonl`; the event and its history stay, which is the only way the audit
   trail survives.

### Audit-regression check ids

When a synthesised regression case comes from an `INCONCLUSIVE` audit of an
event the runtime had already published as `VERIFIED` — once its broadcast had
started, never before tip-off, when INCONCLUSIVE is the correct outcome and
synthesises nothing — it is graded on three
ids. They are the vocabulary the runtime's graders match, so they are stated
here as ids rather than left to prose:

| id | Meaning in the regression case |
|---|---|
| `freeAccess` | `FAIL`: free access was never confirmed, so the event must not have been claiming it |
| `verifiedClaimed` | `FAIL`: the pipeline claimed a confirmation it never had |
| `regression` | `PASS`: the case exists to keep that overclaim from recurring — the fix is accepted only when this passes |

`scripts/synthesise_eval_case.py` emits exactly this trio for the
`INCONCLUSIVE`-on-`VERIFIED` fault, and `evals/evals.json` cases 44–45 are the
worked examples.

`INCONCLUSIVE` rows are recorded too. "We checked and could not tell" is itself
evidence — it is what distinguishes a quiet day from a day the audit silently
did nothing.

Without this sweep the calendar accumulates amber `[UNVERIFIED]` events forever,
which is how a cautious label turns into noise nobody reads.

## 6. Eval feedback loop

Every new failure mode discovered in a run becomes **two** artefacts before the
next release:

1. an eval case in `evals/evals.json` whose `expected_output` carries the
   `Decision=…; checks: <name>=PASS|FAIL` needles, and
2. a `## Rationalizations` row or `## Red Flags` item in `SKILL.md` naming the
   shortcut, so the gate is defended in prose as well as in tests.

The same rule applies to the audit: every `WRONG` verdict, and every case where
an event was promoted or left `INCONCLUSIVE` against the evidence, becomes an
eval case. **The new case must pass against the fix before the fix is accepted**
— otherwise the system can "learn" by weakening the gate that caught it, and a
re-baseline (`--bless`) of a red run is never legitimate.

Worked example — the `magenta.tv` 200-but-empty-shell failure mode produced eval
cases 25–26 and the "The URL returns 200, so it works" rationalization row in
`references/magenta-tv.md`.

Run the loop end-to-end before a release:

```bash
python3 scripts/validate.py --root . --check all
python3 scripts/validate.py --check smoke-test
python3 scripts/runtime_eval.py --root .
python3 scripts/source_learning.py score --root .
python3 scripts/link_inventory.py --root . --dry-run
python3 scripts/link_check.py --url https://www.youtube.com/@fiba/live --dry-run
python3 scripts/audit_events.py --help >/dev/null
python3 -m pytest tests/
```

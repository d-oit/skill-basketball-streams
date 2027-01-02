## [Unreleased]

### Added

- **All YouTube channels linked from the public calendar are approved.** The calendar's explicit channel links and its direct video links resolve to 12 channels that were not yet in the skill: FIBA 3x3 (`@fiba3x3`), B.LEAGUE International (`@b.leagueinternational`), Super League Basketball (`@SuperLeagueBasketballM`), WNBL (`@wnbl`), FRB TV (`@romania.basketball`), DBB-TV (`@dbb_basketball`), TEAM Ehingen Urspring (`@teamehingenurspring`), DTV Basketball Köln (`@DTVBasketballKoeln`), Heilbronn REDS (`@HeilbronnREDS`), PKF Titans Stuttgart (`@pkf_titans_stuttgart`), SPORT BILD Alles außer Fußball (`@sportbild-allesausserfussball`) and WELT (`@WELTVideoTV`). They are added to `config/sources.json`, `config/youtube-live-queries.json` (channel tabs/RSS plus targeted search queries), `DEFAULT_ALLOWED_HANDLES`, `youtube_tab.CHANNEL_IDS` and `extract_from_evidence.HANDLE_LEAGUE_MAP` where one league is known. Deterministic extraction also strips B.LEAGUE's leading `[International sound]` or `[English]` broadcast tag before parsing the two teams. The four regional club handles and the multi-competition/multi-sport handles `@romania.basketball`, `@dbb_basketball`, `@sportbild-allesausserfussball` and `@WELTVideoTV` stay approved for agent validation without a guessed league; every game still needs per-game free/live proof.

- **`fixture_recall` has a real free-game denominator.** The telemetry fixture list had 37 rows and none marked free, so the metric stayed `n/a` and could not judge search-coverage changes. `scripts/fixtures.py` now reads Sporteurope's public `next-livestreams` catalogue as a fourth fixture source and records each game's `monetizations` list as `free_access` (`[]` = free, non-empty = paid, missing or malformed = `unknown`). The runtime fetches it with the other sources; BBL, BCL and EuroLeague still carry no access field and stay `unknown`.

### Fixed

- **iCalendar revisions are reconciled before fixture conversion (issue #156).** `parse_ics` converted each VEVENT as it closed, so a rescheduled game appeared at both its old and new start, and a cancelled game still appeared once — the cancellation arrives as a separate VEVENT that `_event_to_fixture` dropped in isolation while the earlier confirmed version had already been emitted. Both polluted the recall denominator with games that will never have a matching stream. Parsing is now two-phase: all VEVENTs are collected, revisions are resolved by UID and RECURRENCE-ID (highest valid SEQUENCE wins, missing/invalid/negative reads as zero, ties broken by later DTSTAMP, identical duplicates collapse, conflicting unresolved versions drop the group rather than silently selecting one), and only the survivors are converted. A winning cancellation suppresses its earlier version even without SUMMARY or DTSTART; distinct RECURRENCE-ID values stay separate; UID-less entries pass through independently. Fixture schema and `game_key` are unchanged. Twenty offline cases in `tests/test_ics.py` cover both input orders, duplicates, recurrence instances, floating DTSTAMP timezones, negative SEQUENCE values, and the captured feed.
- **A runaway agent cannot starve the GitHub runner during the skill step.** Four active runtime runs (51870260227, 51984914650, 52366755264, 52566073998) were stopped by the runner with `The runner has received a shutdown signal` 143–173 s into `opencode run`, with no kernel OOM line in the log; memory pressure is the working cause. `agent_guard.py` now takes `--max-memory-mb` (the runtime passes 4096 MiB), kills an over-cap attempt, records `peak_rss_mb` in telemetry, and retries the fallback model; a cap hit is `FAILED_MEMORY`, and the deterministic candidates and write steps still run when both attempts hit it.
- **Deterministic extraction understands `@legabasket`'s scheduled-broadcast titles.** The channel writes `🔴 LIVE | Napoli Basket - Virtus Bologna | 14ª Giornata SerieA SisalClub 26/27`; the leading `LIVE |` wrapper and trailing round block hid the pairing, so Napoli Basket vs Virtus Bologna was rejected as not naming two teams even though its scheduled start, approved channel and direct YouTube link were present. The extractor now removes that channel-specific wrapper and accepts only an exact two-half dash pairing; a title with three parts is still rejected. Direct-link and approved-channel rules are unchanged.
- **The calendar plan summary names the same ten-day window the planner uses.** `runtime-daily.yml` still computed its summary cutoff with `timedelta(days=7)` after the planner and list snapshot moved to `window_days: 10`, so the job summary showed a shorter eligibility window than the run actually enforced. The cutoff now matches `config/calendar.json`, pinned by `tests/test_runtime_window.py`.
- **"Mailand" and "Milano" are the same club for duplicate detection.** A 2026-12-28 candidate called "Armani Olimpia Mailand" did not match the stored VERIFIED "Armani Olimpia Milano" event; with a 75-minute tip drift neither the slot matcher nor the same-day guard fired, and three duplicate creates were planned. `TEAM_TOKEN_ALIASES` now maps the German exonym `mailand` to `milano`, with regression tests in `tests/test_team_tokens.py` and `tests/test_upsert_events.py`.

## [1.17.1] - 2026-12-28

### Fixed

- **Sporteurope rows are `VERIFIED` only after the rendered page shows the exact event as `UPCOMING` or `LIVE`.** The deterministic extractor hardcoded `state: UNVERIFIED`, so a game that had already passed the official `Nur Gratis` + `Basketball` selection and Scrim page verification still appeared as `[UNVERIFIED]` with the Banana colour. The Scrim sandbox now reads the main `asset-meta` status and start instant, `sporteurope_evidence.py` requires both to match the API row, and `extract_from_evidence.py` marks the row `VERIFIED`. A sidebar `UPCOMING` card for another game cannot satisfy the check, and a page whose main badge is `HIGHLIGHTS` or `REPLAY` is rejected. The visible-title check also accepts API abbreviations such as `Hertener Löwen e.` against the page's `Hertener Löwen e. V.` via the shared token comparison. Verified locally on 2026-12-28: all 14 Sporteurope calendar links rendered with `UPCOMING` and matching starts; 14/14 became `VERIFIED`.

## [1.17.0] - 2026-12-28

### Added

- **`@aycorpsports` is an approved YouTube source.** Operator-requested AYCORP Sports (`UCpJXOJYrJhXzgGcjL9Qdeiw`) carries regional US high-school and Christmas-tournament basketball live and free on public YouTube. It is registered in `config/sources.json`, `config/youtube-live-queries.json` and the Tier 6 allow-list; because it is not a German league, every game still passes the full seven-check pipeline. Verified 2026-12-28 with two live and two upcoming broadcasts.
- **`@dynbasketball` and `@aycorpsports` join the in-day league watch.** Both are flagged `"watch": true`, so `league-watch.yml` re-polls their `/streams` tabs and RSS feeds at 12:30, 16:30 and 20:30 UTC instead of waiting for the next daily run. AYCORP uses the `basketball_nba` title filter to drop non-basketball uploads before watch-page enrichment; Dyn has no filter.

### Changed

- **Channel IDs are mapped for watch-page lookups.** `scripts/youtube_tab.py` resolves `@dynbasketball` (`UCCZUPWzG8DALMNwAVy5OEZQ`) and `@aycorpsports` (`UCpJXOJYrJhXzgGcjL9Qdeiw`) directly, and `DEFAULT_ALLOWED_HANDLES` includes AYCORP.
- **Deterministic extraction understands both channels' title conventions.** `scripts/extract_from_evidence.py` now reads Dyn's `Team A - Team B (competition)` titles and strips AYCORP's `- Basketball 2026/27 - AYCORP SPORTS` suffix before applying the existing exactly-two-teams rule. AYCORP tournament-day blocks (`DAY 2 (Games 1-4)`) still name no pairing and stay rejected; the change does not guess teams or widen the dash rule to other channels.
- **Documentation and tests pin the expanded allow-list and watched-channel set.** `references/approved-sources.md`, `references/youtube-live-search.md`, `docs/runtime.md`, `SKILL.md` and `README.md` name the new channels; the YouTube and league-watch tests assert the channel IDs, filters and watched set.

## [1.16.0] - 2026-12-28

### Added

- **Sporteurope free-Basketball pages are verified with pinned Scrim before they can become calendar candidates.** The official `/livestreams` filter Zugang "Nur gratis" + Sportart "Basketball" is still selected from the public `next-livestreams` API by the existing Phase 0 pre-read. `scripts/sporteurope_evidence.py --evidence .tmp/phase0-evidence.json --update-evidence` then renders every selected event page through pinned Scrim 0.3.0 in `scripts/scrim_sandbox.py` — a fresh `unshare -Urn` network namespace, an SSRF-filtering `CONNECT` proxy over a Unix socket, and no direct egress. A game survives only when the visible title names it and the page carries Basketball plus a media marker (`Video-Livestream`, `<video>`, `.m3u8`, `.mpd` or schema.org `VideoObject`); the verified subset replaces `sporteurope.games` and carries `verification.verified_at`. `extract_from_evidence.py` independently rejects any row without `page_verified`, `basketball_marker` and `video_livestream_marker`. This is page evidence, never playback proof. Measured 2026-12-28: 58/58 selected pages verified, and a 10-day runtime-shaped run produced 14 verified rows with 0 proxy denials.

- **ProB is no longer rejected merely for being ProB.** It is eligible only when the official Sporteurope free filter lists that exact game and Scrim verifies its page; a paid ProB row, a generic-source ProB claim, and ProA remain rejected. `upsert_events.py` no longer carries a blanket ProB exclusion; it now requires `page_verified: true` and a `sporteurope.tv` sourceReference for any ProB candidate. Evals 42, 69 and 70 encode the boundary: paid ProB and generic-source ProB are skipped, an officially listed and page-verified ProB game is created.

- **Scrim 0.3.0 is pinned by source digest and built locally.** `scripts/install_scrim.py` downloads the codeload archive for commit `2c61e8d87769eb45c9a08dfb6d8b7786539debb9`, verifies its SHA-256 before extraction, rejects absolute and `..` members plus unsafe links, builds with `cargo build --release --locked`, and requires the binary to report `scrim 0.3.0`. A failed digest or version stops before any Scrim process starts. `scripts/scrim_sandbox.py` is the only production launcher.

- **Deterministic candidate extraction from phase-0 evidence (issue #147).**
  `scripts/extract_from_evidence.py` reads `.tmp/phase0-evidence.json` and
  emits candidate-shaped records without invoking any LLM. Previously the
  runtime depended on the OpenCode agent returning one correctly fenced JSON
  block in its final transcript; a timeout, cancellation, or prose-only
  response meant zero candidates even though phase-0 evidence had been
  collected. The deterministic adapter applies strict gates (approved channel,
  accepted URL shape, not-a-game format filter, parseable future start,
  exactly two teams parsed from the title, league inferred from single-league
  channel handles) and emits rejected records with stable machine-readable
  reason codes. Nothing is guessed. Candidates carry `extraction_source:
  "deterministic_phase0"` and full provenance back to the source video.
  `tests/test_extract_from_evidence.py` covers 20 cases.

- **Structured agent telemetry (issue #148).** `scripts/agent_guard.py` gains
  `--telemetry-out`, writing a JSON document recording every attempt — model,
  elapsed time, bytes written, failure reason, and a stable outcome code
  (`SUCCESS`, `FAILED_TIMEOUT`, `FAILED_STALL`, `FAILED_START`,
  `FAILED_NO_OUTPUT`, `FAILED_EXIT`, `FAILED_BUDGET_EXHAUSTED`). A cancelled
  or timed-out run is now distinguishable from a valid zero-candidate run.

- **Auditable source lifecycle ledger (issue #149).**
  `scripts/source_ledger.py` records source discoveries from phase-0 evidence
  into an append-only JSONL ledger with explicit lifecycle states
  (`DISCOVERED`, `PENDING_APPROVAL`, `APPROVED`, `REJECTED`, `RETIRED`).
  Deduplication is by stable YouTube channel ID, never by handle spelling.
  Approval and rejection actions record timestamp, reviewer, and evidence
  URLs. Channel-level approval does not bypass per-game free-access checks.

- **Machine-readable run decision report (issue #150).**
  `scripts/decision_report.py` emits a concise JSON + Markdown report making
  the entire decision chain visible: videos discovered, candidates extracted
  (deterministic + LLM, merged and deduped), rejections by reason code,
  pending source approvals, duplicates, planned/created/updated events, and
  calendar write errors. Terminal outcome states: `SUCCESS_CREATED`,
  `SUCCESS_NO_ELIGIBLE_EVENTS`, `SUCCESS_DRY_RUN`, `PARTIAL_LLM_FAILURE`,
  `FAILED_EXTRACTION`, `FAILED_CALENDAR_WRITE`, `CANCELLED`.

- **Workflow: deterministic extraction runs before the LLM stage.**
  `runtime-daily.yml` now runs `extract_from_evidence.py` and
  `source_ledger.py record` immediately after the phase-0 evidence pre-read,
  before the OpenCode agent stage. The candidate merge step combines
  deterministic and LLM candidates (deduped by `game_key`), so an agent
  timeout cannot discard deterministic candidates. A decision report step
  runs at the end of every run (`if: always()`), and the new artifacts
  (`decision-report.json`, `agent-telemetry.json`,
  `candidates-deterministic.json`, `source-ledger.jsonl`) are uploaded and
  persisted to the telemetry branch.

- **`Run the skill` names the command it was running when it gets SIGTERM.**
  Run 51870260227 (2026-12-26) ended with exit 143 and GitHub said only
  "Process completed with exit code 143": the transcript was empty, and nothing
  in the log named which of the step's commands was interrupted. Every command
  in the step now logs its stage name before it starts, and a `TERM`/`INT` trap
  prints a `::warning::` annotation with the stage and the command bash was
  running (`$BASH_COMMAND`). The trap also appends a warning block to the job
  summary itself, because a cancelled job skips the later `if: always()` steps.
  The agent run's exit code (124 timeout, 143 SIGTERM, other) and elapsed time
  are logged, and that code still becomes the step's exit code, so
  `continue-on-error` behavior is unchanged. The final Job summary step warns
  when `steps.skill.outcome` is not `success` or candidate extraction failed,
  and names the last stage started from `.tmp/skill-stage.txt`.
  `tests/test_agent_run_transcript.py` pins the stages, the trap, the exit code
  and the summary warning.

- **Sporteurope.TV's Zugang "Nur gratis" + Sportart "Basketball" selection is now part of discovery.** The `/livestreams` filters are client-side only, so the direct-list rung reproduces them from the public `next-livestreams` API (`profile.sport_type.slug == "basketball"`, empty `monetizations`), builds `https://sporteurope.tv/<profile.slug>/<event.slug>` links, and the Phase 0 evidence pre-read places the next-10-day selection under `sporteurope` in `.tmp/phase0-evidence.json` for the daily agent. ProB then becomes admissible only when that official selection lists the exact game and Scrim verifies its event page (below); NBBL/JBBL and valid free Regionalliga rows are discoverable.
- **Read-only audit for similar existing calendar entries.**
  `scripts/audit_calendar.py` reads a `calendar_io list` export or calls the
  list-only calendar path, keeps entries in the same 10-day forward window as
  the planner, and groups similar entries with each entry's state, start/end
  time and parsed stream links. It has no calendar write path; `--json` and
  `--out` produce a machine-readable report. `--markdown` renders a job-summary
  section, and the daily runtime appends it from the existing `.tmp/existing.json`
  snapshot, listing similar groups on each run (or naming a missing snapshot)
  without adding a calendar call, credential or write path to that report step.

### Changed

- **The daily workflow verifies Sporteurope pages before deterministic extraction.** `runtime-daily.yml` enables unprivileged user namespaces, builds the pinned Scrim binary once, and runs `sporteurope_evidence.py --update-evidence` inside the `Run the skill` step after the Phase 0 fallback and before `extract_from_evidence.py`. The agent prompt now describes only the verified `sporteurope.games` subset. The step passes `--allow-failures` so one dead event page cannot discard the other verified games, but every failed page is printed as `WARN:`, recorded in `verification.failures`, and removed from the evidence; raw API rows can never reach the planner. The existing planner and calendar write gate are unchanged.

- **Every workflow pins the Node 24 majors of the actions it runs.** The runner
  force-runs a Node 20 action on Node 24 and annotates each job that does
  ("Node.js 20 is deprecated"), and every job of the 2026-12-25 run carried that
  annotation for `actions/checkout@v4`, `actions/setup-python@v5` and
  `actions/upload-artifact@v4`. So `actions/checkout` (v7.0.1),
  `actions/setup-python` (v7.1.0), `actions/upload-artifact` (v7.0.2),
  `actions/download-artifact` (v8.0.2) and `github/codeql-action` (v4.39.7) are
  now named by full commit in **every** workflow, not by tag — `verify.yml`
  already required that of itself, and its pin table now lists all five
  releases for the next update. Each input used here
  (`python-version`, `cache`, `cache-dependency-path`, `fetch-depth`, `name`,
  `path`, `if-no-files-found`, `retention-days`, `languages`, `queries`,
  `category`) exists unchanged in the new majors, and neither breaking change
  reaches this repository: `setup-python@v7` dropped the `pip-install` input,
  which is unused, and `download-artifact@v5` changed the extraction path for a
  single artifact downloaded **by ID**, while both downloads here name their
  artifact (`name:`). `codeql-action` moves with them because v4.39.7 is also
  the release that fixes GHSA-r4rr-x8p7-qv2x, a token exposure in `init` that
  affects custom workflows of exactly this shape.

  The pin is a rule now, not a habit: `check_workflow_pins.py` — already a
  `validate.yml` step and the `workflow-pins` sensor — also fails a `uses:` that
  names a tag or a branch, for the same reason it already failed a mutable
  `raw.githubusercontent.com` ref. Prose about a tag in a comment is not read as
  a claim, so `verify.yml`'s own pin table stays legal, and `./…` / `docker://`
  references are left alone because they are not upstream code that can move.

### Fixed

- **A failed Scrim navigation is not read as a valid page.** Scrim 0.3.0 still exits 0 on a failed navigation and puts `Navigation failed: …` in the returned document (d-oit/scrim#11, with the fix in the still-open d-oit/scrim#12). `scrim_sandbox.py` scans for that diagnostic and marks the row `navigation_failed`; it never accepts exit 0 alone. Keep the check when the pin moves.

- **The harness installer retries a transient download failure.** `do-harness verify` failed twice when `raw.githubusercontent.com` answered HTTP 503 `Backend.max_conn reached` while fetching the pinned `install.sh` (PR #143 run 51926252067 and main run 52083512365). `download()` in `scripts/install_harness.py` now retries HTTP 429/5xx and connection errors up to four attempts with short backoff, while a missing URL still fails at once; the pinned commit and SHA-256 check are unchanged.

- **A silent or stalled agent run is detected in 3 minutes and retried with the fallback model.** GitHub run 51958503317 spent 40 minutes with a zero-byte transcript and then failed at candidate extraction. Root cause: the free OpenCode Zen stream (`opencode/deepseek-v4.1-flash-free`) intermittently accepts a request and never sends a first token — `opencode run --format json` writes nothing, debug logs stop at `llm runtime selected`, and it never exits. Reproduced locally with the exact CI invocation, with a short prompt, and both with and without `--port`; it is intermittent per request, so the PONG probe can pass and the full run still stall. `scripts/agent_guard.py` now owns `.tmp/transcript.json`: it kills an attempt after 180 s without stdout (or when the 40-minute budget ends), retries once with the fallback model (`FALLBACK_MODEL`, `opencode/big-pickle`), gives each attempt a fresh transcript so failed output never mixes with a successful retry, and exits 1 early if both fail. The outer `timeout` remains as a hard backstop. Offline tests cover silent, mid-stream stall, empty-exit, non-zero-exit, same-model retry and total-budget cases with a stub CLI.

- **The agent prompt reaches the model as written, not as bash rewrote it.**
  `Run the skill` passes the prompt as one **double-quoted** argument, and
  inside double quotes a bare backtick is command substitution — so every
  backticked word in the prompt was executed by the shell first. Measured on run
  51810153388 (2026-12-25): `line 84: /streams: No such file or directory`,
  `results: command not found`, `rss_url: command not found`, `streams_url:
  command not found`, `.tmp/: Is a directory`, `glob: command not found`,
  `.tmp/phase0-evidence.json: Permission denied`, and a `watch(1)` usage block
  printed where the prompt said "webfetch a `watch` page". The model was
  consequently told *"gitignored, so  will never list this file"* — the
  sentence naming the attached Phase 0 evidence file arrived with its subject
  deleted, which is exactly the pre-read the prompt spends a paragraph
  establishing. The backticks are escaped now, as the `` ```json `` fences
  already were, so `$NOW_UTC` and `$DRY_RUN` still expand while the prose
  arrives verbatim; `tests/test_runtime_prompt.py` runs the real invocation
  against a stub `opencode`, fails on an unescaped backtick (verified against
  the unfixed workflow), and pins that the runtime values are still substituted
  — a prompt carrying the literal `$NOW_UTC` would stamp every candidate with a
  string the planner rejects. The same corruption ran silently in the 12:30 job
  that still passed, because a mutated prompt only costs the run when nothing
  else salvages the answer.

- **Similar calendar entries are never created twice.** Before any create, the
  planner now treats a same-day same-pairing same-competition entry outside the
  ±30-minute slot as the same game: `VERIFIED`/`WRONG` is skipped and
  `UNVERIFIED` is updated or promoted in place instead of duplicated beside it.
  A second candidate naming a game already planned as a create in the same run
  is `skip`ped, with its stream link merged into the first create row. The
  apply-time duplicate guard repeats the same-day similarity check, club-name
  matching folds translated city spellings (`Bayern Munich` = `FC Bayern
  Muenchen`) and club prefixes such as `FC`, and `SKILL.md`/references tell the
  agent to read existing titles and descriptions for similar entries, not only
  exact times and `Teams:` lines.

## [1.15.0] - 2026-12-16

### Added

- **An in-day discovery pass for the approved league channels (issue #122).**
  The runtime looks once a day at 08:30 UTC, and `@legabasket`/`@basketliga`
  publish late: measured 2026-12-10, the Varese vs Maxima Roma broadcast (tip
  2026-12-13 11:30 CET) appeared on `@legabasket` at 16:34 UTC, eight hours
  after that morning's pass, and the next pass was ~16 hours later — so an
  Italian Sunday game could be played before anything looked again, after
  which the live-only gate rejects it permanently. Both channels now carry
  `"watch": true` in `config/youtube-live-queries.json`, and
  `.github/workflows/league-watch.yml` re-polls them at 12:30, 16:30 and 20:30
  UTC through `scripts/league_watch.py` (RSS + `/streams` + up to six watch
  pages per handle — no search API, no model). It diffs the poll against
  `league-watch-state.json` on the `telemetry` branch and dispatches the full
  runtime (`repository_dispatch: streams-refresh`, which the daily workflow
  already listened for) **only** when an *actionable* row appeared — one that
  carries `scheduled_start` or `is_live_now` — or when either changed. A new
  upload does not qualify: both channels post highlights and full-game VODs
  (`@basketliga` after every round) that the live-only gate rejects before
  Check 1, so dispatching on them would buy one model call per upload to be told
  "not a live broadcast". They are still recorded in the state and the candidate
  ledger. A quiet pass spends two requests per handle and no LLM quota. A
  poll where no channel answered on any surface
  fails the job instead of reporting a quiet day: `youtube_tab.discover()`
  returns `videos == []` for a dead network exactly as for a quiet channel,
  which is why `discover(report=…)` now records which surfaces answered.

- Evaluate Scrim (strelov1/scrim, MIT, pinned 0.1.1) as an experimental renderer: an opt-in, held `scrim` rung in `scripts/render_ladder.py` (never in a default or host ladder; refused unless `SCRIM_ENABLE=1`; top-level SSRF guard; argv-list subprocess with least-privilege env, hard timeout and output cap), the repeatable test-matrix harness `scripts/scrim_benchmark.py` (fail-closed: no network until explicitly enabled), hand-authored loopback fixtures in `tests/fixtures/scrim/`, the measured record `docs/scrim-benchmark-results.json` and the go/no-go decision `docs/scrim-evaluation.md` — currently **no-go**, held because Scrim's own `ureq` subresource requests cannot be forced through an SSRF-aware egress proxy (issue #104).

- Add official East Asia Super League and EuroLeague Women YouTube channels with territory-aware validation.

- Expand DAZN free-to-view policy for 2026/27 men's Super League Basketball; require exact-event playback verification in Germany.

- Add targeted EASL, EuroLeague Women, FIBA Europe Cup and Liga Sudamericana discovery queries and regression evals 58–60.

- **Added the official PGE Basket Liga YouTube source (`@basketliga`).**
  The 2026/27 league guide says usually four games per round are free on
  YouTube, and its fixture schedule marks the selected games; the remaining
  games are carried on Polsat. Added the channel ID
  `UCT3PGkIHb_jd6Nr8dmQGUMQ`, its RSS/`/streams` pre-read, and Polish/English
  Live-filter queries. The source is `selected`, not globally free: each
  fixture still needs its official YouTube marker and a real live/upcoming
  broadcast. Evidence: official league guide (2026-09-30) and schedule,
  verified 2026-11-13. Added eval cases 56–57.

- **League labels match on tokens, not word order.** The 2026-11-13 dry run
  stored "FIBA Women's EuroBasket 2027 Qualifiers" while the agent re-read
  "FIBA Women's EuroBasket Qualifiers 2027" — same tokens, different order —
  and the old substring rule read two competitions, so neither the matcher
  nor the same-day guard fired. `_leagues_compatible` is now a token-subset
  check (empty label still constrains nothing; disjoint labels still never
  match). New eval case 55 (`leagueWordOrder`).

- **Fixture fetches retry transient failures.** The same 2026-11-13 run
  fetched zero fixtures (EuroLeague 429) and one attempt per source meant a
  single throttle killed the tip anchor and the fixture-driven second search
  pass for the whole run. `fetch_with_retry` retries 5xx, transport faults
  and throttle-429s (honouring `Retry-After`, exponential backoff, 2 retries),
  fails fast on bot-challenge 429s / 401 / 403 / 451 / 404 / 410, and ledgers
  every attempt.

- **Tip times are pinned to the fixture feed, with a same-day backstop.**
  The 2026-11-13 dry run caught the agent reading 13:50 for a 15:00 game —
  70 minutes past the match window — and planning a duplicate next to the
  VERIFIED event. `plan_upsert --fixtures` now snaps an unambiguous candidate
  (same pairing, compatible league, same UTC date, exactly one fixture) to
  the feed's start before eligibility, matching and event creation, and says so
  in the plan row; a same-pair same-league same-date collision against a
  settled event skips instead of creating (covers feed-less DBB games, exempts
  `UNVERIFIED` promotions). New eval case 54 (`fixtureAnchored`).

- **Search asks for games that exist, and learns the ones it missed.**
  `scripts/queries.py` merges per-fixture queries (`ALBA Berlin Bayern live
  kostenlos`) into the Phase 0 run (`run_daily.py --fixtures`, capped so a
  60-game window cannot burn a free tier), and the telemetry job runs a second
  ladder pass with them after the fixture fetch — same ledger, appended, with
  cross-pass duplicates dropped. A keyless `direct-list` rung fetches the free
  listing pages in `config/direct-lists.json` (MDR livestreams, sportschau
  basketball); a `youtube-expand` post-pass resolves `@handle`/`/channel/` URLs
  the search hits merely mentioned into full tab+RSS leads (bounded, quarantined
  until Check 3 / `approve_source.py`). Every ledger row carries its `query`, so
  per-query hit rates are evidence; `queries.py --suggest` inverts the join for
  self-improvement (fixtures no row covers become tomorrow's advisory-only
  search list). New eval case 53 (`fixtureQuery`).

- **Approved the ENBLeague and LBA Serie A YouTube channels (Tier 6).**
  `youtube.com/@ENBLeague` streams every league game live free (schedule at
  `enbleague.eu/schedule`); `youtube.com/@legabasket` streams full Serie A
  games live free, scheduled ~1–3 days before tip. Both verified live
  2026-11-11 after their upcoming streams were found missing from the
  calendar. New `config/sources.json` Tier 6 entries, `DEFAULT_ALLOWED_HANDLES`,
  YouTube Live queries, and eval cases 48–49 (upcoming passes, ended full game
  rejected).

- **Magenta free block is not EuroLeague-only.** DBB national-team games (all
  free under the Telekom–DBB deal to end of 2029) and select EuroCup free games
  appear under `KOSTENLOS & OHNE LOGIN`; a `webSearch` excerpt of
  `magenta.tv/sport` counts as announcement evidence. New eval case 50 (DBB
  Check 1 without a per-game marker).

- **YouTube discovery no longer depends on the Live-filter results pages.**
  All 12 `results?search_query=&sp=EgJAAQ` URLs returned boilerplate to a
  non-JS client while 8 in-window ENBL games sat scheduled on `@ENBLeague`.
  New `scripts/youtube_tab.py` (stdlib, keyless) discovers via the
  server-rendered `/streams` tab, RSS feed and `watch`-page
  `liveBroadcastDetails`; the Phase 0 ladder gains a `youtube-tab` rung, and
  `youtube-live-searches.json` now carries per-channel RSS/`/streams` URLs the
  runtime `webfetch`es directly. The `render-arena` rung additionally emits one
  ledger row per `/tv/` program link from the rendered arena (e.g.
  `live-deutschland-ungarn`), so per-game magenta URLs are recorded even when
  no search backend indexes them. New eval case 51 (channel-tab lead passes
  the live-only/future-only gate).

- **The agent is handed the bot-blocked surfaces pre-read, not just their URLs.**
  Measured 2026-11-12: the agent runtime (`webfetch` + `websearch` only) got
  boilerplate from every YouTube tab and 404s from all 7 channel RSS feeds,
  and the 858-byte shell from `magenta.tv/sport` — while the runner read both
  surfaces seconds earlier (207 YouTube videos, 24 arena links incl.
  `live-daenemark-deutschland` and `live-portugal-deutschland`).
  `run_daily.py --evidence-out` records the newest channel videos with
  watch-page starts plus the rendered arena (markers, text, per-game links)
  into `.tmp/phase0-evidence.json`, attached to the agent prompt; the file's
  verbatim same-run evidence is the agent's Check 6/7 proof for exactly the
  URLs named there, cited with its `recorded_at`. Eval case 52.

### Fixed

- **Check 5 no longer rejects early tips on approved league channels.** The
  2026-12-10 sweep found an eligible LBA Serie A broadcast on `@legabasket`
  (Pallacanestro Varese vs Maxima Roma, 11ª Giornata, tip 11:30 CET) absent
  from the calendar while German-scheduled sources filled it: the only
  structural gate it could fail is the "typically 14:00–23:00 CET" kickoff
  band in Check 5, and Italian games regularly tip at 11:30/12:30/15:00 CET.
  `references/validation-workflow.md` now scopes that band to club and
  broadcaster listings — a verified live/upcoming broadcast on a Tier 6
  channel in `config/sources.json` passes `dateTimeRange` at any CET kickoff
  time inside the today…today+10d window, and SKILL.md Check 5 says the same.
  Added eval case 66 pinning an 11:30 CET LBA broadcast as CREATE.

## [1.14.5] - 2026-12-13

### Fixed

- **Phase 0 spent its query budget on games played two months ago.** The
  telemetry `fixtures.jsonl` is an idempotent append of every 10-day window
  ever fetched, so #120's round-robin gave each league a turn — to the
  *oldest* row in each source. The three real runs after #118 (2026-12-11,
  12-12 and 12-13) named only October games and all read `recall=0.0`
  (eligible 4/5/4). `fresh_fixtures()` now keeps only the forward window
  `fixtures.py` fetched (`[start of today UTC, +days+1)`, default 10) and
  sorts oldest-first before the cap; a fixture with no parseable `start` is
  dropped rather than guessed. Replaying the real 2026-12-13 fixture file
  now yields 12 queries naming six games — three BBL and three BCL, all
  inside the current window. `--suggest` still sees the whole history,
  because self-improvement needs every missed game, not just today's.

## [1.14.4] - 2026-12-09

### Fixed

- **The query cap starved a whole league by file position.** `fixtures.jsonl`
  is written source by source and starts with 84 BCL rows before 83 BBL rows,
  so a cap of 12 fixture-derived queries always covered six BCL games and
  **zero** BBL games. `expand_queries_tagged` now interleaves by source before
  applying the cap; the same budget covers three games a side. Fixtures with
  no declared source keep their exact previous order.
- **The text behind game attribution is now recorded.** `names_a_team()` may
  read a result's title as well as its URL, but `normalise_row()` dropped the
  title — so a `game_key` whose only evidence was the title could not be
  re-derived by a later reader. Candidate rows now carry `title`.

### Changed

- Documented the "worth watching" replay result in `docs/runtime.md`: no
  production run has happened since #118, but applying the new attribution to
  the real recorded fixture-derived queries names games and lowers the
  capture-biased ratio, which confirms the mechanism without claiming a
  production result.

## [1.14.3] - 2026-12-09

### Fixed

- **`recall` was measured over live-looking URLs, not games.** The published
  number `0.007` (30/4601) counted 4601 distinct URLs as games — 2479 YouTube
  watch pages, 141 site roots, and broadcaster landing pages hit 242 and 230
  times. Measured 2026-12-09, **zero** of 38,264 `live_signal=True` rows carried
  a `game_key`; all 168 keyed rows came from the agent, which deliberately
  asserts no live signal. `recall_metrics` now excludes URL-only buckets and
  reports them as `unattributed_urls`.

### Added

- **Fixture identity now travels with the query.** `expand_queries_tagged()`
  returns each derived query's fixture `game_key` and teams alongside the query
  text; `expand_queries()` keeps its plain-string contract. A query claimed by
  two fixtures (same teams, different dates) carries **no** identity — like the
  existing rule for a URL that names two games, attributing it to either would
  be a coin flip dressed as data. The CLI publishes the map as `query_context`.
- **Phase 0 rows can name a game.** A hit from a fixture-derived query gets that
  fixture's key only when its URL or title names one of the fixture's teams.
  Measured 2026-12-09, a game-specific BCL query returned both a league landing
  page and a season-draw article; without the team check those would be tagged
  as observations of that game. Base-query and canary hits stay URL-only.
- **`capture_biased` warning.** Games named only by a capture outcome are
  counted separately: capture is what named them, so a ratio over that sample
  is flattering by construction. Replaying the historical ledger gives
  `recall=0.882 (30/34)` with `capture_biased=34` — an artifact, not an
  improvement, and now labelled as one.

### Changed

- `metrics.py` prints `url_only=N (not games, excluded)` and
  `capture_biased=N (games named only by their outcome)` when either applies.
- The earlier "BCL routing bug" diagnosis was **wrong** and is corrected in
  `docs/runtime.md`: BCL's 496 rows / 52 URLs (not 730) were not mis-routed — no
  search backend anywhere emits `game_key`. The agent simply never proposes BCL
  games. Query-derived identity fixes the cause rather than the symptom.

## [1.14.2] - 2026-12-09

### Fixed

- **`fixture_recall` was measured over fixtures that could never have a stream.**
  Both fixture leagues stream *selected* games only (`free_access: "selected"`
  in `config/sources.json`), so a schedule full of paid and placeholder games
  was being counted as ground truth and every one of them as a miss. The
  headline number was `0.006` (29/4497), which reads as "the pipeline is blind"
  when what it actually measured was "the pipeline was asked to find free
  streams for games that do not have one" — 84 of BCL's 167 in-window fixtures
  are season placeholders, and most of the rest are behind a broadcaster. The
  ratio is now measured over fixtures with `free_access: "free"` only.

### Added

- **Every fixture now carries `free_access`** (`free` / `paid` / `unknown`),
  written by all four parser rungs (`scripts/fixtures.py`). It is derived from a
  *measured* marker and never from a guess, and the declaration is per source
  (`FREE_ACCESS_BY_SOURCE`) for the same reason `kind` is: a declaration cannot
  be confused by the content of a response. Measured 2026-12-09, **neither
  source has one** — the BBL iCalendar feed's entire property set is identity
  plus an always-empty `DESCRIPTION`, and the BCL payload's 42-field game object
  says nothing about broadcast — so both are declared `none` and every fixture
  is `unknown`.
- `unknown` is a **value, not a failure**: it is counted in neither the
  numerator nor the denominator, and folding it into either side would be the
  same defect as counting an `INCONCLUSIVE` audit verdict as correct. A fixtures
  file written before this field existed, and any unrecognised value, read as
  `unknown` rather than `free`.
- `fixture_recall` reports `free`, `paid`, `unknown_access`, `eligible` and
  `surfaced_free` alongside the ratio, so a reader can see how much of the list
  the number covers. `unseen` still counts **every** fixture: a paid game nobody
  surfaced is not a recall failure, but it is not a success either.

### Changed

- **The fixture summary says why a ratio is missing instead of printing a bare
  `n/a`.** With no free fixture the line reads
  `fixture_recall=n/a (no fixture states free access; 167 fixture(s), 0
  known-paid)` — the state this repo is in today, and a worse-looking and true
  number. `metrics.py` distinguishes it from the "no fixtures persisted" case.
- BCL does publish access — on `en/where-to-watch`, 17 rights-holder rows — but
  by **country**, not by game (a `?country=de` request returns the identical
  list), and this repo's calendar is one timezone. Recorded as the finding, not
  consumed.

## [1.14.1] - 2026-12-09

### Fixed

- **The audit graded only the games that happened to be late.** `precision` read
  `1.000 (73/73 judged)` and the number was close to meaningless: of 157 rows on
  the telemetry branch, **84 were `INCONCLUSIVE` and every one carried the same
  reason — `broadcast has not finished yet`** — and 43 distinct events were never
  judged at all. The cause is a timing mismatch, not a data gap: the runtime
  lists the calendar from *today* forward, so a game leaves the ledger on the day
  it is played, which is the first day the audit could judge it. A sweep fed only
  the current run's events therefore saw nothing but games that had not started.
  `audit_events.py --reaudit-days` keeps finished events in the sweep for a
  bounded trailing window, and `--events` is now repeatable so the audit job can
  sweep the branch history and this run's ledger together (deduped by
  `event_id`).
- **The artifact download was erasing the history it needed.** `run-ledger`
  extracts into `.tmp/telemetry`, which in that worktree *is* the telemetry
  branch, so `events.jsonl` — the whole append-only history — was replaced by
  today's rows on every run. The run's own events are now copied to
  `run-events.jsonl` before the download, and the audit is fed both. The
  `inputs` guard accepts either ledger, because a failed runtime produces no
  artifact and that is exactly the day an unjudged false positive is most likely
  to be sitting on the branch.
- **`evidence.json` grew without bound and would have capped the window.**
  `event_ledger` rewrites it every run from the branch copy plus this run's
  findings, so it kept one entry per event ever written. That was harmless while
  the audit saw one day; with a re-audit window it decides how far back the sweep
  can reach, because an event whose evidence was pruned reads `INCONCLUSIVE — no
  evidence recorded` forever. `event_ledger --evidence-retention-days` retires
  exactly the entries past the window, and the workflow reads **one** value —
  `REAUDIT_DAYS` — for both, so the two cannot drift apart.

### Changed

- **`docs/runtime.md` says where the sweep's history comes from**, and why the
  precision it reports was flattering: a metric computed only over the rows that
  arrived early enough to be visible can only ever look good. `PRODUCT.md`'s
  `audit-verdict` sensor now states the timing property it relies on.

## [1.14.0] - 2026-12-08

### Added

- **A game-only gate for YouTube, because live and free is not the same as a
  match.** On 2026-12-06 `@BasketballCL` published six live press conferences,
  and a sampled one (`lU3BtJGI5EI`) is a real live broadcast with
  `liveBroadcastDetails` and `lengthSeconds: 0` — it cleared free access,
  liveness, the allow-list, basketball-specificity, the window, the link and the
  player, and two teams can be read out of its title, so the planner would have
  stored it. Nothing asked whether a game was being played: `relevance.py`
  stands down for an approved channel by design, and a press conference on a
  basketball channel is not off-topic, it is off-format. `scripts/game_content.py`
  now rejects press conferences, draws, interviews, podcasts, previews,
  training, watch-alongs and edited packages, wired into `classify_stream` after
  relevance and before the live gates. It fails open — an unrecognised title
  passes and Check 2 still decides — and it matches German compounds with their
  prefixes (`Spielzusammenfassung`, `Pokalauslosung`) and their plurals.
  Eval case 63 pins the observed payload.
- **Toyota DBBL and Dyn Basketball are approved YouTube sources, for the Pokal
  only.** The DBBL's post of 04.12.2026 sends all eight Pokal round-of-16 games
  to free live YouTube: *"Alle Spiele live und kostenlos auf dem offiziellen
  YouTube-Kanal der Toyota DBBL"*, with *"Panthers gegen Nördlingen und ALBA
  gegen Herne laufen live und kostenlos bei @dynbasketball"*. Both channels were
  verified against a sampled broadcast (`qRMvBvp0d_A`, 8397 s; `8TaPUYDswGE`,
  7355 s), and the same channel publishes 2. DBBL **re-lives** and the Pokal
  **draw**, which the two gates now reject. Eval cases 64–65 pin both outcomes.
  The 1. DBBL league entry keeps its paid rule and gains the Pokal carve-out.
- **Courtside 1891 is a registered source.** The DAZN row already named
  `courtside1891.basketball` as the BCL's free-per-game route while no source
  entry existed, so a legitimate `directLink` there failed Check 3. It is a
  JS-rendered SPA (102 KB shell, no readable text), so Checks 6/7 need the
  Step 2.8 ladder.

### Changed

- **The YouTube query set can reach the sources it approves.** Four DBBL/Pokal
  queries were added to `config/youtube-live-queries.json`; without them the two
  new channels were unreachable, which is a source the runtime never sees.
- **`references/approved-sources.md` now says what `youtube_live.py` does.** It
  called a bare `youtube.com/@handle` accepted and `/user/TheDBBTV` the only
  allowed `/user/` URL, while the gate rejects both as *stream links*; the table
  now separates "source" from "stream link".

### Fixed

- **An approved channel's real broadcasts were rejected for not being
  basketball.** `classify_stream` ran the relevance filter on every candidate
  and only skipped it for an approved handle by accident, because step 0 had
  already returned; once a title reached the filter it was judged on whether the
  *channel name* contained a basketball term. `@tampa2films` does not, so a real
  `Women's Landesliga` broadcast from that approved channel was refused before
  any check ran. Relevance now stands down whenever the URL carries a handle —
  which is what `scripts/relevance.py` promises — and only title text is
  filtered elsewhere.
- **A retired channel can be recorded.** `check_retired_sources.py` reduced
  every declared identity through `_host_of`, so `youtube.com/@bbl_basketball`
  became `youtube.com` — a host that can never be retired without retiring every
  channel on it, which left the 404 recorded only in a prose note. Retirements
  now compare a channel identity (`host/@handle`) exactly, and the doc scan reads
  every declaring column instead of "column 3", which on the three-column Tier 6
  table was the Notes column and hid the handle entirely.
- **`bump_version.py` corrupted the two files it exists to keep in sync.**
  `Path.write_text` translated every newline to CRLF on Windows, so a version
  bump rewrote all of `SKILL.md` and the release section landed wherever a
  stranded `## [Unreleased]` happened to sit — here, a thousand lines down in
  the history. The writer now preserves the file's existing line endings and
  inserts the release immediately below the preamble. It had no tests; it has
  them now.
- **A stranded `## [Unreleased]` above the CHANGELOG preamble.** The four
  bullets it held (Scrim, EASL/EuroLeague Women, DAZN, discovery queries) sat
  ahead of "All notable changes to … will be documented in this file", so the
  next release insertion would have split the preamble from its own document.
  The bullets are folded into the real `[Unreleased]` section.

## [1.13.1] - 2026-10-21

### Fixed

- **Self-improvement no longer synthesises overclaim cases from pre-game audits.**
  An audit that runs before tip-off cannot observe anything, so its
  `INCONCLUSIVE` is the correct outcome — not a misjudgement. The synthesiser
  treated every `INCONCLUSIVE`-on-`VERIFIED` row as an overclaim, re-emitted the
  same two cases daily, and the live model refused their needles run after run
  while the loop filed a red-gate issue a day instead of learning. Overclaim
  synthesis now starts at tip-off (game start parsed from `game_key` versus the
  audit timestamp); finished broadcasts are unaffected.

## [1.13.0] - 2026-10-21

### Changed

- **The search, dedupe and calendar window is now ten days.** `SKILL.md` Step 1,
  Check 5 (`dateTimeRange`), the planner default (`--window-days`), the calendar
  read (`list --days`) and the fixture fetch (`--days`) all cover today through
  today + 10 days, so free streams announced further ahead reach the calendar.
  Eval cases 11–12 and every workflow, reference and doc that named the
  seven-day window were updated with it.

## [1.12.1] - 2026-10-13

### Fixed

- **Calendar writes now enforce the actual upcoming seven-day window.** The
  runtime resolves UTC `now` once; the final planner skips candidates at or
  before that instant, after `now + 7 days`, or without a valid start time.
- **ProB is excluded from the calendar's free-stream policy.** The planner
  rejects ProB even when the candidate claims free access, and ProB was removed
  from the YouTube Live query list. YouTube discovery continues to use only
  YouTube's Live filter; ordinary YouTube search results are not accepted.
- **Calendar eligibility now requires source proof, not only model flags.** The
  extractor preserves direct stream/source links, access wording, validation
  timestamp and notes. The final planner skips candidates that lack any of
  those fields or explicit free/live evidence, including a source that says the
  stream is paid. A regression eval covers boolean-only claims.

## [1.12.0] - 2026-10-13

### Added

- **YouTube discovery now uses YouTube's Live filter in the daily runtime.** The
  workflow generates exact `sp=EgJAAQ%3D%3D` URLs from
  `config/youtube-live-queries.json`, attaches them to the agent, and requires
  `webfetch` on those URLs. Generic web search is no longer an acceptable source
  for YouTube livestream candidates. Queries now include ProB, NBBL/JBBL and
  Regionalliga; newly found YouTube handles are quarantined and shown as source
  leads in the daily job summary.
- **Sporteurope.TV has explicit, current-season access rules.** As verified on
  2026-10-13, ProA 2026/27 is paid, NBBL/JBBL remain free through the current
  two-season agreement, and ProB requires an official free statement for the
  exact game. Eval cases 40–42 cover the NBBL acceptance and ProA/ProB rejects.

### Fixed

- **The scheduled runtime no longer makes a redundant model-generation call.**
  The 2026-10-13 run failed at `opencode agent create` with OpenCode's app-only
  free-tier error. The checked-in `opencode.json` already restricts the built-in
  agent, so the workflow now uses that tested policy without generating another
  agent. Its preflight probes the same resolved model the skill run will use.

## [1.6.0] - 2026-09-29

### Added

- **`render-arena`: a Phase 0 rung that can actually read the free arena.**
  Every rung in the search ladder was a *search*, and `magenta.tv/sport` is a
  client-rendered app shell in no web index — so searching for its games
  returned nothing and the run reported "no free streams found today", the one
  failure that is invisible from the outside. Measured 2026-09-29: a plain GET
  returns **858 bytes** of shell with no game and no media token, and Firecrawl
  with a valid key returns `SCRAPE_ALL_ENGINES_FAILED`. `patchright` renders
  the same URL (10,085 chars; `KOSTENLOS` ×11, `OHNE LOGIN` ×10). The rung
  renders that one fixed arena — the only host it will read — and asserts the
  `KOSTENLOS` marker, so an unreadable page is a **transport failure**, never
  an empty result. `runtime-daily.yml` installs the browser, and the Phase 0
  job now receives `FIRECRAWL_API_KEY`, without which the rung skips silently
  and the ladder reports three healthy rungs while finding nothing.

### Fixed

- **The audit could not read the first event it ever produced.** `events.jsonl`
  is JSONL, so a file holding exactly one row parses as *that row* — a dict — and
  `_load` returned it where a list was required, failing with `--events must be a
  list`. Two rows worked, which is why every existing fixture passed: the bug
  fires only on the first event, and the first event is what a fresh install
  writes. Phase 3 would have failed on exactly the run that produced its first
  input. Proven by hand before and after: 1 row → hard failure, 2 rows → pass.

- **The render rung could never fire: its browser was installed in a different
  job.** `patchright` was installed in the `runtime` job while `render-arena`
  runs in Phase 0 — a separate job, on a separate runner, with no browser.
  `available()` requires the key *and* an importable patchright, so the rung
  reported `no rendering credential` on a runner that held the key, and the job
  stayed green. Dispatch `36604509559` proved it: the credential was wired and
  the preflight still printed `NO`. Each job is its own machine; a rung's
  dependency has to be installed where the rung runs.

- **The Phase 0 preflight reported a false negative about its own most
  important source.** `--check-backends` had no `env:` block, so it printed
  `NO backend render-arena: no rendering credential` and `NO backend tinyfish`
  on runners where those secrets *were* registered. The job stayed green while
  denying the existence of the only rung that can read `magenta.tv/sport` — a
  quiet configuration reading exactly like a quiet day. All three credentials
  now reach it. A new test asserts **parity**: any step that reports a rung's
  configuration must be handed that rung's credential, so the reporting step and
  the running step cannot disagree again.

- **The free arena listed basketball that the agent could not classify.** The
  page never writes the word "basketball" — it writes the competition name — so
  a keyword filter finds no basketball, and reading "no BBL" as "no basketball"
  is a wrong answer rather than a safe default. Each listing is now classified
  by research (`"<teams>"` + competition) and accepted only when confirmed:
  **EuroLeague, EuroCup, any national team, any league, any nation**. The
  arena is no longer narrowed to one competition.

  Rendered 2026-09-29, the live block held `Panathinaikos AKTOR Athen -
  ASVEL Villeurbanne` (20:00), `FC Bayern München - Partizan Mozzart Bet
  Belgrad` (Fr. 02.10. 19:30) and `Olympiakos Piräus - Anadolu Efes Istanbul`
  (Fr. 09.10. 20:00), plus `Hapoel Midown Jerusalem - Rostock Seawolves` in
  EuroCup, alongside volleyball, football and darts. `Bayern - Partizan` was
  wrongly rejected by the last three runs as "no per-game free indication
  found" — it is listed free.


### Fixed

- **`runtime-daily.yml` failed GitHub's workflow parser — every trigger was
  dead.** Five comments carried a literal empty `` `${{ }}` `` token (prose
  about expressions, in comments warning about expressions). GitHub scans
  `run:` block values for workflow expressions even inside comments, and an
  empty one is a parse error ("An expression was expected", HTTP 422 on
  dispatch) — so the daily cron never started and dispatch refused with 422.
  The offline gate could not see it: PyYAML parses the file fine and
  `workflow-refs` checks paths, not expressions. The prose now says "a
  workflow expression" instead of the token.

### Added

- **`tests/test_workflow_expressions.py`** — tripwire: no workflow may contain
  an empty `${{ }}`. It is the only offline check that encodes what dispatch
  actually requires, and it asserts the workflow list is non-empty so the
  check cannot be silently disarmed by a rename.


## [1.2.1] - 2026-09-17
## [1.3.0] - 2026-09-17

### Added

- **Free keyless Exa MCP search rung** (`exa-mcp-keyless`) in `run_daily.py`'s
  Phase 0 ladder, now `exa-mcp` → `exa-mcp-keyless` → `tinyfish`. The hosted
  MCP server at `https://mcp.exa.ai/mcp` serves rate-limited search with no API
  key (Exa's "Keyless" mode — verified live: initialize → session →
  `tools/call web_search_exa` returned real BBL results). Consequence: the
  Phase 0 preflight passes with **zero secrets**, so the daily runtime runs on
  a fresh fork on day one. The rung steps aside when `EXA_API_KEY` is set (same
  provider; serving twice would duplicate rows), and TinyFish stays last as the
  independent index. Transport parser unit-tested against the recorded live
  response (`tests/fixtures/exa_mcp_keyless_search.sse`); 429 rate limits are
  recorded in the run's failure detail, never silent.

## [1.4.0] - 2026-09-17

### Changed

- **The LLM ladder is reordered: the free OpenRouter router now serves first**
  (`openrouter` → `gemini` → `opencode`; was Gemini → Zen → OpenRouter, as spec
  §4 pinned it). Operator decision 2026-09-17: OpenRouter's free router works
  from any runner — the Zen free tier refused GitHub Actions with "free tier can
  only be used from within OpenCode" — and its 50 req/day free allowance fits a
  once-daily runtime. Spec §4, `capture_transcripts.LADDER`, `llm_model.py`,
  the rehearsal registry wording, `docs/runtime.md`, and the tests pinning the
  old order all moved together. Failover semantics unchanged: first *configured*
  rung serves; `LLM_MODEL` still overrides everything; `--check-rungs` remains
  the gate.

## [1.5.0] - 2026-09-28

### Added

- **Every check now has an id, and the reference that names it reaches the model
  that has to use it.** The transcript grader matches `checks: <id>=PASS|FAIL` by
  substring, but the ids existed only in `evals/evals.json` and the grader — no
  document a model could read named them, and `evals[].files` had a writer
  (`synthesise_eval_case.py`) and **no reader**. The capture prompt asked for "the
  check names exactly as `references/validation-workflow.md` names them" while
  delivering that file to no one, so the first live capture produced a *correct
  decision with every assertion missing*. Now: `build_prompt` inlines each case's
  declared `files`; a case whose reference is missing is **refused** rather than
  captured without it; the payload records `prompt_files` so a failing transcript
  can be traced to the material the model actually received; the check headings,
  the upsert table, the audit verdict table, the revalidation cadence and the
  YouTube gate all name their ids. A test over the real eval set refuses any
  assertion id that no declared reference contains — the pin that found cases
  22, 23, 26, 32 and 33 asserting ids whose reference they never declared.
  `tests/fixtures/README.md` records the residue: 15 of the 38 cases still assert
  tokens (`duplicateCheck`, `liveOnly`, `linkStatus`, …) that no document names.

- **`fixtures.py` decodes the BCL's Next.js flight payload, so the site stops
  being unparseable by construction.** `championsleague.basketball` publishes
  neither JSON-LD nor microdata anywhere — not on its game list, and on a game page
  its only JSON-LD node is a `BreadcrumbList` — so its `fixture_recall` was `n/a`
  for ever. Joining the `self.__next_f` literals is decoding, not scraping, and it
  is a third rung *after* JSON-LD and microdata, not a replacement. Three
  distinctions keep it from inventing data: season placeholders (no tip-off, one
  side null) are refused, so a phantom fixture is never reported as a game no
  backend surfaced; the empty `"games": []` array the page sends first is not
  trusted as the list; and a window with games parsed but none in range is
  reported as **the window**, not as a markup change. The source URL moves from
  the site root (which redirects to a fixture-free landing page) to `/en/games`.
  The recorded page fixture is trimmed from the live response with its provenance
  in its own header, and `tests/test_fixture_contracts.py` pins the two games the
  CI step is worth.

### Fixed

- **`fixtures.py` now fails the run when *a* named source produced nothing, not
  only when every one did.** The docstring always promised exit 1; the partial case
  was the one it never delivered. It exited 0 behind an `OK` line reading
  `(empty: 2)`, which is how two of the three recall sources could sit dead — one a
  retired domain, one rate-limiting — while every gate stayed green and
  `fixture_recall` quietly meant "BCL only". Each dead source now names its own
  cause, the healthy source's fixtures are still written (so `--json` consumers
  keep what *was* parsed), and the `--input` CI steps are untouched.

- **Dyn Sport Mix's free access is decided per game, and the skill can now say
  so.** Check 1 for a Dyn game had no documented evidence source at all. The
  official monthly free-games list on `dyn.sport` decides it: on the list, free;
  absent, **failed** — even though Dyn broadcasts the same game on its paid
  service, which is exactly how today's Klassiker nearly went in. Written into
  `references/validation-workflow.md` with explicit domain separation
  (`dyn.sport` is announcement evidence, never the stored link), the tier table and
  the registry. `dyn.sport` is promoted out of quarantine on that basis, and the
  Sportschau row now carries the ARD BBL livestream that served the 2026-09-26
  game. Evals 37 (accept a listed game) and 38 (reject an unlisted one) pin both
  directions of the rule against the *same* pluto.tv URL, so the platform cannot
  decide the answer.

- **`recall` could only ever report 0.000, because nothing ever wrote the row it
  counts.** `captured` is "unique games with `disposition == "created"`", and
  `candidates.jsonl` has exactly one writer: Phase 0's `run_daily.py`, which only
  *searches*, so every row it writes is `unverifiable` — a search hit is not a
  decision. The decision lives in Phase 1/2 (`plan.json`, `applied.json`) and
  nothing joined it back. Measured on the branch's own ledger, 10 runs and 1322
  rows: **1322 `unverifiable`, 0 `created`, 0 non-empty `game_key`**, and
  `metrics.json` printing `recall 0.000 (0/270)` as though it were a measured
  total failure. `candidates.py record` is the missing writer; `runtime` produces
  the rows, hands them off in the `run-ledger` artifact (it holds no
  `contents: write` — it holds the calendar credential), and `audit` **appends**
  them to the existing ledger and recomputes the snapshot.

  Four things it took to get right, each of which the obvious version gets
  wrong, and each measured rather than assumed:

  1. **A naive append fixes nothing.** Phase 0 names a game by URL (it has a
     search hit, not a parsed fixture); Phase 1/2 names it by `game_key`. The
     naive append opens a *second* bucket per game, so the "fix" moves the
     denominator too — on the real ledger, two outcome rows took `unique_games`
     399 → 401 and `eligible` 270 → 272, i.e. both numbers moved in the direction
     that hides the bug. `game_buckets()` unions the two identities, so the
     denominator holds at 399/270 while `captured` goes 0 → 2.
  2. **A URL is a hint, never proof.** One pluto.tv channel page backed two
     different games in the 2026-09-26 run, so a URL that has named two
     `game_key`s is ambiguous and joins nothing. The consequence is deliberate:
     that game stays eligible and uncaptured, and the metric **understates**
     rather than crediting a capture it cannot attribute.
  3. **The join cannot be `game_key`-only.** On the **update** path
     `upsert_events.py` deliberately replaces the candidate's key with the
     existing event's, so the two spellings differ for exactly the games that
     already have an event. A `game_key`-only match found nothing, the row was
     written with no URL, and it became a second game: recall read **0.5** on a
     run that captured the only game there was. The writer falls back to the
     teams and start the planner matched on.
  4. **An audit `WRONG` hold is not a duplicate.** The planner emits `skip` for
     both "verified event exists" and "audit verdict WRONG stands", and they
     mean opposite things — the second is the audit *refusing* the game. Both
     as `skipped_duplicate` would score a condemned game as a success, which is
     what §17's hard requirement forbids; it is recorded as
     `rejected_auditWrong`.

  The writer asserts **no** `live_signal`: the agent planned a game, which is
  not the claim that a page was live, and setting it would put a game into the
  denominator that no backend ever saw live. A dry run records nothing. And the
  audit job's commit step is no longer gated on the audit's inputs alone — a day
  that decided games but wrote no new event used to append to the worktree,
  commit nothing, and exit without pushing.

  `tests/test_recall_seam.py` drives the **real** artifacts in the real shapes
  and asserts the pair, not the number: an outcome must move the numerator
  *without* moving the denominator. `tests/test_recall_seam_wiring.py` pins the
  three-job wiring, and the `recall-seam` sensor gates both — the defect was
  invisible precisely because `candidates_ledger.jsonl` is hand-built *with* a
  `created` row, so CI read 0.5 while production could only produce 0. That
  fixture's README entry now says so outright.

- **Five rehearsal tests were asserting a report's *shape* by spending a live
  request — so a free provider's uptime decided whether the build passed.**
  `search:exa-mcp-keyless` needs no credential and is therefore probed for real
  on every non-`--offline` run, and `TestCli` called the bare CLI eight times to
  check exit codes, the `--json` stdout contract and the markdown table. Measured
  on this checkout: a 429 from Exa and a `401 User not found` from the
  `OPENROUTER_API_KEY` in this shell turned those five red — a property of the
  provider, not of the repository, and the reason the same suite passed hours
  earlier. Two count assertions (`"9 missing"`) also failed purely because a
  developer's shell has keys set; they now assert the *property*
  (`0 valid, 0 invalid, N (missing|unverified)`) rather than a number any machine
  can change.

  The fix is in the script, not the tests: `rehearse.py --no-probe` classifies
  the full matrix without calling anything, and every present credential reports
  `unverified` — which is precisely what that state is for ("present, and nothing
  was asked of it"), and is distinct from `--offline`, which only covers the
  credential-free structural half. The suite now passes **with sockets blocked**,
  which is the only version of "hermetic" that means anything.



## [1.6.1] - 2026-09-30

### Fixed

- **The BBL fixture source could never produce a fixture, and the run blamed the
  network for it.** `scripts/fixtures.py` still fetched
  `https://www.basketball-bundesliga.de/spielplan/`, a host the league vacated
  and which now fails TLS SNI (`tlsv1 unrecognized name`) while DNS keeps
  resolving. `config/sources.json` had recorded that migration on 2026-09-17 and
  `references/approved-sources.md` was updated with it — but nothing connected
  the registry to the fetcher, so the correction reached every document and no
  code path. This is the mirror image of the AGENTS.md trap *a rule that reads a
  field nothing writes*: here a fact was written in one place and read in
  another, and the reader was never asked. The daily run had been reporting a
  TLS error, which reads like a transient network fault, while the real fault was
  a URL that had been wrong for months.
  The URL now points at the current official schedule page
  (`easycredit-bbl.de/saison/spielplaene_liga-pokalspiele/hauptrunde`), and
  `tests/test_fixtures.py::TestFixtureSourcesAreApproved` asserts the *relation*
  rather than the URL: every source `fixtures.py` fetches must be hosted on a
  domain `config/sources.json` approves. Asserting today's URL would pass again
  the day the league moves; asserting the relation fails on every future move.
  The test is verified to fail when the old URL is restored, so it is a guard and
  not a description of the fix.

- **The corrected BBL URL is documented as unreadable, rather than quietly
  hoped for.** Verified 2026-09-30 against the live page: HTTP 200, ~285 KB of
  server-rendered markup, **zero** `application/ld+json` blocks, **zero**
  `itemtype` microdata, and the server-rendered game list reads *„Keine Spiele
  für diese Saison gefunden"* — the fixtures are fetched client-side from
  `api.basketball-bundesliga.de`, which answers 401 to any caller without the
  credential the site itself holds. So none of `fixtures.py`'s three rungs can
  read it from a plain GET, and BBL `fixture_recall` stays genuinely `n/a` until
  a *rendered* capture is fed through `--input`. Per design rule 4 a source that
  yields nothing is a `FAIL`, not a silent zero, so this source is honest about
  being unmeasured instead of being wrong. The finding is recorded in
  `config/sources.json` and `references/approved-sources.md` so the next person
  does not re-derive it from scratch.

### Verified (no change)

- `magenta.tv/sport` still returns exactly **858 bytes** of app shell to a plain
  GET, matching the figure recorded on 2026-09-29 — the Step 2.8 render gate is
  still load-bearing and is not measuring a stale number.
- The YouTube Data API `eventType=live` entry point is *still* correctly absent.
  The official `search.list` reference documents `live` as "only include **active**
  broadcasts", with `upcoming` as a separate value, so a scheduled game can never
  appear in an `eventType=live` response. The reference doc had already removed
  that path as unread rather than reachable, and the `SCHEDULED` decision is
  instead produced by the keyless HTML `sp=EgJAAQ%3D%3D` filter, which does return
  upcoming broadcasts. Re-checked against the docs; no change needed.


## [1.7.0] - 2026-09-30

### Fixed

- **The documented way to approve a YouTube channel did nothing.** Check 3's
  channel allow-list is read by `load_allowed_handles()`, whose `HANDLE_RE`
  required a `https?://` scheme — but `config/sources.json` stores its handles
  scheme-less (`youtube.com/@fiba`). The registry therefore parsed to *nothing*,
  every read took the `or DEFAULT_ALLOWED_HANDLES` fallback, and the allow-list
  was the hardcoded tuple. Demonstrated: adding `youtube.com/@newlyapprovedchannel`
  to the registry left the gate returning the same four handles and
  `is_allowed_handle` returning `False` for the new channel.

  The code comment claimed *"`config/sources.json` carries the same list, and
  `tests/test_youtube_live.py` asserts the two agree, so they cannot drift
  apart."* They could not drift apart **because the config was never read**, and
  the test asserting agreement compared the constant with itself — so it passed
  for as long as the promotion path was a no-op. This is the AGENTS.md trap *a
  rule that reads a field nothing writes is not enforced*, with the reader and
  the writer being the same repository. The scheme is now optional, one
  `HANDLE_RE` serves both the URL check and the registry read so they cannot
  diverge again, and a declared registry **replaces** the fallback rather than
  merging with it — unioning would make revoking a channel impossible, since the
  constant would keep admitting whatever the registry removed.

  Two new tests carry the weight, because the old one could not: one asserts a
  sentinel handle declared in a temporary registry comes back out (so the
  fallback can no longer win silently), and one exercises the promotion path
  end to end — registry in, `is_allowed_handle` out. Both were verified to fail
  when the strict regex is restored.

- **A rate-limited source was being diagnosed as a redesigned site.**
  `fixtures.py` `fetch()` returned `""` for every failure — 404, 429, 5xx, DNS,
  TLS — and the caller then reported *"the page fetched but no fixture parsed
  (markup change?)"*, telling the reader to capture a page and add a parser
  fixture. Measured 2026-09-30: `euroleaguebasketball.net` answers **HTTP 429 to
  every user agent and every path** from this network, so the run log has been
  carrying a parser instruction for a block. Acting on it means writing a parser
  that is already correct and is still blocked.

  `fetch()` now returns a `FetchResult` — a `str` subclass carrying `status` and
  `code`, so the suite-wide `lambda url: "<html>"` monkeypatches keep working —
  and the status vocabulary mirrors `scripts/link_check.py`, which already drew
  this line: `ok` / `blocked` (401, 403, 429, 451) / `not_found` (404, 410) /
  `server_error` (5xx) / `unreachable`. The same live run now reports
  *"the source is BLOCKED (HTTP 429) — not a markup change"*, and the closing
  summary no longer contradicts the per-source lines above it by advising a
  parser capture when every source was blocked. A page that genuinely arrives
  and parses to nothing still gets the original capture advice.

### Added

- **`scripts/relevance.py` — a fail-open pre-filter for obvious off-topic
  results.** YouTube's live filter returns *live broadcasts* matching loose
  terms, not basketball: the 2026-09-28 run spent a full 7-check pass each on
  `Pop The Balloon`, `Acerting Art` and `Melbourne Luxury Accommodation`. The
  rejections were correct; the spend was not.

  It is wired into `classify_stream` **after** the allow-list gate, so it only
  ever sees URLs that carry no `@handle` (`/live/<id>`, `/watch?v=`) — the
  shapes the allow-list structurally cannot judge, and the real gap, since every
  off-topic channel *with* a handle was already refused cheaply at step 0.

  The property that matters is that it **fails open**: no text, or no recognised
  term, means relevant. A pre-filter that guesses rejects a real game silently,
  and a rejected game is not an error — it is a stream nobody gets. It also never
  overrides an approved channel (the BBL channel is basketball by definition,
  whatever it is streaming), and it is not Check 3 or Check 4, which remain the
  authoritative answers.

  Writing the tests caught the exact bug the design was meant to prevent: the
  first vocabulary was missing `regionalliga`, and `tests/test_relevance.py`
  failed on *"Regionalliga Nord Spieltag 12 LIVE"* — a real German league fixture
  refused as off-topic noise. The vocabulary is now broad over the German pyramid
  and the major European competitions, and the residual incompleteness is
  documented in the module rather than left implicit, because a fixed list can
  only be kept safe by adding to it. The off-topic strings in the test are taken
  verbatim from `logs/run-log.jsonl`, not invented.

### Verified (no change)

- `euroleaguebasketball.net` cannot be captured from this environment, so
  `fixture_recall` still has a denominator of one league. **No capture was
  fabricated**: `tests/fixtures/README.md` requires outputs to be captured, and a
  hand-written page presented as a recording would be invented evidence.
  Closing this needs either a rendered BBL capture or an unblocked EuroLeague
  fetch. What the 429 *is*, and the logging that now records it, is under
  **Fixture fetch diagnostics** below.

### Added

- **Fetch-attempt ledger, so a blocked source can be diagnosed after the fact.**
  A `FAIL` line naming a status code is a claim; this is the evidence for it.
  `fetch()` now keeps the response headers it used to discard and returns them
  on `FetchResult`, together with `elapsed_ms`, `body_bytes` and a `<title>`
  fingerprint. `--fetch-ledger [PATH]` appends one row per attempt in the shape
  `rung_health.py` already uses — append-only JSONL, **named fields only, never
  the body** — and `--fetch-log [PATH]` prints what failed and why. A blocked
  response is typically a 31 KB interstitial, and the rule that keeps the ledger
  affordable is the one `rung_health.py` states: a page body never reaches the
  ledger. The `<title>` is the compromise, and it is the whole diagnosis:
  `Vercel Security Checkpoint` and `Just a moment…` are different blocks with
  different answers.

  Writing is **opt-in** (`--fetch-ledger`), deliberately. The suite drives
  `main()` with a patched `fetch`, and the first version wrote by default: 8 of
  the first 13 ledger rows were synthetic test bodies mixed in with real
  attempts, which is a ledger that cannot be trusted to describe anything. A
  test that writes real telemetry is not hermetic, so the guard belongs in the
  code rather than in each of the call sites that would otherwise need it.

  `runtime-daily.yml` passes `--fetch-ledger .tmp/telemetry/fetch-attempts.jsonl`
  and gained a `Report blocked fixture sources` step that reads the ledger back
  into the run summary, so a block is diagnosed in the morning it happens rather
  than reconstructed weeks later.

### Fixed

- **A blocked source with a body was misreported as a redesigned site.** Reading
  the interstitial body off the `HTTPError` — the change that made the cause
  reportable at all — meant a blocked response was no longer an empty string, so
  the caller's `if not html` branch stopped firing and a 31 KB Vercel challenge
  page was classified as *"the page fetched but no fixture parsed (markup
  change?)"*. The exact misdiagnosis re-entered by a different route. The ledger
  is what caught it: the row said `blocked` while the FAIL line said "markup
  change?". The branch is now on `status`, never on body emptiness, and
  `test_a_blocked_response_with_a_body_is_still_reported_as_blocked` fails if
  that reverts to a truthiness check.


## [1.11.0] - 2026-10-04

### Added

- **`unchanged`: the calendar is checked before every write, and an event that
  needs no change is not rewritten.** "Check if it already exists and change it
  if anything changed" was half true. `events_match` decided *is this the same
  game* — the 30-minute window, the team pair, the league — and every match
  that was not `VERIFIED` and not held by an audit `WRONG` then became an
  `update`. So a quiet day re-`PATCH`ed every unverified event over HTTP and
  appended an `action: "update"` row to `events.jsonl` claiming the calendar had
  changed, when nothing about it had. Identity was being answered; equality was
  never asked.

  The planner now asks both. On a matched, unpromoted event it builds the exact
  payload `apply_plan` would send — through the same `build_event_body` and
  `description_for`, so there is no second opinion about what that payload is —
  and compares `summary`, `start`, `end`, `description` and `colorId` against
  what the stored event already holds (`calendar_io.body_matches_event`). Equal
  is `unchanged`: **no request is sent at all**, in the live path, with no
  credentials. Any difference, or a state transition, stays an `update`.

  Three properties are deliberate rather than incidental:

  - **A promotion is never `unchanged`.** The `UNVERIFIED -> VERIFIED` gate is
    explicit, not a side effect of the colour table changing, because the state
    is the event's label on a public calendar.
  - **A blank is never a wildcard.** A legacy event with an empty description,
    or no usable start, does not match a non-blank planned value; it gets the
    update that fills it in. "Missing" must not mean "equal to anything", which
    is the same rule `events_match` documents for an absent `Teams:` line.
  - **`visibility` is not compared.** `parse_event` does not read it back, so
    the stored side has no field for it. Comparing it would be a rule reading a
    field nothing writes.

  Proven on the real path, not on a hand-built event: a first run plans
  `create`, and feeding its own output back through `parse_event` plans
  `unchanged` with **zero** HTTP calls; changing the stored link, the colour or
  the end time, or promoting the game, plans `update`. `unchanged` is handled
  everywhere the three old actions were — `apply_plan` counts it separately and
  keeps the result shape additive, because `.tmp/applied.json` is read by
  `event_ledger.py` and `candidates.py` on the real path; the planner's
  `summarise` seeds it at zero so a reader can tell "none unchanged" from "this
  plan does not speak about unchanged".

- **`scripts/calendar_log.py` + `references/calendar-log.md` — every calendar
  decision, including the ones nothing is sent for.** `events.jsonl` records
  only `create`/`update` rows that reached the calendar, so a `skip` was recorded
  nowhere, and the planner's own reason for it (`"verified event exists"`,
  `"audit verdict WRONG stands"`) lived only in `.tmp/plan.json` — runner
  scratch that is never uploaded and never committed. The decision a subscriber
  would ask about was unobservable.

  One `calendar-log.jsonl` row per game in the plan, in plan order, carrying the
  action, the planner's verbatim `reason`, the state, league, teams, times,
  `dry_run`, and the stream links — because the links are what a later
  revalidation reads. `event_id` is never invented (the applied id, else the
  plan's); a dry run carries `dry_run: true` and no invented id. `fields_changed`
  is a **real diff** against the runtime's own `calendar_io list` snapshot when
  one was supplied, `[]` when compared-and-identical, and `null` when no
  comparison happened — never an empty list, which would read as "nothing
  changed" about an event nobody compared.

  Append-only JSONL on the `telemetry` branch, alongside `events.jsonl`. Not
  `.do-harness/agent_state.db`: that store is harness-owned and gitignored, and
  `trace add` records agent interaction traces, not product telemetry — putting
  this there would give one file a second meaning. `actions/download-artifact`
  overwrites an existing path, so the publishing job re-reads the branch copy
  from `git show HEAD:calendar-log.jsonl` and merges, making a re-run idempotent
  rather than replacing history with the newest run's rows.

- **`PRODUCT.md` and `tasks.md`, and the `product-contract` sensor that makes
  them real.** Neither file existed, and do-harness has no concept of either —
  its full source tree has zero hits for `PRODUCT.md` or `tasks.md`, so the
  convention is defined here and is machine-checked rather than decorative.
  `PRODUCT.md` states the product, its audience, and a **sensor table**; the
  checker requires every sensor named in that table to be declared in
  `do-harness.toml`, so a promise guarded by a sensor that does not exist is a
  gate failure. `tasks.md` mirrors the committed `plans/tasks.json` export, and
  a stale board — any id, title, status or total disagreeing — fails.

  Two checks were chosen for what they *cannot* do. The invariants are not
  duplicated into `PRODUCT.md` as prose: 26 hand-copied strings would be a
  second hand-edited copy of `plans/invariants.json`, the exact drift the
  document refuses to create elsewhere, so adding an invariant with a new
  sensor is what forces a doc update, not adding an invariant at all. And the
  eval-case count is checked against `evals/evals.json` rather than asserted —
  the doc says 39, the file holds 39, and adding a case now reds the gate instead
  of quietly making the doc false.

  The checker fails on all six real defects: a stale `tasks.md`, a
  `PRODUCT.md` naming a deleted sensor, a contents list promising a section
  that does not exist, `plans/methods.json` naming a deleted sensor, a stale
  eval count, and `PRODUCT.md` removed entirely.

- **`scripts/record_run_outcomes.py` + the `run-outcomes` sensor — the caller
  `source_learning.py record` never had.** `references/self-learning.md`
  documents five loops; three had a producer with a caller, but the run-log had
  a *writer* and **no caller at all**. Nothing in `.github/` invoked
  `source_learning.py record`, so `logs/run-log.jsonl` was never created by CI,
  `score` exited 1 on the empty file, and `candidates` had nothing to read. The
  loop was documented, implemented, and inert — the "reader is not a producer"
  trap one level down, since the writer existed and the caller did not.

  The new step derives rows from the ledgers **already in the telemetry
  worktree** — `candidates.jsonl` (search hits), `fetch-attempts.jsonl` (a
  blocked, gone or 5xx fixture source: an issue during the run),
  `rung-attempts.jsonl` (a failing or parked render rung) and `events.jsonl` —
  and hands them to `source_learning`'s own `mode_record`, importing it rather
  than forking it. It then runs the readers too (`score`, `candidates`),
  because a log nobody reads is the same defect one step later. Newly surfaced
  domains stay **quarantined**; nothing is promoted automatically.

  **The log goes on the `telemetry` branch, not `logs/`.** `logs/` is gitignored
  (`.gitignore:12`), so a run log written there would be invisible to every CI
  job — which is precisely how the retired `source-registry` sensor passed
  vacuously. The telemetry worktree is a checkout of the orphan `telemetry`
  branch, whose tree carries no `.gitignore`, so `git add -A` there commits the
  file. The `run-outcomes` sensor re-derives from **committed** ledgers and
  exits 1 on each of three real defects: a dropped blocked-source row, a dropped
  dying-rung row, and a missing `run-log.jsonl`.

### Fixed

- **`validate.yml` could not be parsed by YAML, so that workflow could not run.**
  `- name: Run rehearse (offline half: registry + issue grant)` contains an
  unquoted `: ` inside a plain scalar, which is the exact construct YAML reserves
  for a mapping key. `yaml.safe_load` failed at line 229, so every consumer of
  the file failed with it — including `scripts/replay_ci.py`, which reported
  `unparseable YAML` and stopped. Present in the committed tree, not introduced
  here; confirmed by parsing the `HEAD` copy of the file. Quoting the value fixes
  it, and all six workflows now parse.

- **A method catalog subtask named a sensor deleted a month earlier.**
  `plans/methods.json`'s `add-source-reader` pinned subtask 2 to `source-registry`,
  the sensor removed in `01f8e77` and replaced by `retired-sources`. It parses
  (`Subtask.sensor` is optional upstream), so nothing failed: the subtask simply
  pointed at nothing, and the sibling fix had already remapped
  `plans/invariants.json:47`. Repointed at `retired-sources`, and
  `check_product_contract.py` now refuses any method or invariant that names an
  undeclared sensor, so the next deletion cannot leave one behind.

- **`validate.yml`'s fixtures step asserted a misdiagnosis, and had never run.**
  It parses three **saved HTML** fixtures, but `DEFAULT_SOURCES["bbl"]` declares
  `kind: "ics"` (its live URL is the league's own iCalendar feed, added in
  1.9.0). `parse_source` therefore read JSON-LD as an iCalendar file, found
  nothing, and printed *"the page fetched but no fixture parsed (markup
  change?)"* — naming a markup change when the parser was fine, the fixture was
  fine, and the step was feeding the wrong format to the reader. `--input-kind
  html` existed for exactly this (*"parse a saved `--input` page as this format,
  overriding the source's declared kind"*) and was simply never passed when BBL
  moved to a feed.

  It went unnoticed because the step **had never run in CI**: the unparseable
  YAML above failed every `validate.yml` invocation at 0s, so the last three
  `main` runs reported *"This run likely failed because of a workflow file
  issue"* and no step executed at all. Fixing the YAML exposed this one directly
  underneath. All three fixture pages now parse (`replay_ci`: 27 passed, 0
  failed), so a green step exercises the HTML parser again.

- **`references/search-backends.md` promised a search ladder that does not
  exist.** The "Recommended default ladder" read `TinyFish -> Firecrawl -> Exa
  -> Tavily`. The implemented `LADDER` is `(exa-mcp, exa-mcp-keyless, tinyfish,
  render-arena)` — Exa first, and Firecrawl is a *render* rung in
  `render_ladder.py`, not a Phase 0 search rung. **Tavily has no code at all**:
  grep for it across `*.py`/`*.yml`/`*.json`/`*.toml` finds zero hits, and
  `.env.example` carries no `TAVILY_API_KEY`; it exists only in prose. The same
  document stated the implemented order correctly two paragraphs later, so it
  contradicted itself. Corrected to the code, which is the truth.

- **Every count of the eval cases was one behind.** `evals/evals.json` holds
  **39** cases with 39 unique ids; `README.md` (×3) and `SKILL.md` all said 38.
  A stale count in a product document is a claim nobody checks, so the number is
  now asserted against the file by `check_product_contract.py` instead of merely
  corrected.

- **`do-harness` pinned to `v0.2.0`**, up from `v0.1.2`, in `verify.yml`,
  `AGENTS.md` and `docs/do-harness.md`, and two defect claims re-measured rather
  than carried forward:

  - **§3, `verify --record` segfaulting on the full set — FIXED.**
    [d-o-hub/do-harness#267](https://github.com/d-o-hub/do-harness/issues/267)
    is resolved. Re-measured on the pinned v0.2.0 in this working copy:
    `feedback` (2), `verification` (21) and `release` (23) all record with
    exit 0, and `status --set release` reads `green`. The `--record`-free
    workaround this repository had to run since v0.1.2 — and had to caveat in
    every commit in that window — is **withdrawn**, and the documented
    bottom-up loop is back to `--record`. The 0.1.2 behaviour is kept on
    record in the defect register, because the note re-measured before it wrote
    anything.

  - **§1, `do-harness eval` SIGSEGVing on its second invocation — still does not
    reproduce**, measured separately and on purpose: `eval` is what the
    `continue-on-error` mitigation exists for, so the fix to §3 was never
    evidence about §1.

  The upstream repository is **`d-o-hub/do-harness`**. There is no
  `d-o-it/do-harness` — that URL 404s. `d-o-it` is a real account and authored
  the last two v0.2.0 release commits, which is the likely origin of the
  confusion; recorded in `docs/do-harness.md` so the next instruction naming
  it can be recognised rather than followed literally.

### Changed

- `docs/runtime.md`, `SKILL.md` (Step 5), `references/calendar-setup.md` and
  `README.md` now state the four-action planner outcome set and say what
  `unchanged` means, instead of listing `create`/`update`/`skip`.

## [1.10.0] - 2026-09-30

### Added

- **`config/retired-sources.json` + `scripts/check_retired_sources.py` — the
  negative registry, and the `retired-sources` sensor that replaces
  `source-registry`.** `config/sources.json` can say which hosts are approved;
  it cannot say which ones **failed**, and that is the half that mattered. The
  BBL's old host stopped serving, the correction was written into the registry
  and into a prose note, and `fixtures.py` kept fetching the dead URL for
  months — reporting a TLS error whose real cause was a stale string. A failure
  and an absent entry look identical from the positive registry's side.

  The gate reads the three places a source can be *declared*:
  `config/sources.json` (domains, social hosts, handles), `DEFAULT_SOURCES`, and
  the **Domains column** of `references/approved-sources.md`. That last one is
  the interesting constraint: the document *must* be able to name a retired
  domain in its Notes column, because that is where a human is told why it was
  retired, so a check over the whole file would forbid the explanation and force
  the retirement to go undocumented — which is how the next person re-adds the
  host. An **empty or missing** negative list is refused rather than passed: a
  gate with nothing to check passes on anything.

  Verified failing on all three real mutations: the dead URL restored in
  `DEFAULT_SOURCES` (the exact 2026-09-30 defect), the dead host appended to the
  BBL registry entry, and the dead host restored to the doc's Domains column.

### Removed

- **The `source-registry` sensor.** It could not fail and it read an input CI
  does not have — two requirements, both met by nothing. `source_learning.py
  candidates` **returns 0 on every branch**, so candidates found and none found
  are both a pass; and its input `logs/run-log.jsonl` is **gitignored**, so on a
  CI runner the file was absent, `read_log` returned `[]`, and the sensor
  printed `OK: source_learning: no new source candidates found` and passed. A
  green that asserted nothing about anything, in a set whose whole purpose is
  to be evidence. Locally it printed its findings **prefixed `OK:`** — a
  quarantined domain read as a success, which is the `SKIP:` trap inverted.

  `source_learning.py candidates` is unchanged and still useful: as a *report*
  over the local run log, for a human deciding whether to approve a domain. It
  was never a gate.

### Fixed

- **A rule that was obviously right and forbade the fix.** The new gate first
  matched a retired domain's **subdomains** too, on the reasonable argument that
  retiring `example.com` while leaving `api.example.com` approved retires
  nothing. It failed immediately on this repository's own committed state:
  `api.basketball-bundesliga.de` is a subdomain of the retired web host, and it
  is where the league serves the feed that *fixed* the defect the gate was
  written to prevent. A host failure is about that host, so matching is exact by
  default and the stricter rule is opt-in per entry
  (`"takes_subdomains": true`). Two smaller gaps came out of the same tests: a
  port was not stripped from a host (`example.de:443` never matched
  `example.de`), and `_matches` trusted its caller to have normalised — which
  turns a retirement into a no-op, silently. It normalises now.

- **`do-harness` pinned to `v0.1.2`**, up from `v0.1.0`, in `verify.yml`,
  `AGENTS.md` and `docs/do-harness.md`. The divergence had been left standing
  because `tests/test_harness_boundary.py::test_documented_pin_matches_the_workflow`
  enforces the CI value, so the docs could not be moved alone — correct, and the
  right resolution was to move the pin, not the test.

  Every defect claim in `docs/do-harness.md` was then **re-measured on 0.1.2**,
  because the document asserted them as "observed, not inferred" and one of them
  no longer holds:

  - §1, "`do-harness eval` SIGSEGVs on its second invocation" — **does not
    reproduce.** Three consecutive `do-harness eval` runs on a *fresh*
    `git archive` checkout (no `.do-harness`, no `logs/`, no `.tmp` — the shape
    CI gets) all exited **0**, and the third printed real per-skill output
    rather than dying silently. The old framing — "invisible in a long-lived
    working copy, appears only on a fresh checkout" — described 0.1.0. The
    workflow's mitigations are **kept**, on a different and still-valid
    argument: `eval` grades only `.agents/skills` and never the root skill, so
    per Step 6 it is supplemental by construction, and a supplemental step
    should not be able to red the build. The SIGSEGV argument is gone and
    should not be cited again without measuring it.
  - §3, `verify --record` segfaulting on the full set — **confirmed still
    present**: `feedback` (2) and `verification` (19) record cleanly, `release`
    (21) exits 139 before any sensor runs. The file is upstream as
    [d-o-hub/do-harness#267](https://github.com/d-o-hub/do-harness/issues/267).
    Sensor counts throughout the two files are corrected for the new
    `feed-corpus` sensor (20 → 21).

## [1.9.0] - 2026-09-30

### Added

- **The BBL source reads a real feed, so fixture recall has two leagues instead
  of one.** `DEFAULT_SOURCES["bbl"]` pointed at the schedule *page*, which is
  reachable and unreadable: HTTP 200, ~285 KB of server-rendered markup, zero
  `application/ld+json`, zero `itemtype` microdata, and a game list that renders
  “Keine Spiele für diese Saison gefunden”, because the fixtures come
  client-side from `api.basketball-bundesliga.de`, which answers 401 without
  the credential the site holds. A plain GET of it can never yield a fixture, so
  BBL’s `fixture_recall` contribution was permanently `n/a` and
  `fixture_recall` quietly meant *BCL only*.

  The same host serves the league’s **own iCalendar feed** to any caller:
  `https://api.basketball-bundesliga.de/calendar/ical/all-games` answers HTTP
  200, 90,568 bytes, **321 VEVENTs**, no credential. `api.basketball-bundesliga.de`
  is now an approved domain in `config/sources.json`, and the source is declared
  `kind = "ics"`. 321/321 events parse.

- **`scripts/record_feeds.py` + `tests/fixtures/feeds/`** — the recorded feed
  corpus, and its writer. A feed’s `SUMMARY` format is a **provider’s output**,
  so a hand-written fixture would encode this repository’s guess at it and prove
  the guess. Seven of the 321 events are kept, verbatim, covering every
  (competition prefix × folded `SUMMARY` × non-ASCII) cell the response
  contains. `--check` is the offline gate (`validate.yml` step + a new
  `feed-corpus` sensor).

- **Competition prefixes are stripped from club names, measured not guessed.**
  The feed writes every summary as `easyCredit BBL Spiel ALBA BERLIN vs NINERS
  Chemnitz`. Left alone, every club name becomes the competition plus the club,
  the `game_key` stops matching what search surfaces, and the league reports
  **zero recall while looking healthy** — a fixture set that is entirely wrong
  and entirely green. Across all 321 events there are exactly two prefixes, all
  left-hand side (`easyCredit BBL Spiel` 306, `BBL Pokal Spiel` 15), so the list
  is closed and exact. A leading word that is *not* on it is assumed to be part
  of the club name: guessing at it is how a real team ends up renamed, so a new
  competition surfaces as a visibly odd team name, which is the symptom that
  should prompt extending the list.

- **`feed-corpus` sensor** (verification + release sets).

### Fixed

- **`parse_ics` never read the calendar’s declared timezone.** The
  `X-WR-TIMEZONE` branch sat *after* the `if event is None or depth: continue`
  gate, so no calendar-level property could ever reach it and every floating
  `DTSTART` silently took the reader’s default. The official feed writes all 321
  of its `DTSTART`s floating and declares `Europe/Berlin` once at the top, so
  the bug was invisible on this feed and wrong on any other. The declaration is
  now read before the gate, and a feed declaring a *different* zone is asserted
  to move the timestamps — a fixture on the same zone as the default could not
  have caught it.

- **A guard that could not fail.** The prefix test asserted
  `team.startswith(FEED_SUMMARY_PREFIXES)` against the tuple the reader strips
  with, so it passed for *any* value of that tuple, including a one-entry one.
  Verified: shortening `FEED_SUMMARY_PREFIXES` to a single competition left the
  suite green. The assertion is now the **measured literals**, plus a check that
  the reader carries every one of them.

- **`--check` on the feed corpus proved *unchanged*, never *readable*.** The
  first recorder stripped `BEGIN:VEVENT`/`END:VEVENT` while selecting events, so
  the corpus held seven events with no envelope; it parsed to nothing, and the
  hash check passed, because the bytes it had recorded were exactly the wrong
  bytes. The gate now also asks `parse_ics` to read the payload, refuses a
  manifest naming a URL `DEFAULT_SOURCES` no longer declares, and refuses a
  corpus that is no longer a strict trim. Both mutations are kept as tests.

- **The recorder guessed readability instead of asking for it.** Its selection
  accepted any event carrying a `DTSTART`, including `DTSTART;VALUE=DATE:` —
  which the reader refuses on purpose, since an all-day entry has no tip-off.
  The corpus would then hold an event that parses to nothing while passing every
  other check. Selection now asks the reader.

### Changed

- `config/sources.json` → 1.3.0; `api.basketball-bundesliga.de` added to the BBL
  entry, with the measured feed format recorded in its notes.
- `tests/test_fixtures.py` CLI cases moved from `--source bbl` to `--source bcl`:
  they feed **HTML** page fixtures, and `bbl` now declares `ics`, so the declared
  kind correctly makes those bytes unparsable. `--input-kind html` is asserted to
  override it, which is the flag’s whole purpose.

## [1.8.0] - 2026-09-30

### Added

- **`scripts/fixtures.py` can read an iCalendar feed.** A league that publishes
  a `.ics` hands us a *file*, not a page: no JavaScript to render, no WAF to
  climb, and no markup for a redesign to break. That is the most durable ground
  truth available, and it is the answer to both dead recall sources. Researched
  2026-09-30: the BBL publishes per-team calendar subscriptions at
  `easycredit-bbl.de/saison/kalender-abos` (the `.ics` URLs are client-rendered,
  so one render discovers them), and EuroLeague's data API lives on a **separate
  host**, `live.euroleague.net`, which is not behind the `www` site's bot
  challenge — though `/api/Points` is currently answering 503 on every attempt,
  so it is down rather than blocked.

  The format is **declared per source** (`kind = "html" | "ics"`) rather than
  sniffed from the body, because sniffing is how a block page starts being
  parsed as a feed: an HTML error page is not valid iCalendar, but "does this
  text mention `VEVENT`" is true of a challenge page that quotes what it was
  asked for. `--input-kind` overrides the declared kind for one offline read, so
  a candidate feed can be evaluated before it is pinned into the registry.

  `zoneinfo` is used for `TZID`, and that is load-bearing rather than tidy: a
  feed states its own timezone, and reading `DTSTART;TZID=Europe/Berlin:19:00`
  as UTC is wrong by two hours in summer and one in winter — an error that moves
  with the seasons and silently breaks both the `--days` window and the
  `game_key` join. A *floating* time (no `Z`, no `TZID`) is read as the calendar's
  timezone for the same reason. An unknown `TZID` falls back to that local
  reading rather than to UTC, because being two hours out in the other
  direction is no better.

  Four refusals, each a case where a fixture would be **wrong** rather than
  missing — and a wrong fixture is reported as a game no backend surfaced, for
  ever: no usable `DTSTART` (including `VALUE=DATE`, since an all-day entry has
  no tip-off), no team pair, `STATUS:CANCELLED`, and a property read out of a
  nested `VTIMEZONE` (which carries a `DTSTART` of 1970, so a naive reader
  invents a half-century-old game).

  A comma after the pairing is a **refusal, not a cut**: "Real Madrid vs
  Barcelona, EuroLeague" could be a club with a comma in its name, and cutting
  would invent a team. One real feed settles whether that becomes a cut rule
  with a citation; until then the event is dropped and the limitation is written
  down rather than guessed at.

- **New invariant, seeded.** *"Every fixture source `scripts/fixtures.py` fetches
  is hosted on a domain approved in `config/sources.json`, in any format the
  parser supports."* A second format is a second way around Check 3: a fixture
  read from an unapproved domain would quietly become recall measured against a
  source the skill would refuse as a stream. It is already enforced, per format,
  by `TestFixtureSourcesAreApproved` — the same relation that would have caught
  the BBL URL sitting wrong for months.

- **`plans/methods.json` — the HTN method catalog this workspace was missing.**
  `do-harness task done` refuses a task with no method (*"task 2 has no method;
  cannot mark done"*), so the coding workflow could be started but not closed.
  The schema was mapped from the validator's own diagnostics rather than guessed
  at: `Method {name, preconditions, subtasks}`, `Precondition {description}`,
  `Subtask {name, sensor, spike_candidate}` — and the struct is strict, so a
  `description` on a subtask is rejected by name. Three methods, each expressing
  a rule this repository learned the hard way: `add-source-reader` (parse into
  the existing shape, pin the source with a date, declare the format rather than
  sniff it, and *prove the guard fails when the fix is reverted*),
  `unblock-a-fixture-source` (classify the failure before attempting anything, and
  read the diagnosis from the response rather than the status code), and
  `prove-a-guard-can-fail`. Task 5 carries `unblock-a-fixture-source` and is the
  real open item: discovering and pinning the BBL feed URL.
  The two schema-probe tasks are closed as `failed` rather than deleted — the
  harness refuses to remove a task that has workflow events, because the event
  log is the audit trail, and that refusal is correct.

### Fixed

- **`SUMMARY` trailing context no longer defeats the feed pairing.** The BBL
  subscription writes `ALBA BERLIN vs FC Bayern Muenchen - easyCredit BBL`, which
  has two separators, and `split_teams` requires exactly two halves — so the
  first version of this reader **refused a real game**. `split_feed_teams` now
  reads the pair around the match marker (`vs` / `gegen` / `v`) and discards
  what follows. A bare `-` is not treated as a match marker, because it is the
  separator a feed uses for trailing context; `A - B` still works via the generic
  path. The false claim that the naive split "splits on the first separator" was
  caught by running the parser against a feed, not by reading the code.

### Verified (no change)

- No official feed URL is pinned yet, so **no league is switched over to iCal**.
  `tests/fixtures/fixtures_feed_bbl.ics` is a synthetic *input*, which
  `tests/fixtures/README.md` permits; it is not presented as a captured provider
  response, and it is served with CRLF and folded lines so unfolding is exercised
  rather than assumed. Discovering the real URL needs one render, which
  `runtime-daily.yml` can already do — `patchright` is not importable locally, so
  it is not done here.


## [1.11.1] - 2026-10-04

### Fixed

- **The runtime job could not start, because a security control depended on a
  live model.** `opencode agent create` *generates* the agent with an LLM, and
  on 2026-10-04 it failed the whole `runtime` job with a provider's balance
  error -- "This request requires at least $1.00 in balance for image or video
  output". `opencode.json` now pins `opencode/space-bunny-free`, the free Zen id
  that serves `agent create` itself, so that step runs on a repository with no
  paid balance.

- **The permission restriction was never in effect.** `opencode run` without
  `--agent` selects the built-in `build` agent, whose permission set is
  `*: allow`; an agent file that nothing selects is dead config. The 2026-10-02
  production log shows the consequence -- the agent invoked `bash` and the step
  spent 21 minutes exploring the runner until `timeout` killed it. So
  `PRODUCT.md`'s "denied `edit` and `bash`" was a promise nothing kept. The
  restriction now lives in `opencode.json`'s project `permission` block, which
  opencode merges into **every** agent -- including the default `build` one --
  so it holds without a flag. It is written in config, not in the workflow,
  because `.github/workflows/runtime-daily.yml` cannot be changed by this
  repository's automation credential (a GitHub App without the `workflows`
  permission), so a `--agent` flag there could not land.

- **`bash: deny` would have reddened the run one step later, so it is denied
  per-command instead.** Disabling the tool outright drops it from the request,
  and the CLI's free provider (OpenCode Zen -- the only rung the agent can use)
  then refuses the whole call with HTTP 403 `FreeTierError`: *"OpenCode's free
  tier can only be used from within OpenCode"*. Measured 2026-10-04 on the
  pinned 1.18.33 binary, `bash: deny` and `read: deny` both 403 while
  `edit`/`todowrite`/`task`/`lsp`/`glob`/`webfetch` denials are all accepted.
  The config therefore keeps the tool with `"*": deny` plus one inert `"true":
  allow`. `opencode debug agent build` is the check that the CLI resolved it.

- **`calendar_io.py` crashed instead of raising `CalendarError` on a synthetic
  `HTTPError`.** `HTTPError.read()` returns `bytes` from a real response but
  `str` when the error was constructed with `fp=None` (some stdlib builds back
  that with a `StringIO`), so `.decode` was an `AttributeError` that replaced
  the calendar error with a crash the caller could not act on.

## [1.12.0] - 2026-10-05

### Added

- **The source registry now covers every European country's top division and the
  German lower tiers — researched live, not compiled.** The request was "search
  the league in each country, then the name of each team, then on YouTube and
  web search". What that search actually found, and what the registry now
  records, is the *verified free-access reality* of each league:

  * **BKT EuroCup** (`eurocupbasketball.com`) — the one European competition
    missing from Tier 1. Evidence only: in Germany EuroCup games sit with
    paid/geo-restricted broadcasters, so it is never a `directLink`.
  * **2. Basketball Bundesliga, ProA/ProB** (`2basketballbundesliga.de`) —
    **paid**. Verified from the league's own pass page, 2026-10-05: *"Die
    Spiele der 2. Basketball Bundesliga ProA kostenpflichtig auf Sporteurope.TV"*,
    Einzelspiel 5,99 € (PPV), Teampass 109,99 €, All-Access 189,99 €. The league
    site is announcement evidence only.
  * **Damen Basketball Bundesliga, 1. DBBL** (`toyota-dbbl.de`) — **paid from
    this season**. The DBBL's own announcement (verified 2026-10-05): 2025/26
    ran free on the "Dyn Basketball" YouTube channel, but *"Ab der Saison
    2026/27 ist die Ausstrahlung aller Frauenbundesliga-Spiele auf der
    Streaming-Plattform Dyn Sport geplant"*, and no DBBL game is in the current
    month's Dyn Free Spiele list. Last season's free source is gone; the
    registry now says so.
  * **Regionalliga** (`rln-basketball.de`, `regionalliga-suedost.de`) —
    official 4th-tier league sites with **no centralised stream**; a free game
    requires the club's own official channel with a live/upcoming broadcast.
  * **Tier 7: European domestic leagues (evidence only)** — one official site
    per country: Spain `acb.com`, Italy `legabasket.it`, France `lnb.fr`,
    Adriatic `aba-liga.com`, Greece `esake.gr`, Türkiye `bsl.org.tr`,
    VTB `vtb-league.com`, BNXT `bnxtleague.com`, Austria `basketball.at`,
    Switzerland `swiss.basketball`, Poland `plk.pl`. Their domestic streams are
    paid or geo-restricted in Germany, so they are **evidence and sourceReference
    only, never a `directLink`** — a link with no explicit free marker fails
    Check 1. Several answer 403/connection-reset to datacenter IPs (the
    documented runner-IP class), so an unreachable host is recorded as a
    transport fact, not evidence against a game.

- **Sporteurope.TV is now explicitly excluded** with the verified pricing, so a
  quarantined discovery can no longer look promotable.

### Changed

- **Every new row carries its measurement date.** The per-team search (all 17
  German clubs playing in the 7-day window, plus the per-country league sites)
  surfaced no German club self-streaming — BBL/BCL rights are centralised — and
  the TV-guide aggregators it found (`basketballimtv.de`, `liveimtv.de`) are
  listings sites, not sources, so they were deliberately **not** added. Adding a
  source now means having verified what it is and what it costs, not having
  found its URL in a search result.

### Fixed

- **The render ladder's primary local rung could never have worked — three
  defects in one class, all found by using it.** `SKILL.md` Step 2.8 and
  `references/magenta-tv.md` both route a JS-rendered, bot-blocked page through
  `scripts/render_ladder.py`, and its `patchright` rung was broken in three
  independent ways:

  1. **The driver was resolved at the package root.** `dir(patchright)` is
     *empty* — `sync_playwright` lives at `patchright.sync_api` — so the rung
     raised `AttributeError: module 'patchright' has no attribute
     'sync_playwright'`. `run_daily.py`'s render-arena rung imports from
     `patchright.sync_api`, which is why *it* read the same page while the
     ladder could not.
  2. **The driver was never entered.** `sync_playwright()` returns a *context
     manager*, and the browsers exist only inside it, so
     `getattr(playwright, "chromium")` raised `'PlaywrightContextManager' object
     has no attribute 'chromium'` — the error the 2026-10-02 production log
     recorded verbatim. The agent worked around it by hand at runtime; the rung
     was never repaired.
  3. **It asked for a Chrome that nothing installs.** `launch_kwargs =
     {"channel": "chrome"}` needs the *system* Chrome, while
     `runtime-daily.yml` installs `patchright install --with-deps chromium`:
     `Chromium distribution 'chrome' is not found at /opt/google/chrome/chrome`.
     The working render-arena rung launches the bundled chromium headless with
     `--no-sandbox`, so those are the kwargs now.

  `tests/test_render_ladder.py` pins all three — a faked browser cannot see any
  of them, which is why they survived. `offline`'s docstring also records that a
  rung which *is* importable stops the ladder on its own failure, so the
  `urllib` assertion is only made when the ladder got that far.

- **`references/search-backends.md` now documents the two routes that read a
  blocked page without a renderer**, because finding them is what the ladder is
  for. Verified 2026-10-05: `championsleague.basketball/en/games` carries its
  whole 136-game fixture list as JSON escaped inside the served HTML, and
  `search.sporteurope.tv/api/v1/search?q=<query>` returns the complete stream
  catalogue (`name`, `home_team`, `content_start_date`, `type`,
  `monetizations`) for a site whose pages are otherwise an empty app shell.




## [1.12.2] - 2026-10-15

### Fixed

- **TinyFish rung calls the documented Fetch endpoint.** The rung posted to
  `api.tinyfish.ai`, which does not resolve, so the magenta.tv rung was parked
  with a DNS failure (#46). It now posts to `POST https://api.fetch.tinyfish.ai`
  with a `urls` array, and per-URL error codes from `errors[]` (e.g.
  `empty_content`, which rides alongside HTTP 200) surface as code strings.
  Verified live: the rung answers status 200 with nothing parked.
- **Metrics CLI no longer crashes on Windows consoles.** Trend output carries
  non-ASCII markers that raised `UnicodeEncodeError` under cp1252; streams are
  now reconfigured to UTF-8, the same fix the render ladder received.

### Changed

- `requirements-dev.txt` gains `tzdata`, so `zoneinfo` resolves
  `Europe/Berlin` on platforms without system tzdata (Windows).


## [1.12.3] - 2026-10-18

### Fixed

- **The daily runtime extracts candidates from the model's own answer, not from
  a concatenation of the whole event stream.** `opencode run --format json`
  writes JSONL, and a `webfetch` result in the 2026-10-18 run quoted page source
  containing a bare ` ``` ` opener. `transcript_text` joined every text leaf, so
  that opener paired with the closing fence of the model's ` ```json ` block,
  the "block" between them was 47 KB of page source, and a correct run failed
  with `no usable candidates ... no-block`. Extraction now parses the model's
  `part.text` chunks first and each chunk separately, so a fence cannot pair
  across a tool/model boundary; the joined transcript remains the fallback for
  the document shapes that already worked. The same fix restores `source_leads`.
- **The failure diagnosis reports the model's text, not the envelope.** It
  scored the fence and size over the collected transcript while scoring
  diversity over `part.text`, so the same run was called "ordinary prose and no
  fenced json block" despite carrying a complete block. `chars`, `fence`,
  `head` and `tail` now come from the model's own text when there is any.
- **A JSON event stream is decoded by value, not by line.** `str.splitlines()`
  also splits on U+2028, which JSON allows inside a string; the 2026-10-13
  transcript contains 15 of them inside `webfetch` output. Every fragment after
  the first failed to parse and the whole stream fell back to raw text, so a
  valid model block was invisible. `JSONDecoder.raw_decode` walks the values
  themselves, and a trailing non-JSON line still returns no decode at all.
- **An explicit `{"candidates": []}` is a quiet day, not a failed run.** The
  runtime prompt requires that block when nothing was found and explains that a
  *missing* block is what a failure looks like, but the extractor exited 1 for
  the empty one — so the 2026-10-13 run, which did exactly what it was told,
  reddened the job before the planner could record a quiet day. The extractor,
  `upsert_events.py` and `calendar_io.py` now carry an empty candidate list
  through to a zero-row plan. The fault they used to signal is still detectable:
  a transcript with no block, a block whose candidates were all rejected, a
  candidates object without its `"candidates"` key, and a bare `{"plan": []}`
  with no producer summary all still fail.
- **The self-improvement gate is green again on its own regression cases.** The
  2026-10-17 synthesis added eval cases 44–45 for `INCONCLUSIVE` audits of
  events already published as `VERIFIED`, but nothing named the ids they are
  graded on (`verifiedClaimed`, `regression`), and `PRODUCT.md` still stated 43
  cases. The gate correctly refused its own output. The ids are now stated as
  ids in `references/self-learning.md` — one of the references those cases
  declare — and the count is 45 in `PRODUCT.md`, `README.md` and `SKILL.md`. The
  eval cases themselves are unchanged: this documents the vocabulary the gate
  grades, rather than re-baselining the gate.
- **Search rungs survive a transient fault and report what they did.** A single
  429 from the free Exa tier used to discard every remaining query for that
  backend. 429/5xx/transport faults are now retried with bounded backoff and
  `Retry-After` honoured (never 401/403, and never in a way that can duplicate a
  row); duplicate queries are dropped before the ladder; and
  `queries/requests/retries/failures/elapsed_ms` are printed per backend and
  exposed as `backend_stats` in `--json`. The local render rung now returns the
  renderer's error instead of an empty string, so "the browser failed" no longer
  reads as "the arena had nothing free".
- **Calendar writes have a capability-aware retry policy and carry exact
  identity.** 429 is retried on every tool; 5xx and dropped connections only on
  the idempotent list/get/patch/delete tools, never on an ambiguous
  `CREATE_EVENT` — a second create would duplicate a public event. New events
  store the plan's `game_key` in `extendedProperties.private`, so the next run
  matches the game exactly instead of relying on the ±30-minute slot and club
  spellings, and they are written `transparency: transparent` so a stream
  listing does not mark subscribers busy. Failed rows now name the `tool`,
  `attempts` and Composio `request_id`.
- **A time-varying page is no longer treated as a permanent corpus control.**
  The 2026-10-19 weekly refresh reported `youtube-channel-live` as
  `lost-evidence`, but the gate had not changed: `@FIBA/live` carries a
  broadcast only while that channel is live. The page is now a **frozen**
  fixture (`RecordedPage.frozen`), recorded once and preserved verbatim on
  every refresh; its bytes are still hash-checked and its game-anchor tests
  still run. The first refresh against a corpus without it seeds it once.


## [Unreleased]



### Added

- **`youtube.com/@tampa2films` is an approved Tier 6 source** (operator,
  2026-10-10). A free Berlin amateur-sport channel — Tom films local teams
  as a hobby project — that carries amateur basketball (DBBL-Pokal,
  Landesliga, 3x3) alongside other local sport. Verified live 2026-10-10:
  the channel answers HTTP 200 and its RSS feed lists those games. It is
  added to `config/sources.json`, the Tier 6 table, the YouTube allow-list
  (`scripts/youtube_live.py`) and the `link_inventory` count pin (58 → 59).
  It is a source only for a game it actually carries live, and the
  live-only / future-only gate is unchanged.









### Changed

- **The free Magenta game is announced on `magenta.tv`, not `magentasport.de`**
  (operator, 2026-09-29). The rule in force was *"a `magenta.tv` URL is only
  valid if a free announcement exists on `magentasport.de`; no announcement =
  REJECT"*, and on the first live run of that rule it rejected **two real
  EuroLeague games**:

  > the Magenta two-domain rule requires a matching per-game free announcement —
  > none found

  Both were rejected because the evidence had moved. The rule is now:

  | | role | effect of silence |
  |---|---|---|
  | `magenta.tv` | free-access evidence **and** stream | n/a — this is where you look |
  | `magentasport.de` | corroboration only | **never** rejects |
  | official social | corroboration only | **never** rejects |

  What did **not** change is the rule that actually matters: free access is
  decided **per game**, and a `magenta.tv` game whose rendered page shows no
  free indication is still **REJECTED** at Check 1. Only the *domain the evidence
  is read from* moved.

  Rewritten together across `SKILL.md` (note, Constraint 11, Step 2.3, Red
  Flags, references index), `references/validation-workflow.md`,
  `references/magenta-tv.md` (header, cross-reference rule, worked log,
  rationalisation), `references/approved-sources.md` (tier-4 row, social rows) and
  `config/sources.json`, which now separates the two roles as data —
  `free_access_evidence: ["magenta.tv"]` and `free_access_corroboration: [...]` —
  because they were previously indistinguishable in the registry.

  Eval cases 17 and 18 were rewritten to the new rule and a **39th** added for
  the regression itself: a free indication on `magenta.tv` plus silence on
  `magentasport.de` must be **accepted**. Nothing asserted that before, which is
  why a live run could regress it silently.

  `tests/test_magenta_evidence_domain.py` pins the change and — just as
  importantly — pins that the rule which *requires* evidence survives it, that
  free access is still per-game, and that the superseded rule does not linger as
  a second contradicting copy.

  **Web search cannot settle this fact.** Every search for it returned mutually
  contradictory summaries — some claiming a free game per matchday, some
  claiming none at all, most about other sports or other seasons. The change is
  therefore recorded as an **operator statement**, and the tests assert the
  codebase agrees rather than trying to re-derive it. A rule that rejects valid
  games is worse than no rule: it is invisible, it looks like correct caution,
  and it silently shrinks coverage.


### Removed

- **`YOUTUBE_API_KEY` is gone, because no code ever read it.** The rehearsal
  asked for a credential whose only consumer was `build_api_live_search_url()`
  — a function that *assembles a URL string* and returns it. Nothing ever
  fetched that URL: its only callers were `--print-urls` and a unit test
  asserting the returned string. Meanwhile `runtime-daily.yml` never referenced
  YouTube at all; the runtime reaches it through the agent's `youtubeLiveSearch`
  tool, and the gate that actually decides live-vs-VOD is the **keyless** HTML
  Live filter (`sp=EgJAAQ%3D%3D`, YouTube's own filter). So every release
  reported a `missing` surface that setting the key could never have resolved —
  noise in the one report whose entire value is being trustworthy.

  Removed: the `youtube-data-api` rehearsal surface, `build_api_live_search_url()`,
  `--api-key`, the `api:` line from `--print-urls`, and the key from
  `.env.example`, `SETUP.md` and `references/search-backends.md`.
  `references/youtube-live-search.md` keeps its field-mapping table — including
  the API v3 column — because the agent normalises whatever a search returns;
  that mapping is about the payload, not about a credential.

  This is the mirror image of the "a rule that reads a field nothing writes"
  class this repository has been bitten by repeatedly: a *probe* reading a field
  nothing *consumes*. `test_no_surface_names_a_credential_the_code_never_reads`
  now asserts the property over the real registry, so the next dead credential
  fails in the suite instead of in a release report.

  Found by asking why the rehearsal wanted a YouTube key at all, when the
  calendar goes through Composio and YouTube goes through the keyless filter.

### Fixed

- **The LLM preflight could not see any credential, so it gated on a rung it
  believed was unconfigured.** `Preflight — at least one LLM rung is configured`
  had **no `env:` block**, while the resolver one step later and the agent step
  after that both received all seven. The first real Phase 1/2 run (2026-09-28,
  dispatched after `ENABLE_CALENDAR_WRITES` and `OPENROUTER_API_KEY` were set)
  showed both answers in the same log, seconds apart:

  ```
  NO   rung openrouter: none of OPENROUTER_API_KEY is set
  ...
  OK: llm_model: rung openrouter -> openrouter/openrouter/free
      — OPENROUTER_API_KEY is set, so the free OpenRouter rung serves the run
  ```

  `--check-rungs` passed only because the `opencode` CLI was on PATH, so both
  directions were wrong: a repository with a good key and no CLI would have
  been **red**, and one with a CLI and no key **green**. Neither is visible in a
  passing run — the gate is satisfied by a fallback rather than by the thing it
  checks. `Report which LLM rungs are configured` had the same missing `env:`,
  and it matters more there: that step exists precisely to separate "the run
  found nothing" from "every rung was dead", and it was reporting a rung
  unconfigured on a run that had just used it.

  Both steps now receive the same credential list the resolver does, and
  `tests/test_run_daily.py` pins that the gate and the resolver see the **same
  set** — so they cannot drift apart again, which is how the two disagreed in
  the first place.

- **The agent's model id had to come from the CLI's catalogue, not OpenRouter's
  — and the CLI cannot attach a directory.** Two independent blockers in the same
  step, both found by running the real `opencode` v2.0.16 locally rather than
  reasoning about it.

  `llm_model.py` selected the agent's model from the *capture* ladder, so a
  configured `OPENROUTER_API_KEY` produced `openrouter/openrouter/free`. That
  slug is correct for `capture_transcripts.py`, which posts to OpenRouter's
  HTTPS API, and **wrong** for the agent, which is invoked as
  `opencode run --model <id>` and resolved against the CLI's own provider
  registry. Measured:

  | model id | CLI answer |
  |---|---|
  | `opencode/big-pickle` | **answered** |
  | `openrouter/openrouter/free` | `provider.auth` — 401 `User not found` |
  | `openrouter/free`, `openrouter/auto` | `provider.no-route` — Model unavailable |
  | `opencode/mimo-v2.5-free` | `provider.no-route` — Model unavailable |

  Three of the six free ids in `references/search-backends.md` no longer
  resolve, so that table is stale on its own evidence. The resolver no longer
  selects on credentials at all: it returns `opencode/big-pickle` unless
  `LLM_MODEL` pins something else, and that id is served by the CLI **with no
  credential of any kind** — verified with `OPENROUTER_API_KEY`,
  `OPENCODE_ZEN_API_KEY`, `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` all stripped.
  So the agent now runs on a repository with no secrets at all.

  The same test found `--file references/`: the CLI answers *"Cannot attach a
  directory, special file, or file larger than 10 MiB"*, so the agent received
  the contract and none of the references it depends on. Every reference is now
  passed explicitly.

  Three guards, each falsified by reintroducing the defect: no `--file` may be a
  directory, every attached path must exist, and **every reference `SKILL.md`
  names must be attached** — the last in the other direction, because a
  reference added to the contract without being attached is documented as a
  source of truth and silently absent from the run.

  **Four times in this release I wrote a confident cause that was wrong.** Every
  one named something *external* — the provider's free tier, then the server's
  missing environment, then a CLI version that does not exist — so each read as
  somebody else's fault while a credential, a model id, a path and a flag order
  sat in this repository the whole time. What settled it each time was reading
  what the tool actually says, and specifically the log the runner writes about
  itself: `OK   opencode cli: 1.18.33` had been in plain sight since the first
  dispatch.

- **`agent create` also needs a credential, and it is the fourth step in this job
  to have had no `env:` block.** `opencode agent create` *generates* the agent
  with a model, so without a credential it cannot reach one — and it fails with
  the CLI's **default provider's** error rather than its own, which is the same
  message that sent the first three diagnoses wrong.

  The three before it were the preflight, the server, and the agent step itself.
  Each was found only after the previous was fixed, which is what a real gate
  looks like from the inside. The guard is now a **property over every step that
  invokes the CLI**, not one assertion per step, because the pattern is the
  lesson: a step that cannot reach a model reports a provider's opinion about
  the provider, and that reads as somebody else's fault.

- **`BASKETBALL_CALENDAR_ID` was a 23-character paste of a 90-character id, and
  every step before the calendar call succeeded anyway.** The value was
  `f8a14c4037d9ab411f93...` — the elision a UI shows when a value will not fit
  on screen — so the run installed the CLI, passed the preflight, proved the
  model, started the server, resolved the model, created the agent, **ran the
  seven-step skill for seven minutes**, and was then told by *Google* that the
  calendar did not exist. The error named the calendar, four steps from the
  cause.

  It was silent in the way that matters at every layer: `gh variable list` shows
  the value, so it *looked* configured; the env var was non-empty, so the
  override branch ran and `config/calendar.json`'s correct id was never
  consulted. `calendar_config.py` now **refuses** an elided id — a calendar id
  is hex plus an optional `@group.calendar.google.com` and can never contain an
  ellipsis, so the check is exact — and it refuses rather than falling back,
  because falling back would write to a calendar the operator did not name.

  The tell was in this repository's own output. `validate.py` printed
  `calendarId=f8a14c4037d9ab411f93... (valid format)`, so the elided form was
  on screen every time a gate ran, indistinguishable from a real value. It now
  labels the abbreviation as its own and says so:

  ```
  calendarId=f8a14c4037d9ab411f93… (90 chars, elided here for display only —
  never copy this form into a variable)
  ```

  **A credential that is present but unusable is neither set nor missing**, and
  the two cases need opposite handling: one is a value to use, the other is a
  value to fix. Every gate in this repository answered "set", and the chain
  between the mistake and the report was four steps and seven minutes long.

- **Nothing ever asked the agent for the candidates the planner reads.** The
  first run to complete all seven steps then failed at the next one:

  ```
  FAIL: extract_candidates: no usable candidates (0 rejected)
         — the agent must emit a fenced ```json block of candidate objects
  ```

  It had done the work correctly. It ran Steps 1–7, verified two real BBL games
  against the Dyn free-games list, rejected a paid EuroLeague window and an
  all-paid BCL slate, and produced the Step 7 table. `SKILL.md` Step 7 specified
  **the table**, the workflow prompt said *"Emit the Step 7 table"*, and
  `extract_candidates.FENCED_BLOCK` required a fenced JSON object **that no
  instruction mentioned**. So the agent produced exactly what it was asked for
  and the step reported "no usable candidates" — byte-identical to a day with no
  free streams, which is the failure this repository records as its worst.

  The agent is denied `edit` and `bash`, so it cannot write the file; the
  transcript is the only channel it has. That is why the requirement is a
  **consequence of the permission model** rather than a belt-and-braces ask,
  and `test_the_agent_cannot_write_the_file_itself` now asserts the permission
  model so the two cannot drift apart.

  The contract now lives in `SKILL.md` — where it belongs, since that is what
  every run is given — with a worked example, and the prompt states the same
  requirement for the case where a caller reads only the prompt. The load-bearing
  test is not that the words are present but that **the examples in both
  documents are fed to the real parser**: an example the extractor would refuse
  is a contract that teaches the agent to fail. Both cases were falsified by
  restoring the pre-fix text.

  A table for the human and a block for the machine is not redundancy; it is the
  only way one channel serves a reader and a parser.

- **The agent did everything right and the planner read nothing, because the
  transcript was never decoded.** With the contract above in place, the next run
  emitted exactly the right block — and `extract_candidates.py` still reported
  *no usable candidates*. Feeding its own output to the parser proved the block
  was fine, and the file was the problem.

  `runtime-daily.yml` runs `opencode run --format json` and `tee`s that stdout
  verbatim to `.tmp/transcript.json`. That is a **JSONL event stream** — one
  JSON object per line, 22 of them. `transcript_text` received it as a *string*,
  so the escape sequences inside each event's `text` field survived into the
  fenced block, and the agent's own `{"candidates": …}` reached `json.loads`
  carrying literal backslashes. `json_blocks` dropped it without a word, and the
  step reported the failure mode this repository calls its worst: **a run that
  found two real games, read exactly like a day with none.**

  The **shape** of the file decided whether the planner worked at all, and every
  transcript fixture in the suite was a single JSON *document* — so the only
  shape the pipeline ever produced was untested. `validate.yml` ran the document
  shape on every push and called it covered.

  Two things now guard it, and the second is the one that matters:

  - `tests/fixtures/agent_transcript_jsonl.txt` is the **real** shape, two lines
    long so the shape is the point. On the pre-fix parser it reproduces the exact
    CI failure; the assertions include one that a merely "contains ```json" test
    would have passed, because the fence *was* there and the quotes were not.
  - `validate.yml` runs **both** shapes, so the gate matches the consumer rather
    than the easier input.

  I got this one wrong in the middle: a first attempt decoded the stream and
  then walked it, which flattened each candidate object to its bare string
  leaves and produced *the same zero-candidate outcome from the other
  direction*. A second attempt re-serialised the stream, which buried the block
  inside escaped JSON and lost it again. Both were caught only by running the
  real command, not by reasoning about the code — which is now four for four in
  this release.

- **A step that started a server never returned, and held the job for 45
  minutes.** The run was *cancelled*, not failed — and the two steps above it,
  the preflight and the CLI proof, both reported success, so the log read like a
  clean run that stopped for no reason.

  ```bash
  opencode serve --port 4096 --hostname 127.0.0.1 &
  for i in $(seq 1 30); do
    curl -fsS http://127.0.0.1:4096/ >/dev/null 2>&1 && break
    sleep 1
  done
  ```

  Every line is correct. The loop reaches the server on its first iteration and
  breaks. But Actions runs a `run:` block under `bash -e`, and **bash waits for
  every job it started** before the script can exit — so the step held the
  long-lived server open and never returned, until the job timeout cancelled it
  and every step below was skipped.

  **The first fix was wrong, and the correction is the useful part.** I added
  `disown`, measured one run that returned in 2s against one that took 67s, and
  concluded `disown` was the cause. The next dispatch **hung identically** — 18
  minutes on the server step. Re-measuring five runs each showed the truth:

  | body | blocked |
  |---|---|
  | `disown`, no redirection | **2 in 5** |
  | all three streams to `/dev/null` | **1 in 5** |

  That difference is inside the noise. **Neither form was verified to fix it**,
  and the single-run measurement that convinced me was one sample of a flaky
  behaviour read as a fact — the same error as everywhere else in this release,
  one level up: I concluded from a single observation what only a distribution
  could settle. The step now detaches the streams *and* the job, the test
  refuses the form that has now failed twice, and the comment in the workflow
  says to re-measure rather than trust either number.

  The loop also gained what it should always have had: a check that the server is
  still alive (`kill -0 "$SERVER_PID"`) so a crash is reported as a crash, and a
  **failing** readiness check so exhausting the retries reds the step rather
  than continuing into one that will fail on an unready server.

  A hang is the worst failure shape this repository has, because nothing in the
  log says which step is wrong — and a backgrounded process is the one thing in
  a step that can hang while every command inside it succeeds. The tell is
  **"the steps above it are green"**, which is what I should have treated as the
  anomaly rather than as evidence that the failing step was still running.

- **The free-model list was three-quarters stale and had the right warning
  anyway.** `references/search-backends.md` carried six "genuinely free" OpenCode
  ids, observed 2026-09-14, annotated *"the free catalogue rotates — re-read
  before relying on a specific ID"*. Two weeks later **three of the six no longer
  resolved** against the CLI, and the fourth — the one the runtime pins —
  **degenerated into gibberish mid-generation** on a real run, emitting 39,289
  characters with `reat` recurring throughout and no answer at all.

  `scripts/free_models.py` fetches `https://models.dev/api.json` and reports every
  provider model whose `cost` block is all-zero: **34 free OpenCode models** as of
  2026-09-29, all supporting reasoning and tool calls. Two properties are load
  bearing:

  - **Free is decided by `cost`, not by a name suffix.** This is not pedantry:
    `big-pickle` is free and has no `-free` in it, while several `-free` ids have
    stopped resolving entirely. A suffix is a guess about a catalogue that
    changes; `cost` is the fact.
  - **It is a report, not a gate.** No workflow and no sensor calls it, and two
    tests assert that separation. A *selection* that follows a live catalogue
    changes the model under a pinned expectation with no diff to review, and turns
    a provider hiccup into a red cron at 08:30; a *report* is read by a human,
    who then moves a pinned constant on a branch where the diff explains itself.
    That is the same reasoning as `--check-rungs` being presence-based and
    `write_mode.py` being a tested function. Offline it exits 1 naming the URL
    rather than inventing a list — inventing a list is how the hand-written one
    went stale in the first place.

- **The extraction failure named the wrong fault, so the fix went to the wrong
  place.** The 2026-09-29 run failed with:

  ```
  FAIL: extract_candidates: no usable candidates — the agent must emit a fenced
  ```json block of candidate objects
  ```

  and the model had in fact emitted **39,289 characters of near-random tokens**
  and no answer at all. The contract was never read. That message covers three
  unrelated faults, and I responded to it by editing `SKILL.md` Step 7 **twice**
  before reading the transcript — which is the most expensive possible reading
  of an error that was pointing away from the truth.

  `diagnose()` now classifies what the agent actually did — `degenerate`,
  `no-block`, `malformed-block` or `empty` — and prints the evidence beside the
  verdict, plus a head and tail excerpt so the artifact does not have to be
  opened. A model fault says so, and points at `free_models.py`.

  **The signal is randomness, not repetition, and the first implementation was
  exactly inverted.** I assumed a collapsed model repeats itself and scored
  repeated 12-grams: the real degenerate output scored **0.6%**, because the
  fragments alternate and no 12-gram repeats, while a *healthy* markdown answer
  scored **83%** — tables genuinely are repetitive. Token **diversity** separates
  them cleanly:

  | output | unique-token share |
  |---|---|
  | degenerate run (real) | **0.986** |
  | contract miss | 0.093 |
  | healthy answer | 0.787 |

  And the score must be taken over the **model's own prose**, never the collected
  envelope: tool results, session ids and state hashes are all unique-token noise
  that dragged the same file from 0.986 down to 0.646 — a diagnostic that reported
  "ordinary" for a collapsed model. `tests/fixtures/agent_transcript_degenerate.jsonl`
  is reduced from the real transcript for exactly this reason: a synthetic
  "gibberish" string would score whatever the generator happened to produce, and
  the whole point is that it did not.

  Two smaller things fell out of measuring. `_collect` used an `elif` in
  `only_text_keys` mode, so it **never descended into a nested key** — the real
  envelope puts the model's output at `part.text`, so the preferred path returned
  nothing and extraction only ever worked via the "every string leaf" fallback.
  That fallback is where the 73,425 characters of noise came from. And the model
  pin moved from `big-pickle` to `longcat-2.5-preview-free` (newest free id, 1M
  context, measured answering the contract) — `big-pickle` was never paid, it is
  simply the **oldest** model in the free catalogue, which is why it collapsed.

- **A day with nothing to write was a failure, and the first complete dry-run
  proved it.** The run reached `Apply the plan` and reported:

  ```
  FAIL: calendar_io: the plan had nothing to create or update
  OK: calendar_io: dry_run=True created=0 updated=0 skipped=2 failed=0
  ```

  Nothing was wrong. The agent found two real BBL games on the Dyn free-games
  list, correctly rejected the paid EuroLeague window and the all-paid BCL slate,
  and both candidates came back as **skips** because the games are already on the
  calendar as `VERIFIED`. That is the most common legitimate outcome a nightly
  job can have, and a workflow that reds on it has a red carrying no information
  — and "no games tonight" reads exactly like "the pipeline is broken".

  The two are now told apart by **what the plan said**, not by whether anything
  was written:

  | plan | meaning | exit |
  |---|---|---|
  | rows, all skips | the planner decided: nothing to write | **0** |
  | no rows at all | the planner produced nothing — a broken pipeline | **1** |
  | rows, a write was rejected | the toolkit refused an event | **1** |

  The middle row is the one that keeps the exit code worth having: a plan the
  planner *emitted* is a decision even when every row is a skip, and an empty plan
  means nothing was decided and nothing was reported.

  One detail worth recording, because the obvious implementation is wrong:
  `result["actions"]` holds only create/update rows, so a skips-only plan looks
  empty through it. The check counts `created + updated + skipped`.

  **The first revision of that table was wrong, and the first live dispatch
  proved it.** It had a third row — "writes permitted, none happened" → exit 1 —
  on the reasoning that a skip reason is not an explanation when writes were
  allowed. The live run (2026-09-29) planned two skips and the skip reason *was*
  the explanation: both games were already on the calendar as `VERIFIED`.

  | | dry run | live run |
  |---|---|---|
  | the same all-skips plan | exit 0 | exit 1 |

  Same fact, same night, opposite exit code. Enumerating every reachable
  `(created, updated, skipped, failed)` tuple shows the live branch was
  reachable **only** when the plan was all-skips — with `failed` already handled
  above it, it never caught a write problem at all, and re-reported a dedupe
  decision without the `game_key` that `result["failed"]` carries. So the
  asymmetry was pure noise, and the third row is now a *rejected write* — which
  `result["failed"]` already reports per event, by name and by reason.

  The live path itself is now proven end to end: `write_mode` resolved to
  `LIVE WRITES PERMITTED`, Composio authenticated, the calendar read returned 22
  real events, and both apply invocations ran — the dry one and `--live`. The
  only path still unexercised is Composio **creating** an event, because there
  was nothing new to create.

- **The long-lived `opencode serve` is gone, and three dispatches in five were
  the argument for it.** The step started a server in the background and the
  agent attached to it, to avoid one MCP re-boot per run. At **one run a day**
  that is not a trade worth making against a step that can hang.

  It hung on 45 minutes, 34 minutes, 18 minutes, and — after the stream
  redirection went in — 7 minutes more. Every time the two steps above it were
  green, which is the signature of a step that never returned rather than of one
  still working.

  **Two shell-level fixes failed, and the second is the instructive one.**
  `disown` was the first, and it was reported as working on the strength of *one*
  run returning in 1 second. The next dispatch hung identically. Stream
  redirection was the second, and re-measuring it eight times, twice, on
  identical code gave:

  ```
  2/8 blocked      …and, minutes later, the same body:
  0/8 blocked
  ```

  The environment was the variable, not the code — so a fix I could not reproduce
  was not a fix, and I had already written that lesson up one commit earlier and
  then repeated it. A detached child inside a step that must return is the wrong
  *shape*; I reached for shell mechanics three times before questioning that.

  So the failure is deleted rather than patched: the agent step now runs
  `opencode run --port 4096`, which makes **the CLI own the server lifecycle** —
  it starts one, uses it, and exits with the answer, so the step cannot outlive
  its job. The cost is one boot per run. The step is also bounded by
  `timeout --signal=TERM --kill-after=30s 1200`, because an unbounded step
  produces a 45-minute cancellation that says only "Phase 1/2" — not which step,
  and not that it was waiting. The run needs ~8 minutes, so 20 is generous and
  still an answer.

  `test_no_step_starts_a_long_lived_service` asserts the **absence**, so the
  shape cannot come back half-applied.

  **The first version of that fix used `--standalone`, which does not exist.**
  1.18.33's `run --help` lists `--attach` and `--port`; there is no such flag, and
  an unknown flag makes the CLI print its usage and exit. The dispatch that proved
  it produced an **empty transcript** and a red step in 30 seconds — and I had
  written the changelog entry for the fix before the dispatch that falsified it.

  So `KNOWN_RUN_FLAGS` in `tests/test_agent_run_transcript.py` is now recorded
  **verbatim from `opencode run --help`** on the pinned binary, and
  `test_the_agent_step_uses_only_flags_this_cli_has` fails on any flag outside it.
  That is the third flag-shape change in this file — `--standalone` invented from
  an unpublished 2.0.16, `--attach` removed on the strength of that same binary,
  and now `--port` — and every one was committed before anyone ran `--help`
  against the version CI actually installs. The list is the fix; the intent is
  what I kept getting wrong.

### Notes

- **The prompt was the last argument, and `--file` is an array.** The real cause,
  found by running the CLI that CI actually installs rather than the one on the
  machine I happened to be using.

  In opencode **1.18.33** the flag is declared `-f, --file … [array]`, so every
  token after one is consumed as a filename. The prompt was last, so the CLI
  read the message as a path:

  ```
  Error: File not found: Execute Steps 1-7 for today (Europe/Berlin). DRY_RUN=…
  ```

  A directory is refused for a related reason — `Cannot attach local directory
  without a shared filesystem: references/` — so every reference is named
  explicitly. The prompt now precedes the `--file` flags, verified by running
  the exact workflow command against the published binary: it answers.

  ### The correction, which is the point of recording it

  An earlier revision of this entry claimed `--attach` did not exist and
  replaced it with `--standalone`. **Both were wrong.** They were tested against
  a `2.0.16` binary found on a local machine, and:

  - `opencode-ai@latest` is **1.18.33**;
  - the upstream release feed has **no `v2.0.16`** — the tag 404s;
  - the pinned `https://opencode.ai/install --version 2.0.16` therefore fetched
    nothing, failed to extract, and left no binary, while the version check
    **passed against the stale binary already on `PATH`**.

  That last point is the one worth keeping. A guard that passes when the thing
  it guards is absent is the vacuous pass this repository keeps warning about,
  and it was introduced *in the step written to catch exactly that*. The check
  now runs `command -v opencode` alongside the version comparison, and the
  install is pinned to a version that is published.

  The transferable lesson, and the reason three wrong diagnoses shared a shape:
  **every one of them named something external** — the provider's free tier,
  then the server's environment, then a CLI version — so each read as somebody
  else's fault while the cause sat in this repository. The fix is to test
  against the artifact the *consumer* gets. Here that was one command:

  ```bash
  npm install opencode-ai@latest --prefix /tmp/x && /tmp/x/node_modules/…/opencode --version
  ```

  The runner had been logging `OK   opencode cli: 1.18.33` in plain sight since
  the first dispatch. Reading the log the tool writes about itself is cheaper
  than any of the four diagnoses, and it is the habit to keep.

- **A sweep for settings that are read but never written found a second instance — and the
  "documented gap" it produced was the wrong answer.** The first instance was `visibility`, now
  fixed. The second was **`defaultColorId`**: `calendar_config.get_default_color_id()` existed
  with **no code path calling it**, while the same value was hardcoded as the literal 6 in four
  more places (`upsert_events`, `audit_events`, `event_ledger`, and `color_mapping`'s fallback
  rule). Measured rather than inferred: with the config set to `defaultColorId: 3`,
  `get_default_color_id()` returns 3 and a plan row for an unmapped league still carries 6 —
  **changing the field changes nothing.** It was first left open as a documented gap, on the
  reasoning that wiring it required a product decision (override the league table, or only
  stand in for a league it does not know?). That reasoning rested on a false premise: the value
  is not a preference, it is `verification.STATE_COLOR_IDS["VERIFIED"]`, and the field was
  therefore **removed rather than wired** — see the `Changed` entry below for the evidence.
  The lesson worth keeping: *reported and not fixed* is a legitimate outcome only while the
  open question is real. Here the question was the defect's own framing, and a month of
  documentation would not have found the collision that made the answer obvious. The other
  three classes checked were clean: every telemetry artifact named in `docs/runtime.md` has a
  module that writes it, every secret and variable in the docs table is used by a workflow, and
  every env var a workflow passes to a step is read by something (the shell, for the three the
  first pass flagged).

### Added

- **`scripts/link_inventory.py` — the producer `link_check.py --input` never had — and
  `scripts/stream_links.py`, the vocabulary its writer and its reader share.**
  `references/self-learning.md` lists link revalidation as one of five learning loops, and its
  input is `links.json`: a file named in that table, in `SKILL.md`, in `docs/do-harness.md` and
  in `link_check.py`'s own docstring, and **produced by nothing**. The loop could not run even
  in principle — the same shape as `telemetry/events.jsonl` and `evidence.json` before
  `event_ledger.py`, and it had a second cause one layer up (see *Fixed*). The inventory is
  built from two places because the links live in two: the stored event descriptions, read back
  out of the `FREE STREAM LINKS:` block, and `config/sources.json` — which is the half no check
  covered, since of its **22 approved domains only 4** are reachable from the recorded page
  corpus, so `fiba.basketball`, `euroleaguebasketball.net`, `sportschau.de`, `zdf.de`,
  `joyn.de`, `pluto.tv`, `zattoo.com` and 11 others had never been tested at all. Each entry
  carries a `kind` (`calendar-event` / `approved-domain` / `approved-channel` /
  `validation-account`), because the right reaction differs: a dead event link is quarantined, a
  dead domain means the tier table is stale, and a `validation-account` answering 401/403 is the
  **expected** result rather than a finding. It makes no network request, so it is deterministic
  and can gate a change, while `link_check.py` remains the probing half and deliberately gates
  nothing — a league behind a rate limit must not red a build. `events_without_links` is
  reported rather than dropped, because "the calendar has no dead links" and "no event had a
  link to check" must not read the same.

- **The rehearsal can now be filled in from one gitignored file, run with no credential at
  all, and pasted into the release PR.** `.env.example` lists every variable `build_checks()`
  names with where to get it, and `--env-file PATH` loads it — **explicitly, never
  discovered**, so a stray `.env` cannot change what a report says about the environment it was
  given, while an already-set environment variable wins over the file so a single run stays
  overridable (`GEMINI_API_KEY=other python3 scripts/rehearse.py --env-file .env`). It mutates
  `os.environ` rather than a private dict because the probes are the *runtime's own* code and
  read the environment directly; a malformed line is refused by name and line number, because
  a skipped `GEMINI_API_KEY gemini-…` reads as `missing` and sends the reader to Google
  instead of to their own typo. `--offline` probes only the credential-free checks, which is
  the half that now gates CI (`validate.yml`, both matrix versions): every workflow that files
  an issue must declare `issues: write`, or the run reads fine and the issue never appears.
  `--markdown` writes the same table to stdout for the PR, and `--json --markdown` is a usage
  error rather than an interleave — two payloads cannot share stdout. `.env` is gitignored and
  `.env.example` is not, both asserted, because the file holds a calendar API key and this
  repository is public. Six new guards, all falsified before being trusted.
- **`scripts/rehearse.py` — one command for every credential a release needs, reported
  `missing` / `valid` / `invalid` / `unverified`.** It exists because a credential that is *set*
  is not a credential that *works*, and this repository had no single place that asked the second
  question about the whole system. `--check-rungs` and `--check-backends` are presence-based
  **by design** — the reasoning is written down in both, "a preflight that reds a correctly
  configured runner gets deleted" — so a dead key reads as configured everywhere except in a
  live probe. Measured on this checkout: `OPENROUTER_API_KEY` is set and answers
  `HTTP 401 User not found`, and `ANTHROPIC_AUTH_TOKEN` is the **same secret** while the
  `opencode` CLI it is supposed to authenticate refuses to install — two rungs reported `OK` by
  a presence check and `invalid` here. The command covers the calendar, GitHub issues, the three
  model rungs, both search backends and an optional YouTube Data API, and **imports every probe
  rather than restating it** (`probe_opencode_cli`, `probe_openrouter_key`, `list_gemini_models`,
  and the backends' own `last_error`), so it cannot green-light a rung the ladder does not read —
  pinned by two registry tests that fail when a rung or backend is added without a surface.
  **It never writes**: the calendar probe reads one day, the search probes ask for a single
  result. `missing` and `invalid` are kept apart deliberately: an unconfigured surface is a
  legitimate local state, a *rejected* one means the runtime will try it and fail at 06:00, and
  only the second is fatal (with `--require-all` extending that to required-but-missing). Only
  `assess(checks, environ, prober)` — a pure function — is tested, because the live half must not
  become a sensor: `do-harness` sensors are offline and deterministic, and a free provider having
  a bad day cannot be allowed to red the build. Wired into the release flow in
  `CONTRIBUTING.md` and `scripts/README.md` → Releasing, where the harness has no step.

- **The rehearsal grew the two surfaces a credential list cannot answer, and the search for
  them found a real gap.** Three additions, each from something that went wrong:

  - **`github-issues:grant` — the CI half of the GitHub surface.** On a runner `GITHUB_TOKEN`
    is *always* set, and `gh api user` succeeds for a token scoped read-only, so the token
    probe can only ever prove **identity**. Whether the surface works is decided by the
    workflow's `permissions:` block, which is what this check reads (offline). The live row
    now says so in its own result rather than leaving a bare `valid` to be over-read.
  - **A false-negative found by falsifying the guard, not by reading it.** The first version
    checked `"issues: write" in text` — and `corpus-refresh.yml`'s own header comment says
    "`contents: read` plus `issues: write`", so the check reported the grant as present
    **after it had been deleted from the YAML**, and the test still passed. A rule reading a
    string no block writes, which is the fourth time this repository has found that shape. It
    is now a structural scan of `permissions:` blocks, pinned by a test that asserts a comment
    mentioning the grant is not the grant. The detector also had to grow: a script-name list
    alone **misses `self-improve.yml`**, which files with `gh issue create` directly — while a
    bare `--file` would be a false positive, since `opencode` takes attachments with the same
    flag.
  - **`render:firecrawl`, and the registry test that found it missing.** `FIRECRAWL_API_KEY`
    is a real secret the workflows pass (`render rung 1`), and the per-component registry tests
    in the new file would not have noticed, because it belongs to neither the model ladder nor
    the search backends. The test is now over the **union** of every credential the three
    runtimes read, and it fails with `unrehearsed credential(s): <name>`. Its probe is
    deliberately absent (`unverified`): the ladder treats `blocked` as "climb", so a dead key
    (provider `401`) and a working ladder (target `403`) look identical, and a probe would
    spend a paid credit to say so.

- **`SETUP.md` → Production credentials (the dress rehearsal).** One row per surface with
  where each key comes from, what `OK`/`NO`/`FAIL` mean, and the `--require-all` gate, plus a
  test that every surface in `build_checks()` appears there — a surface nobody can configure
  is a `NO` row with no instructions.

- **`validate.py --check calendar-config` refuses an unaccepted `visibility`, with the smoke-test
  fixture the rule requires.** `calendar_io.py --visibility` defaults to the config value and
  sends it on every create and update, so an unaccepted one was rejected by the API *at write
  time*, naming its own parameter rather than the config file that supplied the typo. Caught
  before a run needs it. `validate.py` restates the enum rather than importing
  `calendar_config.py` — it is deliberately self-contained and its smoke-test fixtures are bare
  directories with no `scripts/` in them — so `tests/test_validate.py` asserts the two lists are
  equal; that assertion is what keeps the restatement from becoming a second truth. The
  self-test's fixture registry now accepts **more than one fixture per check**, because `_fail`
  exits on the first branch it trips: `calendar-config` has two FAIL branches and a single entry
  would have left the newer one permanently unexercised while the output still read
  `OK: smoke-test` (4 subprocess invocations became 5).
- **`tests/fixtures/composio/` + `tests/test_composio_contract.py`** (NEW) — the calendar
  transport's argument contract, checked against the **provider's own recorded schema** rather
  than against a fixture this repo wrote. `tests/test_calendar_io.py` pins how Composio's
  *responses* are parsed, and a hand-built envelope supplies whatever the test author believed
  the API sends — so nothing in it could tell you whether the argument names go anywhere. The
  recorded corpus (`GET /api/v3.1/tools/{slug}`, read-only, five tools, toolkit `20260915_00`)
  closes that: every argument `create_arguments`/`patch_arguments`/`list_events` sends is asserted
  to be a real property of the tool it is sent to, obtained by *calling* the mappers so the test
  cannot drift from the code. Two of the assertions are the reasons the transport is shaped the
  way it is — **`CREATE_EVENT` has no `color_id` property** (which is why a coloured create is two
  calls) and **`visibility` is a real property of both event tools** — and recording them found
  two things a hand-built fixture never would have: `start_datetime` is the *only* required
  property of `CREATE_EVENT`, so omitting `calendar_id` does not fail but silently targets the
  user's **primary** calendar; and the `create_meeting_room` / `exclude_organizer` descriptions
  are the provider's own statement that both default to the opposite of what a public streams
  calendar wants. Follows `tests/fixtures/pages/`'s rule — *inputs may be authored, outputs must
  be captured* — with the same provenance README and the same "residual risk, stated plainly"
  section, which records that the `CREATE_EVENT` **response** envelope is verified but not
  stored (storing it means writing to a public calendar on a schedule).
- **A live smoke test of the whole write path, run 2026-09-15.** One labelled
  `[UNVERIFIED] SMOKE TEST — ignore` event on the group calendar, created through
  `calendar_io.py apply --live`, read back raw, then deleted — with a before/after event count
  proving nothing was left behind. It confirmed seven things the offline suite cannot: the
  `visibility` value is **accepted and stored** as `public`; the colour really does need the
  follow-up `PATCH` (it came back `colorId: 5`); **no Meet link and no attendee** were added; the
  event id is recorded in `applied.json`; and the `League:`/`Teams:` description round-trips
  through `parse_event`, which is the property the dedupe planner depends on. The read path was
  smoke-tested the same day (5 real events, states recovered from title prefixes).
  One thing that run surfaced and this change does **not** fix: every event on the live calendar
  carries `teams: []`, because they were authored by hand — and `upsert_events.events_match`
  skips the teams check whenever either side is empty, so a hand-made event still matches *any*
  candidate inside the 30-minute window.
- **`models` in the capture payload — which model wrote each transcript, not just which rung.**
  `rungs` already recorded the rung per case, and that is not the same claim:
  `openrouter/free` is a *router*, so "the openrouter rung served this" leaves "which model
  produced this grading failure?" unanswerable. The answer is read from the response's own
  `model` field (`LAST_MODELS`), because for that rung the id in the request is deliberately
  not a model. `gemini` records the id it resolved, since a direct call to one id is its own
  evidence. `opencode` is deliberately **absent**: the CLI picks its own model and may fail over
  inside itself, so the id on the command line is what was *asked for* — and a wrong
  attribution is worse than none. A case that produced no output is never attributed, so a
  stale per-rung record cannot credit a failed case to the model that answered the last one.
  The top-level `model` key (the single-rung shape) is now derived from the same record rather
  than from `_GEMINI_MODEL` directly, so the two keys cannot disagree.
- **`scripts/event_ledger.py`** (NEW) — **the writer Phase 3 never had.** `§10.1` lists
  `telemetry/events.jsonl` and `docs/runtime.md` documents `telemetry/evidence.json`, the `audit`
  job reads both, and its own comment calls them "two artefacts that Phase 2 must produce" — but
  nothing produced them. Every run therefore found its inputs absent, printed a notice, and did
  nothing: Phase 3 had never run, `metrics.json` reported precision `n/a` for the life of the
  project, §17's "precision ≥ 0.95" was unmeasurable, and §9's loop had no ledger to learn from.
  `record --plan p.json --applied a.json --dest DIR --run-id ID` writes both from the **applied
  result** (what the calendar now holds, and under which id) plus the plan row, never from the
  plan alone, which only says what was intended. Four rules, each of which is a way to be wrong:
  a **dry run records nothing** (there is no event, so a verdict about it would be about
  nothing); an event with **no `event_id` is refused** rather than keyed to an empty string,
  because the audit resolves a verdict back to an event by id and such a row could never be
  acted on; **evidence is copied from explicit flags and never derived**, because a missing key
  is `INCONCLUSIVE` and an explicit `false` is `WRONG`, so a default would relabel live games as
  wrong; and the ledger is **append-only**, with the duplicate rows the audit collapses — so the
  "never pruned" promise in §10.3 stays literally true without one event being judged twice.
  `evidence.json` is derived, so a touched event's entry is **replaced** rather than merged: a
  union would let yesterday's `live_confirmed: true` outlive today's observation.
- **`scripts/evidence.py`** (NEW) — the `{live_confirmed, free_confirmed, paid}` contract in one
  place, used by `extract_candidates.py` (which must carry the flags through) and
  `event_ledger.py` (which must record them). `coerce_evidence()` has **no defaults**: only an
  unambiguous flag survives (a real bool, or `true`/`false`/`yes`/`no`/`1`/`0` — a model writes
  those), and `"unknown"`, `null` or a number means *not recorded* rather than `false`. Two
  modules disagreeing about that distinction would be enough to relabel a live game as wrong.
- **`.github/workflows/runtime-daily.yml`** — the `run-ledger` artifact handoff. The `runtime`
  job writes the ledger (it is the only job that knows what it wrote) and **uploads** it; the
  `audit` job **downloads** it into the telemetry worktree and commits it. The split exists
  because `runtime` holds the calendar credential and deliberately has no `contents: write`, and
  because an artifact adds no permission — the same producer/publisher separation `rung-health`
  and `rung-issues` use. The audit's `needs: runtime` is an **ordering** dependency only: its
  condition is `always()`, so it still runs on a day the skill run failed, which is when a false
  positive is most likely to have been created.
- **`tests/fixtures/upsert_verdict_existing.json`, `upsert_verdict_candidates.json`,
  `upsert_verdicts.jsonl`** (NEW) — the pair the `upsert-verdicts` sensor runs. Two `UNVERIFIED`
  events that both candidates would promote, one of which the audit has condemned, plus a third
  ledger row (an `INCONCLUSIVE` for the other event) proving only `WRONG` holds anything. Without
  the ledger the plan is `update=2`; with it, `update=1 skip=1` — asserted in `pytest` as well as
  exercised by the sensor, because a sensor only checks an exit code.
- **`tests/test_evidence.py`, `tests/test_event_ledger.py`, `tests/test_run_ledger_wiring.py`**
  (NEW) — 120 offline tests. The one that matters is a **round trip**: the ledger's output is fed
  to `audit_events.sweep` and the verdicts are asserted, so producer and consumer are tested
  against each other rather than against their own documentation. The rest pin the refusals, the
  evidence semantics, and the workflow handoff (artifact name matched on both sides, download
  before the inputs check, an absent artifact tolerated, no write permission added to `runtime`).
- **`scripts/rung_health.py`** (NEW) — the writer behind `live-stream-runtime-spec.md` §10
  (`rungs.json`) and §18.4 ("a rung parked for N consecutive days raises an issue"). Both were
  unimplementable as written: `RungHealth` parks a rung for the rest of one run and is then gone,
  so a retired backend — GitHub Models was withdrawn 2026-07-30 — left one `failed` line in one
  morning's log as its only trace. `probe` climbs **every** host in one invocation with one
  shared strike tracker (a tracker per host gives a dead backend one strike each and never parks
  it) and appends `rung-attempts.jsonl`; `snapshot` derives `rungs.json` from that ledger;
  `parked --days 3` reports and optionally files one deduped issue. Four semantics are
  load-bearing: rows are built from named fields so a **page body never reaches the ledger**
  (`render_ladder --probe --json` dumps whole documents, >1 MB on a YouTube page); `skipped`
  (no key / no package) **breaks** a strike streak instead of extending it, or every keyless run
  would park the hosted rungs and a later key would start from a fake history; a calendar day
  with no rows **breaks** a streak and the gap days are named, because a dead backend and a dead
  cron otherwise read identically; and a streak ends at the rung's **latest observed** day, so a
  rung fixed today stops re-reporting last week's. Only *fileable* failures are filed — a hosted
  rung failing, or a local rung that cannot connect at all — so a target's WAF tightening is
  recorded in `rungs.json` and never opened as an issue.
- **`scripts/gh_issue.py`** (NEW) — the **one** implementation of "create the issue, or comment
  on the open one", shared by `corpus_flip_issue.py` and `rung_health.py` rather than copied.
  The title marker is the dedupe key and is a required, keyword-only argument, so two features
  cannot answer "is there already an issue?" with each other's key and silently merge unrelated
  findings; an unparseable `gh` list returns `None` instead of guessing, so a `gh` format change
  cannot open a duplicate issue every week.
- **`.github/workflows/runtime-daily.yml`** — two new jobs. `rung-health` probes the ladder and
  commits the ledger; it is deliberately **not** `needs: telemetry`, because the search preflight
  reds when no search backend is configured and a dead *render* backend is a different fault that
  must still be recorded on that day. `rung-issues` files the §18.4 finding and is separated the
  way `self-improve.yml` is: it holds `issues: write`, holds no search or render key, and never
  writes the branch. All three jobs that push `telemetry` now share one job-level concurrency
  group, so writers wait instead of racing to a non-fast-forward rejection — with `queue: max`,
  which is not decoration: the default `queue: single` is documented to **cancel and replace** a
  pending job in the group, so a third writer eligible at the same moment would silently cancel
  one rather than wait, and a cancelled ledger job is indistinguishable from a quiet day.
- **`tests/test_rung_health.py`, `tests/test_gh_issue.py`** (NEW) — 79 offline tests: the ledger
  contract (no body, idempotent by `(run_id, rung, url)`), the snapshot derivation, the four
  streak rules, the workflow's privilege split and writer serialisation, and a stub `gh` on
  `PATH` proving a run with nothing parked never reaches GitHub at all.

### Changed

- **The approved-source registry's BBL row pointed at three locators that no longer answer, in
  three different files.** Found by actually running the inventory: the league renamed to
  easyCredit BBL, and every part of the Tier-1 entry had gone stale independently —
  `basketball-bundesliga.de` no longer serves the site (TLS SNI failure on both the bare and
  `www` host, while DNS still resolves), `x.com/BBLofficial` is a **404** while the other four
  approved X accounts answer 200, and `youtube.com/@bbl_basketball` is a **404** while
  `@fiba`, `@EuroLeague` and `@BasketballCL` all answer 200 — so the probes were discriminating
  rather than reporting a provider outage. The current locators are `easycredit-bbl.de`
  ("easyCredit BBL — Die offizielle Seite"), `x.com/easyCreditBBL` (also linked from the
  league's own homepage) and `youtube.com/@basketballbundesliga` (channel: "easyCredit
  Basketball Bundesliga"). Updated in lockstep in `config/sources.json`,
  `references/approved-sources.md`, `references/youtube-live-search.md`, `README.md`, `SKILL.md`
  and `scripts/youtube_live.py`'s `DEFAULT_ALLOWED_HANDLES` — the last of which matters most,
  because that tuple is what the live gate actually enforces and `tests/test_youtube_live.py`
  asserts it matches the registry. **The Facebook page is deliberately left alone, and marked
  unverified rather than "verified good":** `facebook.com` answers HTTP 400 to every user agent
  this repo sends, for every handle including a known-good control, so a probe there cannot
  distinguish a dead page from a blocked one. Two related findings are reported and **not**
  fixed, because both need a decision rather than an edit: `scripts/fixtures.py`'s BBL source
  URL (`basketball-bundesliga.de/spielplan/`) cannot simply be repointed to the new domain,
  which serves **no JSON-LD and no microdata** on either of its schedule pages, so Phase 5's
  BBL fixture fetch needs a different extraction strategy; and 18 of the 22 approved domains had
  never been checked at all before this.

- **BREAKING (config) — `defaultColorId` is removed, not wired up.** The field was reported as
  read-but-never-written and deliberately left open, on the reasoning that fixing it meant
  choosing whether it *overrides* `color_mapping`'s league table or only stands in for a league
  the table does not know. That framing was wrong, and the collision is measurable: the value is
  not a preference, it is `verification.STATE_COLOR_IDS["VERIFIED"]`, and the precedence rule —
  an uncertain state wins over the league colour — holds only while the league default stays
  distinguishable from `5` (UNVERIFIED) and `7` (WRONG). `SETUP.md` was offering the user **all
  eleven** colours for that field, both of those included, so the knob was a safety label that
  could be set to the opposite of what the calendar meant. Deleted from `config/calendar.json`,
  `calendar_config.DEFAULT_CONFIG`, `get_default_color_id()`, `validate.py`'s recommended fields
  and its three smoke fixtures, and `SETUP.md` (whose eleven-line colour list is replaced by
  what each colour *means*). The field was inert, so **a fork that set it only has a line to
  delete** — no event changes colour. In its place: one definition,
  `verification.DEFAULT_LEAGUE_COLOR_ID`, imported by all four call sites that used to carry
  their own literal `"6"`, and `verification.FORBIDDEN_LEAGUE_COLOR_IDS` (`2`, `5`, `7`, `11`),
  which `tests/test_color_mapping.py` asserts the default is never in plus a redeclaration check
  that fails if any module reintroduces a local copy. Both guards were verified to fail rather
  than assumed to pass: pointing the constant at `STATE_COLOR_IDS[STATE_WRONG]` reds the
  collision test, and a scratch `DEFAULT_LEAGUE_COLOR = "6"` in `scripts/` reds the
  redeclaration test.
- **`scripts/upsert_events.py` — a stored event with no `Teams:` line is no longer a wildcard.**
  This was the most consequential defect found, and it was found by measuring the live calendar
  rather than by reading the code. Of 102 events, **78 carried no `Teams:` line** — most predate
  the description writer. `events_match` skipped the teams check entirely whenever *either* side
  was empty, so the 30-minute window was the only gate (the league check applied only when the
  stored entry also carried a `League:` line, which 11 of the 78 did not). Every one of the 78 is
  `VERIFIED`, and a `VERIFIED` match is a **skip** — so the effect was never a duplicate event:
  it was a **silently dropped game**, a real fixture treated as already present and never
  written. With no teams recorded, the entry must now *name the candidate's clubs* in its own
  text (`team_tokens.text_names_all`, new). Verified against the live calendar both ways:
  **0 of 78** entries match a candidate for a different game, while **24/24** entries carrying a
  `Teams:` line and every club-naming entry still match their *own* game — including the four
  live entries that write the pairing `A - B`, which a `vs`-only rule would have made
  unmatchable and turned into real duplicates. The fix is deliberately not a backfill: no write
  to the live calendar was needed, and a backfill would have left the rule intact.
- **BREAKING — the calendar credential is Composio's, not Google's.** `scripts/calendar_io.py`
  no longer calls the Calendar API: it executes Composio toolkit tools
  (`POST /api/v3.1/tools/execute/{slug}`, an `x-api-key` header, `{user_id, arguments, version}`
  in the body). **A fork must set two secrets — `COMPOSIO_API_KEY` and `COMPOSIO_USER_ID` — and
  can delete `GCP_WORKLOAD_IDENTITY_PROVIDER` / `GCP_SERVICE_ACCOUNT`.** The Google Cloud
  project, the service account, the calendar-sharing step and the
  `google-github-actions/auth@v2` step in `runtime-daily.yml` are all gone. The interface is
  deliberately unchanged: same modes, same flags, same output files, same exit codes, same
  dry-run guarantee (no HTTP at all without `--live`), same `parse_event`/pagination code. What
  changed is the transport and the argument names, and what it costs is on the other side of the
  ledger — a long-lived credential that can write to a public calendar now lives with a third
  party, which is the opposite of what WIF was chosen for. The four Composio behaviours this
  depends on were **verified against a live account, not assumed**, and each is silent in a
  passing run: `CREATE_EVENT` **ignores `color_id`** (so a coloured create is *two* calls, and a
  failed colour patch is reported as a failure even though the event exists — a wrong colour is a
  wrong label on a public calendar — while the event id is still recorded, because the audit
  must not lose it); it **adds a Google Meet link and adds the connected user as an attendee**
  unless `create_meeting_room: false` / `exclude_organizer: true` are sent, which they now always
  are; it nests the created event under `data.response_data` where `EVENTS_LIST` puts the Google
  body straight under `data`, so reading only `data` finds **no id** — which is why `_payload()`
  falls back to the envelope rather than to `{}`, an empty payload being exactly what "no events
  today" looks like; and `data` is documented as a string but is a dict on v3.1, so both are
  accepted. The toolkit version is `latest`, **not a pin**: Composio records that older pinned
  versions can drop or remap `timeMin`/`timeMax` before Google sees them, and a dropped window
  filter returns the wrong window silently. `COMPOSIO_USER_ID` beats a pinned
  `COMPOSIO_CONNECTED_ACCOUNT_ID` for the same reason — it survives a reconnect — and passing
  both is refused rather than resolved, because the request would be ambiguous about whose
  calendar a write belongs to.
- **`SKILL.md`, `references/calendar-setup.md`, `references/implementation-notes.md`,
  `references/search-backends.md`, `README.md`** — the product's calendar contract now names the
  tools that exist. `googleCalendarListEvents` / `googleCalendarCreateEvent` appear nowhere in
  the skill: they are MCP names for an environment this repository never wired, and after the
  change above the repository's own credential could not serve them. In their place:
  `GOOGLECALENDAR_EVENTS_LIST`, `GOOGLECALENDAR_CREATE_EVENT` and `GOOGLECALENDAR_PATCH_EVENT`,
  with the argument names those tools actually take (`start_datetime`, not `startTime`) and the
  two mandatory arguments whose defaults are wrong for a public calendar. `tests/test_calendar_
  credential_wiring.py` enforces both directions — every `GOOGLECALENDAR_*` slug the docs name
  must be a `TOOL_*` constant `calendar_io.py` calls, and every tool it calls must be named
  somewhere — so this cannot rot back into documentation for tools that do not exist.
- **`.github/workflows/runtime-daily.yml`** — the `google-github-actions/auth@v2` step is
  **removed** from both jobs, and the two steps that run `calendar_io.py` now receive
  `COMPOSIO_API_KEY` and `COMPOSIO_USER_ID`. Removing the step rather than leaving it inert is
  the point: nothing downstream reads a Google access token any more, so it could only ever fail
  or be ignored, and it was one of the two places a fork was told to configure a GCP project it
  no longer needs. The audit job's copy went too — it was producing a token nothing consumed.
  A missing credential is a loud exit 2 naming the variable, not a quiet empty run.
  `tests/test_calendar_credential_wiring.py` (NEW, 14 tests) pins the whole substitution: no step
  reads `steps.auth`, no workflow authenticates to Google, the `GCP_*` variables are gone, both
  calendar steps carry **both** halves of the credential (a key alone scopes to nobody and fails
  as a broken key), no workflow exports a `COMPOSIO_*` name the CLI does not read — asserted in
  both directions against `os.environ.get` in the module itself — and both steps are still gated
  on `ENABLE_CALENDAR_WRITES`, so the credential never becomes the thing that decides a write.
- **`scripts/calendar_io.py`** — **`visibility` is now sent, closing a reader with no writer.**
  `config/calendar.json` carries `visibility: "public"`, `SETUP.md` and
  `references/calendar-setup.md` both documented events as public, and `calendar_config.py`
  exposed `get_visibility()` — which **no code path called**. So the promise rested entirely on a
  reader nobody invoked, and every event took whatever the calendar's own default was. It is a
  real argument of both `CREATE_EVENT` and `PATCH_EVENT` (`default` / `public` / `private` /
  `confidential`, taken from the live tool schema), and it now travels on **both** paths: a
  `PATCH` that omitted it would replace the field with nothing and let a later run silently undo
  the visibility an earlier one set. The value comes from the config file — `--visibility`
  defaults to `calendar_config.get_visibility()` rather than to a literal, so the file that
  documents the setting is the file that decides it — and an unknown value is refused at the CLI
  with exit 2 naming the enum, because forwarding a typo produces a rejection that names the
  API's parameter instead of the config file that was wrong. This is an event-level property,
  not a substitute for the calendar's sharing setting; both are needed for a reader to find an
  event, and the reference now says so.
- **`references/calendar-setup.md`** — the *Visibility* section and the tool notes now describe
  what the code does. An earlier revision of this change asserted that Composio's `CREATE_EVENT`
  has no `visibility` parameter and documented that as a permanent gap; that was **wrong** — the
  field is in the live schema. The claim was written from a remembered probe instead of a
  re-check, which is the same mistake as a unit test with a hand-built input: it described the
  fixture, not the contract.
- **`scripts/upsert_events.py`** — a new optional `--verdicts audit.jsonl`, and the **only** way
  its `WRONG` policy row is reachable on the real path. `plan_upsert` reads the stored state off
  the calendar, and the calendar recovers `WRONG` from a `[WRONG] ` title prefix that
  `audit_events` computes and nothing applies — so an event the audit had proved was paid or
  never live stayed on the calendar looking like one awaiting confirmation, and the next run's
  fresh guess was free to promote it to `VERIFIED`: exactly what §17 calls a hard requirement,
  violated on every run. The planner now honours the newest `WRONG` verdict from the ledger
  itself, joined by `event_id` (a calendar event has no `game_key`), checked **before** the
  calendar's own `VERIFIED` label because the audit outranks it. The dedupe reuses
  `audit_events.latest_per_event` — the same function the audit uses, since two implementations
  disagreeing about which row is current would invert the guarantee. A **single-row** ledger is
  read as a row rather than as a wrapper object: reading it as `{"verdicts": …}` yields *no*
  verdicts, and "no verdicts" is the state in which the wrong event gets promoted.
- **`scripts/calendar_io.py`** — two things the write path used to drop. It now returns the
  **`event_id` the API assigned** on a create (and on an update), because `audit_events` resolves
  every verdict back to an event by id and the id was being thrown away: even with a ledger
  writer, `events.jsonl` would have been unkeyable. `--out` also works for `apply` and writes the
  applied *result* — it is written before the exit-1 path, so a partially failed apply is still
  recordable, and the events that landed are exactly the ones a subscriber can see. And it
  writes the documented **`League:`/`Teams:` description** from the plan row: `list_events` reads
  that `Teams:` line back out and `upsert_events.events_match` matches on it, but `apply_plan`'s
  `descriptions=` map was never passed by anything, so every event carried `description: ""`.
  Because the teams check is **skipped** whenever either side is empty, a stored event matched
  *any* candidate inside the 30-minute window — a different pairing at the same time was planned
  as an `update` of it rather than a new event, which is a mislabel on a public calendar. An
  explicit `descriptions=` entry still wins; `league_from_description()` is the reader's
  counterpart, so a stored event now carries a league too.
- **`scripts/audit_events.py`** — the **latest row per `event_id` is the one judged**. The ledger
  is append-only forever, so an event updated on five days has five rows; judging all of them
  would append five verdicts for one event and count it five times in the precision denominator.
  Rows with no id are kept rather than dropped, because dropping one would hide a write we cannot
  name, and the number collapsed is reported on stderr so `--json` stdout stays payload-only.
- **`scripts/extract_candidates.py`** — the field whitelist now carries the **evidence flags**
  through (`evidence.py`). It dropped them, so the audit could never get past "no evidence
  recorded" regardless of what the agent observed: the Phase 3 loop was dead twice over.
- **`scripts/upsert_events.py`** — plan rows carry `league_color_id` and the `evidence` flags. The
  colour is needed because a later `VERIFIED` promotion must restore the *league* colour (the
  row's `color_id` is already the state colour), and the evidence travels with the row so the
  ledger can record an event from the plan and the apply result alone — no re-join against the
  candidate list, whose `game_key` an update row deliberately replaces with the existing event's.
- **`scripts/render_ladder.py`** — an attempt's state now has one implementation,
  `attempt_state()` (`evidence` / `ok-no-evidence` / `blocked` / `failed` / `skipped`), read by the
  probe report, the `--probe --json` payload (which gains a `state` field) and the rung ledger.
  It previously derived the label inline with `skipped` missing from the chain, so a rung with no
  key printed `failed` — the same word as a retired backend — and `rungs.json` would have kept
  that reading for months. The browserless-rung skip on a JS host now also carries `skipped`,
  so it is not counted as a failure either.

- **`live-stream-runtime-spec.md`** (NEW) — spec for the daily runtime, evals and
  self-improvement loop, derived from an interview with the repo owner. 18 sections
  covering the verification state machine, recall measurement, telemetry schemas,
  the render-ladder module contract, a Phase 0-5 plan, and the research findings
  that constrain all of it. **SPEC ONLY** — records decisions, does not implement them.
- **`plans/invariants.json`** (NEW) — 18 `DecisionHeader` invariants for the do-harness
  contract (`{invariant, rationale, sensor, category}`), encoding every non-negotiable
  gate: no event without all 7 checks, magenta.tv needs a `magentasport.de` announcement,
  YouTube needs `start > now` with no `actualEndTime`, BCL is per-game, social media is
  never a `directLink`, new sources stay quarantined, and the default render ladder
  contains zero AGPL rungs.
- **`scripts/candidates.py`** (NEW) — the Phase 0 candidate ledger and recall
  denominator. `append` / `recall` / `retry`, with recall computed over **unique games**
  rather than rows, because one game is routinely surfaced by several backends.
- **`scripts/render_ladder.py`** (NEW) — ordered render ladder (firecrawl → tinyfish →
  curl_cffi → patchright → camoufox, with `nodriver` opt-in only). Two properties are
  deliberate: `blocked` (401/403/429/451) is a distinct outcome from a real error, so
  403 climbs the ladder instead of discarding a game; and `assert_shippable()` plus a
  test guarantee no default rung is AGPL-3.0, protecting this MIT repo's licence.
- **`scripts/run_daily.py`** (NEW) — Phase 0 daily shell: search ladder (Exa → TinyFish)
  into the ledger. Has **no calendar access at all**, so a bad run cannot reach a
  subscriber. Fails loudly when no backend key is present rather than writing an empty
  ledger, because an empty denominator is a lie, not a result.
- **`scripts/capture_transcripts.py`** (NEW) — captures **real** runtime transcripts for
  grading (`opencode` / `command` / `replay`). Exits non-zero and names the cases with no
  output instead of inventing one.
- **`.github/workflows/runtime-daily.yml`** (NEW) — cron `30 8 * * *` plus
  `workflow_dispatch` and `repository_dispatch`. The telemetry job writes zero calendar
  calls; calendar writes and the audit job are gated behind `ENABLE_CALENDAR_WRITES` /
  `ENABLE_AUDIT`, both defaulting off.
- **`docs/runtime.md`** (NEW) — operator guide: secrets and variables, cadence rationale,
  telemetry layout, rung health, the AGPL note in plain language, the LLM budget, and a
  recovery runbook.
- **`tests/fixtures/README.md`** (NEW) — documents why `runtime_transcripts.json` is
  absent by design, and the rule that distinguishes the two fixture kinds: **inputs may be
  hand-written, outputs must be captured.**
- **`tests/test_candidates.py`, `tests/test_render_ladder.py`, `tests/test_transcripts.py`**
  (NEW) — 93 offline tests, bringing the suite to 271.
- **`scripts/verification.py`** (NEW) — the verification state machine
  (`VERIFIED` / `UNVERIFIED` / `WRONG`) shared by the write and audit paths, so the prefixes
  and colours cannot drift apart. One deliberate precedence rule: an uncertain state
  **overrides** the league colour, because losing a final's Tomato red to a "reserved"
  colour would hide exactly the uncertainty the state exists to expose.
- **`scripts/upsert_events.py`** (NEW) — the dedupe-then-write planner. Lists the whole
  window, matches on ±30 min **and** the team pair **and** a compatible league, and prints a
  `create`/`update`/`skip` plan **without calling the calendar API** — which is what keeps
  the write policy testable without credentials. Short and long club names count as the same
  club (`ALBA` = `ALBA Berlin`), because one missed match is a duplicate event on a public
  calendar.
- **`scripts/audit_events.py`** (NEW) — post-hoc verdicts and the promotion sweep, with
  `--out` appending `audit.jsonl` rows. Three designed-in properties: absence of evidence
  yields `INCONCLUSIVE` rather than `WRONG` (a scraper failure must never read as "was never
  live"); `WRONG` is terminal; nothing is ever deleted. `--events` accepts JSONL as well as
  JSON, because the documented input is the telemetry branch's ledger.
- **`tests/test_verification.py`, `tests/test_upsert_events.py`, `tests/test_audit_events.py`,
  `tests/test_fixture_contracts.py`** (NEW) — 122 offline tests, bringing the suite to 393.
- **`tests/fixtures/{upsert_existing,upsert_candidates,audit_events,audit_evidence}.json`,
  `tests/fixtures/candidates_ledger.jsonl`** (NEW) — hand-written *inputs* that
  `.github/workflows/validate.yml` invokes directly. `test_fixture_contracts.py` pins their
  documented outcomes, so a drifted fixture fails the suite instead of quietly turning a CI
  step vacuous.
- **`evals/evals.json` cases 33–36** — the new behaviour was untested by the eval set. The new
  cases cover the `[UNVERIFIED]` labelling concession, the `WRONG` relabel-not-delete rule,
  `INCONCLUSIVE` on missing live evidence, and the zero-duplicate re-run. Eval count 32 → 36.
- **`scripts/extract_candidates.py`** (NEW, Phase 1) — the transcript → planner seam. The
  runtime agent is denied `edit` and `bash`, so the transcript is its only channel; the
  fenced-```json``` contract is therefore enforced in code with tests rather than assumed of
  the model. It refuses `state=WRONG`, because that is an audit verdict and a run that could
  assert it would be overwriting the one label a human is meant to trust.
- **`scripts/calendar_io.py`** (NEW, Phase 1) — the only module that talks to the Calendar
  API. `list` normalises events into the planner's shape and recovers
  `VERIFIED`/`UNVERIFIED`/`WRONG` from the title prefix, which is what makes "never touch a
  verified event" enforceable at all. `apply` performs **no HTTP request** unless `--live` is
  passed: whether a run wrote to a public calendar should be answerable by reading the
  command line, not by trusting a code path.
- **`scripts/fixtures.py`** (NEW, Phase 5) — official league fixtures → the ledger's
  `game_key` shape. JSON-LD first (a standard with a stdlib parser), a microdata fallback
  second, and **no match means no fixture** — a half-parsed event would be reported as a
  missed game that does not exist.
- **`scripts/synthesise_eval_case.py`** (NEW, Phase 4) — audit misjudgement → regression eval
  case. Encodes the bug, not the fix, so it fails until the gate is tightened; refuses to
  write a case whose assertion has no needle (such a case grades nothing); and is idempotent,
  because the dedupe key deliberately excludes the audit timestamp.
- **`.github/workflows/self-improve.yml`** (NEW, Phase 4) — synthesise, push a
  `self-improve/YYYY-MM-DD` branch, gate it on `validate.py` + `runtime_eval.py` +
  `synthesise_eval_case.py --verify` + `pytest`, then open a PR only if green. Holds
  `contents: write` but **no `id-token: write`** and no Google auth step, so it can edit the
  instructions and still cannot reach a calendar.
- **`scripts/candidates.py`** gains the `unseen` class — fixture games that appear in no
  ledger row, the failure the search-derived metric structurally cannot see — plus
  `--fixtures` on `recall`. `recall_metrics` is unchanged and still reports `null` rather
  than `0.0` when there is nothing to measure.
- **`tests/test_extract_candidates.py`, `test_calendar_io.py`, `test_fixtures.py`,
  `test_synthesise_eval_case.py`** (NEW) — 187 offline tests, bringing the suite to 617.
- **Six new input fixtures** — `synthesise_verdicts.jsonl`, `league_fixtures.jsonl`, two
  synthetic league pages (one JSON-LD, one microdata-only), and an agent-transcript envelope
  sample. `tests/fixtures/README.md` records why the transcript sample is legitimate where a
  hand-written `runtime_transcripts.json` would not be: it is an input to the extractor, not
  a record of what the skill did.

- **`do-harness` adopted** (`do-harness.toml`, `AGENTS.md`, `scripts/check-commitlint.sh`,
  `.github/workflows/verify.yml`) — **14 offline sensors** plus the `feedback` / `verification`
  / `release` signal sets. Every sensor is deterministic and credential-free; the two
  network-adjacent ones (`live-gate`, `link-gate`) run against fixtures in `--dry-run` mode.
  Hooks are installed and `do-harness verify --set verification --strict` passes with
  evidence. `docs/do-harness.md` records the whole adoption, including the one step that had
  to be withdrawn.
- **`scripts/metrics.py`** (NEW) — derives `metrics.json` from the append-only telemetry
  streams. Three metrics, deliberately not collapsed: **recall** (of the games a backend saw,
  how many were captured), **fixture recall** (of the games that actually happened, how many
  any backend even *saw* — the only metric that can detect a systematically invisible
  source), and **precision** over the post-hoc audit. Two semantics are load-bearing: a
  missing input reports `None`, never `0.0`, because "we did not measure" and "we measured
  zero" are different claims; and `INCONCLUSIVE` is excluded from the precision denominator,
  so an audit that reached no verdict cannot make a quiet day look accurate.
- **`tests/test_harness_boundary.py`** (NEW) — 27 tests pinning the adoption boundary:
  every declared sensor has an `argv`, signal sets and hooks reference only declared sensors,
  `plans/invariants.json` is a bare array naming only real sensors, and the four product
  graders are still wired into `verify.yml`. See the withdrawal note below.
- **`tests/test_metrics.py`** (NEW) — the metrics contract, including that `.render()` prints
  `n/a` rather than a misleading `0.000`.
- **`scripts/metrics.py --trend`** — per-run history derived from the `run_id` on the existing
  append-only streams, so no new storage was needed. Three semantics are deliberate: per-run
  recall answers "of what *this* run saw, how much did it capture?" (the number that moves when
  a gate changes) and is not cumulative recall; a run appearing only in the audit stream still
  produces a row (`rows=0`, `recall=n/a`, `judged=1`) because dropping it would hide the day a
  false positive was found; and the sparkline scale is **absolute 0..1, not min/max**, because
  normalising to the observed range would draw `0.980` vs `0.985` as a dramatic climb — exactly
  the misreading a trend is meant to prevent. A gap renders as `·` rather than being
  interpolated. Wired into the runtime job summary and into `validate.yml`.
- **`tests/fixtures/candidates_ledger_runs.jsonl`, `tests/fixtures/audit_runs.jsonl`** (NEW) —
  three runs whose recall climbs 0.000 → 0.500 → 1.000, plus an audit run with **no** candidate
  rows, so the trend's direction and the run-id merge are pinned rather than asserted.
- **`tests/fixtures/youtube_live_candidates.json`** (NEW) — the `live-gate` sensor's input.
  It immediately caught a real gap: `@FIBAWorld` was rejected only in prose and by
  `evals/evals.json`, while no Python gate enforced it, so a channel-shaped URL for a handle
  that does not exist sailed through as `SCHEDULED`. `youtube_live.py` now reads the
  allow-list from `config/sources.json`.
- **`scripts/capture_transcripts.py`** — the ladder's **rung 1 now exists**. `--runner gemini`
  calls the free AI Studio product directly over HTTPS, so the documented primary rung no
  longer requires the opencode CLI; `--runner ladder` fails over gemini → opencode →
  openrouter and records **which rung served each case** in the output file. `--list-models`
  reports the ladder, which credentials are set, and the live model list (Lite tier first)
  without spending a generate call. The model id is **discovered at run time, not pinned** —
  free tiers are withdrawn without notice, so a hardcoded id is how a rung rots unnoticed.
- **`scripts/check_workflow_refs.py`** (NEW) — every repo path a workflow names must exist.
  Written for a step that read a fixture which is *deliberately* absent and hid the exit code
  behind `|| true`, so it no-opped on every run and still read as a pass. The check is
  deliberately narrow about what counts (URLs, globs, `${{ }}`, `.tmp/`, write targets and
  existence-guarded paths are all ignored): a check that cries wolf gets deleted rather than
  investigated.
- **`tests/test_capture_gemini.py`, `tests/test_check_workflow_refs.py`** (NEW) — 52 offline
  tests: the shared transport's error contract, distinct reasons for a missing key / 429 /
  safety block / empty candidate, Lite-first model ranking, ladder failover and total-failure
  diagnosis; and the reference gate's false-positive traps plus the pre-fix step text it must
  reject.

- **`scripts/capture_transcripts.py`** — `--list-models` now probes the `opencode` rung
  (`opencode --version`, zero-token). Found in the wild on this machine: `--check-rungs`
  reported `OK rung opencode: ANTHROPIC_AUTH_TOKEN is set` while the binary on `PATH` failed with
  `failed to install the right version of the opencode CLI for your platform`. The rung status is
  presence-based **by design**, and `--list-models` probed the OpenRouter key and the Gemini list
  but not this rung — so nothing anywhere checked whether it was usable, the CI preflight passed,
  and the capture then produced no transcript. A rung that reports `OK` and cannot serve a request
  is exactly the silent failure the preflight exists to prevent.
- **`scripts/replay_ci.py`** (NEW) — replays a workflow's `run:` steps against a **clean
  copy** of the repo. This is the technique that found every CI-only defect here, and it had
  been re-derived by hand three times. It encodes the two traps that fail *misleadingly*: the
  clean copy must exclude `.git`/`.do-harness`/`.tmp`/caches (inheriting them hides the defect
  being looked for), and it must supply `GITHUB_STEP_SUMMARY`/`GITHUB_OUTPUT`, which Actions
  always sets — without them a step dies with `: No such file or directory` and the replay
  blames the workflow for its own omission. Steps that could write outside the replay directory
  (`--live`, `git push`, Google auth, any `opencode` invocation) are never executed, and every
  `*_API_KEY`/`*_TOKEN` variable is stripped from the environment first, so a replay cannot
  spend quota or touch a real calendar.
- **`tests/test_replay_ci.py`, `tests/test_run_daily.py`** (NEW) — 74 offline tests. The replay
  harness is pinned on the properties that make it trustworthy rather than on its output: the
  clean copy really is clean, credentials really are stripped, and a denied step is **skipped
  rather than run** (verified by a marker file the step would have created).
- **`tests/test_run_daily.py`** (NEW) — 45 tests for the Phase 0 runtime, which until now had
  **no test at all** despite being the only thing that populates the recall denominator. Covers
  the plumbing filter (including that a lookalike `notgoogle.com` is *not* suppressed), de-duplication
  across queries, contributed-vs-attempted backends, the `--check-backends` gate, the `--json`
  stdout contract, and the `runtime-daily.yml` ordering — the gate must precede the ladder it
  gates, and the ladder must not be piped, since a pipe would report `tee`'s status and turn the
  tolerance into a no-op.
- **`scripts/record_pages.py`** (NEW) — records and re-checks the corpus of **real HTTP responses**
  that the stream-evidence gate is judged against. `--refresh` re-fetches every page and writes a
  manifest carrying each response's byte length, **SHA-256**, verdict and why the page is
  interesting; `--check` is the offline gate (a `validate.yml` step plus the `page-corpus` sensor)
  that the stored pages still classify as recorded **and are still the recorded bytes** — an edited
  fixture would otherwise pass while encoding a weakened gate. YouTube documents, at 1.2–1.4 MB, are stored as
  verbatim extracts of the two fields and one meta tag their verdict turns on; two pages are
  `verify-only` because 250 KB of gzip for "no media token anywhere" is not worth committing twice.
- **`tests/fixtures/pages/`** (NEW) — eight real pages with `manifest.json` and a README stating what
  each one proves and the residual risk that remains.
- **`tests/test_recorded_pages.py`** (NEW) — 34 tests over that corpus, including the one that
  matters most: **the historical rule is required to keep failing on the recorded negatives**, so the
  corpus cannot be relaxed into passing for the wrong reason. Seven more pin the game anchor against
  the same real titles.
- **`scripts/team_tokens.py`** (NEW) — the one club-name matcher, shared by `upsert_events.py` (to
  avoid creating the same game twice) and `render_ladder.py` (to decide whether a page names the
  game). Folding is case-, punctuation- and diacritic-insensitive and covers the German digraph
  spellings; matching is set equality or nesting.
- **`tests/test_team_tokens.py`** (NEW) — 14 tests for those rules, including that `vs` is never
  split into `v` + `s` and that a name with no identity (`Basketball`) never matches by nesting.
- **`.github/workflows/corpus-refresh.yml`** (NEW) — the evidence corpus is re-fetched **weekly**,
  because `record_pages.py --check` answers a question about *bytes* and cannot notice that the
  live page changed shape. It holds `contents: read` + `issues: write`, no credential, and never
  commits. **Only a verdict change files anything**: a byte change is expected (the stored YouTube
  fixtures are extracts of a 1.3 MB document, so their hash moves whenever a sidebar suggestion
  changes) and reporting it would file an issue every week until nobody read them. A persistent
  flip comments on the open issue rather than piling one up per week, and a failed fetch is
  reported as a warning naming the page — never as a flip, since that would look like a finding
  about the gate.
- **`scripts/corpus_flip_issue.py`** (NEW) — turns `record_pages.py --refresh --json` into one
  deduplicated issue. Files nothing when no verdict changed (the expected outcome on nearly every
  run), exits **1** when a flip cannot be filed rather than dropping the finding, and reports the
  two directions separately because they need different fixes: `lost-evidence` is missed streams,
  `gained-evidence` is the false positives the corpus exists to prevent. `--file` is the whole
  capability, byte-for-byte like `calendar_io`'s `--live` — and it is denied in `replay_ci.py` for
  the same reason.
- **`tests/test_corpus_flip_issue.py`** (NEW) — 26 tests. The negative ones carry the weight: a run
  with no flip must **never invoke `gh`** (proven with a stub `gh` on `PATH` that records every
  call), and the title must stay free of dates so a stuck page cannot spawn a weekly issue.
- **`scripts/write_mode.py`** (NEW) — the calendar write switch, extracted from the workflow for
  exactly one reason: a `${{ }}` expression cannot be unit-tested, so the dead-cron defect had no
  way to be caught before a subscriber noticed no events were appearing. Pure
  `resolve_dry_run(event, dispatch_input, enabled)` plus a CLI that prints the `GITHUB_OUTPUT`
  payload (`dry_run`, `reason`); stdout is the payload alone, because a stray human line would not
  merely be untidy — GitHub's parser rejects it and the step would fail. Reason text is sanitised
  before it becomes an output, since it echoes a repository variable and lands in a shell `echo`
  and a markdown table.
- **`tests/test_write_mode.py`** (NEW) — 33 tests: the decision matrix (including that the
  variable is the switch on a cron, and that a dispatch cannot widen it), the `$GITHUB_OUTPUT`
  contract, and the workflow wiring. The structural pins scan the YAML **with comments stripped**,
  because the buggy expression is quoted verbatim in the explanatory comment above its own fix —
  prose describing a defect is not the defect, a trap this repo has already paid for once.
- **`plans/invariants.json`** — a 20th invariant: the unattended runtime writes only when
  `ENABLE_CALENDAR_WRITES` is exactly `true`, and a `workflow_dispatch` input can never widen
  that. `sensor: pytest` (the sensor that actually proves it), so the do-harness contract still
  resolves every invariant to a real sensor.
- **`do-harness.toml`** — an 18th sensor, `upsert-verdicts`: the audit's verdicts honoured by the planner, run against a committed fixture pair so the §17 guarantee is exercised in CI and not only in `pytest`. Added to both the `verification` and `release` signal sets; `plans/invariants.json` gains a 23rd invariant resolving to it.
- **`do-harness.toml`** — a 17th sensor, `event-ledger`: the Phase 2 → 3 seam as one command,
  running the round trip (`tests/test_event_ledger.py`) that writes both of the audit's inputs
  and asserts the verdicts it returns from them. Added to both the `verification` and `release`
  signal sets. `plans/invariants.json` gains a 22nd invariant — the audit judges only events
  Phase 2 actually wrote, and only ones it can name — resolving to that sensor.
- **`.github/workflows/runtime-daily.yml`** — the `runtime` job gains a read-only "Read the audit
  verdict ledger" step and passes it to the planner. Deliberately a `git show` of the telemetry
  branch rather than a branch checkout or an artifact: this job holds the calendar credential and
  has no `contents: write`, and reading needs none. An absent ledger is a notice (a repository
  whose audit has not run), and the job summary names each event an audit verdict held, because
  a `skip` count on its own does not say *why* a game was left alone.
- **`.github/workflows/validate.yml`** — the write-path step now passes `--out
  .tmp/applied.json` and a new step runs `event_ledger.py record` against it. The fixture apply
  is a dry run, so the ledger records nothing and says so, which is the correct answer and the
  one worth pinning in CI.

### Fixed

- **`link_check.py --json --out` produced unparseable output.** The `--out` confirmation was
  printed to stdout in both modes, so asking for the machine-readable report *and* writing it to
  a file emitted a JSON document with a human line in front of it — a parse error for every
  reader, including the tests that assert the payload. The confirmation now goes to stderr when
  `--json` is set, which is the rule this repo has written down and then re-learned four times
  (`upsert_events`, `calendar_io`, `synthesise_eval_case`, `run_daily`); it is now pinned by a
  test that parses stdout with `--json --out` together.

- **A candidate's `directLink` was dropped at the planner boundary, so no event the runtime
  wrote recorded its link anywhere — which is why `links.json` had no producer.** The link was
  lost at *every* boundary, measured rather than inferred: `upsert_events._event_fields`
  projected `start`/`end`/`league`/`teams`/`league_color_id` (+ `evidence`) and named no link
  field at all, `calendar_io.description_for` wrote only the `League:`/`Teams:` lines out of
  the six parts `references/calendar-setup.md` specifies, and `event_ledger.ledger_row` records
  no link either. `grep` for `directLink`, `sourceReference`, `Validated:` or
  `Validation Notes:` across `scripts/` returned **zero writers** — while four readers depended
  on them: `SKILL.md` Constraint 9 ("every event description must contain `sourceReference` and
  validation timestamp"), the validation pseudocode in `references/lessons-learned.md`
  (`if (!stream.directLink) REJECT`), `references/self-learning.md`'s revalidation loop, which
  quarantines a link *by removing it from the description*, and `link_check.py`'s own docstring
  ("every calendar event carries a `sourceReference` and one or more direct stream links").
  This is the third instance of the class the repo keeps finding — a rule that reads a field
  nothing writes — and its tell was the same: a *unit test with a hand-built input*, where the
  fixture supplied the link the real pipeline never carried. The writer now exists in one place,
  `scripts/stream_links.py`: `_event_fields` carries the fields from the candidate,
  `description_for` renders the block, and `parse_event` reads it back, so a link written and
  read back still decides the same way. Only the parts a row actually has are rendered, so a row
  with no link information produces byte-identical output to before.

- **`calendar_io.parse_event` crashed on its own output, and was not idempotent.** It read
  `raw["start"]["dateTime"]`, but `calendar_io list` writes this function's *flattened* result —
  so re-reading a `list` export died with `AttributeError: 'str' object has no attribute 'get'`,
  and that export is the documented input of `link_inventory.py`. Feeding a parsed event back in
  also lost `id` (read only as `id`, never `event_id`) and `colorId` (never `league_color_id`),
  so the second pass was not equal to the first. Closed at the parser rather than special-cased
  at the caller: a normaliser that cannot read what it writes is how the round trip above stays
  broken in a way no unit test notices.

- **`scripts/rehearse.py` could not be imported on Python 3.9 — one of the two versions the CI
  matrix runs.** `Probe = Callable[[], tuple[bool | None, str]]` is an *assignment*, not an
  annotation, so its right-hand side is evaluated at import — demonstrated rather than assumed:
  `X = Callable[[], 1//0]` raises at import — and the `bool | None` inside it is PEP 604,
  Python 3.10+. On 3.9 that is `TypeError: unsupported operand type(s) for |` before a single
  test collects, and the pytest job is exactly where it would have surfaced: after the push, on
  a suite that is green on 3.12. The return type is now quoted, which leaves the annotation
  identical and evaluates nothing. Found by reading `validate.yml`'s matrix while adding the
  step below, which now makes the version explicit rather than incidental — `rehearse.py
  --list` runs on both versions, so a script that only works on the newest installed Python
  cannot reach `main`.

- **The corpus refresh's "stop rather than partially update" rule was not true — an
  aborted in-place refresh left the corpus corrupted, and unrecoverably so.** `record()`
  wrote each stored page file as it fetched it and the manifest only at the end, so a page
  that could not be reduced halfway through rewrote the files of the pages that had
  **succeeded** while the manifest kept their old hashes. Measured on a copy of the corpus:
  a refresh blocked on a YouTube `429` rewrote two of the three stored files, after which
  `--check` reported `FAIL: … is not the recorded bytes (hash mismatch) — re-record it
  rather than editing it` for both, and re-recording was unavailable for exactly as long as
  the blocking page stayed blocked. The documented way to refresh is *in-place*, so this was
  the path a maintainer would take. Two changes:

  - **The write is all-or-nothing.** Everything is buffered and written only once every page
    has been reduced; an aborted refresh now leaves the corpus byte-identical (checked: all
    four files' hashes unchanged, `--check` still exit 0).
  - **The page is collected rather than fatal.** `UnreduciblePage` carries back the flips
    among the pages that *were* reduced, `--json` adds `unusable` and `"ok": false`, and
    `corpus_flip_issue.py --markdown` renders it as a partial comparison — so a week when a
    provider rate-limits the runner is no longer a week with no verdict comparison at all,
    which read exactly like a week in which nothing flipped. Nothing is written and no issue
    is filed: that is what the exit code still decides. Live, the same run that previously
    died on page 5 of 8 now reports `0 flip(s) among 6 reachable page(s)` and names both
    `429` pages.

  The summary had the same bug in a smaller place: it read "8 pages re-recorded ⏐ no verdict
  changed" without mentioning the pages it never reached, which is an unasked question
  reported as a clean bill of health.

- **`run_daily.py` swallowed the one cause an operator can act on.** A configured but
  *rejected* search key and a query that legitimately found nothing both arrive as an empty
  result list, and the loud failure that ends a run could therefore only say "surfaced no
  candidates" — so a `401` from Exa and a quiet day were the same sentence. Found by auditing
  every network entry point in `scripts/` for the "an error response is data" assumption (the
  one `record_pages._fetch` had): six of the eight were clean, two of them *explicitly* —
  `calendar_io` already refuses a `200` carrying `successful: false` with the reasoning written
  out, and `capture_transcripts._request` documents that no caller can mistake an HTML error
  page for a model that answered with nothing. `run_daily` was the one that failed *closed but
  mute*: it exits 1 rather than writing an empty ledger, which is right, but never said why.
  Each backend now records its first transport failure (`last_error`, first rather than last so
  the message does not depend on how many queries the ladder happened to run) and the failure
  names it — `backends ['exa-mcp'] surfaced no candidates across 8 queries — exa-mcp: HTTP 401`.
  The presence-based `--check-backends` is deliberately **unchanged**: a dead key still counts
  as configured, because that gate answers a different question. Validity is now
  `rehearse.py`'s job. Five tests, four falsified: with the recording disabled the message
  reverts to the bare "surfaced no candidates".

- **A `429` from YouTube was classified as a page — the one way this corpus could report a
  false "missed games" finding.** `_fetch` returns an error's status *and body* like any other
  response, and `record()` treated only `status is None` — a connection failure — as a failure,
  so an HTTP error body passed through as content. Found by running the weekly job's own
  command against the live web rather than by reading it: `record_pages.py --refresh` died with
  an unhandled `ValueError: no ytInitialPlayerResponse and no og:video in document` on page 5
  of 8, and a `429` body was the document it choked on. Two consequences, neither hypothetical.
  On an `expect=evidence` page an error body carries no evidence, so it reads as a
  **`lost-evidence` flip** — an issue filed saying real broadcasts stopped being recognised,
  caused by nothing but a rate limit — and because the documented refresh is *in-place* it
  would have written the error body over the recorded fixture. An HTTP error status is now a
  fetch failure, alongside a dead URL and a 200 that carries no extract (the YouTube consent
  wall), and **all three name the page in a `FAIL:` line**. That last part is why the shape
  mattered: `corpus-refresh.yml` tolerates the failure with a warning telling the reader "the
  FAIL line above names it", and the failing path printed a traceback instead — so the
  instruction pointed at a line that did not exist. `--refresh` exits 1 without writing a
  manifest, so the cycle still stops rather than partially updating the corpus. Four tests,
  two falsified to prove they bite: with the status guard disabled the refresh records
  `clb-home status=429 evidence=False` and the false-flip test fails.

- **The `LLM_MODEL` default named a rung the repository might have no credential for.** Both
  workflows pinned the agent's model with `LLM_MODEL: ${{ vars.LLM_MODEL ||
  'opencode/big-pickle' }}`, and `opencode/big-pickle` is an **OpenCode Zen** id — rung 2 of
  the ladder. The ladder is credential-driven and `capture_transcripts.py --check-rungs`
  passes for a repository holding only `GEMINI_API_KEY` or only `OPENROUTER_API_KEY`; those
  repositories are correctly configured, and the run still asked the CLI for a model it had no
  credential for, produced no transcript, and read exactly like a quiet day. Which rung serves
  is a fact about the credentials that are set, so it cannot be a workflow literal. The choice
  now lives in `scripts/llm_model.py` — a pure `resolve_model(pin, environ)` with the matrix
  written down — and both steps **read** `steps.llm.outputs.model` instead of re-deriving it,
  the same move `write_mode.py` made for the dead `DRY_RUN` switch. Precedence is the ladder's
  own (`gemini` → `opencode` → `openrouter`, imported from `capture_transcripts` rather than
  restated), and `LLM_MODEL` still wins over all of it. Two boundaries are deliberate: it is a
  **selector, not a gate** (`--check-rungs` is the gate, upstream, and a resolver that refused
  to run with no credential would break a `replay_ci.py` replay, where the keys are stripped by
  design), and a runner authenticated only through the CLI's own auth store is **not**
  detected — a Zen id is meaningless without a Zen key, so that case falls through to the free
  router and is what the `LLM_MODEL` pin is for. Selections are never silent: the rung, the
  model and the reason go to the log, and each workflow's run step now carries the credential
  for the rung the resolver picked, including the `GOOGLE_API_KEY` alias.
- **The agent run's transcript was not always a transcript.** Both `opencode run` steps
  persisted it with `... | tee FILE`, and a pipeline's exit status is the *last* command's: the
  CLI could fail and the step would still be green, with every step below it working from a file
  that was never written. The repo had already learned this once — `runtime-daily.yml`'s Phase 0
  ladder carries the comment "Do not pipe this through `tee`: the pipe would mask the exit
  status", pinned by `tests/test_run_daily.py` — and the ladder avoids the pipe. Here `tee` *is*
  the writer, so the pipe is armed with `set -o pipefail` instead, in both workflows.
- **`Run the skill` could not open its own output file.** It was the earliest step in its job to
  write into `.tmp`, and nothing before it created the directory, so `tee .tmp/transcript.json`
  failed on ENOENT — and the artifact upload's `if-no-files-found: ignore` hid both that failure
  and the missing transcript. The step now runs `mkdir -p .tmp` first, and
  `tests/test_agent_run_transcript.py` pins that it is still the first writer (a future earlier
  `.tmp` writer must not be allowed to make the `mkdir` look redundant).
- **`--runner ladder` sent the CLI rung's model id to OpenRouter.** `run_openrouter` used
  `args.model or OPENROUTER_DEFAULT_MODEL`, and in ladder mode `--model` names the *CLI* rung's
  model (`opencode/…`) — never an OpenRouter slug. The rung answered `no choices in response`
  and read as dead for a reason that had nothing to do with it; `resolve_gemini_model` already
  applied the same guard on the other side of the ladder. `openrouter_model_for` now does.
- **§17's hard requirement could not be enforced.** A `WRONG` event was never shown as
  `VERIFIED` on paper and always could be in practice: the planner's `WRONG` row reads a
  `[WRONG] ` title prefix from the calendar, and nothing wrote one — `audit_events` computes the
  relabelled title and stores it in `audit.jsonl`, and no component consumed it. So the audit's
  terminal verdict existed only as a telemetry row, and a later run's fresh guess was free to
  promote the condemned event. The runtime job now reads the ledger read-only (a `git show` of
  the telemetry branch, needing no `contents: write`) and passes it to the planner, which holds
  the event whatever the candidate claims. No new permission, no new writer: the *same*
  `latest_per_event` decides which verdict is current on both sides.
- **Phase 3 had never run.** `telemetry/events.jsonl` and `telemetry/evidence.json` are the
  audit's documented inputs and the `audit` job reads them, but nothing wrote them: it found them
  absent, printed a notice, and did nothing on **every** run. No verdict was ever recorded,
  `precision` was `n/a` for the life of the project, and the self-improvement loop had no ledger
  to learn from — while every workflow, sensor and gate read green. `scripts/event_ledger.py` is
  the writer; the chain needed three more links repaired before its output was usable at all
  (the discarded event id, the dropped evidence flags, the non-deduping audit). Verified end to
  end offline: candidates → plan → applied result → ledger → audit gives `verified=1 wrong=1
  inconclusive=1`, `metrics.py` reports `precision=0.500 (1/2 judged, 1 inconclusive)` where it
  used to report `n/a`, and `synthesise_eval_case.py` turns the paid-access misjudgement into a
  regression case.
- **A stored event with no description matched any candidate within ±30 minutes.**
  `upsert_events.events_match` compares the `Teams:` line of the event description — the format
  `references/calendar-setup.md` specifies and `list_events` parses back out — and
  `calendar_io.apply_plan`'s `descriptions=` map was never passed by anything, so every event the
  runtime created carried `description: ""`. The teams check is **skipped** whenever either side
  is empty, so a different pairing at the same time was planned as an `update` of the existing
  event: the wrong game written onto a subscriber's event instead of a new one. The block is now
  derived from the plan row's own `league`/`teams`, and `parse_event` reads the `League:` line
  back so the league check is usable on stored events too.

- **The daily cron could never write to the calendar.** `runtime-daily.yml` resolved dry-run
  with `DRY_RUN: ${{ inputs.dry_run || 'true' }}` in *both* the agent step and the apply step.
  On a `schedule` event there is no `inputs` object, so that expression is **always** `'true'`
  and `--live` was unreachable: with `ENABLE_CALENDAR_WRITES=true` the job planned every event,
  wrote nothing, and ran green every morning. `docs/runtime.md` names that variable as *the*
  switch, so the documented control was dead on the only path nobody watches — the same
  "green and empty" shape as the Phase 0 ledger with no backend configured. The decision now
  lives in `scripts/write_mode.py`, and a workflow step **reads** the resolved value instead of
  recomputing it; `tests/test_write_mode.py` reds if any workflow re-derives the mode (checked
  by restoring the expression, which fails three pins).
- **The write mode is now fail-closed about the master switch.** On a `workflow_dispatch` the
  `dry_run` input can only ever *add* dry-run: `--input false --enabled ''` is still dry-run, so
  poking the button cannot widen what the repository variable allows. An empty event name or an
  unrecognised input value fails closed and names the reason.

### Changed

- **The resolved write mode is printed in the `runtime` job summary**, with the input that
  decided it. "No events were created" means something quite different in dry-run than with
  writes permitted, and the old `::notice::` inside the apply step was only visible to somebody
  already reading the log.
- **`validate.yml` asserts both directions of the switch.** The `--enabled true` case had no
  fixture and no step, which is why a permanently-dry-run cron went unnoticed; the step also
  pins that a dispatch cannot grant a write the variable did not.
- **Workflow context reaches shells through `env`, not `${{ }}` interpolation**, in the resolve
  step and both job summaries. That is GitHub's script-injection guidance, and it is what makes
  the steps replayable at all: a `${{ }}` inside a `run:` block arrives at the shell unexpanded,
  where it is a bash *bad substitution*, so the replay `runtime-daily.yml` showed two permanent
  FAILs that had nothing to do with the workflow. `replay_ci.py` and `docs/do-harness.md` now
  record the limitation (a step's `env:` block is **not** injected) and why injecting it is the
  wrong fix — a literal `${{ secrets.X }}` reads as *configured* to a backend and could start
  real network calls with a bogus key.

- **`record_pages.py --refresh` now reports verdict flips** (`--baseline`, default `--out`, read
  *before* anything is written, so an in-place refresh can see what it is replacing). `--json`
  carries the same as `pages`/`flips` and remains the payload alone on stdout, since the workflow
  redirects it straight into a file the next step parses. A page absent from the baseline is new,
  not a change, so a first run reports nothing.
- **`replay_ci.py` denies GitHub writes.** `gh issue create|comment|edit|…` and
  `corpus_flip_issue.py --file` are skipped, never executed: a replay cannot delete what it
  created, and replaying `self-improve.yml` would otherwise open a real PR on the public repo. The
  denial is on the **capability** (the flag) rather than the step name, matching how `--live` is
  handled, and it is matched with `re.DOTALL` because the flag is nearly always on the next line
  of a wrapped command — exactly where a line-anchored regex steps quietly over it. The read-only
  halves stay replayable.
- **A page must name the game before its evidence may become a calendar link.** `--expect-teams`
  adds `render_ladder.anchor_game()`, which matches the expected clubs against the document's
  **own name** (`<title>`, `og:title`, `twitter:title`, YouTube `videoDetails.title`) and never
  against the body — a body links to every club it mentions, the same trap as a body-wide "live"
  marker. Two behaviours come from real recorded pages: a title that advertises **more than one
  pairing** (`"… USA vs France live | Germany vs Spain"`) is reported `ambiguous` rather than
  attributed to one of them, and a competition name (`"Tauihi Basketball Aotearoa"`) is no longer
  mistaken for a club. Both are now regression-tested against the recorded titles.
- **The render ladder can no longer be empty, and an unavailable rung no longer ends the climb.**
  `curl_cffi not installed` was classified as a *real error*, so the ladder stopped at its first
  rung: in a stdlib-only environment — which is what `requirements-dev.txt` promises and what CI
  installs — no rung could ever run, and every game would have become `UNVERIFIED` for a reason
  unrelated to the game. `skipped` is now a distinct outcome that climbs, and a keyless
  `urllib` rung leads the server-rendered ladders (and trails the `magenta.tv` SPA ladder, where a
  browserless GET cannot succeed but does prove the gate posture). `--probe` now prints **every**
  rung's reason instead of one line for whichever rung happened to be first.
- **Diacritics fold in club names, because a real recorded page proved they did not.** `Kāhu`
  tokenised to `{k, hu}`, so the page titled `LIVE - Tauranga Whai v Northern Kāhu` could not be
  attributed to that game. `München`, `Munchen` and `Muenchen` now match, as do `Straße` and
  `Strasse` — which also stops the dedupe planner creating the same game twice from two spellings.
- **The stream-evidence gate now meets the real web, and it was wrong (2026-09-15).**
  `FetchResult.has_stream_evidence()` is the last check before a rendered page may become a link in
  the calendar. It required a "player marker" **and** a "live marker", but both sets were bare words
  (`player`, `dash`, `live`, `läuft`, `hls`) matched against the whole document — and every modern
  page embeds its JavaScript runtime inline, where all of those words always appear. Run against
  eight recorded real responses, the old rule accepted:

  | Recorded page | Why it streams nothing |
  |---|---|
  | a **recorded YouTube video** | `isLiveContent:false`; `player`/`dash`/`live`/`livestream` are bundle strings |
  | the **MagentaSport announce home page** | it announces games, `magenta.tv` streams them; bundle has `.mpd` and `läuft` |
  | the **Basketball Champions League home page** | a league homepage; prose says "live now", bundle says `player` |
  | the **YouTube home page**, and the Live-filtered **results** page | neither is a stream |

  Only the 942-byte `magenta.tv` app shell was correctly rejected. The gate is now a conjunction of
  a **media** marker (`<video`, `.m3u8`, `.mpd`, a stream content type, `og:video`) and a
  **live-state** marker (`Jetzt live`, or a structured YouTube field such as `"isLiveContent":true`),
  with media markers matched after `<script>` blocks are stripped and the structured fields matched
  against the raw document — a script block is the only place they occur. All eight recorded pages
  now classify correctly, including both real live pages. `LIVE` as page *text* is no longer
  evidence; that is a deliberate narrowing, recorded in `references/magenta-tv.md`, `docs/runtime.md`
  and the corpus README rather than left as a surprise.
- **The self-improvement loop now closes end to end, offline.** `tests/test_self_improve_loop.py`
  runs audit verdict → synthesised case → capture → graded transcript, with the `replay` runner
  standing in for a model. Three real defects it caught, none of which the existing tests could
  see because each link was tested alone:
  1. **`synthesise_eval_case.py --json` was not parseable.** The summary line was printed
     *before* the payload, so `json.load(stdout)` raised — the same defect already fixed in
     `upsert_events.py` and `calendar_io.py`. The payload is now alone on stdout and the human
     line moved to stderr. `tests/test_synthesise_eval_case.py` had a test **named**
     `test_json_mode_is_parseable` that read `stdout.split("\n", 1)[1]`: it encoded the
     workaround, not the contract, so it asserted the opposite of its name.
  2. **The self-improve gate could never grade a synthesised case.** It ran
     `--transcripts tests/fixtures/runtime_transcripts.json`, which covers ids 1..N, while a
     synthesised case is N+1 — so the gate failed with "no transcript supplied" for a
     legitimate PR, for a reason unrelated to the PR. The workflow now captures transcripts for
     **exactly the new ids** and grades those.
  3. **A scoped capture could not be graded at all.** Grading a 3-case file against the 36-case
     eval set fails on the other 33, so `runtime_eval.py` gained `--allow-partial`: grade the
     cases the file covers and **report how many were skipped**. The strict default is
     unchanged (a missing transcript is a FAIL), the concession is a named flag at the call
     site rather than a silent behaviour, and two new rules make it safe — a transcript for an
     id that is not in `evals.json` is an error (stale, not extra evidence), and a file that
     grades nothing fails even with the flag.
- **`scripts/runtime_eval.py`** — `--transcripts` now grades a real capture instead of
  demanding equality with `expected_output`. The two regimes are kept apart on purpose:
  `--stubs` (canned, we author them) still requires byte-equality, because a stub drifting
  means the canonical answer changed; `--transcripts` grades the `assertions[]` needles and
  *reports* whether the canonical text matched, because a live model cannot reproduce it.
  Requiring equality made the real-transcript path unable to pass anything, which is exactly
  why the workflow's grading step could only ever print a warning. Both regimes now also
  require a `Decision=` line and at least one assertion, so neither passes vacuously.
- **`scripts/capture_transcripts.py`** — the capture prompt no longer appends
  `expected_output[:200]`. For a short case that is not a shape hint, it is the answer, and
  since grading collects `name=PASS|FAIL` needles by substring, a model echoing the prompt
  back would have scored 100%. The prompt now states the *form* and points at
  `references/validation-workflow.md` for the check names — the vocabulary is fair to give,
  the verdict is not.
- **`plans/invariants.json`** — three changes. The wrapper object was replaced by a **bare
  array** (a shape `do-harness init`/`seed` actually accepts); the set grew from 13 to 18
  invariants; and three invariants that named sensors existing nowhere (`eval-integrity`,
  `write-path`, `fixture-recall`) were remapped to the sensors that really do guard them.
  An invariant pointing at a sensor that does not exist is guarded by nothing while looking
  guarded.
- **`scripts/fixtures.py`** — `--out` is now **idempotent**: a `game_key` already in the file
  is skipped. The telemetry job re-observes the same 7-day window daily, so a blind append
  wrote every game once per day forever; the file grew without bound and `fixture_recall`
  would have measured file length instead of coverage.
- **`scripts/candidates.py`** — `fixture_recall` now measures **distinct games**, not rows,
  via the new `distinct_fixtures()`. It also reports `dropped` (no usable `game_key` — a
  parser regression) and `duplicates` (a re-observation — harmless) separately, because those
  two numbers mean opposite things and were previously conflated into one `dropped` count.
- **`.github/workflows/runtime-daily.yml`** — the telemetry job now fetches official league
  fixtures into `telemetry/fixtures.jsonl` (tolerated, not required: a markup change must
  degrade `fixture_recall` to `n/a`, not red the run) and writes the `metrics.json` snapshot.
  The job summary reuses `metrics.py`'s renderer rather than reformatting the snapshot.
- **`.github/workflows/validate.yml`** — adds a `metrics.py` step on fixture inputs, so the
  metric contract is enforced offline in the Python matrix as well.
- **`scripts/bump_version.py`** — adds a non-mutating `--check` mode comparing the `SKILL.md`
  frontmatter version against the newest dated `CHANGELOG.md` heading. Needed by the
  `version-sync` sensor, and it exits `0`/`1` without writing anything.
- **`docs/do-harness.md`** — **Step 6 is withdrawn**. It instructed making `do-harness eval`
  the sole grading authority and demoting `scripts/validate.py --check evals`. Measured,
  `do-harness eval` resolves skills **only** under `.agents/skills` (the path is hardcoded; it
  reports `error: skill '...' not found under .agents/skills`) and never sees the root skill.
  Both skills it does grade are do-harness's own tooling. Following the step would have left
  `evals/evals.json` ungraded behind a green tick reading `structure=ok evals=8/8
  pass_rate=1.00` about an unrelated skill. The four product graders stay; `do-harness eval`
  runs in addition.
- **`AGENTS.md`** — extended from the generated routing contract with this repository's
  specifics: the product is the **root** skill (`.agents/skills/*` is development tooling),
  which commands are the product gate, the release flow, and the pre-completion gate. It also
  documents the strike-halt behaviour (a sensor that fails 3 times consecutively is *halted*
  and reported failed without being run — which reads as a permanent, unexplained red) and
  the `do-harness errors list` / `errors clear` escape hatch.
- **`.github/workflows/verify.yml`** — adds a `Harness trends` step (`do-harness metrics`:
  per-sensor runs/failures, open strikes, eval pass-rate history) marked `if: always()`, so
  the strike report survives the very failure that makes it interesting.
- **`CONTRIBUTING.md`** — corrected two drift claims that would have misled a contributor:
  the CI matrix runs Python **3.9 and 3.12** (not 3.8–3.12), and the pytest suite takes
  ~**15s** (not ~1s). Also documents the `do-harness verify` gate, points at `tests/` and
  `docs/runtime.md` from the edit list, and states explicitly that `do-harness eval` is not
  part of the product gate.
- **`scripts/source_learning.py`** — adds `--dest DIR` so the daily runtime can write
  `run-log.jsonl` into a telemetry worktree without a second writer implementation, plus
  optional `--game-key / --backend / --rung / --llm / --state / --color-id / --event-id`
  keys. Optional keys are emitted **only when supplied**, so pre-existing rows keep their
  exact shape and the original 18 tests pass unchanged.
- **`scripts/runtime_eval.py`** — adds `--transcripts PATH`, accepting the rich
  `{"transcripts": [{"id", "output"}]}` shape from `capture_transcripts.py` as well as the
  flat `{id: output}` shape. `--stubs` keeps its exact semantics, so the canned mode
  survives as an offline smoke test rather than being replaced.
- **`scripts/color_mapping.py`** — `get_color_id(league, event_type, state=None)`. The
  verification-state dimension is **added**, not substituted: the league rules stay
  orthogonal, so FIBA remains Sage and a confirmed final remains Tomato, and omitting
  `state` preserves the previous behaviour exactly.
- **`SKILL.md`** — Step 5 now states dedupe-before-write over the whole window; Step 6
  documents the three states and reconciles constraint 10 (free access that is merely
  *unconfirmed* is labelled `[UNVERIFIED]` rather than rejected); a new Step 6.5 documents
  the audit and its three safety rules; constraints 17–19 and four new red flags enforce
  the state machine.
- **`.github/workflows/runtime-daily.yml`** — the audit job now runs the real
  `scripts/audit_events.py` against the telemetry branch instead of echoing a notice. It is
  deliberately self-contained (`needs: telemetry`, not `needs: runtime`) so it still runs
  on a day the skill run failed — which is exactly when a false positive is most likely to
  have been created. The runtime job's write path is now four ordered steps — extract,
  list, plan, apply — instead of leaving the calendar call to the workflow shell, and the
  dry run always runs before the live write so the log contains the intended change even
  when the write then fails.
- **`.github/workflows/validate.yml`** — the previously documented-but-absent offline
  contract checks are now actually executed: verification, the upsert fixture plan, the
  audit fixture audit, the candidates fixture ledger, the render-ladder registry, an
  offline link check, the YouTube URL builders and source-learning discovery. Phases 1–5 add
  six more, including the whole Phase 1 write path (transcript → candidates → plan → dry-run
  apply) with **no credentials at all**.
- **`scripts/upsert_events.py`** — plan rows now carry `start`, `end`, `league` and `teams`,
  so a plan is executable without the caller re-deriving the event body. On an update the
  *existing* event's start time wins, because a source re-announcing a game an hour later
  must not silently move an event subscribers already have.
- **`scripts/verification.py`** — adds `state_from_title`, the inverse of `title_for`. An
  unprefixed title reads as `VERIFIED` deliberately: events created before the state machine
  existed carry no prefix, and reading them as `UNVERIFIED` would repaint a whole calendar
  amber on the first run.
- **`references/calendar-setup.md`** — colour coding documented as two orthogonal
  dimensions with the precedence rule; duplicate detection rewritten around
  dedupe-first ordering plus the replace-if-unverified table.
- **`references/self-learning.md`** — the audit promoted to a first-class loop with its
  verdict table and three safety rules; the eval-loop section now states that a new case
  must pass against its own fix before that fix is accepted.
- **`docs/runtime.md`** — status table updated (Phases 2 and 3 implemented), plus new
  sections on verification states, the write path and auditing, and three new recovery rows.
- **`scripts/README.md`** — contents table, test list and CI table extended with the three
  new scripts and five new test files, plus an explicit rule: do not add a script that can
  only be tested with credentials. The CI table was also corrected to match the workflow it
  describes — it listed steps that did not exist and claimed a five-entry Python matrix
  where the workflow has two.
- **`README.md`** — file layout and key features cover the state machine, the
  dedupe-before-write rule and the audit path; test count 271 → 393; two new checklist items
  for the fixture contract runs.
- **`README.md`** — file layout now covers `docs/`, `plans/`, the workflows and
  `tests/fixtures/`; key features gain the in-code guardrails and recall measurement;
  test count 178 → 271.
- **`.gitignore`** — ignores `.tmp/` (workflow scratch), `logs/` (local run logs),
  `.do-harness/` and `.opencode/`.
- **`scripts/capture_transcripts.py`** — `--check-rungs` added: the offline, presence-based
  **gate** that fails when no ladder rung is configured at all, as distinct from
  `--list-models`, which is a **report** and exits 0 whenever it managed to report (even when
  the report is "every rung is down"). `--list-models` also gained a zero-token proof of the
  OpenRouter key (`GET /api/v1/key`), written after finding a key that was *present* and
  returned `401 User not found`. The distinction matters: a run with no LLM configured cannot
  apply the 7 checks, yet its summary looks exactly like "no free streams found today".
- **`.github/workflows/runtime-daily.yml`** — a `Preflight — at least one LLM rung is
  configured` step, placed **after** the CLI install (a runner whose only credential is the
  CLI's own auth store is configured, and checking earlier would red it) and before the
  backend boot. It is deliberately not `continue-on-error`: the failure it catches is a
  configuration fault, not a quiet day.
- **`.github/workflows/runtime-daily.yml`** — the two transcript-grading steps were replaced by
  one honest step. They previously ran a `--from tests/fixtures/runtime_transcripts.json`
  replay (the file is deliberately absent) and fed the **raw run stream** to
  `runtime_eval.py --transcripts`, which requires one output per eval case — a single daily run
  is not 36 cases. Both tolerated failure, so neither could ever grade anything. The step now
  distinguishes the two states that matter: no captured set (a notice, with the exact capture
  command) versus a captured set (**grade it, and fail hard**). A new step reports which LLM
  rungs the run actually had, because "found nothing" and "every rung was dead" look identical
  without it.
- **`.github/workflows/validate.yml`, `do-harness.toml`** — `check_workflow_refs` added as a CI
  step and as a `workflow-refs` sensor in the `verification` and `release` sets, so the class of
  bug cannot come back through a different workflow.
- **`scripts/capture_transcripts.py`** — a capture that fails for **any** case now writes 
  **no file at all** (previously it wrote the cases that worked and exited 1). The grading gate
  keys on the file *existing*, so a partial write would satisfy the gate while covering fewer
  cases than the eval set. `--request` is now the module's only network call, shared by both
  HTTP rungs and monkeypatchable in tests.
- **`scripts/run_daily.py`** — `--check-backends` added: the offline, presence-based **gate** on
  there being at least one configured search backend, and `runtime-daily.yml` now runs it
  *before* the ladder and deliberately does **not** tolerate it. Phase 0 is the only producer of
  the recall denominator, so a run with no backend configured writes no rows while staying green
  — and absence looks exactly like a quiet day. This is the same split already used on the LLM
  ladder (a gate that reds on configuration, a report for everything else), and the ladder step
  still tolerates a *content* failure, so a transient 429 cannot take the telemetry commit down
  with it.
- **`scripts/run_daily.py`** — `--json` now leaves stdout as the payload **alone**; every human
  line moved to stderr. This is the fourth instance of the same defect in this repo
  (`upsert_events.py`, `calendar_io.py`, `synthesise_eval_case.py`, and here), and the first time
  the contract is pinned by a test at the point of introduction. `--json` also gained
  `attempted` alongside `backends`: the two are now kept apart, because a configured backend that
  returned nothing was previously reported as a *source of candidates* — so "5 candidates from
  [exa-mcp, tinyfish]" could not be told from the case where exa contributed all five. The
  run summary prints both (`N candidates from [...] of [...] attempted`).

### Notes

- Corrected a false premise during research: **GitHub Models was fully retired on
  2026-07-30**, so no free LLM is reachable from Actions via `GITHUB_TOKEN`. Also recorded
  that a GCP project and the Calendar API require **no billing**, and that Gemini's free
  tier is a separate AI Studio product — keyless WIF does not force any spend.
- The daily cron was moved from 06:30 to **08:30 UTC** because Gemini free-tier RPD resets
  at midnight **Pacific**, so an earlier run would spend the previous day's quota.
- **Two real bugs were caught by the new tests, both of the kind that reach a public
  calendar.** (1) `--json` mode printed a human summary line after the JSON payload,
  breaking machine parsing; both writers now emit the payload alone and send progress to
  stderr. (2) The dedupe matcher compared club names exactly, so a source writing `ALBA` and
  another `ALBA Berlin` would have produced **two events for one game**; matching is now
  token-nested (both teams must still match, within ±30 min, with compatible leagues, so the
  looseness stays bounded).
- The audit job deliberately records a **notice and does nothing** when
  `telemetry/events.jsonl` or `evidence.json` is absent. Inventing a verdict for an event it
  cannot see would be worse than having no audit at all.
- **Phases 1–5 are all written now, and all of them have an offline mode**, so the whole
  runtime is exercisable in CI without a single credential. What remains unproven is not code
  but *inputs*: real transcripts have never been captured (`tests/fixtures/runtime_transcripts.json`
  is absent by design), so the grader has never graded a real run, and the pre-fix-red
  property of a synthesised eval case is asserted rather than demonstrated. That gap is
  stated in `docs/runtime.md` and in the workflow itself — `self-improve.yml` emits a warning
  rather than a green tick when no transcript is present.
- Two more bugs were caught by the new tests. `calendar_io`'s summary line unpacked a result
  dict containing a `failed` list into `.format(failed=…)`, raising `TypeError` on every
  successful dry run; and the microdata fallback's `div`-based block tracking closed on the
  wrong element, so it silently produced **zero** fixtures for any page whose container was
  not a `div`. Depth-based tracking replaced it.
- **`do-harness eval` does not grade this repository's skill**, and that finding changed an
  adopted plan. It resolves skills only under `.agents/skills` — a hardcoded path with no
  config key to widen it — so it grades do-harness's own tooling and never the root
  `SKILL.md`. The plan's Step 6 assumed otherwise and would have demoted
  `scripts/validate.py --check evals` on the strength of a green tick about an unrelated
  skill; it is withdrawn, and `tests/test_harness_boundary.py` asserts the product graders
  stay so a later edit cannot perform the swap while reading this file as an instruction.
  The general lesson is in `docs/do-harness.md`: "at least as strict" is a claim about
  *coverage*, and the only way to settle it was to run the tool against this repo's actual
  layout.
- **Two real defects in the harness gate, both invisible locally and both fatal in CI.**
  Found by replaying `verify.yml` against a *fresh* checkout rather than trusting a green
  local run. (1) **`do-harness eval` SIGSEGVs (exit 139) on its second invocation** once
  `.do-harness/agent_state.db` exists — `rm -rf .do-harness; do-harness eval` (0) then
  `do-harness eval` (139), and `do-harness seed && do-harness eval` reproduces it. It never
  happens in this working copy. (2) **`do-harness status` exits 1** on a checkout with no
  recorded beats, which is every fresh CI run. The workflow would therefore have gone red on
  every first run for two independent reasons. Fixes: `eval` now runs **first** (before
  anything creates the database) and is `continue-on-error` as the supplemental check it is;
  `status` is reporting-only; and `seed` is removed from CI entirely, since seeding an
  ephemeral database proves nothing the `invariants-shape` sensor and
  `tests/test_harness_boundary.py` do not already prove — and it is one of the triggers for
  the crash. Both defects and the reasoning are recorded in `docs/do-harness.md`, and six new
  boundary tests pin the ordering and the tolerance so a later reorder cannot reintroduce
  them.
- **`do-harness` Step 9 was exercised rather than assumed, and three claims about it were
  wrong.** Running the documented loop against two real bugs found in this repo showed that
  (a) `--task` must be a *numeric* id and the task must exist (`task add` allocates it);
  (b) `distill` refuses the root skill outright —
  `error: unknown skill 'skill-basketball-streams': no SKILL.md under .agents/skills` — the
  same hardcoded-`.agents/skills` boundary as Step 6, so distilling a heuristic from a
  root-skill bug lands it in the **tooling** skill (the experiment was reverted for that
  reason); and (c) **`--to-fixture` does not write a fixture and does not add an eval case.**
  It appends the heuristic to the target skill's `references/heuristics.md` and ratchets that
  skill's pass-rate floor (`floor now 0.95`). An earlier draft of `docs/do-harness.md` claimed
  the flag *enforces* the "every new failure mode becomes an eval case" rule. It does not — it
  only makes the bar stricter, which on a skill with no case for that failure is a stricter
  bar over unchanged coverage. The rule that creates the case for this repo is
  `scripts/synthesise_eval_case.py` + `self-improve.yml`.
- **The `live-gate` sensor earned its place immediately.** It caught `@FIBAWorld` being
  rejected only in prose — the rule lived in `SKILL.md` and `evals/evals.json` but in no
  Python gate, so a channel-shaped URL for a handle that does not exist was promoted as
  `SCHEDULED`. A sensor asserting a real outcome, rather than an arbitrary exit code, found
  it on the first run.
- **One deliberate deviation, pinned rather than assumed.** `scripts/check-commitlint.sh`
  **fails open** when its `--message` file cannot be read (exit `0` with a warning). A hook
  must not block a commit because it could not read its own input; the fail-closed case is
  the script or repository being *missing*, which do-harness enforces. `test_harness_boundary.py`
  pins this so it stays a decision instead of becoming an accident.
- The telemetry job's fixture write needed the same care as the derived snapshot. Fetching
  is tolerated (a league markup change degrades one metric to `n/a`), the write is
  idempotent, and the metric is computed over distinct games — three separate guards against
  `fixture_recall` drifting into a number that measures the file rather than the coverage.
- The Phase 4 loop is now *executed* in CI rather than described: the end-to-end test runs the
  whole chain with the `replay` runner, including the red direction. What is still simulated is
  the model — `replay` proves the plumbing, not that a free provider answers.
- **Still unproven, and it is inputs rather than code.** `--runner gemini` cannot be exercised
  here: this machine has no live `GEMINI_API_KEY` (the `OPENROUTER_API_KEY` present returns
  `401 User not found`), so no real transcript has been captured and the grader has still never
  graded a real run. What the tests prove is the *contract* — request shape, error taxonomy,
  ranking and failover — not that a free rung answered. Run
  `python3 scripts/capture_transcripts.py --list-models` first; it is the one command that
  answers "which free provider can this runner actually use?" without spending a call.

## [1.2.0] - 2026-09-14

### Added

- **`references/magenta-tv.md`** (NEW) — magenta.tv playbook: why a plain fetch
  fails (verified: `openUrl https://www.magenta.tv/` returns "No readable text
  found at URL"), the five-rung fetch ladder (Firecrawl → TinyFish Fetch → Exa →
  Tavily → headless browser), the `player + live marker` acceptance rule, URL
  shapes, and worked accept/reject validation logs.
- **`references/youtube-live-search.md`** (NEW) — live-only, future-only
  contract: both search entry points (`sp=EgJAAQ%3D%3D` HTML filter and Data API
  `eventType=live`, 100 units per call against a 10,000/day free quota), the
  raw-payload → candidate-schema field mapping table, the five-part gate, the
  channel allow-list, and three worked examples.
- **`references/search-backends.md`** (NEW) — free search/search-MCP backends
  (TinyFish, Firecrawl, Tavily, Exa, Brave, YouTube Data API) with allowances and
  JS-render support, free LLM IDs on OpenCode Zen (`big-pickle`,
  `mimo-v2.5-free`, `ling-3.0-flash-fin-free`, `nemotron-3-ultra-free`,
  `nemotron-3.5-lightning-free`, `muse-spark-1.3-contributor-free`), MCP wiring,
  the Google Calendar v3 path, and a list of the gates that must **not** be
  delegated to an LLM.
- **`references/self-learning.md`** (NEW) — run log → source scoring →
  quarantined new-source discovery → link revalidation cadence → eval feedback
  loop, including the four conditions a source must meet before a human may
  promote it.
- **`scripts/youtube_live.py`** (NEW) — stdlib live-only/future-only gate:
  `classify_stream` returns `LIVE`/`SCHEDULED`/`REJECT`, `filter_candidates`
  promotes survivors, `build_live_search_url`/`build_api_live_search_url` emit
  the two search entry points. Rejects regular uploads, fixed-duration videos,
  ended broadcasts, past `scheduled_start`, and non-live URL shapes.
- **`scripts/link_check.py`** (NEW) — link revalidation classifying
  `OK`/`BROKEN`/`BLOCKED`/`ERROR`/`UNREACHABLE`/`INVALID`; `--dry-run` performs
  structural checks with no network I/O; `--out` writes a JSON report with a
  summary and an ISO `checked_at` stamp.
- **`scripts/source_learning.py`** (NEW) — three modes: `record` (append a JSONL
  run-log row), `score` (per-source attempts/creates/hit_rate, sorted), and
  `candidates` (discover unapproved domains, write them `quarantined` to
  `logs/source-candidates.json`). Never promotes a source.
- **`config/sources.json`** (NEW) — machine-readable approved-source registry
  (tiers, domains, social handles, exclusions) consumed by
  `source_learning.py` and kept in sync with `references/approved-sources.md`.
- **`docs/do-harness.md`** (NEW) — adoption plan for the external `do-harness`
  CLI (sensors, signal sets, grading authority, risks). PLAN ONLY; nothing in it
  is executed.
- **`tests/test_youtube_live.py`, `tests/test_link_check.py`,
  `tests/test_source_learning.py`** (NEW) — 95 tests covering the three new
  scripts (units + CLI contracts), bringing the suite to 178 tests.
- **BCL as an approved source** — `championsleague.basketball` added to Tier 1
  with the **selected-games** rule: free access is decided *per game* via the
  site plus `@BasketballCL` and `facebook.com/BasketballCL`; silence is not
  consent. Added to `references/approved-sources.md`, `config/sources.json`,
  `SKILL.md` Step 2.6, and four eval cases.
- **Social media validation table** — `@BasketballCL`, `@MagentaSport`,
  `@EuroLeague`, `@BBLofficial` documented as Check 1 evidence only, never as a
  `directLink`.
- **Eval cases 21–32** — YouTube live accept / regular-upload reject /
  ended-broadcast reject / past-`scheduled_start` reject, magenta.tv
  SPA-shell reject / Firecrawl-render accept, BCL free accept / paid reject /
  silence reject, link 404 quarantine, link 403 retry, quarantined new source.

### Changed

- **`SKILL.md` version** bumped `1.1.2` → `1.2.0`; `description` rewritten (and
  kept under the 1024-char frontmatter limit); `allowed-tools` extended with
  `firecrawlScrape tinyfishFetch youtubeLiveSearch linkCheck`.
- **`SKILL.md` — new Steps 2.6–2.9**, placed after the existing 2.5 so no prior
  step number moved: 2.6 BCL selected-games handling, 2.7 YouTube live-only
  search, 2.8 the dynamic-page fetch ladder, 2.9 link revalidation + run log +
  new-source discovery.
- **`SKILL.md` — Check 2/5/6 definitions tightened**: Check 6 now requires a
  *readable* body (an empty SPA shell is UNVERIFIED, not a pass) and 401/403/429/451
  are documented as *blocked*, not *broken*; Check 2 rejects YouTube items with
  `liveBroadcastContent == none`, a set `actualEndTime`, or a fixed duration.
- **`SKILL.md` — Constraints 12–16** added (magenta render rule, BCL per-game
  rule, YouTube live-only rule, social-media-is-evidence rule, quarantine-never-delete).
- **`SKILL.md` — 5 new Rationalizations rows and 7 new Red Flags items** covering
  the SPA-shell 200, the 403-misread-as-paywall, "BCL lists it so it's free",
  `/live` URLs surviving after a broadcast ends, and deleting events on link failure.
- **`SKILL.md` — `## Available scripts`** now documents all seven scripts with
  the shared exit-code convention.
- **`references/approved-sources.md`** — Tier 1 gains BCL; Tier 4 renamed to
  MagentaSport / MagentaTV; the YouTube table gains `/live/<id>`,
  live/upcoming `watch?v=`, and `/playlist|/results|/shorts` rejections; new
  "Social Media as Validation Sources" section.
- **`references/validation-workflow.md`** — Check 6 gains the readable-body and
  anti-bot clauses; Check 2 gains the YouTube VOD clauses; new BCL special case;
  the Magenta stream-search step now points at `references/magenta-tv.md`.
- **`README.md`** — description, file layout (now including `config/`, `docs/`),
  key features, approved-source categories, and the self-validation checklist
  updated; eval count 12 → 32; test count recorded as 178.

### Notes

- All new scripts remain **stdlib-only on Python 3.8+**; the only test dependency
  is still `pytest` in `requirements-dev.txt`.
- No network access is required to validate the repo: every new test runs offline
  (dry-run mode, monkeypatched HTTP errors, or pure functions).

## [1.1.2] - 2026-07-02

### Added

- **`SKILL.md` — `> IMPORTANT MAGENTA NOTE` blockquote** under `## Approved Sources` — explains the two-domain split: `magentasport.de` (content/announcement provider) vs `magenta.tv` (streaming platform), dynamic URL problem, and the mandatory both-domain check requirement.
- **`SKILL.md` — `### Step 2.3 — MagentaSport/MagentaTV Special Handling`** — new sub-step between Step 2 and Step 2.5 with: domain separation, mandatory two-step announcement + stream search strategy, free stream indicators (PASS), paid indicators (FAIL → REJECT), and cross-reference rule (no announcement = REJECT).
- **`SKILL.md` — Constraint #11** — `Magenta two-domain rule`: a `magenta.tv` stream URL requires a matching official free-access announcement on `magentasport.de` or MagentaSport social media; without it → REJECT.
- **`SKILL.md` — Rationalizations row** — `"The magenta.tv URL looks valid so no announcement needed"` → why it's wrong.
- **`SKILL.md` — two new Red Flag checklist items** — (1) used `magenta.tv` stream URL without a matching free-access announcement on `magentasport.de`; (2) searched only one Magenta domain and skipped the other.
- **`references/validation-workflow.md` — expanded `### MagentaSport/MagentaTV Special Case`** — replaced the thin 3-bullet `### MagentaSport Free Game` section with full coverage: domain separation, free stream policy (one game per matchday), mandatory two-step search strategy, free/paid indicators, and a Validation Note for Check 1 (HTTP 200 alone is insufficient without a matching announcement).

### Changed

- **`SKILL.md` version** bumped `1.1.1` → `1.1.2`.
- **`SKILL.md` References section** — `references/validation-workflow.md` description updated to mention `MagentaSport two-domain rule + 1-game rule`.


## [1.1.1] - 2026-06-26

### Added

- **`CONTRIBUTING.md`** (NEW at repo root) — top-level contributor doc
  with quick-start, eval-case schema (required vs recommended fields),
  release-workflow pointer, broken-link issue format, and a
  Conventional Commits prefix note.
- **`scripts/README.md` → Releasing`** — canonical release workflow
  section covering pre-v1.1.0 (legacy GH013 + admin-bypass) vs
  post-v1.1.0 (direct push) flows, the `gh pr merge --rebase --admin`
  command, the tag + tag-push step, and the `delete_branch_on_merge`
  note.
- **`.github/workflows/codeql.yml`** (NEW) — CodeQL analysis on
  every push + PR + weekly cron (`0 6 * * 1`) on the default branch.
  Security-extended query suite over Python, SARIF upload via
  `github/codeql-action/analyze@v3`. Augments the validator matrix
  with security scanning.
- **`.gitignore`** — created with `__pycache__/`, `*.pyc`, `*.pyo`,
  `*.pyd`, and `.pytest_cache/` patterns. pytest bytecode cache is no
  longer tracked.

### Changed

- **Ruleset 18142708 (`Main`)** — removed the `code_scanning` rule.
  CodeQL default-setup was `not-configured`; the rule was checking
  against absent results. Direct `git push origin main` now succeeds
  for any contributor with admin role. Other rules (`deletion`,
  `non_fast_forward`, `required_linear_history`, `code_quality`)
  preserved.
- **Repo setting `delete_branch_on_merge: true`** — feat branches
  auto-cleanup after a successful PR merge (was `false`).
- **`scripts/validate.py:smoke_test`** — driven by `CHECKS.keys()`
  iteration over a per-check `fail_fixtures` registry. Adding a 4th
  check now produces a typed error ("no FAIL-fixture builder
  registered") if its fixture is not also registered.
- **`tests/test_validate.py`** — added
  `@pytest.mark.parametrize`-decorated
  `test_each_check_fail_branch_via_parametrize` for the 3 CHECKS
  entries, plus module-level `_setup_*_fail` helpers. Adding a 4th
  check requires one tuple entry.

### Cleanup

- **`feat/test-suite-and-eval-expansion`** branch REFERENCE —
  deleted locally + on remote after PR #1 (v1.1.0 release) merged at
  commit `21e7bcc`. The merged commits themselves remain on `main`
  (post-rebase at `21e7bcc`); only the branch ref is gone. `git log
  main` still shows the contribution.

## [1.1.0] - 2026-06-26

### Added

- **Test suite (`tests/`)** — pytest suite covering both `scripts/validate.py`
  (per-check PASS + targeted FAIL branches via tmp fixtures + CLI / USAGE
  contracts) and `scripts/runtime_eval.py` (structural pass + runtime pass +
  `.strip()` normalization + non-string stub rejection + missing-stub
  detection + malformed JSON + non-coercible int keys). Run with
  `pytest tests/` from the project root. Stdlib-only except for
  `pytest` itself; see `requirements-dev.txt`.
- **`requirements-dev.txt`** — declares `pytest>=8.0` as the only test
  dependency (lower bound keeps Python 3.8 supported in the CI matrix —
  pytest 9 dropped 3.8). Production scripts remain stdlib-only on Python 3.8+.
- **`tests/pytest.ini`** — pytest configuration (testpaths, default options,
  warning filter).
- **CI step: pytest** — `.github/workflows/validate.yml` now installs
  `requirements-dev.txt` and runs `pytest tests/` per matrix entry, so
  the full unit-test suite runs alongside the validator + smoke-test +
  runtime_eval on every push/PR (5 Python versions × `fail-fast: false`).
- **CI step: runtime_eval structural pass** — `.github/workflows/validate.yml`
  now runs `python3 scripts/runtime_eval.py --root .` as an additional
  step, so the per-case structural coverage runs alongside the validator
  on every push/PR.
- **CI Python matrix** — `.github/workflows/validate.yml` runs the validator
  + smoke-test + runtime_eval + pytest over
  `python-version: ['3.8', '3.9', '3.10', '3.11', '3.12']` so every
  documented stdlib compatibility range is covered.
- **Eval cases 9–12** — `evals/evals.json` extended from 8 to 12
  standard-schema cases. New coverage: positive (BBL club website on
  `albaberlin.de` passes all 7 checks; Dyn Sport Mix free tier via
  Pluto TV) and negative (past event violates Check 5; future event >+7d
  violates Check 5).
- **`scripts/runtime_eval.py`** — stdlib-only scaffold runtime-evaluator
  with two modes — **structural pass** (`--root .` walks every case
  and asserts `id:int` + `expected_output:str` + `assertions:list`) and
  **runtime pass** (`--stubs stubs.json` asserts each stub string equals
  the case's `expected_output` AND every evaluation-assertion needle
  parses out of the corpus).
- **`scripts/README.md`** — maintenance doc covering: which scripts exist,
  how to add a new check, how to add a new eval case (JSON-aware heredoc
  edits), how to update `runtime_eval.py`, exit codes + CLI conventions,
  and CI integration.
- **`CHANGELOG.md`** — Keep-a-Changelog format with `[Unreleased]` and
  dated release sections.

### Changed

- **`check_evals` type-coverage** — extended with per-case type assertions:
  `isinstance(expected_output, str)` and `isinstance(assertions[i], str)`
  per entry. Loose by design: empty strings / empty lists / whitespace
  remain legitimate (a case can carry "no PASS/FAIL signal" via
  `assertions: []` or "no output" via `expected_output: ""`). Catches
  type-shape regressions like `expected_output: 42` without rejecting
  legitimately-empty cases.
- **`scripts/validate.py --check evals` exit code** — moved from exit 1
  on first failure to "print all failures, then exit 1" so a single run
  surfaces every regression in one go instead of forcing an
  edit-fail-fix loop.
- **Eval case assertions populated** — cases id=3, id=7, id=8 (which had
  `assertions: []` after the initial `expected.checks` migration) now
  carry a single `officialSource expected PASS|FAIL` assertion derived
  from each case's prompt + expected_output, with matching
  `; checks: officialSource=...` tokens appended so the assertion
  needle parses out of the corpus.

### Fixed

- **Format consistency for case id=3 / id=7 / id=8 expected_output** —
  replaced the double-semicolon + empty `checks:` field produced by the
  initial assertion-population edit with the comma-separated token
  pattern used by cases id=1, 2, 4, 5, 6.

## [1.0.0] - 2026-06-26

### Added

- Initial release of `skill-basketball-streams`.
- `SKILL.md` — frontmatter + 7-step pipeline (date range → webSearch →
  validateStreamUrl → 7 checks → extract → duplicate check → create
  event → output table), strict YouTube URL rules, 7 mandatory checks,
  `## Rationalizations` + `## Red Flags` sections.
- `references/approved-sources.md` — broadcast platforms (Dyn Sport
  Mix, MagentaSport, Sportschau/ARD), regional broadcasters (MDR, BR24,
  RBB24), BBL club website allow-list, YouTube allow/reject table.
- `references/validation-workflow.md` — 7-check pipeline with PASS/FAIL
  criteria per check + decision logic + special cases (MagentaSport
  1-game rule, Dyn Sport Mix free tier, YouTube live-URL-only, duplicate
  handling).
- `references/calendar-setup.md` — Google Calendar event schema, color
  codes, duplicate detection parameters.
- `references/implementation-notes.md` — query templates, time/team/vocab
  helpers, full TypeScript `validateStreamUrl` implementation.
- `references/lessons-learned.md` — incident post-mortem (broken
  `/user/FIBA` events), root causes, prevention checklist.
- `evals/evals.json` — 8 standard-schema eval cases (cases 1–8) covering:
  valid FIBA, `@FIBAWorld` reject, `/user/FIBA` reject, MagentaSport
  free EuroLeague pass, Sky paid reject, highlights reject,
  `/user/TheDBBTV` accept, `/channel/UC…` reject.
- `scripts/validate.py` — stdlib-only validator running `check_evals`
  (v1.0.0 schema), `check_skill` (frontmatter + body ≤250 lines +
  mandatory sections), `check_references` (backtick-wrapped `.md` path
  resolution), plus `--check smoke-test` regression guard with three
  target-fixture subprocess invocations.
- `.github/workflows/validate.yml` — initial CI with concurrency group,
  cancel-in-progress, 5-min timeout.
- `README.md` — overview + Mermaid dataflow + self-validation
  checklist.

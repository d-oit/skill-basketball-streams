---
name: skill-basketball-streams
description: Search for FREE basketball live streams in Germany from approved official sources (BBL, PGE Basket Liga, EuroLeague, FIBA, Basketball Champions League, MagentaSport/MagentaTV, public broadcasters, clubs, YouTube channels), validate them with a 7-check pipeline (URL, page content, source allow-list, basketball-specific, date range, live proof, source reference), then add confirmed streams to Google Calendar. Renders bot-blocked magenta.tv via a fetch ladder, searches YouTube live-only (start must be in the future), and revalidates stored links while discovering new sources through an append-only run log. Use when the user wants free basketball streams in Germany on a calendar, needs a stream URL validated, or reports broken links in past events. Triggers - "find basketball streams", "free BBL stream", "any free EuroLeague game today?", "validate this basketball URL", "add stream to basketball calendar". Not for paid streams (Sky/WOW, Prime, DAZN unless free), highlights, or non-basketball sports.
version: "1.17.1"
category: workflow
license: MIT
allowed-tools: webSearch openUrl webFetch firecrawlScrape tinyfishFetch youtubeLiveSearch linkCheck GOOGLECALENDAR_EVENTS_LIST GOOGLECALENDAR_CREATE_EVENT GOOGLECALENDAR_PATCH_EVENT GOOGLECALENDAR_DELETE_EVENT
compatibility: Requires internet access (webSearch + openUrl HTTP probe + an optional browser-rendering backend for magenta.tv) and calendar access through **Composio tool execution** (`GOOGLECALENDAR_EVENTS_LIST` + `GOOGLECALENDAR_CREATE_EVENT`, credential `COMPOSIO_API_KEY`, account `COMPOSIO_USER_ID`). Timezone configurable via `config/calendar.json` (default: Europe/Berlin). Free search/LLM backends: see `references/search-backends.md`.
---

# Basketball Streams Finder & Calendar Manager

> **CRITICAL**: A previous incident created calendar events with broken YouTube links. Every event MUST pass all 7 checks — URL tested with `openUrl`, page content read, live stream verified, source reference recorded. See `references/validation-workflow.md` for the canonical 7-check pipeline and `references/lessons-learned.md` for the incident post-mortem.
>
> **Never create the same or similar calendar entry twice.** Before ANY `GOOGLECALENDAR_CREATE_EVENT` call, run `GOOGLECALENDAR_EVENTS_LIST` over the **whole** window `today 00:00 … today+10d 23:59`, then match in memory: same club pair and compatible league within ±30 min **or** on the same day, or an existing title/description naming both clubs when `Teams:` is missing. One game gets one event with all stream links; short/long names and translated cities are the same club (`ALBA` = `ALBA Berlin`, `Bayern Munich` = `FC Bayern Muenchen`). An event already holding exactly what this run would send gets **no request at all** — `unchanged`, not `create`. Details: Step 5 and rule 18.
> **Four hard gates that are easy to get wrong:** (0) **dedupe before write** — list existing events first, and never re-create an event that already exists (Step 5); (1) `magenta.tv` is a JS-rendered, bot-blocked SPA — a 200 with no readable body is NOT a working stream (`references/magenta-tv.md`); (2) a YouTube hit must be a real live broadcast whose start datetime is **greater than now** — never a VOD, replay or ended stream (`references/youtube-live-search.md`); (3) Basketball Champions League games are free **per game, not per source** — always check the site plus `@BasketballCL` and the BCL Facebook page.

## Purpose

Search for FREE basketball live streams in Germany from official sources, validate them, and add confirmed streams to Google Calendar (Calendar ID configured in `config/calendar.json`, override via `BASKETBALL_CALENDAR_ID` environment variable).

## When to Use

- User requests **free** basketball live streams in Germany
- User wants to find official basketball broadcasts (BBL / EuroLeague / FIBA / club channels)
- User asks to update the basketball calendar with free streams
- User asks to validate a candidate basketball streaming URL
- User reports broken YouTube links in a previous run

## Approved Sources

Full list and YouTube URL rules: `references/approved-sources.md`; machine-readable mirror in `config/sources.json`. Summary: Dyn Sport Mix (free **per game**), MagentaSport / MagentaTV (selected free games: one EuroLeague per round, all DBB national-team games, select EuroCup), Sportschau / ARD (selected free BBL games), Sporteurope.TV (NBBL/JBBL free in 2026/27; ProA paid; ProB free only when the official `/livestreams` selection Zugang "Nur gratis" + Sportart "Basketball" lists that game and Scrim verifies its page and UPCOMING/LIVE status for the exact start, as pre-read by Step 2.8), regional broadcasters, Basketball Champions League (selected games), official clubs, and approved YouTube channels including Tampa 2 Films, ENBLeague, LBA, PGE Basket Liga (`@basketliga`, selected free games only), AYCORP Sports (regional US high-school/tournament games; still validated per game), and the calendar-listed channels: FIBA 3x3, B.LEAGUE International, Super League Basketball, WNBL, FRB TV, DBB-TV (`@dbb_basketball`), four regional club channels, SPORT BILD and WELT (still validated per game; no league is inferred from club, multi-competition or multi-sport channels). Courtside 1891 (BCL free per game; JS-rendered, render it) is approved. ProA and 1. DBBL league games are paid — but the **DBBL-Pokal is free live** on `@dbblbasketball` and `@dynbasketball`; Regionalliga streams require per-game free evidence; BKT EuroCup and Tier 7 European league sites are evidence-only. Regionalliga, NBBL/JBBL and club channels are discovery targets; unapproved channels stay quarantined. YouTube discovery uses only YouTube's Live filter (`sp=EgJAAQ%3D%3D`); accepted stream links are `youtube.com/@handle/live`, `youtube.com/live/<id>`, and `youtube.com/watch?v=<id>` for live/upcoming broadcasts. Reject channel, playlist, results and shorts URLs as stream links.

## Process

### Step 1 — Determine Date Range

Today (00:00, timezone from `config/calendar.json` default `Europe/Berlin`) through today + 10 days (23:59). Convert times to ISO 8601 with `+02:00` (CEST) or `+01:00` (CET).

### Step 2 — Search for Streams

Run `webSearch` against each approved source with `limit: 20`, focusing on official domains. **Search in tier order (Tier 1 → Tier 6)** as defined in `references/approved-sources.md`. If a stream is confirmed from a higher tier, skip lower tiers for that same event to reduce redundant searches. Canonical query list in `references/implementation-notes.md`.

### Step 2.3 — MagentaSport/MagentaTV Special Handling

1. **Render `magenta.tv/sport`** via the Step 2.8 ladder — required (a plain GET
   is an 858-byte app shell) — and take the live listings under "KOSTENLOS &
   OHNE LOGIN: LIVE-EVENTS VON MAGENTA SPORT". `magentasport.de` / social are
   corroboration only; their silence is **not** evidence against free access.
2. **Classify each listing as basketball by research, not by keyword** — the
   block mixes volleyball, football and darts, and the page never writes
   "basketball". Search each entry ("<teams>" + competition) and accept only
   what research confirms: EuroLeague, EuroCup, any national team, any league,
   **any nation**. An absent string is never an absent game.
3. **Stream URL** is `magenta.tv/tv/live-[game-slug]/[dynamic-id]`, read from
   the rendered page.
4. **PASS** on `"kostenlos für alle"`, `"ohne Abo"`, `"ohne Login"`,
   `"für alle zugänglich"`, `"Jeden Spieltag eine Partie kostenlos"`. **REJECT**
   `"mit MagentaSport Abo"`, `"nur für Abonnenten"`, `"Login erforderlich"`.
5. **Cross-reference**: the listed game must be **this** game — a `magenta.tv`
   URL for a game absent from the listing is REJECTED.

### Step 2.5 — Validate Direct URLs

For every result, call `validateStreamUrl(url)` (TypeScript in `references/implementation-notes.md`). It rejects `@FIBAWorld`, every `/user/[name]` except `TheDBBTV`, every `/channel/UC…`, and any URL that fails an HTTP probe via `openUrl`. **Rejected URLs never reach Step 3.**

### Step 2.6 — Basketball Champions League (Selected Games Only)

`championsleague.basketball` is approved, but **free access is per game, not per source**. Some BCL games are free, others are not. Run the mandatory triple check for **every** BCL game:

1. Game page on `championsleague.basketball`
2. `x.com/BasketballCL` (official handle `@BasketballCL`)
3. `facebook.com/BasketballCL` (page: *Basketball Champions League*)

**Accept** only when at least one of the three states free access for that specific game (matching teams + date). **Reject** when none states it (silence ≠ free), when the BCL page only links out to a broadcaster, or when the free claim is for a different game that matchday. Record in `Validation Notes` which source carried the announcement. Social accounts are validation evidence only — never the `directLink`.

### Step 2.7 — YouTube Live-Only Search (real live, start datetime > now)

A YouTube hit is promotable only when it is a **real live broadcast** of a **match**, AND its start datetime is **greater than now** (or it is live at this moment with no end timestamp). Full contract: `references/youtube-live-search.md`. Gate every candidate with `scripts/youtube_live.py`.

1. **Search YouTube only with its Live filter** (`sp=EgJAAQ%3D%3D`); never use generic `webSearch` results or the Data API for YouTube stream discovery. The Live-filter `results` URLs return boilerplate to a non-JS client, so do not spend `webfetch` calls on them. In the daily runtime, start from the attached `phase0-evidence.json`: the runner has already read each approved channel's `/streams` tab, RSS feed and watch pages minutes earlier. Its `scheduled_start`/`is_live_now` values plus `recorded_at` are your Check 6/7 proof for exactly those URLs — cite them verbatim in `validationNotes`, and do not re-fetch them (that is not a failed Check 6). The attached `.tmp/youtube-live-searches.json` lists per-channel RSS and `/streams` tab URLs under `channels` plus any `seed_urls`; fetch those only as a fallback when `phase0-evidence.json` is missing or lists no videos for a handle, and webfetch a `watch` page only for a video absent from the evidence file or for a `seed_url` you revalidate from scratch. Interactive runs use `youtubeLiveSearch`. In particular, keep polling the official league channels `@legabasket` (LBA Serie A, full games) and `@basketliga` (PGE Basket Liga, selected free games), plus the late-publishing `@dynbasketball` (free DBBL-Pokal games) and `@aycorpsports` (regional US high-school/tournament games), for live AND upcoming broadcasts; PGE must still be checked against the official fixture schedule to establish that the specific game is one of the free YouTube selections, and AYCORP games still pass all seven checks. Also poll `@SkySportDE` for Sky Sport's free basketball games; Sky Sport free access is per game, so confirm the exact game's free announcement on `sport.sky.de`/`skysport.de` and reject paid Sky/WOW games. A seed URL is never proof that a stream is still live or upcoming.
2. **Normalize** each Live-filter hit into the candidate schema (field mapping in the reference).
3. **Gate** with `classify_stream`: direct `/@handle/live`, `/live/<id>` or `/watch?v=<id>` URLs only; reject `liveBroadcastContent == none`, a set `actualEndTime` (ended broadcast → archived VOD), a fixed `duration_seconds` while not live now, any `scheduled_start` that is not strictly greater than now (unless the stream is live now), and any non-match title (`gameContent`: press conference, draw, interview, preview, re-live) — `scripts/game_content.py`, which fails open. An approved channel publishes those too, so the channel is never the proof of format.
4. Only `LIVE` and `SCHEDULED` decisions continue to Step 3. Never invent or reuse a `/live` URL from a finished broadcast; unapproved handles are quarantine leads only.

### Step 2.8 — Fetch Ladder for Dynamic / Bot-Blocked Pages

`magenta.tv` is a JavaScript-rendered SPA that blocks plain HTTP clients: a 200 returns an app shell with **no readable text**. A bare 200 on the shell does **not** satisfy Checks 6 or 7. Climb the fetch ladder until the page yields stream evidence, and log which rung was used: Firecrawl scrape → TinyFish Fetch → Exa `search_and_contents` → Tavily `extract` → headless browser. In the daily runtime, the attached `phase0-evidence.json` already carries the same-run arena render (free-block markers plus every per-game `/tv/` link with titles): those URLs arrive with Check 6/7 proof recorded — validate Checks 1–5 yourself against readable sources and cite the file verbatim. Acceptance markers, URL shapes and worked logs: `references/magenta-tv.md`. Backend keys and MCP wiring: `references/search-backends.md`. If every rung fails → UNVERIFIED → no event. Never treat `401/403/429/451` as "broken": those mean *blocked*, so climb the ladder rather than rejecting the game. `https://sporteurope.tv/livestreams` has client-side filters Zugang "Nur gratis" + Sportart "Basketball" that never change the URL: reproduce them from the public paginated `https://api.sporteurope.tv/api/web/public/next-livestreams?page=<n>&per_page=50&lang=de` feed by keeping `profile.sport_type.slug == "basketball"` with empty `monetizations` and building `https://sporteurope.tv/<profile.slug>/<event.slug>`. The daily runtime pre-reads that selection into `phase0-evidence.json` under `sporteurope`, then renders each selected page with pinned Scrim 0.3.0 inside an isolated network namespace; only a row whose visible title names the event, whose page carries Basketball plus a media marker (`Video-Livestream`, `<video>`, `.m3u8`, `.mpd` or schema.org `VideoObject`), and whose main asset says `UPCOMING` or `LIVE` with the same start instant survives, and its `verification.verified_at` is your Check 6/7 proof for exactly that URL. Validate Checks 1–5 yourself; if the section is absent or a row lacks `page_verified` or a valid `page_status`, no free proof exists. ProB is admissible only through that official filter + Scrim verification for the exact game; a ProB claim from any other source is rejected. ProA remains paid. Listed NBBL/JBBL and game-specific free Regionalliga games may be proposed. See `references/search-backends.md` and `references/implementation-notes.md`.

### Step 2.9 — Revalidate Links, Log the Run, Discover New Sources

Self-learning is conservative: the skill never promotes a source or deletes an event by itself. See `references/self-learning.md`.

1. **Link revalidation** — `scripts/link_check.py` classifies stored links: `OK`, `BROKEN` (404/410 → quarantine the link), `BLOCKED` (401/403/429/451 → climb the fetch ladder, keep the event), `ERROR` (5xx → retry, do not delete), `UNREACHABLE`, `INVALID`. Revalidate daily for events inside today…today+10d and again ~2 h before start.
2. **Run log** — append one row per candidate with `scripts/source_learning.py record` (outcome `create|skip|reject|blocked|error`).
3. **Source scoring** — `scripts/source_learning.py score` reports per-source hit rate; use ≥10 attempts before re-ordering tiers.
4. **New-source discovery** — `scripts/source_learning.py candidates` writes unapproved domains and YouTube channel identities as **quarantined**; runtime discoveries travel in the `source_leads` JSON field. Search NBBL/JBBL and Regionalliga for new leads; ProB needs the official Sporteurope Nur gratis + Basketball evidence and Scrim page verification. A host or `@handle` is promoted to `config/sources.json` only on evidence: the `approve-sources` job runs `scripts/approve_source.py` after a live run, and the script re-checks free and live proof. Every genuinely new identity also needs fresh, exact-video German public-player evidence through `--germany-evidence`; absent, stale, wrong-video or wrong-publisher evidence stays quarantined. An already-approved handle does not gain per-game German, free or live status by association. Anything discovered but not verified on a live write stays quarantined and is rejected at Check 3. See `references/self-learning.md`.

### Step 3 — Run the 7-Check Pipeline

Full definitions in `references/validation-workflow.md`. **ANY failure → REJECT**, no calendar event:

1. **Free Access** — no `Abo`, `kostenpflichtig`, `pay-per-view`, members-only access, or subscription. ProB passes only with the official Sporteurope Nur gratis + Basketball selection and Scrim verification for that exact game. For BCL, a per-game free statement from Step 2.6; for Sporteurope see the current ProA and NBBL/JBBL rules in `references/approved-sources.md`, and use the Step 2.8 `Nur gratis` selection as the per-game free marker for its listed NBBL/JBBL and Regionalliga games.
2. **Live Content** — page contains `live`/`Live`/`LIVE`; no `highlights`/`replay`/`zusammenfassung`/`on demand`. YouTube items must pass the Step 2.7 live/`actualEndTime` rules.
3. **Official Source** — domain in approved list; quarantined domains fail.
4. **Basketball-Specific** — mentions BBL, EuroLeague, FIBA, Basketball Champions League, or approved club name
5. **Date/Time Within Range** — start strictly after the current time and no more than ten days ahead; kickoff may lie outside the typical 14:00–23:00 CET band when it is the league's own tip time on an approved official league channel (LBA Serie A tips from 11:30 CET). `scripts/upsert_events.py` enforces the rolling time window immediately before any calendar write.
6. **Working Link** — HTTP 200 **with readable page content** (not 404 / 500 / paywall redirect / empty SPA shell)
7. **Direct Stream Verification** — page content contains active video player and / or "Live" badge text; for `magenta.tv`, the Step 2.8 render markers

### Step 4 — Extract Game Details

For each surviving stream: league, teams, ISO 8601 date/time in CET, direct link, access requirements, `sourceReference` URL, validation timestamp.

### Step 5 — Check Google Calendar for Duplicates

**Dedupe before any write.** Call `GOOGLECALENDAR_EVENTS_LIST` on calendarId from `config/calendar.json` (or `BASKETBALL_CALENDAR_ID` env var) over the **whole window** `today 00:00 … today+10d 23:59`, then compare every candidate with **every** existing entry in memory — never by exact title or one time probe. An entry already exists when (a) both clubs and the compatible league match within ±30 minutes; (b) both clubs and the compatible league match on the same calendar day, even at a different time (drifted tip time); or (c) the stored title or description names both clubs when the stored side has no `Teams:` line — read both `summary` and `description`. Short and long names are the same club (`ALBA` = `ALBA Berlin`, `Bayern Munich` = `FC Bayern Muenchen`), team order does not matter, and league labels match when their words are reordered or one names the other (`BBL` = `easyCredit BBL`). Both clubs must match, so two games sharing one club are not duplicates. If two candidates this run name the same game, keep ONE create row with all stream links and skip the other. `scripts/upsert_events.py` implements this planner without touching the calendar; `unchanged` means exactly what this run would send is already stored (send nothing), `skip` means do not touch it, and a matched `VERIFIED`/`WRONG` entry is never created again while a matched `UNVERIFIED` entry is updated or promoted in place. Any real difference or state change is an `update`.

### Step 6 — Create or Update Event (Only If No Duplicate AND All 7 Checks Passed)

Every event carries one of **three verification states**, and the state — not a boolean — decides title and colour:

| State | Meaning | Title | `colorId` |
|---|---|---|---|
| `VERIFIED` | free access **and** a live stream both confirmed by ≥1 approved source and Check 7 | unchanged | league colour (`6`, or `2`/`11`) |
| `UNVERIFIED` | live stream plausible, free access **not** confirmed | `[UNVERIFIED] …` | `5` Banana (amber = caution) |
| `WRONG` | the audit proved it was paid, or never live | `[WRONG] …` | `7` Peacock |

An uncertain state **overrides** the league colour: a final whose free access is unconfirmed must not look like a confirmed final. `VERIFIED` keeps Tomato (`11`) for finals and Sage (`2`) for FIBA. `scripts/verification.py` is the single source of truth; `get_color_id(league, event_type, state)` adds the dimension.

Then `GOOGLECALENDAR_CREATE_EVENT` with required arguments (`summary`, `start_datetime`, `end_datetime`, `calendar_id`, `timezone="Europe/Berlin"`) and a `description` containing League / Teams / Date/Time / FREE STREAM LINKS / Access / SOURCE REFERENCE-with-ISO-timestamp / Validation Notes. Default duration 2.5h regular season / 3h playoff. Two arguments are mandatory because their defaults are wrong for a public streams calendar: `create_meeting_room: false` (otherwise a Google Meet link is added) and `exclude_organizer: true` (otherwise the connected user is added as an attendee). The colour is a **follow-up** `GOOGLECALENDAR_PATCH_EVENT`, because `CREATE_EVENT` ignores `color_id`. `scripts/calendar_io.py` is the reference implementation of all three calls. A re-run over the same window must create **zero** duplicates and leave `VERIFIED` events byte-identical. See `references/calendar-setup.md`.

### Step 6.5 — Post-hoc Audit and Promotion Sweep

Run `scripts/audit_events.py` over events that have **finished** since the last run. Verdicts: `VERIFIED` (free + live confirmed → colour 5→6, prefix dropped), `WRONG` (paid, or provably never live → `[WRONG]`, colour 7), `INCONCLUSIVE` (**untouched** — not finished yet, or evidence missing). Three rules:

- **Absence of evidence is not evidence.** Only an explicit `live_confirmed: false` on a *finished* broadcast is `WRONG`; a missing key is `INCONCLUSIVE`. Marking a game wrong because a scraper failed would poison the audit and then be "learned" from.
- **`WRONG` is terminal** — a later run never promotes it back.
- **Nothing is deleted.** A `WRONG` verdict relabels the event; it never removes it, so the audit trail survives.

### Step 7 — Output Results

Markdown table with columns `Status | League | Teams | Date/Time (CET) | Direct Link | Calendar Event`. Row formats: `created | BBL | ALBA Berlin vs Bayern | 2026-06-20 19:30 | [link] | [event link]` and `skipped | EuroLeague | Real Madrid vs Barcelona | 2026-06-21 20:00 | [link] | Event already exists: abc123`.

**Then emit a fenced `json` block, and it is not optional.** The table is for the human; the block is the *only* channel the runtime has. The daily agent is denied `edit` and `bash`, so it cannot write a file, and `scripts/extract_candidates.py` reads its result out of the transcript. A table, prose, or a tool result are all invisible to it — a run that finds two valid games and omits the block is indistinguishable from a run that found nothing, and it fails the step.

```json
{"candidates": [
  {"league": "Example League", "teams": ["Club North", "Club South"],
   "start": "2026-10-18T18:00:00+02:00", "state": "VERIFIED",
   "summary": "Example League: Club North vs Club South", "url": "https://stream.example/live/game", "directLink": "https://stream.example/live/game",
   "sourceReference": "https://official.example/schedule/game", "access": "Free", "validationTimestamp": "2026-10-13T18:00:00Z",
   "validationNotes": "Official game page confirms free live viewing.", "evidence": {"free_confirmed": true, "live_confirmed": true}}
]}
```

Refused rather than repaired, so get them right: exactly two teams; a `start` that parses as ISO-8601; and a `state` of `VERIFIED` or `UNVERIFIED` — `WRONG` is an audit verdict and is never a proposal (see Step 6.5). Every candidate also needs a direct stream URL, official `sourceReference`, explicit free `access`, `validationTimestamp`, descriptive `validationNotes`, and true `free_confirmed` and `live_confirmed` evidence flags. A boolean or an official-looking URL by itself is not proof; unclear, missing, or paid access means no candidate. The final planner enforces these fields and the rolling window. A ProB candidate must also set `page_verified: true` and point `sourceReference` at the official `sporteurope.tv` event page; the planner rejects ProB without both. One entry per game you decided to store, **including the ones already on the calendar** — that is how the dedupe step sees them. If you found nothing, emit `{"candidates": []}` rather than leaving the block out. For a broadcast that is live now, add `"is_live_now": true` to its candidate and put its real start time in `start`. A live-now start may be up to 6 hours before now; without the flag the planner skips any start that is not strictly after now. Set the flag only from live-now evidence (`is_live_now=true` in `phase0-evidence.json`, or `isLiveNow=true` on the watch page) with no end time — never for an ended broadcast or a regular upload.

## Important Constraints

1. **Only approved sources** — no exceptions, even if a search result looks official.
2. **All 7 checks must PASS** — including Direct Stream Verification (page read).
3. **No paid content — verify free or paid per game** — a subscription, pay-per-view or paid signup page → REJECT. Sky Sport and DAZN are approved per game only: a game their own official page or stream listing states is free to watch (e.g. a Sky Sport NBA game announced free on `@SkySportDE` / `skysport.de`) PASSES Check 1; a paid Sky/WOW or DAZN game, general Prime (Dyn Sport Mix free tier only), Sport1+, or any game with no game-specific free statement → REJECT, even if its domain or channel is approved.
4. **No unofficial streams** — no pirate sites, third-party aggregators, fan-run YouTube.
5. **Date accuracy** — every event must start strictly after now and no later than now + 10 days, or be a live-now broadcast (`is_live_now: true`) whose start is no more than 6 hours before now; the final planner enforces this window.
6. **Link testing** — every direct link tested with `openUrl` and confirmed working, or recorded in that run's `phase0-evidence.json` (whose runner-side render/fetch IS the test, cited verbatim with its `recorded_at`).
7. **Live verification** — read page content to confirm an active live stream exists.
8. **YouTube URL rules** — only `@handle`, `@handle/live`, and `/user/TheDBBTV` are accepted.
9. **Include references** — every event description must contain `sourceReference` and validation timestamp.
10. **No event without explicit free and live proof** — the final planner requires `free_confirmed=true`, `live_confirmed=true`, a direct stream URL, a source reference, `access` explicitly marked Free/Gratis/Kostenlos, a valid validation timestamp, and notes describing the evidence. If any required fact is missing, paid, or unclear, the candidate is skipped. `UNVERIFIED` may describe secondary uncertainty only after those core facts pass; it cannot bypass the free-access gate.
11. **Magenta per-game free rule (changed 2026-09-29, widened 2026-11-11)** — free basketball games are listed under "KOSTENLOS & OHNE LOGIN: LIVE-EVENTS VON MAGENTA SPORT" on `magenta.tv/sport`: the block is **not** EuroLeague-only — it also carries DBB national-team games (all free under the Telekom–DBB deal running to end of 2029, each announced `kostenlos bei MagentaSport und MagentaTV` on `basketball-bund.de`) and select free EuroCup games. Render the page; if every render rung fails, a `webSearch` excerpt of the same URL is announcement evidence (which game is free, when, on which channel — verified 2026-11-11) but never Check 6/7 proof for the per-game stream URL. `magentasport.de` / social are corroboration only, and their silence is **not** evidence against free access. A `magenta.tv` game absent from that section is **REJECTED** and cannot be created as `UNVERIFIED` without explicit free-access proof.
12. **Magenta render rule** — a `magenta.tv` URL only counts as *working* after a browser-rendering backend (Step 2.8) returns player + live markers. A plain GET returning 200 on the app shell fails Check 6/7 and creates no event.
13. **BCL per-game rule** — Basketball Champions League free access is decided per game via site + `@BasketballCL` + BCL Facebook; silence is not consent.
14. **YouTube live-only, game-only rule** — only real live broadcasts of a **match** with `scheduled_start` strictly greater than now (or a live-now stream with `is_live_now: true`, no `actualEndTime`, and a start no more than 6 hours before now) may be promoted. VODs, recordings, replays, ended broadcasts, press conferences, draws, interviews and shows never are.
15. **Social media is evidence, not a source** — official social accounts may satisfy Check 1; they are never stored as the `directLink`.
16. **Quarantine, never delete** — a failed revalidation removes the dead link and records the reason in `Validation Notes`; calendar events are never deleted on a link failure, and new sources are promoted only when a live calendar write proved them free and live (see `scripts/approve_source.py`).
17. **Verification-state rule** — every event carries `VERIFIED`/`UNVERIFIED`/`WRONG`; title prefix and colour come from `scripts/verification.py`, never from ad-hoc formatting.
18. **Dedupe-before-write rule** — `GOOGLECALENDAR_EVENTS_LIST` over the full window runs *before* any write; a similar entry (same club pair and compatible league within ±30 min or on the same day, or named in its title/description) means no second create: `VERIFIED`/`WRONG` is never modified, `UNVERIFIED` is updated/promoted in place, and duplicate candidates within one run collapse to one create with all links.
19. **Audit-only demotion** — only `scripts/audit_events.py` may set `WRONG`, and it relabels; it never deletes an event.

## Output Format

Always emit the Step 7 table. On total failure return `"Found [N] potential streams, but none passed validation."`. On zero hits: `"No free basketball live streams found in the next 10 days from official sources."`. On tool errors: log and continue with the next source.

## Available scripts

All scripts are stdlib-only on Python 3.8+ and share the same exit codes: `0` PASS, `1` FAIL, `2` USAGE. `OK: …` goes to stdout, `FAIL: …` to stderr.

- **`scripts/validate.py`** — self-contained validator. `python3 scripts/validate.py --root .` runs every check: `--check {all,evals,skill,references,calendar-config,smoke-test}`. Wire into CI so a failing validation never lands in the basketball calendar.
- **`scripts/youtube_live.py`** — the live-only, future-only gate (Step 2.7). `--input candidates.json [--now ISO] [--json]` classifies candidates as `LIVE`/`SCHEDULED`/`REJECT`; `--queries-file config/youtube-live-queries.json --out PATH` builds only Live-filtered URLs. Exits `1` when nothing is promotable. Approved channel identities are read from `config/sources.json` (`handles`).
- **`scripts/relevance.py`** — a fail-open "is this basketball at all?" pre-filter, used by `youtube_live.py` for URLs that carry no `@handle` (`/live/<id>`, `/watch?v=`), which the allow-list cannot judge. It removes obvious off-topic live results before they consume a 7-check pass. It **fails open** — unrecognised text passes — because a rejected game is not an error, it is a stream nobody gets, and it never overrides an approved channel. Not Check 3 or Check 4, which remain authoritative.
- **`scripts/link_check.py`** — revalidates stored links (Step 2.9). `--input links.json [--dry-run] [--out report.json]`; `--dry-run` makes no network requests. Classifies `OK`/`BROKEN`/`BLOCKED`/`ERROR`/`UNREACHABLE`/`INVALID`.
- **`scripts/link_inventory.py`** — builds the `links.json` that revalidation reads: the stored links out of each event description, plus every approved domain/channel/account in `config/sources.json`. Makes no network request; only `link_check.py` probes.
- **`scripts/source_learning.py`** — self-learning (Step 2.9). `record` appends a JSONL run-log row, `record-leads` persists runtime-discovered URLs, `score` reports per-source hit rates, and `candidates` quarantines newly discovered domains and YouTube channel identities. Never promotes a source.
- **`scripts/calendar_config.py`** — reads `config/calendar.json` with the `BASKETBALL_CALENDAR_ID` override.
- **`scripts/color_mapping.py`** — `get_color_id(league, event_type, state)` for the calendar `colorId`. The league and verification-state dimensions are orthogonal.
- **`scripts/verification.py`** — the verification state machine (`VERIFIED`/`UNVERIFIED`/`WRONG`): prefixes, colour precedence, idempotent `title_for`.
- **`scripts/upsert_events.py`** — dedupe-then-replace planner (Step 5/6). `--existing existing.json --candidates candidates.json --now ISO [--window-days 10] [--json]` prints the plan; it skips candidates without explicit free/live proof and source provenance, and starts outside the strict upcoming window; it never calls the calendar API.
- **`scripts/audit_events.py`** — post-hoc verdicts and the promotion sweep (Step 6.5). `--events events.json --evidence evidence.json [--now ISO] [--out audit.jsonl]`; `--events` accepts JSONL as well as JSON.
- **`scripts/extract_candidates.py`** — the transcript → candidate seam for Steps 5/6. The runtime agent has no file-write tool, so this is its only channel; it refuses `state=WRONG` (an audit verdict, never a proposal) and any candidate without two teams and a parseable start, and preserves the evidence and link fields the planner requires.
- **`scripts/calendar_io.py`** — the only module that reads or writes the calendar, through Composio tool execution (`COMPOSIO_API_KEY`; no Google project). `list` recovers the verification state from the title prefix, which is what lets Step 6 honour "never touch a verified event"; `apply` makes **no HTTP request at all** unless `--live` is passed.
- **`scripts/fixtures.py`** — official league fixtures → `game_key`s, so recall can be measured against something other than our own search results. JSON-LD first, microdata fallback, and a fixture that fails to parse is dropped, never guessed. A named source that yields nothing is a failure **even when another league parsed** (`exit 1` + a `FAIL:` line per source), so two dead sources cannot hide behind one healthy `OK` line.
- **`scripts/synthesise_eval_case.py`** — audit verdict → regression eval case (Step 6.5 feeds it). `--verify` asserts every assertion needle resolves, so no case can be filed that grades nothing.
- **`scripts/bump_version.py`** — keeps `SKILL.md` and `CHANGELOG.md` versions in sync.

## Rationalizations

| Excuse | Why it's wrong |
|---|---|
| "The URL came from a search result so it's safe" | Even official searches return `/user/FIBA` and `/channel/UC…` 404s; every URL must clear `validateStreamUrl` first. |
| "Domain matches the allow-list, no need to test" | Allow-list match can't detect a paywall inside the page; `openUrl` + page read is required. |
| "Page returned HTTP 200, so it's live" | A 200 can be a channel homepage with no active stream; Check 7 requires reading the body. |
| "Highlights are 'live content' enough" | Replays and highlight reels explicitly FAIL Check 2 (`highlights`, `replay`, `zusammenfassung`). |
| "The user can filter Sky / DAZN themselves" | Rejecting paid games is the skill's contract, and free games on a paid broadcaster still pass. Verify each game against its own free statement — silence or the broadcaster name alone decides nothing. |
| "The magenta.tv URL looks valid so the free indication isn't needed" | Free access is decided per game, and the indication is read off the `magenta.tv` page. A URL alone is never sufficient. |
| "The magenta.tv URL returns 200, so it works" | The SPA shell always returns 200 with no readable body. Stream evidence must come from a rendered page (Step 2.8). |
| "Firecrawl hit a 403 so the game isn't free" | 403 is anti-bot, not a paywall. Climb the fetch ladder before concluding anything. |
| "The BCL site lists the game, so it's free" | BCL free access is per game. Silence on the site, X and Facebook means NOT free. |
| "It's a YouTube live URL, so it's a live stream" | `/live` URLs and `isLiveContent` survive after a broadcast ends. Without an `actualEndTime` check you would ship a link to a finished game. |
| "The highlights video is live enough" | Rejected at Check 2: `liveBroadcastContent == none` or a fixed duration means a recording. |

## Red Flags

- [ ] Skipped `validateStreamUrl` before promoting a search result to Step 3.
- [ ] Accepted any `/user/` YouTube URL other than `/user/TheDBBTV`.
- [ ] Accepted `youtube.com/@FIBAWorld/...` or any `/channel/UC…` URL.
- [ ] Skipped Check 7 (Direct Stream Verification) because the URL "looks live".
- [ ] Created an event without a `sourceReference` and validation timestamp in the description.
- [ ] Used a date outside the today…today+10d window.
- [ ] Added an event without running `GOOGLECALENDAR_EVENTS_LIST` for duplicates first.
- [ ] Logged a `CREATE` decision when any of the 7 checks were FAIL.
- [ ] Used a `magenta.tv` stream URL without first finding a free-access indication for **that game** on `magenta.tv`.
- [ ] Treated silence on `magentasport.de` as evidence against free access — it is corroboration only since 2026-09-29.
- [ ] Accepted a `magenta.tv` link on an HTTP 200 without a rendered body (Check 6/7 passed on the SPA shell).
- [ ] Promoted a YouTube item whose `scheduled_start` is not greater than now, whose `actualEndTime` is set, or that is a VOD (`liveBroadcastContent == none` or a fixed duration).
- [ ] Created an event for a live press conference, draw, interview or preview — approved channel, free, live, and still not a game.
- [ ] Accepted a BCL game without finding a per-game free statement on the site, `@BasketballCL` or the BCL Facebook page.
- [ ] Stored a social media URL as the `directLink`.
- [ ] Created an event for an unconfirmed-free game **without** the `[UNVERIFIED]` prefix and colour `5`.
- [ ] Let an uncertain game keep the league colour (Tomato/Sage) instead of the amber caution colour.
- [ ] Marked a game `WRONG` because a scraper failed or evidence was missing, instead of `INCONCLUSIVE`.
- [ ] Promoted a `WRONG` event back to `VERIFIED`, or deleted an event instead of relabelling it.
- [ ] Wrote to the calendar before listing existing events for the whole window, or created a second event for a similar game already on the calendar or already planned in this run.
- [ ] Deleted a calendar event because a link failed revalidation instead of quarantining the link.

## References

- `references/approved-sources.md` — full approved source list and YouTube URL allow/reject table
- `references/validation-workflow.md` — 7-check pipeline, decision logic, special cases (MagentaSport/MagentaTV free-per-game rule, Dyn Sport Mix free tier, YouTube live-URL-only, duplicate handling)
- `references/calendar-setup.md` — Google Calendar event schema, color codes, duplicate detection parameters, time-handling rules
- `references/implementation-notes.md` — query templates, time-handling, team-name variants, exclusion vocabulary, full `validateStreamUrl` implementation and end-to-end workflow TypeScript
- `references/magenta-tv.md` — magenta.tv fetch ladder, URL shapes, acceptance markers, worked validation logs
- `references/youtube-live-search.md` — live-only/future-only gate, search entry points, payload field mapping, worked examples
- `references/search-backends.md` — free search APIs and MCPs (TinyFish, Firecrawl, Tavily, Exa; Brave is excluded by policy), free LLM IDs (OpenCode Zen), Google Calendar implementation, cost guardrails
- `references/self-learning.md` — run log, source scoring, quarantine-and-promote process, link-revalidation cadence, eval feedback loop
- `docs/runtime.md` — daily runtime operations: cadence, secrets, telemetry schema, rung health, recovery runbook, AGPL notice
- `references/lessons-learned.md` — incident post-mortem (broken `/user/FIBA` events), root causes, prevention checklist, validation log template and worked examples
- `config/sources.json` — machine-readable approved-source registry + excluded sources
- `evals/evals.json` — 70 eval cases (driving the `skill-evaluator` rubric; see `README.md` → Self-Validation)

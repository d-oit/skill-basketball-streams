# Free Search Backends, Free LLM APIs, and the Google Calendar Path

The skill needs three capabilities that are all available at $0:

1. **Search** — find candidate URLs (`webSearch`).
2. **Fetch/render** — read a page, including JS-rendered, bot-blocked ones
   (`magenta.tv`). See `references/magenta-tv.md`.
3. **Decide** — apply the 7 checks and extract game details (an LLM step).

**An LLM API cannot search the web by itself.** OpenCode Zen (or any other free
LLM endpoint) replaces the *decide* layer only. The *search* and *render* layers
come from the backends below.

## Search backends (free tiers)

| Backend | Free allowance | JS render | MCP | Best for |
|---|---|---|---|---|
| **TinyFish** | Search + Fetch **free at any balance**; 5,000 req/month allowance, 30 req/min (Search), 150 URLs/min (Fetch) | Fetch yes; Browser tool for hard pages | — | Primary search: `after_date` / `before_date` / `recency_minutes` filters map directly onto the "datetime > now" gate |
| **Firecrawl** | 1,000 credits/month, no card; keyless mode (no API key) for search + scrape | **Yes** (`waitFor`, `onlyMainContent`) | `firecrawl-mcp` | Rendering `magenta.tv` and other SPAs; the paid-plan escape hatch for anti-bot pages |
| **Tavily** | 1,000 credits/month, no card | via `extract` | `tavily-mcp` | `/search`, `/extract`, `/crawl` for announcement pages |
| **Exa** | MCP server is **free, keyless, rate-limited** (`https://mcp.exa.ai/mcp`); sign-up adds $20 credits (~2,800 searches) | `search_and_contents` returns page text | `exa-mcp-server`; hosted `mcp.exa.ai/mcp` | Semantic discovery of unindexed dynamic slugs; the keyless rung is Phase 0's zero-secret default |
| **Composio (Google Calendar toolkit)** | Free Hobby tier, 100K tool calls/month | n/a | Composio's own MCP server | Reading and writing the events — no Google Cloud project, no service account |

YouTube live discovery is separate from this search ladder: the workflow builds
keyless URLs carrying YouTube's `sp=EgJAAQ%3D%3D` Live filter, then fetches those
URLs directly. Do not use generic web search or the Data API for YouTube stream
discovery; see `references/youtube-live-search.md`.

The implemented search ladder is `run_daily.py`'s `LADDER`, and it is the truth:

    ("exa-mcp", "exa-mcp-keyless", "tinyfish", "direct-list", "youtube-tab", "render-arena")

i.e. paid Exa → keyless Exa → TinyFish → keyless direct listing pages →
keyless YouTube channel tabs+RSS → headless render. `direct-list` fetches the
free listing pages in `config/direct-lists.json` (Sporteurope free basketball,
MDR livestreams, sportschau basketball, Dyn Sport Mix free, ARD live, ZDF sport,
RBB24 livestreams, BR sport) with stdlib urllib and keeps only stream-leaning
links — no index between us and the broadcaster's own listing. The Sporteurope
entry is API-backed because its Zugang "Nur gratis" and Sportart "Basketball"
filters are client-side only: the rung reads the public paginated
`https://api.sporteurope.tv/api/web/public/next-livestreams?page=<n>&per_page=50&lang=de`
feed, keeps items whose `profile.sport_type.slug` is `basketball` and whose
`monetizations` list is empty (the site's free predicate), and builds the site's
event URL `https://sporteurope.tv/<profile.slug>/<event.slug>`. No query-string
filter exists on `/livestreams`, so guessing URL parameters would not reproduce
the selection. Every row carries its `query`, so
`source_learning.py score` can report per-query hit rates, not just per-backend
ones. The two bot-blocked rungs and the filtered Sporteurope selection are
additionally pre-read for the agent: `run_daily.py --evidence-out` records the
YouTube videos (with watch-page starts), the rendered arena and the free
basketball Sporteurope games into `.tmp/phase0-evidence.json`, attached to the
agent prompt, because the agent runtime (webfetch only) reads neither bot-blocked
surface and should not have to guess client-side filters. The table above lists
the backends an *agent runtime* may also call, which is a different list: it
includes Composio (not a search rung) and Firecrawl,
which `run_daily.py` has no backend for — `render_ladder.py` uses Firecrawl as a
**fetch/render** rung (`firecrawl`, `tinyfish`, `curl_cffi`, `patchright`,
`urllib`), not as a Phase 0 search step.

**Tavily is not in the implemented ladder.** `run_daily.py`'s `ALL_BACKENDS`
declares no Tavily backend and `LADDER` names none, and nothing in this
repository reads `TAVILY_API_KEY` — the only reference is the `tavily-mcp` entry
in the runtime MCP configuration further down this file. It is a free `extract`
fallback available to an agent that wires that MCP itself, not a Phase 0 rung; a
ladder step a reader cannot run is worse than an admitted omission.

If the agent runtime already exposes `webSearch` + `openUrl`, use those first and
treat the backends above as the fallback rungs for dynamic/blocked pages.

### Fixture-driven queries and YouTube expansion (recall beyond the index)

Generic queries ask the index what it ranks; fixtures name games that exist.
`scripts/queries.py` merges per-fixture queries (`ALBA Berlin Bayern live
kostenlos`) into the run (`run_daily.py --fixtures fixtures.jsonl`, capped so a
60-game window cannot burn a free tier), and the telemetry job runs a second
ladder pass with them after the fixture fetch — same ledger, appended.
`--suggest` inverts the join for self-improvement: fixtures no ledger row covers
become tomorrow's query list.

YouTube coverage is not limited to the approved handles either. After the
ladder, `run_daily.py` resolves every `@handle`/`/channel/` URL the rows merely
mentioned (`youtube_tab.discover_handles_from_urls`, at most 8 new channels,
IDs + RSS titles only) and appends the videos as `youtube-expand` rows. They
are leads, not sources: calendar use still requires Check 3 and
`approve_source.py` on a live write.

### The keyless Exa MCP rung (Phase 0's zero-secret default)

`run_daily.py`'s search ladder is `exa-mcp` (paid, needs `EXA_API_KEY`) →
**`exa-mcp-keyless`** (free, no key) → `tinyfish` (needs `TINYFISH_API_KEY`). The
keyless rung speaks to the hosted MCP server at `https://mcp.exa.ai/mcp` — Exa
serves it rate-limited with no API key at all (their "Keyless" auth mode,
https://exa.ai/docs/get-started/exa-mcp). Consequences:

* The Phase 0 preflight (`run_daily.py --check-backends`) passes with **zero
  secrets**: a fresh fork runs Phase 0 on day one.
* A free-tier rate limit surfaces as HTTP 429 in the run's failure detail; the
  ladder moves on, and a paid `EXA_API_KEY` remains the upgrade path.
* The keyless rung steps aside entirely when `EXA_API_KEY` is set — same
  provider, so serving twice would only duplicate rows and burn limits.
* Transport: JSON-RPC over Streamable HTTP — `initialize`, echo the returned
  `mcp-session-id`, then `tools/call` for `web_search_exa`; the answer is SSE
  with `result.content[0].text` holding `Title:`/`URL:` records split by `---`.
  The parser is unit-tested against a recorded live response
  (`tests/fixtures/exa_mcp_keyless_search.sse`).

Ordering rationale: paid Exa outranks keyless Exa (same index, better limits),
and TinyFish stays last as the *independent* index — the rung that still works
when Exa-wide is having a bad day.

**Excluded by project policy: Brave Search API.** Do not use it as a search rung,
a fallback, or an MCP, and do not add a `--backend` entry for it. `run_daily.py`
has no Brave rung and takes no `BRAVE_API_KEY`; a proposal that reintroduces it is
a regression, not a coverage improvement.

### Credentials

```
TINYFISH_API_KEY   https://agent.tinyfish.ai/api-keys
FIRECRAWL_API_KEY  https://www.firecrawl.dev/           (keyless mode works without one)
TAVILY_API_KEY     https://www.tavily.com/
EXA_API_KEY        https://dashboard.exa.ai
COMPOSIO_API_KEY   https://composio.dev/                (Google Calendar toolkit connected)
COMPOSIO_USER_ID   the Composio user whose connected account the call acts as
```

`COMPOSIO_USER_ID` is a scoping handle rather than a credential — but the workflows
still take it from `secrets`, because this repository is public and the handle
identifies an account. It is set **instead of** `COMPOSIO_CONNECTED_ACCOUNT_ID`,
never as well as: a `user_id` survives the account being reconnected, where a pinned
connected-account id does not, and a request carrying both is refused as ambiguous
about whose calendar a write belongs to. Both are read by `scripts/calendar_io.py`,
and neither is needed for a dry run.

TinyFish Search is a single GET:

```bash
curl "https://api.search.tinyfish.ai?query=Basketball+Champions+League+live+free&after_date=2026-09-14&language=de&location=DE" \
  -H "X-API-Key: $TINYFISH_API_KEY"
```

`after_date` must be `YYYY-MM-DD`; never combine it with `recency_minutes`.

Firecrawl scrape (rendering `magenta.tv`):

```bash
curl -X POST https://api.firecrawl.dev/v2/scrape \
  -H "Authorization: Bearer $FIRECRAWL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.magenta.tv/tv/live-basketball-euroleague-88213",
       "formats":["markdown","html"],"waitFor":6000,"onlyMainContent":false}'
```

MCP wiring (any MCP-capable runtime):

```json
{
  "mcpServers": {
    "tinyfish":   { "command": "npx", "args": ["-y", "tinyfish-mcp"] },
    "firecrawl":  { "command": "npx", "args": ["-y", "firecrawl-mcp"],
                    "env": { "FIRECRAWL_API_KEY": "..." } },
    "tavily":     { "command": "npx", "args": ["-y", "tavily-mcp"],
                    "env": { "TAVILY_API_KEY": "..." } },
    "exa":        { "command": "npx", "args": ["-y", "exa-mcp-server"],
                    "env": { "EXA_API_KEY": "..." } }
  }
}
```

Verify package names against the vendor docs before installing — treat this
block as a template, not a pinned manifest.

## Reading a JS-rendered or bot-blocked page without a renderer

`SKILL.md` Step 2.8 climbs the fetch ladder because some pages are app shells.
Before paying for a render, try the two routes that need no browser — both were
verified working on 2026-10-05, and both were found by *using* the ladder and
reading what the shell actually loads:

1. **The page's embedded state.** A client-rendered page usually ships its data
   inside the HTML it serves. `championsleague.basketball/en/games` is a 1 MB
   document whose game list is a JSON array escaped inside a script string —
   136 games with `gameId`, `teamA`/`teamB`, `gameDateTime`, `gameDateTimeUTC`,
   `statusCode`, `isLive`, `round`, venue — readable with one GET and a
   `json.loads` after unescaping. That is the whole BCL fixture feed, no browser.
   Look for `__NEXT_DATA__`, `__NUXT__`, `window.__*__`, `application/json` and
   the escaped `\"key\":` form.
2. **The site's own public API.** A shell that renders nothing still names the
   API it calls. `www.magenta.tv/sport` is an 858-byte shell loading
   `static-app/client.<version>.js`; the bundle names its backends, and the app's
   settings come from `dcm.telekom-dienste.de`. `sporteurope.tv` is the same
   shape: its bundle names `https://api.sporteurope.tv/api/web/public/...` and
   `https://search.sporteurope.tv/api/v1/search?q=<query>`, and that last one
   returns the **whole stream catalogue as JSON** — `name`, `home_team`,
   `content_start_date`, `type` (`LIVESTREAM`/`VIDEO`), `monetizations`,
   `product_names`, `flags`. The `/livestreams` page's own feed is
   `https://api.sporteurope.tv/api/web/public/next-livestreams?page=<n>&per_page=50&lang=de`
   (50 per page, 20 pages / 1000 events; `per_page` above 50 is a 404). Its
   filters are applied in the browser bundle: Zugang "Nur gratis" keeps
   `(monetizations ?? []).length === 0`, and Sportart "Basketball" keeps
   `profile.sport_type.slug === "basketball"`. Event links are
   `https://sporteurope.tv/<profile.slug>/<event.slug>`. Grep the bundle for
   `https://`, `"/(api|graphql|v[0-9])/` and `baseUrl`.

Neither route is a substitute for the render when the data really is drawn by
JavaScript, and neither bypasses a paywall — `monetizations` and the league's own
pass page are the evidence for that. They are the cheap first attempt, and they
leave the ladder for the pages that need it.

## Free LLM APIs (the *decide* layer)

### OpenCode Zen — the free catalogue, and how to see it

Base URL `https://opencode.ai/zen/v1`, OpenAI-compatible
`/chat/completions`. Config model id format is `opencode/<model-id>`.

**Do not keep a list of the free ids here.** This section used to carry one — six
ids observed 2026-09-14, with the correct warning that *"the free catalogue
rotates"*. Two weeks later **three of the six no longer resolved** against the
CLI, and the fourth, `big-pickle`, degenerated into gibberish mid-generation on
a real run. A list that is out of date is worse than no list, because it reads as
current.

Fetch it instead:

```bash
python3 scripts/free_models.py --pinned          # the table, and is the pin still free?
python3 scripts/free_models.py --json           # payload on stdout alone
```

`https://models.dev/api.json` publishes every provider's catalogue with a `cost`
block per model. **Free is decided by `cost`, not by a name suffix** — that
distinction is not cosmetic: `big-pickle` is free and has no `-free` in it, while
several `-free` ids have stopped resolving entirely. As of 2026-09-29 there are
**34** free OpenCode models, all of them supporting reasoning and tool calls.

**It is a report, not a gate.** Nothing in the runtime calls it. A selection that
follows a live catalogue changes the model under a pinned expectation with no
diff to review, and turns a provider hiccup into a red cron at 08:30. The model a
run uses is a pinned constant in `scripts/llm_model.py`, moved on a branch where
the diff explains itself — the same separation as `--check-rungs` being
presence-based and `write_mode.py` being a tested function.

```bash
curl https://opencode.ai/zen/v1/chat/completions \
  -H "Authorization: Bearer $OPENCODE_ZEN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"big-pickle","messages":[
        {"role":"user","content":"Apply the 7 checks to this payload: ..."}]}'
```

### What the LLM is allowed to do

| Allowed | Forbidden |
|---|---|
| Normalize a raw search hit into the candidate schema | Invent a stream URL |
| Score the 7 checks and emit `Decision=CREATE\|SKIP` + reasons | Override a failed check because the game "looks free" |
| Draft the calendar description from verified fields | Decide that a `magenta.tv` URL is free without the `magentasport.de` announcement |

The deterministic gates that must **not** be delegated to an LLM:
`scripts/youtube_live.py` (live + future-only), `scripts/link_check.py`
(link validity), `scripts/color_mapping.py` (colour), the Check 1/2/3/5 keyword
sets, and duplicate detection.

## Google Calendar path

The target calendar (`config/calendar.json` →
`f8a14c4037d9ab411f93f19ee369218f0ed54be7c2d88deaf09d6b76fbe72e7f@group.calendar.google.com`)
is already configured; `scripts/calendar_config.py` reads it with the
`BASKETBALL_CALENDAR_ID` override, and `scripts/validate.py --check calendar-config`
keeps it well-formed.

**One way to write events, and it is not the Calendar API.** The credential is a
Composio API key for a connected Google account; there is no Google Cloud project, no
service account and no OAuth client to configure. Two interchangeable front doors onto
the same credential:

1. **MCP tools** (what `SKILL.md` names): `GOOGLECALENDAR_EVENTS_LIST` for the ±30 min
duplicate probe, then `GOOGLECALENDAR_CREATE_EVENT` with `summary`,
`start_datetime`, `end_datetime`, `calendar_id`, `timezone`, `description` — plus
`create_meeting_room: false` and `exclude_organizer: true`, because both default the
wrong way for a public streams calendar — and a follow-up
`GOOGLECALENDAR_PATCH_EVENT` for `color_id`, which `CREATE_EVENT` ignores.
2. **Tool execution over HTTP** (scripted/CI runs): `scripts/calendar_io.py`,
which POSTs to `/api/v3.1/tools/execute/{slug}` with an `x-api-key` header and
`{user_id, arguments, version}` in the body. It passes `version: latest`
deliberately: Composio records that older pinned toolkit versions can drop or remap
`timeMin`/`timeMax` before Google sees them, and a dropped window filter returns the
wrong window silently — which is how a duplicate event gets planned.

Scopes: the toolkit needs `https://www.googleapis.com/auth/calendar.events`. Under
that scope an *enumeration* of calendars can come back empty, which is harmless here
and worth knowing before it is mistaken for a broken credential: every call in this
repository names an explicit `calendarId` from `config/calendar.json`, and none of
them needs to enumerate anything.

Every created event description must keep the `SOURCE REFERENCE` block
(`Found at:`, `Validated:`, `Validation Notes:`) — see
`references/calendar-setup.md`.

## Cost guardrails

- Prefer the free rungs before spending credits; log the backend used per
  candidate in the validation log (and in `logs/run-log.jsonl`).
- One search call per tier, `limit: 20`, stop when a higher tier confirms the
  event (see the tier order in `references/approved-sources.md`).
- `scripts/source_learning.py score` surfaces sources that burn attempts without
  producing creates, so the tier order can be re-tuned.

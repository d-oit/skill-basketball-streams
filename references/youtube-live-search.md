# YouTube Live-Stream Search (Live-Only, Future-Only)

Contract for the YouTube sub-skill: **only real live broadcasts whose start
datetime is greater than now** (or that are live at this moment) may enter the
7-check pipeline. A normal upload, a highlights reel, a re-run, or an ended
broadcast is rejected **before** Check 1.

Implementation: `scripts/youtube_live.py` (`classify_stream`,
`filter_candidates`, `build_live_search_url`).
Eval cases 21–24 in `evals/evals.json` pin this behaviour.

## The search entry point: YouTube's Live filter

Append YouTube's "Live" search filter to a results URL:

```
https://www.youtube.com/results?search_query=<query>&sp=EgJAAQ%3D%3D
```

`sp=EgJAAQ%3D%3D` decodes to *type=video + features=live*: the result page then
contains only live-now and upcoming broadcasts. Build it with
`build_live_search_url(query)` — never hand-assemble the URL.

The daily GitHub workflow generates the query URLs from
`config/youtube-live-queries.json` and attaches them to the runtime, but the
agent starts from the runner's `phase0-evidence.json` instead: the Live-filter
`results` URLs return boilerplate to a non-JS client, so the prompt tells the
agent **not** to spend `webfetch` calls on them. It fetches a channel RSS or
`/streams` URL only when the evidence file is missing or has no videos for that
handle. Interactive runs use the `youtubeLiveSearch` tool. **Never use generic
`webSearch` results or the YouTube Data API for stream discovery.** A YouTube
results URL without the exact Live filter is not an acceptable search input.

## When the Live filter is blind: channel-tab discovery

Measured 2026-11-11: all 12 Live-filter `results` pages returned boilerplate
to a non-JS client while 8 in-window ENBL games were scheduled on
`@ENBLeague` and none reached the calendar. The channel's own surfaces ARE
server-rendered — `webfetch` them instead:

1. **RSS feed** — `https://www.youtube.com/feeds/videos.xml?channel_id=<id>`
   (static XML: videoId + title + published for the 15 newest uploads).
2. **`/streams` tab** — `https://www.youtube.com/@<handle>/streams` (each
   listed stream has a `lockupViewModel`: its video ID, title and a badge —
   `Upcoming`, `LIVE`, or a duration for an aired VOD; catches placeholders
   that fell out of the 15-item RSS window).
3. **`watch` page per candidate** — `liveBroadcastDetails` carries `isLiveNow`
   plus an ISO `startTimestamp` for scheduled broadcasts (preferred), else the
   offline slate's `scheduledStartTime` epoch; the player title names the game
   and usually embeds its date (`|Nov 11, 2026, 6:30 PM|`).

The workflow's `youtube-live-searches.json` carries both URLs per approved
handle under `channels` (channel IDs in `config/youtube-live-queries.json`). A
channel row may also carry `seed_urls`: explicit video URLs supplied as discovery
hints. Fetch each seed URL and re-read its watch-page metadata on every run;
never treat a previously live URL as current evidence. The LBA seed
`https://www.youtube.com/live/oh4HpiwOPsQ?is=qGwNcBZBTlDpU2CY` is associated
with the approved `@legabasket` channel. It is a candidate locator only: require
current live/upcoming state, a future scheduled start (or live-now proof), and
all seven validation checks before adding anything to the calendar. The
`@legabasket`, `@basketliga`, `@dynbasketball` and `@aycorpsports` channel RSS
and `/streams` surfaces must be polled for live and upcoming broadcasts on
every run. **Once a day is not that**: measured 2026-12-10, `@legabasket`
created the Varese vs Maxima Roma
broadcast (tip 2026-12-13 11:30 CET) at 16:34 UTC — eight hours after the
morning run — and the next run was ~16 hours later, so an Italian Sunday tip
could be played before anything looked again. Those four channels are therefore
flagged `"watch": true` in `config/youtube-live-queries.json`, and
`.github/workflows/league-watch.yml` re-polls them at 12:30, 16:30 and 20:30 UTC
through `scripts/league_watch.py` (RSS + `/streams` + up to twelve watch pages,
`Upcoming`/`LIVE` tab entries first, no search API, no model). `@SkySportDE` is
watched there too, with `"watch_filter": "basketball_nba"`: Sky's channel also
carries football and other sports, so non-basketball titles are dropped before
watch-page enrichment and never enter the state or dispatch the runtime.
`@aycorpsports` uses the same filter for its football and volleyball uploads. It
diffs the poll against the state it keeps on the
`telemetry` branch and dispatches the full runtime only when a row appeared and
is **actionable** — it carries `scheduled_start` or `is_live_now`, i.e. it could
become a calendar event — or when either of those changed. A highlight, an
interview or an already-aired VOD is recorded but never dispatches: the live-only
gate would reject it before Check 1, so a run would buy nothing. A quiet pass
spends two requests per handle and no LLM quota.
`scripts/youtube_tab.py` is the keyless stdlib implementation of the same
discovery (tab ∪ RSS, watch-page enrichment), and Phase 0's `youtube-tab`
rung records those IDs plus RSS titles into the candidate ledger. Titles that
embed a game date are scheduling evidence; a missing start is still a reject
— open the `watch` page rather than guessing.

## The agent cannot read YouTube: the evidence pre-read

Measured 2026-11-12: the daily agent runtime (restricted to `webfetch` +
`websearch`) got boilerplate from every Live-filter page and every `/streams`
tab, and a 404 from all 7 channel RSS feeds — while the runner read the same
surfaces with stdlib `urllib` seconds earlier. So the workflow pre-reads them
on the runner (`run_daily.py --evidence-out .tmp/phase0-evidence.json`: each
handle's RSS union `/streams` videos, with up to 12 watch-page enrichments
prioritised to `Upcoming`/`LIVE` tab entries, then newest uploads) and attaches
the file to the agent prompt. The agent starts from that file:
Checks 1–5 against readable sources as usual, and the file's verbatim
recorded evidence (URL, title, `scheduled_start`/`is_live_now`, `recorded_at`)
is its Check 6/7 proof for exactly the URLs named there. A video whose
`scheduled_start` is null has no recorded start — still a reject, never a
guess. Re-fetching an evidence URL with `webfetch` only re-proves the block;
it is not a failed Check 6.

## Field mapping (raw payload → candidate schema)

| Candidate key | Live-filtered result/page field |
|---|---|
| `url` | `videoRenderer.navigationEndpoint.commandMetadata.webCommandMetadata.url` → prefix `https://www.youtube.com` |
| `video_id` | `videoRenderer.videoId` |
| `title` | `videoRenderer.title.runs[0].text` |
| `channel` | `videoRenderer.ownerText.runs[0].text` |
| `live_broadcast_content` | `videoRenderer.badges[].metadataBadgeRenderer.label` (`LIVE`/`UPCOMING`) |
| `is_live_now` | `liveBroadcastDetails.isLiveNow` (page) |
| `scheduled_start` | `liveBroadcastDetails.startTimestamp` |
| `actual_start` / `actual_end` | `liveBroadcastDetails.startTimestamp` / page `actualEndTime` |
| `duration_seconds` | `videoRenderer.lengthText` (only present for VODs) |

Open the result page when the search result does not expose a scheduled start or
end state. A missing start time is not evidence that an upcoming stream is
future-dated; reject it.

## The gate (all must hold)

Each rule has an **id** in brackets — the token the runtime's graders match a
validation result on (`checks: <id>=PASS|FAIL`). A result reported for one of
these outcomes names the outcome by its id.

0. **Match broadcast** (`gameContent`) — the title must name a game, not a
   format. Press conferences (`Press Conference`, `Pressekonferenz`), draws
   (`Auslosung`, `Draw ceremony`), interviews, podcasts, previews, training,
   watch-alongs and edited packages (`Highlights`, `Spielzusammenfassung`) are
   REJECT. Implemented in `scripts/game_content.py`; it **fails open**, so a
   title it does not recognise passes and Check 2 still decides.
   An approved channel is not a format guarantee: on 2026-12-06
   `@BasketballCL` carried six live press conferences, each a real live
   broadcast that would otherwise clear every check, and the DBBL channel
   publishes its Pokal **draw** between games.
1. **URL shape** — `youtube.com/@handle/live`, `youtube.com/live/<id>`, or
   `youtube.com/watch?v=<id>`. `/channel/…`, `/user/…` (except `TheDBBTV`),
   `/c/…`, `/playlist`, `/results` → REJECT.
2. **Real live** (`liveOnly`) — `live_broadcast_content ∈ {live, upcoming}` **or**
   `is_live_now` **or** `is_live_content`. A regular upload (`none`) → REJECT.
3. **Not over** (`liveOnly`) — `actual_end` must be absent. An ended broadcast is
   an archived live even though `isLiveContent` is still true → REJECT.
4. **Not a recording** (`liveOnly`) — a non-zero `duration_seconds` while not live
   now means a fixed-length upload → REJECT.
5. **Datetime > now** (`futureDatetime`) — for `upcoming` items `scheduled_start`
   must be strictly greater than now. Missing or past `scheduled_start` → REJECT.
   `is_live_now` items pass this gate because the broadcast is happening now
   (start ≤ now < end); an `is_live_now` item whose `actual_start` is in the
   future is an inconsistent payload → REJECT. The Step 7 candidate must carry
   `"is_live_now": true` for the final planner to accept that past start (up to
   six hours old).

Rules 2–4 share one id: they are three ways a candidate fails the live-only
requirement. Rule 5 is the future-only requirement.

Decisions: `LIVE` (live right now) and `SCHEDULED` (starts in the future) are
promotable; `REJECT` is not.

## Channel allow-list

Only channels in `references/approved-sources.md` Tier 6 / `config/sources.json`:

```
youtube.com/@fiba            youtube.com/@basketballbundesliga
youtube.com/@EuroLeague      youtube.com/@BasketballCL
youtube.com/user/TheDBBTV    youtube.com/@tampa2films
youtube.com/@ENBLeague       youtube.com/@legabasket
youtube.com/@basketliga      youtube.com/@EastAsiaSuperLeague
youtube.com/@EuroLeagueWomen youtube.com/@dbblbasketball
youtube.com/@dynbasketball   youtube.com/@aycorpsports
youtube.com/@SkySportDE      youtube.com/@fiba3x3
youtube.com/@b.leagueinternational youtube.com/@SuperLeagueBasketballM
youtube.com/@wnbl            youtube.com/@romania.basketball
youtube.com/@dbb_basketball youtube.com/@teamehingenurspring
youtube.com/@DTVBasketballKoeln youtube.com/@HeilbronnREDS
youtube.com/@pkf_titans_stuttgart youtube.com/@sportbild-allesausserfussball
youtube.com/@WELTVideoTV
```

The handles after `@SkySportDE` were added on 2027-01-01 from channel links in
the public calendar. `@b.leagueinternational`, `@SuperLeagueBasketballM`,
`@wnbl` and `@fiba3x3` have a known league for deterministic extraction. The
four regional club channels, `@romania.basketball` (men's league, women's
league and cup games) and the multi-competition or multi-sport channels
(`@dbb_basketball`, `@sportbild-allesausserfussball`, `@WELTVideoTV`) stay
approved without a guessed league: validate the competition from the page.
Every channel still needs per-game live/upcoming and free-access proof.

`@ENBLeague` streams every league game live free (schedule at
`enbleague.eu/schedule`); `@legabasket` streams full Serie A games live free,
scheduled ~1–3 days before tip, so re-check a quiet search rather than treating
it as no coverage. Both verified live 2026-11-11; each stream is evidence only
for the game it actually carries.

`@dbblbasketball` and `@dynbasketball` are the free DBBL surfaces: the league's
own post of 04.12.2026 sends every Pokal game to one or the other, and neither
carries 1. DBBL league games (those stay paid on Dyn Sport). Their free access
is per game and announced by the league, never inferred from the channel —
`@dynbasketball` is otherwise a highlights feed.

`@aycorpsports` is an operator-requested regional US high-school and
Christmas-tournament channel whose games are public and free on YouTube. It is
not a German league, so a live stream is only a candidate: confirm the game is
basketball, currently live or upcoming, and still passes all seven checks. Its
tournament-day blocks (`DAY 2 (Games 1-4)`) are multi-game broadcasts, not a
single pairing; only a title naming two teams can become one calendar event.

`@SkySportDE` is Sky Sport's official channel. Sky Sport is a paid broadcaster
with selected free games: accept its stream only when an official Sky Sport page
or stream listing says that exact game is free (e.g. the 2026-12-25 NBA
Christmas Game Knicks–Spurs on `watch?v=-g55yXOdkpk`, also on `skysport.de`); a
paid Sky/WOW game is rejected. The channel also carries other sports, so Check 4
still applies.

A live broadcast on an unlisted channel is a new-source **candidate**
(`scripts/source_learning.py candidates`) — quarantined, shown in the daily
telemetry summary, and never auto-promoted. This is how new Regionalliga,
NBBL/JBBL and club channels can be reviewed without trusting them early.

## Canonical queries

```
"<team1> vs <team2> live"         "BBL live heute"
"EuroLeague live"                 "Basketball Champions League live"
"FIBA Basketball live"            "NBBL Basketball live stream"
"JBBL Basketball live stream"     "Basketball Regionalliga live Deutschland"
"DBBL-Pokal live"                 "Damen Basketball Bundesliga live"
"DBBL live stream"                "Toyota DBBL live"
"<club name> live"
"ENBL live"                   "European North Basketball League live"
"Lega Basket Serie A live"    "Serie A basket live"
"Sky Sport live kostenlos"    "NBA live kostenlos"
"Dyn Basketball live"         "AYCORP Sports basketball live"
```

The workflow's complete query set is in `config/youtube-live-queries.json`.
The DBBL queries are not optional decoration: `@dbblbasketball` and
`@dynbasketball` are approved, and no other query can surface them. A source
with no query that reaches it is a source the runtime never sees.
ProB is not a YouTube search target and no query asks for it; a ProB game is
eligible only through the official Sporteurope `Nur Gratis` + `Basketball`
selection and Scrim page verification. Regionalliga and other unlisted
league streams remain discovery leads and need current, event-specific
free-access evidence before promotion.

## Worked example — promote

```
candidate: {"url": "https://www.youtube.com/@EuroLeague/live",
            "live_broadcast_content": "upcoming",
            "scheduled_start": "2026-10-15T20:30:00+02:00"}
now:       2026-10-13T09:00:00Z
-> SCHEDULED: scheduled live broadcast starts 2026-10-15T20:30:00+02:00
   (greater than now)  -> continue to Check 1
```

## Worked example — reject

```
candidate: {"url": "https://www.youtube.com/@fiba/live",
            "live_broadcast_content": "none",
            "duration_seconds": 6420}
now:       2026-09-14T09:00:00Z
-> REJECT: not a live broadcast (liveBroadcastContent='none') — regular video
   upload
```

```
candidate: {"url": "https://www.youtube.com/live/abc123",
            "is_live_content": true,
            "actual_end": "2026-10-12T22:05:00Z"}
-> REJECT: broadcast already ended (2026-10-12T22:05:00+00:00) — archived live
```

```
candidate: {"url": "https://www.youtube.com/@fiba/live",
            "live_broadcast_content": "upcoming",
            "scheduled_start": "2026-10-13T07:00:00Z"}
now:       2026-10-13T09:00:00Z
-> REJECT: scheduled start 2026-10-13T07:00:00+00:00 is not greater than now
```

```
candidate: {"url": "https://www.youtube.com/@BasketballCL/live",
            "title": "LIVE - Igokea m:tel v ALBA BERLIN - Press Conference | #BasketballCL 2026-27",
            "live_broadcast_content": "upcoming",
            "scheduled_start": "2026-12-08T10:00:00+01:00"}
-> REJECT: not a match broadcast (title names 'Press Conference') — live, free,
   on an approved channel, and still not a game
```

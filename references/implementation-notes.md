# Implementation Notes

Search-query templates, time/team/vocab conventions, and code for `validateStreamUrl` and the end-to-end workflow. Referenced from SKILL.md Steps 1, 2, 2.5, and 5.

## Time Handling

- Timezone: **`Europe/Berlin`** (CEST = UTC+2 Apr–Oct, CET = UTC+1 Nov–Mar)
- Anchor "now" with `new Date().toISOString()` then convert to CET
- Date range: today (00:00 CET) through today + 10 days (23:59 CET)
- Emit ISO 8601 with offset, e.g. `2026-10-13T19:00:00+02:00` (CEST on 2026-10-13)

## Canonical Search Queries

For non-YouTube sources, use `webSearch` with `limit: 20`:

```
- "Dyn Sport Mix Basketball live stream today"
- "MagentaSport free EuroLeague live stream"
- "DBB Länderspiel MagentaSport kostenlos live"
- "MagentaSport kostenlos Basketball heute"
- "Sportschau Basketball live ARD"
- "MDR Basketball live stream"
- "BR24 Basketball live"
- "RBB24 Basketball live"
- "NBBL JBBL basketball live stream Sporteurope"
- "Sporteurope.tv Livestreams Nur gratis Basketball"
- "Basketball Regionalliga livestream kostenlos"
- "ALBA Berlin live stream free"
- "FC Bayern München Basketball live free"
- "ratiopharm Ulm live stream"
- "Basketball Bundesliga live YouTube"
- "EuroLeague live YouTube official"
- "BBL live stream free Germany"
- "BBL-Pokal Basketball live kostenlos"
- "DBB Nationalmannschaft live stream kostenlos"
- "Dyn Sport Mix Free Spiele Basketball live"
- "Sporteurope NBBL JBBL live kostenlos"
- "Basketball Champions League live free stream"
- "ENBL European North Basketball League live"
- "Lega Basket Serie A live stream"
- "DAZN Basketball live kostenlos free"
- "Sky Sport Basketball live kostenlos"
- "NBA live kostenlos Sky Sport"
```

For YouTube, use only the prebuilt Live-filter URLs in
`config/youtube-live-queries.json`; never use these generic search queries to
discover YouTube broadcasts. Focus on official domains in approved-sources.md,
and require current, game-specific free-access evidence for Regionalliga
streams. A ProB game needs the official Sporteurope `Nur Gratis` + `Basketball` selection and Scrim page verification for that exact game. Sky Sport
is checked per game: a game announced free on `sport.sky.de`, `skysport.de` or
`@SkySportDE` passes Check 1; a paid Sky/WOW game is rejected.

Sporteurope.tv's `/livestreams` filters Zugang "Nur gratis" and Sportart
"Basketball" do not change the URL. Read the public feed
`https://api.sporteurope.tv/api/web/public/next-livestreams?page=<n>&per_page=50&lang=de`
(50 per page, max 20 pages) or the attached `phase0-evidence.json` section
`sporteurope`, keep `profile.sport_type.slug == "basketball"` with an empty
`monetizations` list, and build links as
`https://sporteurope.tv/<profile.slug>/<event.slug>`. This is the per-game free
marker for the NBBL/JBBL and Regionalliga rows it lists; a ProB row is admissible
only after the same official selection and Scrim page verification.

## Team Name Variations

- ALBA Berlin / Alba Berlin / ALBA
- FC Bayern München / Bayern Munich / FC Bayern / Bayern
- ratiopharm Ulm / Ulm / Ratiopharm Ulm
- Other BBL teams: ratiopharm ulm, MHP Riesen Ludwigsburg, MLP Academics Heidelberg, etc.

## League Keywords (accept)

- BBL (Basketball Bundesliga)
- EuroLeague
- Basketball Champions League
- FIBA
- ProA (German second division)
- NBA
- ProB (basketball vocabulary; eligible only with the official Sporteurope free selection and Scrim verification)

## Exclusion Keywords (reject)

- `kostenpflichtig`, `Abo`, `subscription`, `pay-per-view` → Check 1 fail
- Paid Sky/WOW, general Prime (unless Dyn Sport Mix free tier), or a DAZN game with no game-specific free statement → Check 1 fail; the broadcaster name "Sky" alone is neither free nor paid proof
- `highlights`, `replay`, `zusammenfassung`, `on demand`, `wiederholung` → Check 2 fail

## Sports Exclusion

Reject: Fußball, Handball, Eishockey, Tennis, Volleyball. Accept: Basketball, BBL, EuroLeague, FIBA.

## URL Validation Helper

```typescript
async function validateStreamUrl(url: string): Promise<{ valid: boolean, reason?: string, finalUrl?: string }> {
  // @FIBAWorld is NOT a valid YouTube channel — only @fiba is official
  if (url.includes('@FIBAWorld')) {
    return { valid: false, reason: '@FIBAWorld is NOT a valid YouTube channel. Only @fiba is the official FIBA channel.' };
  }
  // Only /user/TheDBBTV among legacy /user/ URLs is approved
  if (url.includes('/user/') && !url.includes('/user/TheDBBTV')) {
    return { valid: false, reason: 'YouTube /user/ URLs are deprecated. Only /user/TheDBBTV is accepted as approved official channel.' };
  }
  // /channel/ URLs are not direct live streams
  if (url.includes('/channel/')) {
    return { valid: false, reason: 'YouTube /channel/ URLs are not direct live streams' };
  }
  try {
    const response = await openUrl({ url });
    if (!response || response.status >= 400) {
      return { valid: false, reason: `HTTP ${response?.status || 'error'}` };
    }
    // For YouTube, the URL must point at a live stream page
    if (url.includes('youtube.com') || url.includes('youtu.be')) {
      const isLiveUrl = url.includes('/live') || url.includes('live=') || url.toLowerCase().includes('/@');
      if (!isLiveUrl) {
        return { valid: false, reason: 'YouTube URL does not point to a live stream' };
      }
    }
    return { valid: true, finalUrl: response.url || url };
  } catch (error) {
    return { valid: false, reason: `URL test failed: ${error}` };
  }
}
```

## End-to-End Workflow (TypeScript sketch)

```typescript
// 1. Range
const now = new Date();
const startDate = new Date(now); startDate.setHours(0, 0, 0, 0);
const endDate = new Date(now); endDate.setDate(endDate.getDate() + 7); endDate.setHours(23, 59, 59, 999);

// 2. Search each approved source
const sources = [
  { name: 'Dyn Sport Mix',  query: 'Dyn Sport Mix Basketball live stream site:amazon.de OR site:joyn.de OR site:pluto.tv OR site:zattoo.com' },
  { name: 'MagentaSport',  query: 'MagentaSport free EuroLeague live stream site:magentasport.de' },
  { name: 'Sportschau',    query: 'Sportschau Basketball live site:sportschau.de OR site:ard.de' },
  // ... see full query list above
];

// 2.5. Filter via validateStreamUrl before Step 3
const validated = [];
// Steps 5–6 are shown as they are implemented, not as they are sketched: the
// calendar tools are Composio's `GOOGLECALENDAR_*` slugs and their arguments are
// snake_case, which is not the same shape the Calendar API's own bodies use.
for (const result of searchResults) {
  const v = await validateStreamUrl(result.url);
  if (!v.valid) { console.log(`Rejected ${result.url}: ${v.reason}`); continue; }
  validated.push({ ...result, finalUrl: v.finalUrl });
}

// 3–4. Run the 7-check pipeline; extract game details for survivors.
//       See references/validation-workflow.md for Check definitions.

// 5. Duplicate check. The WHOLE window in one call — a per-game ±30 min probe is
//    8+ calls and, more importantly, cannot see the event created two games ago.
const existing = await GOOGLECALENDAR_EVENTS_LIST({
  calendarId: CALENDAR_ID,
  timeMin: WINDOW_START,
  timeMax: WINDOW_END,
  singleEvents: true,
  orderBy: 'startTime',
  showDeleted: false,
});
const planned = [];
for (const game of validatedGames) {
  // Similar entry: ±30 min OR same calendar day, AND both clubs,
  // AND compatible league; read title/description when Teams: is absent.
  const dup = matchInMemory(game, existing.items) || matchInMemory(game, planned);
  if (dup) { logSkipped(game, dup.id); continue; }
  planned.push(game);  // one create per game; put all stream links in it

  // 6. Create event. Two arguments are not optional here: without them the tool
  //    adds a Google Meet link and the connected user as an attendee. `colorId`
  //    is deliberately absent — CREATE_EVENT ignores it (step 6b applies it).
  const created = await GOOGLECALENDAR_CREATE_EVENT({
    calendar_id: CALENDAR_ID,
    summary: `${statePrefix}${game.league} ${game.team1} vs ${game.team2} - FREE Live Stream`,
    start_datetime: game.startTime,
    end_datetime:   game.endTime,
    timezone:  'Europe/Berlin',
    description: buildDescription(game),
    create_meeting_room: false,
    exclude_organizer: true,
    send_updates: 'none',
  });
  // 6b. The colour is a second call: CREATE_EVENT ignores `color_id`.
  await GOOGLECALENDAR_PATCH_EVENT({
    calendar_id: CALENDAR_ID,
    event_id: created.id,
    color_id: game.colorId || '6',
    send_updates: 'none',
  });
  logCreated(game, created.id);
}

// 7. Emit the results table (see SKILL.md Step 7)
```

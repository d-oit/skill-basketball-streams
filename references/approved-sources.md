# Approved Streaming Sources

Only the sources listed here may be used. No exceptions.

## Source Confidence Tiers

Sources are organized into confidence tiers to prioritize search order. **Always search Tier 1 first, then Tier 2, then Tier 3.** This reduces wasted searches against low-hit-rate sources when a higher-confidence source already confirms the event.

### Tier 1: Official League/Federation Sites (Highest Confidence)
These are the primary, most reliable sources for official basketball content.

| Source | Type | Domains | Notes |
|--------|------|---------|-------|
| FIBA | Federation | `fiba.basketball`, `fiba.com` | Official international basketball federation. FIBA Europe Cup discovery uses the already-present `FIBA Europe Cup live` YouTube query and FIBA's existing official channel; a federation/EBU rights announcement is not per-game free, live or German-playback proof. |
| EuroLeague | League | `euroleaguebasketball.net` | Official EuroLeague site |
| Basketball Bundesliga (BBL) | League | `easycredit-bbl.de`, `api.basketball-bundesliga.de` | Official easyCredit BBL site. **Renamed** — `basketball-bundesliga.de` no longer serves it (TLS SNI failure, DNS still resolving) and `x.com/BBLofficial` is a 404. Re-verified 2026-09-17 via `scripts/link_inventory.py` + `scripts/link_check.py`. The schedule page at `/saison/spielplaene_liga-pokalspiele/hauptrunde` is client-rendered: no JSON-LD, no microdata, and the server-rendered list reads “Keine Spiele für diese Saison gefunden”, because fixtures come from `api.basketball-bundesliga.de` (401 without a credential) — so no plain GET of the page can read it. Verified 2026-09-30. **The same host serves the league’s own iCalendar feed without a credential**: `https://api.basketball-bundesliga.de/calendar/ical/all-games` answers HTTP 200, 90,568 bytes, 321 VEVENTs, and is what `scripts/fixtures.py` now reads (`kind = "ics"`). Its `SUMMARY` lines write the competition onto the first club name — measured across all 321 events: exactly two prefixes, `easyCredit BBL Spiel` (306) and `BBL Pokal Spiel` (15), all left-hand side — and every `DTSTART` is floating with the zone declared once as `X-WR-TIMEZONE:Europe/Berlin`. A trimmed verbatim capture is in `tests/fixtures/feeds/`. Verified 2026-09-30 |
| Basketball Champions League (BCL) | League | `championsleague.basketball` | Official BCL site. **Free for selected games only** — some games are free, others are not. Always check the site *and* the official social accounts (see BCL note below). |
| BKT EuroCup | League | `eurocupbasketball.com` | Official BKT EuroCup site. **Evidence and sourceReference only** — in Germany EuroCup games sit with paid/geo-restricted broadcasters, so this is never a `directLink`. Verified live 2026-10-05. |
| 2. Basketball Bundesliga (ProA/ProB) | League | `2basketballbundesliga.de` | Official German second/third-tier site. **ProA 2026/27 is paid** (official single-game and season passes). A **ProB** game is eligible only when the official Sporteurope `Nur Gratis` + `Basketball` selection lists that exact game and Scrim verifies its event page, including the page's own `UPCOMING`/`LIVE` status at the API start; a free_tier claim or another source is not enough. The league site is schedule and announcement evidence, never a directLink. ProB policy verified 2026-12-28. |
| Damen Basketball Bundesliga (1. DBBL) | League | `toyota-dbbl.de` | Official German women's top league. **League games are PAID from 2026/27** — the DBBL announcement (verified 2026-10-05): 2025/26 ran free on the "Dyn Basketball" YouTube channel, *"Ab der Saison 2026/27 ist die Ausstrahlung aller Frauenbundesliga-Spiele auf der Streaming-Plattform Dyn Sport geplant"*, and no DBBL game is in the current month's Dyn Free Spiele list. **The Pokal is the exception** — the league's post of 04.12.2026 sends all eight Pokal round-of-16 games to free live YouTube (two to `@dynbasketball`, six to `@dbblbasketball`), so the paid rule applies to the league, not the cup. Evidence only, never a `directLink`. **2. DBBL Re-live is replay, not qualifying live coverage**, and is not promoted. |
| Regionalliga (league organisations) | League | `rln-basketball.de`, `regionalliga-suedost.de` | Official German 4th-tier organisers. There is no centralised stream listing. Sporteurope.TV lists some regional games, but access varies; accept only a current, event-specific free statement. Club and regional channels are discovery targets, and each broadcast must pass Check 1. |
| DBB (Deutscher Basketball Bund) | Federation | `basketball-bund.de` | German Basketball Federation |

### Tier 2: National Broadcasters (High Confidence)
National public broadcasters with dedicated sports coverage.

| Source | Type | Domains | Notes |
|--------|------|---------|-------|
| Sportschau (ARD) | National Public | `sportschau.de`, `ard.de`, `ardmediathek.de` | Free public broadcaster. Streams selected **BBL top games** free: a dedicated `sportschau.de/basketball/…,livestream-…html` page *and* the ARD Mediathek, announced days ahead (worked: FC Bayern München vs ALBA BERLIN, 26.09.2026 ab 15:30 Uhr im Ersten). Both answers are Check-1 free; `sportschau.de` is the stored link. |
| ZDF | National Public | `zdf.de`, `zdfmediathek.de` | Free public broadcaster |

### Tier 3: Regional Broadcasters (Medium Confidence)
Regional public broadcasters that occasionally cover basketball.

| Broadcaster | Domains | Notes |
|-------------|---------|-------|
| MDR | `mdr.de` | Regional public broadcaster |
| BR24 | `br.de`, `br24.de` | Bavarian public broadcaster |
| RBB24 | `rbb-online.de`, `rbb24.de` | Berlin-Brandenburg public broadcaster |

### Tier 4: Streaming Platforms (Medium-High Confidence)
Platforms that carry official free basketball streams.

| Platform | Domains | Notes |
|----------|---------|-------|
| Sporteurope.TV | `sporteurope.tv`, `api.sporteurope.tv` | Access is competition- and game-specific. **ProA 2026/27 is paid**. NBBL/JBBL remain free under the two-season agreement for 2025/26 and 2026/27. **ProB is eligible only when the site's official `Nur Gratis` + `Basketball` selection lists that exact game and Scrim verifies its page as `UPCOMING`/`LIVE` at the API start** — never from the platform, league name, or a model boolean alone. The `/livestreams` filters are client-side; the public `next-livestreams` API is filtered by `profile.sport_type.slug == "basketball"` and empty `monetizations` (see SKILL.md Step 2.8), and the daily runner then renders each selected page with pinned Scrim 0.3.0. On 2026-12-28 the live UI filter returned 59 free Basketball cards; 58 stored event pages all rendered with the expected title and marker, and the 14 current Sporteurope calendar links were re-rendered with `UPCOMING` and matching start instants. A Sporteurope candidate with that proof is `VERIFIED`, not `[UNVERIFIED]`. `scripts/fixtures.py` reads the same public API as its `sporteurope` fixture source and records each game's `monetizations` list as `free_access` (empty = free, non-empty = paid), giving `fixture_recall` a real free-game denominator. Verified 2026-10-13 and listing verified 2026-12-28; see the official [ProA pass notice](https://www.2basketballbundesliga.de/livestream-paesse-fuer-die-proa-saison-2026-27-ab-sofort-buchbar/) and [NBBL/JBBL agreement](https://www.2basketballbundesliga.de/nbbl-und-jbbl-kuenftig-auf-der-gleichen-plattform-wie-proa-und-prob-sporteurope-tv-weitet-basketball-angebot-aus/). |
| Dyn Sport Mix | `dyn.sport` (announcement/programme), `joyn.de`, `pluto.tv`, `zattoo.com` (free-tier links), `amazon.de`, `primevideo.com` | Free tier only; NOT behind Prime paywall. **Free access is decided per game**, from the official monthly free-games list on `dyn.sport/deinsender/dyn-sport-mix/` — see "Dyn Sport Mix" in `references/validation-workflow.md`. `dyn.sport` is evidence and the `sourceReference`, never the `directLink`: its own player is behind the paid Dyn service. |
| DAZN (free-to-view basketball) | `dazn.com` | **Free access is decided per game.** Selected basketball is free without a subscription. For 2026/27, every men's Super League Basketball Championship, Cup and Play-Off game is announced free worldwide. Still verify the exact event is playable free in Germany; this does not apply to other DAZN competitions. A DAZN page is a `directLink` only when the event is explicitly free and plays without a paid subscription. **DAZN Portugal / Liga Betclic is not approved by the Portuguese rights announcement**: no Portugal-specific regional adapter or public German per-game playback evidence is registered, so automatic admission remains inconclusive rather than generalising from another country's access. |
| Sky Sport (free-to-view basketball) | `sport.sky.de`, `skysport.de` | **Free access is decided per game, never per platform.** Sky Sport is a paid broadcaster with selected free games. Verified 2026-12-25: the NBA Christmas Game San Antonio Spurs @ New York Knicks (tip-off 18:00 CET, stream from 17:55 CET / 16:55 UTC) streamed free without a subscription on the Sky Sport YouTube channel `@SkySportDE`, on `skysport.de` and in the Sky Sport app, while the other NBA games that night needed a paid Sky/WOW subscription. A Sky Sport URL is a `directLink` only when an official Sky Sport page, article or stream listing states for that exact game (matching teams and date) that it is free/kostenlos and needs no subscription; a paid Sky/WOW game or a page with no game-specific free statement is rejected. |
| MagentaSport / MagentaTV | `magenta.tv` (free-access evidence **and** stream), `magentasport.de` (corroboration only) | One free EuroLeague game per matchday, decided **per game**; the free indication is read off the rendered `magenta.tv` page, and `magentasport.de` silence is **not** evidence against free access (changed 2026-09-29, operator). `magenta.tv` is a JS-rendered, bot-blocked SPA — Checks 6/7 need a browser-rendering backend. See `references/magenta-tv.md` |
| Courtside 1891 (FIBA) | `courtside1891.basketball` | FIBA's OTT platform and the BCL's own streaming home. **Free access is per game**: a BCL game the competition announces as free ("Watch the BCL for free") plays here without a subscription; the rest need a Courtside 1891 pass, so the free marker for *that* game is required at Check 1. Registered 2026-12-08 — the DAZN row already named this platform as the BCL free route while no source entry existed, so a legitimate `courtside1891.basketball` `directLink` failed Check 3. It is a JS-rendered SPA (a plain GET returns a 102 KB shell with no readable text), so Checks 6/7 need the Step 2.8 render ladder. |

### Tier 5: Official Club Websites (Medium Confidence)
Official websites of BBL clubs that may host live streams.

| Club | Domain | Notes |
|------|--------|-------|
| ALBA BERLIN | `albaberlin.de` | ✅ Tier 5 |
| BMA365 Bamberg Baskets | `bamberg.basketball` | ✅ Tier 5 — corrected 2026-11-27: bamberg-baskets.de is a fan site ("Stammtisch Bamberg Baskets") and fails the TLS handshake, while `bamberg.basketball` serves the club ("Bamberg Baskets – Bamberg ist Basketball") |
| Basketball Löwen Braunschweig | `basketball-braunschweig.de` | ✅ Tier 5 |
| EWE Baskets Oldenburg | `ewe-baskets.de` | ✅ Tier 5 |
| FC Bayern München Basketball | `fcbayern.com` | ✅ Tier 5 |
| FIT/One Würzburg Baskets | `wuerzburg-baskets.de` | ✅ Tier 5 |
| MHP RIESEN Ludwigsburg | `riesen-ludwigsburg.de` | ✅ Tier 5 — corrected 2026-11-27: mhpriesen.de does not resolve; `riesen-ludwigsburg.de` serves RIESEN Ludwigsburg |
| MLP Academics Heidelberg | `mlp-academics.de` | ✅ Tier 5 — corrected 2026-11-27: academics-basketball.de does not resolve; `mlp-academics.de` serves MLP Academics Heidelberg |
| NINERS Chemnitz | `chemnitz99.de` | ✅ Tier 5 — corrected 2026-11-27: niners-chemnitz.de does not resolve; `chemnitz99.de` is the club's site, also named as the official website on the EuroCup team page |
| RASTA Vechta | `rasta-vechta.de` | ✅ Tier 5 |
| ratiopharm ulm | `ratiopharm-ulm.de` | ✅ Tier 5 |
| ROSTOCK SEAWOLVES | `seawolves.de` | ✅ Tier 5 — corrected 2026-11-27: rostock-seawolves.de fails the TLS handshake; `seawolves.de` serves the club |
| Science City Jena | `baskets-jena.de` | ✅ Tier 5 — corrected 2026-11-27: sciencecitybasketball.de does not resolve; `baskets-jena.de` serves Science City Jena |
| SKYLINERS | `skygermany.de` | ✅ Tier 5 |
| SYNTAINICS MBC | `syntainics-mbc.de` | ✅ Tier 5 — corrected 2026-11-27: mitteldeutscherbbc.de does not resolve; mitteldeutscherbc.de redirects to `syntainics-mbc.de`, the club's current site |
| Telekom Baskets Bonn | `telekom-baskets-bonn.de` | ✅ Tier 5 — domain corrected 2026-11-27: telekom-baskets.de answers with a certificate whose hostname does not match, while `telekom-baskets-bonn.de` serves the club site over TLS |
| Veolia Towers Hamburg | `hamburgtowers.de` | ✅ Tier 5 — corrected 2026-11-27: towers-hamburg.de does not resolve; `hamburgtowers.de` serves Veolia Towers Hamburg |
| VET-CONCEPT Gladiators Trier | `gladiators-trier.de` | ✅ Tier 5 |

### Tier 6: Official YouTube Channels (Medium Confidence)
Official league, federation, club and approved community channels. An approved channel is not proof that every broadcast is free; check each stream for paywall, membership or login requirements.
Two operator-approved community channels carry local and regional amateur basketball.

| Channel | Handle / URL | Notes |
|---------|--------------|-------|
| FIBA (official) | `youtube.com/@fiba` | ✅ ONLY valid FIBA handle |
| DBB - Deutscher Basketball Bund | `youtube.com/user/TheDBBTV`, `youtube.com/@dbb_basketball` | ✅ Only accepted `/user/` URL; `@dbb_basketball` (`UC0ujQTcvbRIYHvOegGmBW4g`) is DBB-TV's current handle. Carries DBB youth and 3x3 events, so the league is not inferred from the channel. Added from calendar links 2027-01-01. |
| Basketball Bundesliga | `youtube.com/@basketballbundesliga` | ✅ Verified 2026-09-17 — channel "easyCredit Basketball Bundesliga". The old `@bbl_basketball` returns 404 |
| EuroLeague | `youtube.com/@EuroLeague` | Verify |
| ALBA Berlin | Via `albaberlin.de` social links | Verify |
| FC Bayern Basketball | Via `fcbayern.com` social links | Verify |
| Tampa 2 Films (community) | `youtube.com/@tampa2films` | ✅ Verified live 2026-10-10 — Berlin amateur-sport channel, free. Carries local basketball (DBBL-Pokal, Landesliga, 3x3) alongside other local sport, so a stream is evidence only for the game it actually carries. Added at the operator’s request. |
| Dyn Basketball | `youtube.com/@dynbasketball` | ✅ Verified 2026-12-08 — channel `UCCZUPWzG8DALMNwAVy5OEZQ`. Mostly highlights, but it carries individual DBBL-Pokal games live and free; the league's 04.12.2026 post names it: *"Panthers gegen Nördlingen und ALBA gegen Herne laufen live und kostenlos bei @dynbasketball auf YouTube"*. Sampled `8TaPUYDswGE` (ALBA Berlin - Herner TC) is a real live broadcast (`isLiveContent=true`, 7355 s). Its BBL output is highlights only, and the paid Dyn service behind `dyn.sport` is never the `directLink`. |
| AYCORP Sports (regional US high-school/tournament) | `youtube.com/@aycorpsports` | ✅ Verified live 2026-12-28 at the operator's request — channel `UCpJXOJYrJhXzgGcjL9Qdeiw`. Public YouTube live broadcasts of US high-school and Christmas-tournament games (2 live + 2 upcoming at verification: Bloomfield and Southeast Missourian Christmas Tournaments). Free public YouTube, but **not a German league**, so the usual per-game rules still apply: confirm the stream is live/upcoming, is basketball, and passes all seven checks; a title alone is not evidence. Tournament-day blocks such as `DAY 2 (Games 1-4)` name no single pairing and cannot become one calendar event; only a broadcast whose title names two teams is eligible. | ✅ Verified 2026-12-08 — channel `UC7loohQBA9w0eDVeJ2I1cfw`, "Toyota DBBL - Damen Basketball Bundesligen". The league's post of 04.12.2026 states *"Alle Spiele live und kostenlos auf dem offiziellen YouTube-Kanal der Toyota DBBL"*; sampled `qRMvBvp0d_A` (4. Pokalrunde: WINGS Leverkusen vs. TK Hannover Luchse) is a real live broadcast (`isLiveContent=true`, 8397 s). **Free per game and per competition**: the same channel publishes 2. DBBL games as *re-lives* (rejected by the live-only gate) and the Pokal **draw** (rejected by the non-game gate). 1. DBBL league games remain paid. |
| ENBL (European North Basketball League) | `youtube.com/@ENBLeague` | ✅ Verified live 2026-11-11 — official league channel; **every** game streams live free on YouTube ("Catch the action LIVE on YouTube"), per-game schedule at `enbleague.eu/schedule` names the watch URL. A stream is evidence only for the game it actually carries. |
| LBA Serie A (Italy) | `youtube.com/@legabasket` | ✅ Verified live 2026-11-11 — official league channel streams **full Serie A games** live free (e.g. Virtus Bologna vs Verona 09.11.2026, public 2h14 full game; GameDay 7 Milano-Trentino and Reggio Emilia-Venezia; GameDay 6 Cantù-Milano). Streams appear ~1–3 days before tip, so a quiet Live search is not evidence of no coverage. Poll both the channel RSS feed and `/streams` tab for live and upcoming broadcasts. The known broadcast locator `https://www.youtube.com/live/oh4HpiwOPsQ?is=qGwNcBZBTlDpU2CY` is a revalidation seed only; it must be rechecked for current live/upcoming status on every run. `legabasket.it` itself stays Tier 7 evidence-only. |
| PGE Basket Liga (Poland) | `youtube.com/@basketliga` | ✅ Verified 2026-11-13 — official Polska Liga Koszykówki channel. For 2026/27, usually four games per round are free on YouTube; the official schedule identifies the selected games and the others air on Polsat. **Selected games only**: confirm the exact fixture is marked YouTube and independently verify its live/upcoming broadcast. Poll the channel RSS feed and `/streams` tab for upcoming as well as live broadcasts. Former competition name: ORLEN Basket Liga. |
| East Asia Super League (EASL) | `youtube.com/@EastAsiaSuperLeague` | ✅ Official 2026/27 channel. YouTube live streams available globally except Japan, Mongolia, Philippines, Hong Kong SAR, Indonesia, Australia and New Zealand. Germany is not on the published exclusion list; verify the individual game page and actual public live/upcoming stream. |
| EuroLeague Women | `youtube.com/@EuroLeagueWomen` | ✅ Official channel (`UChsN13M_uLLQQ8lFewoXxzA`). All 2026/27 games live/on demand except fixtures geo-blocked in the viewer's territory. Check FIBA's current where-to-watch page and the individual game page for Germany before accepting. |
| FIBA 3x3 | `youtube.com/@fiba3x3` | ✅ Official FIBA 3x3 channel (`UC7LpyJP5fupiJu2CdzRQheg`, "FIBA3x3 - The 3x3 Basketball Channel"). Added 2027-01-01 from calendar links. Verify each broadcast is a live/upcoming game and free; event blocks that do not name two teams stay rejected. |
| B.LEAGUE International | `youtube.com/@b.leagueinternational` | ✅ Official B.LEAGUE International channel (`UCx4M7pOU3Yhq9VAxmEbe1Vg`, "B.LEAGUE INTERNATIONAL (Official)"). Added 2027-01-01 from calendar links. Verify each game's live/upcoming status, free access and Germany availability. |
| Super League Basketball | `youtube.com/@SuperLeagueBasketballM` | ✅ Official channel (`UCAsCfBvGdjAxOzqGOcCxkzg`, "Super League Basketball"). Calendar links mark selected games as "SLB / DAZN Free & YouTube"; added 2027-01-01. Verify each fixture is free and live/upcoming. |
| WNBL | `youtube.com/@wnbl` | ✅ Official WNBL channel (`UCBvJAIEjr5xjoG6uCHicGFA`, "WNBL"). Added 2027-01-01 from a calendar link. Verify each game is free, live/upcoming and not geo-blocked in Germany. |
| FRB TV (Romania) | `youtube.com/@romania.basketball` | ✅ Romanian Basketball Federation channel (`UCZDhK7aWMpa7SC5VufduE2Q`, "FRB TV"). Added 2027-01-01 from a calendar link. Carries men's league, women's league and cup games, so the competition is checked per game; verify each game is free and live/upcoming. |
| TEAM Ehingen Urspring | `youtube.com/@teamehingenurspring` | ✅ Club channel (`UCKIo14vkTCVedOfRhmawW-A`, "TEAM EHINGEN URSPRUNG"). Added 2027-01-01 from calendar Regionalliga links. Per-game free/live confirmation still applies. |
| DTV Basketball Köln | `youtube.com/@DTVBasketballKoeln` | ✅ Club channel (`UCTYnK1rV2CWtfyVPxJSnx_w`, "DTV Basketball Köln"). Added 2027-01-01 from a calendar Regionalliga link. Per-game confirmation applies. |
| Heilbronn REDS | `youtube.com/@HeilbronnREDS` | ✅ Club channel (`UC_RLwmdyALQeseX6fjz425Q`, "Heilbronn REDS"). Added 2027-01-01 from a calendar Regionalliga BW link. Per-game confirmation applies. |
| PKF Titans Stuttgart | `youtube.com/@pkf_titans_stuttgart` | ✅ Club channel (`UC3t_eyXZi5CrgEpjwzaJe4A`, "PKF TITANS STUTTGART"). Added 2027-01-01 from a calendar Regionalliga link. Per-game confirmation applies. |
| SPORT BILD Alles außer Fußball | `youtube.com/@sportbild-allesausserfussball` | ✅ Multi-sport channel (`UC3DNXmROomKGWEmnD6H8dwQ`). Added 2027-01-01 from a calendar link to the 1. BBL Finale 2026. Free-to-air BBL games can appear here, but free access and league are checked per game. |
| WELT | `youtube.com/@WELTVideoTV` | ✅ General news/sports channel (`UCZMsvbAhhRblVGXmEXW8TSA`, also linked as `/channel/UCZMsvbAhhRblVGXmEXW8TSA`). Added 2027-01-01 from a calendar link to a 2025 BBL game. Multi-sport; confirm the league and free access per game. |
| Sky Sport DE | `youtube.com/@SkySportDE` | ✅ Verified 2026-12-25 — official Sky Sport Germany channel (`UCuOwl-VgqBHOzR8hWnonBcA`). Carries other Sky sports too, so Check 4 still applies. **Free access is per game**: the 25.12.2026 NBA Christmas Game `LIVE 🔴 NBA Christmas Game 🏀🎄 San Antonio Spurs @ New York Knicks` (`watch?v=-g55yXOdkpk`, stream from 17:55 CET, tip-off 18:00 CET; `scheduled_start` 2026-12-25T16:55:00+00:00) was announced free on `skysport.de` and the Sky Sport app without a subscription, while the other NBA Christmas games that night were paid on Sky/WOW. Accept a stream only with a game-specific free announcement matching teams and date; a paid Sky game is rejected. |

### Tier 7: European Domestic Leagues (evidence only — never a `directLink`)

Official top-division league sites, one per country, for fixture and announcement
evidence. **Their domestic streams are paid or geo-restricted in Germany**, so
none of these can ever be a `directLink`; a link with no explicit free marker
fails Check 1. Verified live 2026-10-05 — several answer 403/connection-reset to
datacenter IPs (`lnb.fr`, `bsl.org.tr`), the documented runner-IP class, so an
unreachable host is a transport fact, not evidence against a game.

| Country | League | Domains | Notes |
|---------|--------|---------|-------|
| Spain | Liga ACB (Endesa) | `acb.com` | Evidence only |
| Italy | LBA Serie A | `legabasket.it` | Evidence only |
| France | LNB Pro A | `lnb.fr` | Evidence only; WAF-blocked from datacenter IPs |
| Adriatic | ABA League | `aba-liga.com` | Evidence only |
| Greece | Stoiximan Basket League | `esake.gr` | Evidence only |
| Türkiye | BSL | `bsl.org.tr` | Evidence only; connection reset from datacenter IPs |
| Russia/East | VTB United League | `vtb-league.com` | Evidence only |
| Belgium/Netherlands | BNXT League | `bnxtleague.com` | Evidence only |
| Austria | win2day Basketball Superliga | `basketball.at` | Evidence only; free-to-air ORF listings are outside this registry's German scope |
| Switzerland | Swiss Basketball League | `swiss.basketball` | Evidence only |
| Poland | Orlen Basket Liga | `plk.pl` | Evidence only |

### Basketball Champions League (BCL) — Selected Games Only

`championsleague.basketball` is an approved Tier 1 source, but **free access is
per-game, not per-source**. Some BCL games are free, others require a
broadcaster subscription. Never treat "it is on the official BCL site" as free
access.

Mandatory triple check for every BCL game:

1. **Site** — `championsleague.basketball` game page for a free marker
   (`free`, `kostenlos`, `watch free`, `Live auf … kostenlos`).
2. **X/Twitter** — `x.com/BasketballCL` (official handle `@BasketballCL`) for the
   per-game free announcement.
3. **Facebook** — `facebook.com/BasketballCL` (page: *Basketball Champions
   League*) for the same announcement.

A BCL game is **only** accepted when at least one of the three shows the free
marker **for that specific game** (matching teams, matching date). A BCL page
that only links to official broadcast partners is a **link-out, not a stream** →
REJECT at Check 1 unless the partner stream itself independently passes all 7
checks.

## Social Media as Validation Sources (always check)

Official social accounts are **validation evidence for Check 1 (free access)**,
never standalone stream sources. A social post can confirm that a specific game
is free; it can never be the `directLink`.

| Account | Domain | Used to validate |
|---------|--------|------------------|
| `@BasketballCL` | `x.com/BasketballCL` | BCL free-game announcements (mandatory per game) |
| Basketball Champions League | `facebook.com/BasketballCL` | BCL free-game announcements (mandatory per game) |
| `@MagentaSport` | `x.com/MagentaSport` | MagentaSport free-game announcements — **corroboration only** since 2026-09-29 |
| MagentaSport | `facebook.com/MagentaSport` | MagentaSport free-game announcements — **corroboration only** since 2026-09-29 |
| `@EuroLeague` | `x.com/EuroLeague` | EuroLeague broadcaster/timing confirmations |
| `@easyCreditBBL` | `x.com/easyCreditBBL` | BBL schedule/broadcast confirmations. Verified 2026-09-17 and linked from the league's own homepage; `x.com/BBLofficial` is a 404 |
| Basketball Bundesliga | `facebook.com/BBLofficial` | **Unverifiable by probe**: facebook.com answers HTTP 400 to any non-browser user agent, so check by hand |

The machine-readable mirror of this table lives in `config/sources.json`.

## YouTube URL Rules (STRICT)

| Pattern | Status | Reason |
|---------|--------|--------|
| `youtube.com/@handle/live` | ✅ PREFERRED | Direct live URL |
| `youtube.com/live/<id>` | ✅ ACCEPTED | Live broadcast permalink |
| `youtube.com/watch?v=<id>` | ✅ ACCEPTED | Only when `liveBroadcastContent` is `live`/`upcoming` |
| `youtube.com/@handle` | ⛔ NOT A STREAM LINK | A channel page, not a broadcast. Resolve it to the live/upcoming item it lists (`/@handle/live`, `/live/<id>` or `/watch?v=<id>`); `scripts/youtube_live.py` rejects the bare handle, and Check 7 cannot pass on a channel page |
| `youtube.com/user/TheDBBTV` | ✅ SOURCE / ⛔ STREAM LINK | The only approved legacy `/user/` URL, and it is a channel page: the live gate rejects every `/user/` shape, so a DBB TV live stream is stored as `youtube.com/watch?v=<id>` |
| `youtube.com/@FIBAWorld` | ❌ REJECTED | NOT a valid YouTube channel |
| `youtube.com/user/[other]` | ❌ REJECTED | Only TheDBBTV is approved |
| `youtube.com/channel/UC...` | ❌ REJECTED | Not direct live streams |
| `youtube.com/playlist?…`, `/results?…`, `/shorts/…` | ❌ REJECTED | Not direct live streams |

**Live-only + future-only:** a YouTube result must be a real upcoming broadcast with a start time after now, or be live now; reject VODs, replays, highlights and ended broadcasts.
**Game-only:** a live broadcast must be a *match*. Press conferences, draws, interviews, previews, training sessions and watch-alongs are rejected by `scripts/game_content.py` before Check 1 — an approved channel publishes them too.
Discover YouTube streams only through YouTube's Live filter (sp=EgJAAQ%3D%3D), then gate every result with scripts/youtube_live.py. The daily runtime fetches the prebuilt URLs in config/youtube-live-queries.json. Generic web search results are not YouTube stream evidence.
See references/youtube-live-search.md for the full contract.
## Search Order Rationale

The tier system prioritizes sources based on:

1. **Authority**: Official league/federation sites (Tier 1) are the most authoritative
2. **Reliability**: National broadcasters (Tier 2) have high reliability for official content
3. **Coverage**: Regional broadcasters (Tier 3) cover specific regions
4. **Accessibility**: Streaming platforms (Tier 4) carry official content but may have access restrictions
5. **Specificity**: Club websites (Tier 5) provide team-specific content
6. **Verification**: YouTube channels (Tier 6) require careful URL validation

**Search Strategy**: When searching for streams, always follow the tier order. If a stream is confirmed from a Tier 1 source, there's no need to search lower tiers for the same event. This reduces API calls and improves efficiency.

## Explicitly Excluded Sources

| Source | Reason |
|--------|--------|
| Sky Sport paid subscription content | Paid subscription; Sky Sport is an approved source **only** for games its own page or stream listing states are free to watch (for example the 25.12.2026 NBA Christmas game on `@SkySportDE` and `skysport.de`). A paid Sky/WOW game is rejected even though Sky Sport is per-game approved. |
| DAZN paid subscription content | Paid. DAZN is an approved source **only** for games its own page states are free to watch (e.g. BCL via Courtside 1891); a paid DAZN game is rejected even though `dazn.com` is on the allow-list. See the DAZN row of the approved tiers. |
| Sport1+ | Paid |
| Amazon Prime (general) | Paid (Dyn Sport Mix free tier only) |
| ProA on Sporteurope.TV (2026/27) | Paid — official season passes and pay-per-view are required. NBBL/JBBL remain free. ProB is free only with the official `Nur Gratis` + `Basketball` selection and Scrim page verification as `UPCOMING`/`LIVE` for that exact game; a ProB candidate without it is excluded. |
| Pirate/aggregator sites | Unofficial |
| Third-party stream sites | Unofficial |
| EuroLeague TV (`euroleague.tv`) | Paid subscription (day/monthly/annual passes); every EuroLeague and BKT EuroCup stream there sits behind one. Free EuroLeague games stay on MagentaSport (one per round) and the approved YouTube channels. Verified 2026-11-27 against `euroleague.tv/signup`. |
| FIBA TV (`fibatv.com`, `secure.fibatv.com`) | Paid subscription/VOD; live and replay pages answer "You must be a subscriber". FIBA's free schedule and announcement evidence stays on `fiba.basketball`. Verified 2026-11-27 against `fibatv.com/live`. |
| Fubo TV (`fubo.tv`) | Paid subscription; every live-TV plan bills monthly (from $63.99/mo). Verified 2026-11-27 against `fubo.tv/welcome/plans`. |
| FloHoops (`flohoops.com`) | Paid FloSports subscription; exclusive live basketball is subscriber-only. Verified 2026-11-27 against `flohoops.com/signup`. |
| YouTube TV (`tv.youtube.com`) | Paid live-TV membership (main plan $82.99/mo). The approved YouTube source is a channel handle on `youtube.com`, never this host. Verified 2026-11-27 against `tv.youtube.com/learn/explore-plans`. |
| Foxtel (`foxtel.com.au`) | Paid pay-TV and streaming bundles (from $83/mo). Verified 2026-11-27 against `foxtel.com.au/shop.html`. |
| Kayo Sports (`kayosports.com.au`) | Paid subscription ($29.99 Standard / $45.99 Premium per month). Verified 2026-11-27 against the Kayo help page. |
| beIN SPORTS (`beinsports.com`) | Paid CONNECT subscription (AU$16.99/mo or AU$169.99/yr); the free part of the site is highlights, not live games. Verified 2026-11-27. |
| NFHS Network (`nfhsnetwork.com`) | Paid subscription ($6.67–$8.33/mo). Verified 2026-11-27 against `nfhsnetwork.com/subscribe`. |
| BallerTV (`ballertv.com`) | Paid subscription ($44.85 per quarter, Bronze). Verified 2026-11-27 against the BallerTV pricing help page. |
| Fanseat (`fanseat.com`) | Paid subscription (€14.99/mo for all live streams). Verified 2026-11-27 against `fanseat.com/subscribe`. |
| Social media accounts as stream sources | Validation only — never a `directLink` |

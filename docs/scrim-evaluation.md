# Scrim as an isolated discovery renderer — evaluation record (issue #104)

Status: **GO for isolated discovery only.** Scrim is pinned at **0.3.0** and is
used by `scripts/sporteurope_evidence.py` through `scripts/scrim_sandbox.py`.
It is not a default render-ladder rung, it is not a media player, and a Scrim
result is never stream proof.

This document records the original hold, what changed in 0.3.0, and the exact
boundary the production use relies on.

## What Scrim is

[d-oit/scrim](https://github.com/d-oit/scrim) (originally `strelov1/scrim`) is a
minimal MIT-licensed headless browser: DOM extraction and JavaScript execution,
no layout, no paint, **no media playback, no DRM, no canvas/WebGL, no
media-network inspection**. This repository pins the reviewed commit
`2c61e8d87769eb45c9a08dfb6d8b7786539debb9` and requires the built binary to
report `scrim 0.3.0`; a different version is refused, never silently used.

`scripts/install_scrim.py` owns acquisition: it downloads the codeload archive
for that commit, verifies its SHA-256 **before extraction**, rejects absolute
paths, `..` components and unsafe links, builds with `cargo build --release
--locked`, and checks the binary's own `--version`.

## Why 0.1.1 was held

The original review found that Scrim created its own `ureq::Agent` instances and
performed every navigation, redirect, prefetch and subresource request itself,
with no documented proxy configuration or fail-closed request-policy hook. The
top-level URL could be SSRF-checked, but subresource requests could not. That is
why 0.1.1 was `opt_in = True`, absent from every default/host ladder, and
refused unless `SCRIM_ENABLE=1`.

A Scrim result without validated stream evidence was also classified
`no-evidence` by `attempt_state()`; the hold never let it become a discovered
stream.

## What 0.3.0 changed

Scrim 0.3.0 honours `SCRIM_PROXY` for the document **and every subresource
request**. `SCRIM_REQUIRE_PROXY=1` makes a missing proxy a refusal rather than a
silent direct connection.

That is the transport half. The README is explicit that the caller must still
block direct egress. `scripts/scrim_sandbox.py` supplies that half:

1. One fresh `unshare -Urn` network namespace per URL, with only loopback;
2. a host-side HTTP `CONNECT` proxy on a Unix socket that resolves the target,
   refuses any non-public address (loopback, private, link-local, reserved,
   multicast, unspecified) and any port other than 80/443;
3. a loopback TCP forwarder inside the namespace, so Scrim reaches only the
   policy proxy over `SCRIM_PROXY`;
4. `SCRIM_ENABLE=1`, `SCRIM_REQUIRE_PROXY=1`, stdin closed, a least-privilege
   environment, a hard timeout, and a result that is accepted only when Scrim
   exits 0 and produced a readable page.

The parent still applies `ssrf_guard_reason()` to the top-level URL before it
starts a namespace; the proxy re-checks every resulting `CONNECT` target. A
sandbox that cannot start, a proxy denial, a navigation failure, a missing page
title or a missing marker is a **failed row**, never a pass.

The pinned 0.3.0 still exits **0** on a failed navigation: it prints
`Navigation failed: …` as page content (d-oit/scrim#11, fixed by the still-open
PR d-oit/scrim#12). `scrim_sandbox.py` therefore does not trust exit 0 alone —
it scans the returned document for that diagnostic and marks the row
`navigation_failed`. Keep that check when the pin moves; it is defence in depth,
not a workaround to remove.

## What Scrim is allowed to claim

`scripts/sporteurope_evidence.py` uses Scrim for the public
`https://sporteurope.tv/livestreams` filter **Nur Gratis + Basketball**. Its
API-side predicates are `monetizations == []` and
`profile.sport_type.slug == "basketball"`. Scrim renders each selected event
page and accepts it only when:

- the visible `<title>` names the event;
- the page still carries a Basketball marker;
- the page carries a media marker (`Video-Livestream`, `<video`, `.m3u8`,
  `.mpd`, or a schema.org `VideoObject`).

That establishes the event page and its title/label. It does **not** establish
that a player will start, that DRM or geo rules allow playback, or that the
broadcast is live at the event's start. Those remain the normal Check 1-7
judgements, and the evidence file says so in its own `note`.

The runtime consumes this as same-run phase-0 evidence:
`.tmp/phase0-evidence.json` → `sporteurope.games`. It never writes a calendar
event itself; the existing planner and write gate remain the only write path.

## What was measured

Local check on **2026-12-28**, against the live listing:

- the UI filter **Nur Gratis + Basketball** returned **59** free Basketball
  cards;
- the 58 stored cards from the same check were rendered through the sandbox:
  **58/58** Scrim runs exited 0 and exposed the expected event page title;
- 56 of those pages carried the explicit `Video-Livestream` marker and two
  carried a schema.org `VideoObject`; the `VideoObject` form was then added to
  the accepted media markers;
- a 10-day runtime-shaped evidence run produced **14 verified, 0 failed**
  events, with **0 proxy denials** (155 allow decisions).

The original 0.1.1 matrix in `docs/scrim-benchmark-results.json` is retained as
a historical measurement. Its `vite-dynamic-import` limitation is still real:
Vite-built SPAs may serve only their shell, and a shell is correctly classified
as no evidence.

## Decision rule and current decision

Scrim may be used on the automatic path only for the narrow, observed purpose
above, and the conditions are non-negotiable:

1. the binary is pinned and digest-checked;
2. it runs only inside the sandbox/proxy shape, with no direct egress;
3. its output is discovery evidence, never stream proof;
4. a failed render removes that row from the evidence, rather than being
   repaired into a candidate.

Decision: **GO for isolated discovery**, **NO-GO for media proof or a default
ladder rung**. Re-evaluate if Scrim starts playing media, if the proxy contract
changes, or if the Sporteurope page shape makes the title/Basketball/media
markers stop discriminating.

# Scrim as an experimental renderer — evaluation record (issue #104)

Status: **HELD — no-go for the production ladder.** Scrim stays an opt-in,
off-by-default diagnostic rung. This document records why, what was measured,
and what would have to change for a different decision.

## What Scrim is

[strelov1/scrim](https://github.com/strelov1/scrim) is a minimal MIT-licensed
headless browser: DOM extraction and JavaScript execution (QuickJS/V8), no
layout, no paint, **no media playback, no DRM, no canvas/WebGL, no
media-network inspection**. Pinned here at **v0.1.1** (`SCRIM_PINNED_VERSION`
in `scripts/render_ladder.py`); a different `scrim --version` is a reported
skip, never a silent upgrade.

## The hold (do not lift without reading this)

Scrim creates its own `ureq::Agent` instances and performs **all** navigation,
redirect, prefetch and subresource requests itself. There is no documented
proxy configuration and no fail-closed request-policy hook. The review in
do-web-doc-resolver #718 found no way to force every outbound connection
through an SSRF-aware egress proxy with no direct-network bypass.

Consequences, all enforced in code:

- `ScrimRung` is `opt_in = True` and appears in **no** default or host ladder
  (`DEFAULT_LADDER`, `HOST_LADDERS` are untouched; pinned by tests).
- The rung refuses to run unless `SCRIM_ENABLE=1` — an explicit acceptance of
  the unproven egress boundary. Without it the attempt is a reported `skipped`
  and the ladder climbs on, so the hold can never break other rungs.
- The top-level URL passes an SSRF guard (`ssrf_guard_reason`): http(s) only,
  and every resolved address must be public — loopback, private, link-local
  (which covers cloud metadata endpoints), reserved, multicast and unspecified
  addresses are refused. Loopback is admitted only behind
  `SCRIM_ALLOW_LOCAL=1`, which `scripts/scrim_benchmark.py` sets for its
  fixture rows and nothing else. **This guard covers the top-level URL only;
  it proves nothing about subresource requests** — that is exactly why the
  hold exists.
- The scrim process is launched as an argv list (no shell, so page-controlled
  strings are never interpolated), with `stdin` closed, a least-privilege
  environment (only process plumbing such as `PATH`/`TMPDIR` — no credential
  or proxy variables), a hard per-attempt timeout that kills the process, and
  a 2,000,000-character output cap that is reported as part of the error.

## What was measured

The repeatable harness is `scripts/scrim_benchmark.py`; its fixture pages live
in `tests/fixtures/scrim/` (hand-authored inputs, served loopback-only). It
implements the issue's test matrix and records per row: URL, retrieval
timestamp, renderer version, final URL, status, elapsed time, extracted
titles, text size, game-anchor verdict, and the verdict of the existing
evidence validator (`FetchResult.has_stream_evidence()`), in one JSON
document (`--json`, optionally `--out FILE`).

Gates: with no environment set the harness performs **no network request** and
records every row `held`. With `SCRIM_ENABLE=1` the loopback fixture rows run.
The live rows additionally require `SCRIM_BENCHMARK_ALLOW_LIVE=1` and may only
be set inside an SSRF-isolated runner — per the hold they were **not** run for
this record; MagentaTV/YouTube comparison against Patchright therefore remains
open.

Recorded run (`docs/scrim-benchmark-results.json`, scrim 0.1.1, built from the
pinned tag, loopback fixture rows only):

| Row | Result | Elapsed |
|---|---|---|
| `server-rendered-fixture` | `evidence` — full media + live-state conjunction extracted, game anchor matched | 26 ms |
| `spa-hydration` (module-script hydration) | `evidence` — hydration executed, evidence extracted, anchor matched | 26 ms |
| `vite-dynamic-import` | `ok-no-evidence` — the documented limitation (dynamic `import()` from a classic inline script fails to resolve) confirmed: the page stays an SSR shell | 22 ms |
| 4 live rows | `held` — not run outside an isolated runner | — |

Interpretation: on pages it can hydrate, Scrim extracts exactly what the
existing validator needs, fast and cheap (a process launch per fetch, no
browser). The Vite-style limitation is real and material — Vite-built SPAs
(SvelteKit, Astro) would serve their shell only, which the validator correctly
classifies as **no evidence**, never a stream.

## Decision rule and current decision

Per the issue, Scrim may enter a default host-specific ladder only if it
extracts the required evidence on relevant pages, meets or beats the current
renderer path's evidence-validation success rate, improves latency or resource
use, and does not weaken source validation. **None of that can be evaluated
while the live rows are unrunnable**: the deciding rows (MagentaTV SPA vs
Patchright) are exactly the ones the hold forbids.

Decision: **no-go** — keep `scrim` opt-in and held; it is available as a
diagnostic renderer for isolated environments only. Re-evaluate when:

1. scrim grows a documented proxy/request-policy hook (or an isolated runner
   is proven to intercept all of its egress), lifting the hold; then
2. a full run of `scripts/scrim_benchmark.py` (including live rows) shows
   extraction on the MagentaTV pages that Patchright handles, at a latency or
   resource advantage, with the evidence validator unchanged.

A Scrim result without validated stream evidence is classified `no-evidence`
by the shared `attempt_state()` — it can never become a discovered stream.

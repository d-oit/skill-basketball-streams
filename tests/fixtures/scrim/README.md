# Scrim benchmark fixtures

Hand-authored **inputs** for `scripts/scrim_benchmark.py` (issue #104): the
repeatable, offline half of the Scrim test matrix, served to the renderer from
a loopback-only HTTP server. They are not the recorded corpus (`pages/`) and
they pin nothing about the live web — they exist so the *renderer's*
extraction behaviour can be measured without touching a live source:

- `server-rendered.html` — static page carrying the full evidence conjunction
  (a `<video>`/`.m3u8` media marker and a `Jetzt live` live-state marker) with
  no JavaScript; a renderer that reads the DOM must find the evidence.
- `spa-hydration.html` — an empty shell that a **module script** hydrates with
  the same markers; measures whether the renderer executes hydration.
- `vite-dynamic-import.html` + `app.js` — the documented Scrim limitation
  (dynamic `import()` from a classic inline script fails to resolve), so the
  markers never appear and the page must stay a shell.

The team names in the titles exist so the harness can also record the game
anchor (`anchor_game`) verdict per row.

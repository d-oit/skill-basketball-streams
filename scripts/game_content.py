#!/usr/bin/env python3
"""game_content.py — a fail-open "is this a match broadcast?" pre-filter.

YouTube's Live filter returns *live broadcasts*, and `scripts/youtube_live.py`
accepts any real broadcast that starts in the future. Neither asks whether a
**game** is being played. On 2026-12-06 the official BCL channel carried six
live press conferences (`LIVE - Igokea m:tel v ALBA BERLIN - Press Conference |
#BasketballCL 2026-27`), and a sampled one (`lU3BtJGI5EI`) is a real live
broadcast with `liveBroadcastDetails` and `lengthSeconds: 0` — exactly the shape
the live gate promotes. It then clears all seven checks: free (YouTube), live,
approved channel, basketball-specific, in range, working link, player. Two teams
can be read out of the title, so `scripts/upsert_events.py` accepts it, and the
calendar gains an event for a press conference.

`scripts/relevance.py` cannot catch this: it stands down for an approved channel
by design, and a press conference on a basketball channel is not off-topic — it
is off-*format*. The DBBL channel makes the same point from the other side: it
carries Pokal games, 2. DBBL re-lives and the Pokal **draw**, so a channel is
never evidence of what a broadcast is.

This module answers the one question nothing else asks. It is a **pre-filter,
not a gate**, in the same sense as `relevance.py`:

* **It fails open.** No title, unreadable title, or a title it does not
  recognise passes. A rejected game is invisible — it is not an error, it is a
  stream nobody gets — so every rule below names something that is never a match
  broadcast.
* **It reads the title only.** Not the channel, not the page, not the payload:
  a channel carries several formats and a page carries whatever it is given.
* **It is not Check 2.** Check 2 asks whether the page is live rather than a
  replay. This asks whether the live thing is a game. Both must pass, and
  neither substitutes for the other.

Vocabulary is German-first (the calendar is German) plus the English an official
channel writes. Separators are optional because the same item is written
`Press Conference`, `Pressekonferenz` and `press-conference`.
"""
from __future__ import annotations

import re

# Items that are never a match broadcast, however live they are. Kept broad over
# the *formats* an official channel actually publishes rather than narrow over
# spellings, and deliberately missing `PK` — two letters that appear in ordinary
# words, where a word boundary does not make a substring safe.
#
# German compounds the leading boundary and the optional prefix: the DBBL writes
# `Spielzusammenfassung` and `Pokalauslosung`, not `Zusammenfassung` and
# `Auslosung`, and a rule that only knows the head noun misses the item it was
# written for. Plurals are spelled out for the same reason (`Pressekonferenzen`,
# `Auslosungen`), because the trailing boundary would otherwise reject the match.
NOT_A_GAME_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    # Talking about the game instead of playing it.
    r"press\s*-?\s*conference(?:s)?|presse\s*-?\s*konferenz(?:en)?|"
    r"konferencja\s+prasowa|konferencje\s+prasowe|"
    r"medien\s*-?\s*konferenz(?:en)?|"
    r"media\s*-?\s*day(?:s)?|medientag(?:e|en)?|interview(?:s)?|"
    r"talkrunde(?:n)?|talkshow(?:s)?|podcast(?:s)?|"
    # Ceremonies and draws.
    r"[a-zäöüß]*auslosung(?:en)?|draw\s+ceremony|the\s+draw|"
    r"award(?:s)?|[a-zäöüß]*ehrung(?:en)?|ceremon(?:y|ies)|zeremonie(?:n)?|"
    r"opening\s+ceremony|halftime\s+show|"
    # Practice and build-up.
    r"[a-zäöüß]*training(?:s)?|practice(?:s)?|preview(?:s)?|vorschau(?:en)?|"
    r"vorbericht(?:e|en)?|pre\s*-?\s*game|countdown(?:s)?|"
    r"watch\s*-?\s*along(?:s)?|reaction(?:s)?|studio(?:s)?|"
    # Edited packages.
    r"highlights?|[a-zäöüß]*zusammenfassung(?:en)?|best\s+of|top\s+plays|top\s+10"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)

# Stable prefix so the run log stays greppable and a sensor can match on it, the
# same way the 7-check ids are stable tokens.
REASON_PREFIX = "not a match broadcast"


def not_a_game_reason(title: object) -> str:
    """Empty string when the title may be a match, else a stable reason.

    Fails open on purpose: a missing or unreadable title is somebody else's
    decision to make, and this module's job is to remove formats that are never
    a game, not to take responsibility for the call.
    """
    if not isinstance(title, str):
        return ""
    text = title.strip()
    if not text:
        return ""
    match = NOT_A_GAME_RE.search(text)
    if not match:
        return ""
    return f"{REASON_PREFIX} (title names {match.group(0).strip()!r})"

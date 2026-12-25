"""German-exit observations for source approval, separate from game eligibility.

Only manually registered publisher scopes have an adapter. Regional access never
waives the ordinary free/live/official/scheduling checks. A recording contains a
bounded public provider projection, not raw pages, credentials or media URLs.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from importlib import import_module
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import parse_qs, unquote, urlsplit

# Direct CLI execution adds scripts/ to sys.path; package imports add the root.
_module_prefix = "scripts." if __package__ else ""
geo_probe = import_module(f"{_module_prefix}geo_probe")
_probes = import_module(f"{_module_prefix}source_probes")
player_response = _probes.player_response
public_metadata = _probes.public_metadata
public_projection = _probes.public_projection

ROOT = Path(__file__).resolve().parent.parent
SCOPES_PATH = ROOT / "config/source-scopes.json"
EXIT_COUNTRY_URL = "https://ipinfo.io/country"
MAX_AGE = timedelta(hours=72)
MAX_RECORDS = 50
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
HANDLE = re.compile(r"[A-Za-z0-9_.-]{1,100}")
PUBLIC_STATES = {"ok", "unavailable", "inconclusive", "mismatch"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(value) -> datetime:
    if not isinstance(value, str):
        raise ValueError("ISO timestamp required")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timezone required")
    return result


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalise_handle(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().lower()
    if "://" in text:
        try:
            parts = urlsplit(text)
        except ValueError:
            return ""
        path = [part for part in parts.path.split("/") if part]
        if (parts.scheme != "https"
                or (parts.hostname or "").lower().removeprefix("www.") != "youtube.com"
                or len(path) != 1 or not path[0].startswith("@")):
            return ""
        text = path[0]
    else:
        text = text.removeprefix("youtube.com/@")
        text = text.removeprefix("@")
        if "/" in text:
            return ""
    if not text.startswith("@") and value.strip().startswith("youtube.com/@"):
        text = "@" + text
    if not HANDLE.fullmatch(text.removeprefix("@")):
        return ""
    return text.removeprefix("@")


def video_url(url: object) -> tuple[str, str] | None:
    """Return (kind, identity) for an HTTPS YouTube watch/channel target.

    Tracking parameters do not change identity. Other providers need their own
    explicit target parser and adapter rather than a permissive generic claim.
    """
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
        _ = parts.port  # reject malformed/non-numeric ports
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password:
        return None
    if host not in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        return None
    if parts.port not in (None, 443):
        return None
    path = [unquote(part) for part in parts.path.split("/") if part]
    if host == "youtu.be":
        if len(path) == 1 and VIDEO_ID.fullmatch(path[0]):
            return "video", path[0]
        return None
    query = parse_qs(parts.query, keep_blank_values=True)
    if path == ["watch"]:
        values = query.get("v", [])
        if len(values) == 1 and VIDEO_ID.fullmatch(values[0]):
            return "video", values[0]
        return None
    if len(path) == 2 and path[0] in ("live", "shorts", "embed"):
        if VIDEO_ID.fullmatch(path[1]):
            return "video", path[1]
        return None
    if len(path) == 2 and path[0].startswith("@") and path[1] in ("live", "streams"):
        handle = normalise_handle(path[0])
        return ("channel", handle) if handle else None
    return None


def canonical_url(url: object) -> str:
    target = video_url(url)
    if target is None:
        raise ValueError("a supported HTTPS YouTube watch or channel URL is required")
    if target[0] == "video":
        return f"https://www.youtube.com/watch?v={target[1]}"
    return f"https://www.youtube.com/@{target[1]}/live"


def load_scopes(path: Path | str = SCOPES_PATH) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = raw.get("scopes") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError("source scopes must be a nonempty list")
    scopes = {}
    handles = set()
    channels = set()
    for scope in rows:
        if not isinstance(scope, dict):
            raise ValueError("each source scope must be an object")
        key = scope.get("scope_id")
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", key):
            raise ValueError("a stable lowercase scope_id is required")
        if key in scopes or not isinstance(scope.get("enabled"), bool):
            raise ValueError(f"invalid or duplicate source scope: {key}")
        if scope.get("protocol") != "youtube":
            raise ValueError(f"unsupported regional protocol: {key}")
        handle = normalise_handle(scope.get("channel_handle"))
        channel = scope.get("channel_id")
        if not handle:
            raise ValueError(f"invalid channel handle: {key}")
        if not isinstance(channel, str) or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
            raise ValueError(f"pinned channel ID required: {key}")
        try:
            canonical_url(scope.get("probe_url"))
        except ValueError as error:
            raise ValueError(f"public YouTube observation URL required: {key}") from error
        if handle in handles or channel in channels:
            raise ValueError(f"duplicate channel identity: {key}")
        handles.add(handle)
        channels.add(channel)
        scopes[key] = {**scope, "channel_handle": handle}
    return scopes


def check_publisher_registry(root: Path = ROOT) -> None:
    """Cross-check a scope against the independently maintained YouTube map."""
    scopes = load_scopes(root / "config/source-scopes.json")
    payload = json.loads((root / "config/youtube-live-queries.json").read_text(encoding="utf-8"))
    channels = payload.get("channels")
    if not isinstance(channels, list):
        raise ValueError("youtube-live-queries.json must contain a channels list")
    for row in channels:
        if not isinstance(row, dict):
            raise ValueError("YouTube publisher rows must be objects")
        handle = normalise_handle(row.get("handle"))
        related = [scope for scope in scopes.values() if scope["channel_handle"] == handle]
        if related and any(scope["channel_id"] != row.get("channel_id") for scope in related):
            raise ValueError(f"scope/publisher channel ID mismatch: {handle}")


def scope_for(scopes: dict, candidate: dict | None = None,
              source: dict | None = None) -> str | None:
    """Select a configured publisher scope, never by a platform hostname.

    Video URLs do not authenticate their publisher. They must carry the
    explicit channel binding, and the fetched player still has to match the
    independently pinned channel ID and handle.
    """
    candidate, source = candidate or {}, source or {}
    target = video_url(candidate.get("url") or candidate.get("directLink") or source.get("url"))
    if target is None:
        return None
    source_refs = [*source.get("handles", []), source.get("url", ""),
                   source.get("youtube_handle", ""), source.get("youtubeHandle", "")]
    supplied = [candidate.get("channel_handle"), candidate.get("channel"),
                source.get("youtube_handle"), source.get("youtubeHandle"),
                source.get("channel_handle"), source.get("channel"), *source_refs]
    handles = {normalise_handle(value) for value in supplied if normalise_handle(value)}
    if target[0] == "channel":
        if handles and handles != {target[1]}:
            return None
        source_name = str(source.get("name", "")).lower()
        if not (handles == {target[1]} or target[1] in source_name or any(
                target[1] == value.lower().removeprefix("@")
                for value in source_refs if isinstance(value, str))):
            return None
        handles = {target[1]}
    matches = [key for key, scope in scopes.items()
               if scope.get("enabled") and handles == {scope["channel_handle"]}]
    return matches[0] if len(matches) == 1 else None


def chosen(scopes: dict, name: str, *, enabled: bool = True) -> dict:
    scope = dict(scopes[name], scope_id=name)
    if not scope["enabled"] and enabled:
        raise ValueError(f"{name}: scope is disabled")
    return scope


def metadata(scope: dict, body: str) -> dict:
    value = public_metadata(body, scope)
    return dict(
        publisher=value.publisher, playable=value.playable,
        has_player=value.has_player, stream_live=value.stream_live,
        reason=value.reason,
    )


def expected_status(observed: dict) -> str:
    if observed["reason"] == "wrong-publisher":
        return "mismatch"
    if observed["playable"] and observed["has_player"]:
        return "ok"
    if observed["reason"] in ("provider-playback-restriction", "unavailable-in-germany"):
        return "unavailable"
    return "inconclusive"


def record(url: str, scope: dict, proxy: dict, body: str,
           response: dict | None = None) -> dict:
    """Record one response through an independently reported public exit.

    Non-German observations are useful negative experiments but fail ``gate``.
    ``proxy`` must name the exit service and its observation time; simply
    setting ``country`` alone is not an observed German exit.
    """
    if not isinstance(body, str):
        raise ValueError("a public provider response is required")
    if len(body.encode("utf-8")) > 16_000_000:
        raise ValueError("provider response exceeds the bounded capture size")
    url = canonical_url(url)
    country = str(proxy.get("country") or "").upper()
    endpoint = proxy.get("endpoint")
    checked_at = _time(proxy.get("checked_at"))
    if endpoint not in geo_probe.EXIT_COUNTRY_URLS:
        raise ValueError("an approved public exit-country service is required")
    projection = public_projection(body, scope)
    if len(projection.encode("utf-8")) > 131_072:
        raise ValueError("bounded public projection exceeds 128 KiB")
    base = {
        "status": "inconclusive", "scope_id": scope["scope_id"], "region": country,
        "url": url, "reason": "public-player-response-required",
        "public_projection": False,
    }
    if not projection:
        return base
    observed = metadata(scope, projection)
    fetched_at = (response or {}).get("time") or checked_at.isoformat()
    evidence = {
        "url": url,
        "http_code": (response or {}).get("http_code", 200),
        "fetched_at": _time(fetched_at).isoformat(),
        "observable_country": country,
        "exit": {"endpoint": endpoint, "country": country, "checked_at": checked_at.isoformat()},
        "body_sha256": _digest(projection),
        "raw_response_sha256": _digest(body),
        "raw_response_bytes": len(body.encode("utf-8")),
        "public_metadata_only": True,
    }
    return {
        **base, "status": expected_status(observed), **observed,
        "evidence": evidence, "public_projection": True,
        "public_response": projection,
    }


def assert_data(value: dict, scope: dict, body: str | None, *,
                now: datetime | None = None, candidate_url: str | None = None,
                candidate_time: str | None = None,
                fixture: bool = False) -> dict:
    """Replay every admission decision against a sanitized stored response.

    Corpus records explicitly opt into ``fixture`` replay. They cannot become
    admission evidence by renaming a synthetic scope to a configured publisher.
    """
    failure = lambda status, reason: {"ok": False, "status": status, "reason": reason}  # noqa: E731
    if value.get("fixture_kind") is not None and not fixture:
        return failure("inconclusive", "fixture-is-not-live-approval-evidence")
    if fixture and not isinstance(value.get("fixture_kind"), str):
        return failure("mismatch", "fixture-replay-requires-an-explicit-fixture-marker")
    if not scope.get("enabled"):
        return failure("not-enabled", "scope-is-disabled")
    if value.get("scope_id") != scope.get("scope_id") or value.get("status") not in PUBLIC_STATES:
        return failure("mismatch", "source-scope-or-status-mismatch")
    try:
        url = canonical_url(value.get("url"))
        proof = value.get("evidence")
        if not isinstance(proof, dict) or canonical_url(proof.get("url")) != url:
            return failure("mismatch", "recorded-url-binding-missing")
        if candidate_url is not None and canonical_url(candidate_url) != url:
            return failure("mismatch", "candidate-url-does-not-match-observation")
    except ValueError:
        return failure("mismatch", "malformed-or-unsupported-observation-url")
    if proof.get("observable_country") != "DE" or value.get("region") != "DE":
        return failure("inconclusive", "German-exit-evidence-required")
    exit_proof = proof.get("exit")
    if not isinstance(exit_proof, dict) or exit_proof.get("country") != "DE":
        return failure("inconclusive", "public-German-exit-observation-required")
    if (proof.get("public_metadata_only") is not True
            or value.get("public_projection") is not True or body is None):
        return failure("inconclusive", "verified-public-German-response-required")
    # A stored response must equal the adapter's own sanitized projection.
    if public_projection(body, scope) != body:
        return failure("mismatch", "response-is-not-the-bounded-public-projection")
    if proof.get("body_sha256") != _digest(body):
        return failure("mismatch", "recorded-response-digest-mismatch")
    if proof.get("http_code") != 200:
        return failure("inconclusive", "provider-success-response-required")
    observed = metadata(scope, body)
    expected = expected_status(observed)
    if value.get("status") != expected:
        return failure("mismatch", "observation-status-differs-from-replay")
    if any(value.get(key) != observed[key] for key in observed):
        return failure("mismatch", "public-provider-metadata-mismatch")
    if expected == "ok" and observed["publisher"] != scope["channel_id"]:
        return failure("mismatch", "channel-publisher-mismatch")
    target = video_url(url)
    player = player_response(body).get("videoDetails", {})
    if not isinstance(player, dict):
        player = {}
    if expected == "ok" and (target is None or target[0] != "video"
                             or player.get("videoId") != target[1]):
        return failure("mismatch", "response-video-does-not-match-observed-url")
    try:
        fetched = _time(proof["fetched_at"])
        exit_at = _time(exit_proof["checked_at"])
    except (KeyError, TypeError, ValueError):
        return failure("inconclusive", "invalid-observation-time-or-exit")
    if exit_proof.get("endpoint") not in geo_probe.EXIT_COUNTRY_URLS:
        return failure("inconclusive", "unknown-public-exit-service")
    current = now or _now()
    if fetched > current or exit_at > current or current - fetched > MAX_AGE or current - exit_at > MAX_AGE:
        return failure("expired", "regional-evidence-expired")
    if exit_at - fetched > timedelta(minutes=30) or fetched - exit_at > timedelta(hours=3):
        return failure("inconclusive", "exit-and-provider-observations-are-not-contemporaneous")
    if candidate_time is not None:
        try:
            validated = _time(candidate_time)
        except ValueError:
            return failure("inconclusive", "candidate-validation-time-is-invalid")
        # A daily source approval can lag its observation through the write
        # window; it must not replay evidence from an older campaign. A short
        # -5m tolerance accommodates differing public service clocks, not days.
        if (fetched - validated > timedelta(hours=12)
                or validated - fetched > timedelta(minutes=5)):
            return failure("inconclusive", "observation-does-not-cover-this-validation-run")
    if expected != "ok":
        return failure(expected, observed["reason"])
    if not observed["has_player"]:
        return failure("inconclusive", "public-playback-player-required")
    public_evidence = {key: value for key, value in proof.items()
                       if key not in ("raw_response_sha256", "raw_response_bytes")}
    return {
        "ok": True, "status": "ok", "scope_id": scope["scope_id"],
        "url": url, "publisher": observed["publisher"], "reason": observed["reason"],
        "evidence": public_evidence,
    }


def public_fetch(url: str, socks: str) -> tuple[int | None, str, str | None]:
    if not re.fullmatch(r"[a-z0-9.-]+:\d+", socks, re.I):
        raise ValueError("SOCKS endpoint must be host:numeric-port")
    try:
        result = subprocess.run(
            ["curl", "--silent", "--show-error", "--location", "--max-time", "75",
             "--connect-timeout", "15", "--max-filesize", "16000000", "--compressed",
             "--proxy", f"socks5h://{socks}", "--output", "-", "--write-out", "\n%{http_code}", url],
            capture_output=True, timeout=90, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", str(exc)
    if result.returncode:
        return None, "", result.stderr.decode("utf-8", "replace")[-500:]
    body, _, code = result.stdout.decode("utf-8", "replace").rpartition("\n")
    return int(code) if code.isdigit() else None, body, None


def observe(url: str, scope: dict, socks: str, *, http=None, budget: float = 100) -> dict:
    """Observe the exact URL and exit country through one German SOCKS proxy."""
    start = time.monotonic()
    url = canonical_url(url)
    if not socks:
        return {"status": "inconclusive", "scope_id": scope["scope_id"], "url": url,
                "region": None, "reason": "German-exit-SOCKS-required", "public_projection": False}
    if http is not None:
        country = None
        endpoint = ""
        for address in geo_probe.EXIT_COUNTRY_URLS:
            if time.monotonic() - start > min(budget, 35):
                break
            result = http(address, socks)
            if isinstance(result, dict):
                code, text = result.get("http_code"), result.get("body", "")
            else:
                code, text, _ = (*result, None)[:3]
            candidate = text.strip().upper() if code == 200 and isinstance(text, str) else ""
            if len(candidate) == 2 and candidate.isalpha():
                country, endpoint = candidate, address
                break
        if country != "DE":
            return {"status": "inconclusive", "scope_id": scope["scope_id"], "url": url,
                    "region": country, "reason": "German-exit-unproven", "public_projection": False}
        result = http(url, socks)
        if isinstance(result, dict):
            response = result
        else:
            code, body, error = (*result, None)[:3]
            response = {"http_code": code, "body": body, "reason": error}
    else:
        # The experiment covers exit confirmation and one provider request.
        if time.monotonic() - start >= budget:
            return {"status": "inconclusive", "scope_id": scope["scope_id"], "url": url,
                    "region": None, "reason": "observation-budget-exhausted", "public_projection": False}
        result = _probe_bounded(url, socks)
        if result is None:
            return {"status": "inconclusive", "scope_id": scope["scope_id"], "url": url,
                    "region": None, "reason": "German-exit-or-provider-observation-failed", "public_projection": False}
        response, country, endpoint = result
    if response.get("http_code") != 200 or not isinstance(response.get("body"), str):
        return {"status": "inconclusive", "scope_id": scope["scope_id"], "url": url,
                "region": country, "reason": "provider-response-unavailable", "public_projection": False}
    return record(url=url, scope=scope,
                  proxy={"country": country, "endpoint": endpoint, "checked_at": _now().isoformat()},
                  body=response["body"], response=response)


def _probe_bounded(url: str, socks: str):
    # geo_probe supplies the same exit confirmation used by existing reachability
    # checks and its country-service fallback. Do not let inspection change its
    # reachability verdict into playability.
    captured = {}
    def inspect(body, status, error):
        captured.update(http_code=status, body=body, reason=error)

    # The two provider-country responses and the page share this proxy. The
    # callback receives only the provider inspection, not an empty placeholder.
    # Using probe() directly also retains its bounded curl timeouts.
    # Exit endpoint is identified by the country check below, not by page text.
    fetched = []
    original_curl = geo_probe._curl

    def tracking(address, proxy):
        result = public_fetch(address, proxy) if address not in geo_probe.EXIT_COUNTRY_URLS else original_curl(address, proxy)
        if address in geo_probe.EXIT_COUNTRY_URLS:
            fetched.append((address, result))
        return result

    result = geo_probe.probe(url, socks, inspect_body=inspect, fetch=tracking)
    if result["exit_country"] != "DE":
        return None
    endpoint = next((address for address, (code, text, _) in fetched
                     if code == 200 and text.strip().upper() == "DE"), "")
    if not endpoint:
        return None
    return captured, result["exit_country"], endpoint


def read(path: Path | str | None, scope: str | None = None) -> dict:
    path = Path(path) if path else None
    book = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {"version": 1, "records": []}
    if not isinstance(book, dict) or not isinstance(book.get("records"), list):
        raise ValueError("regional catalogue must contain a records list")
    return book


def add(book: dict, observation: dict, scopes: dict, *, allow_disabled: bool = False) -> dict:
    name = observation.get("scope_id")
    selected = chosen(scopes, name, enabled=not allow_disabled)
    if observation.get("region") == "DE":
        selected_time = _time(observation["evidence"]["fetched_at"])
        replay = assert_data(observation, {**selected, "enabled": True},
                             observation.get("public_response"), now=selected_time,
                             candidate_url=observation.get("url"))
        if replay["status"] in {"mismatch", "expired", "not-enabled"}:
            raise ValueError(f"invalid regional observation: {replay['reason']}")
        if observation.get("public_projection") is not True:
            raise ValueError("not a bounded public projection")
    previous = [row for row in book.get("records", []) if isinstance(row, dict)
                and (row.get("scope_id"), row.get("url")) != (name, observation.get("url"))]
    return {"version": 1, "records": (previous + [observation])[-MAX_RECORDS:]}


def gate(catalogue: dict, scope: dict, candidate_url: str | None = None, *,
         fixture_replay: bool = False, candidate_time: str | None = None) -> dict:
    """Latest observation for this exact scope and URL decides admission.

    ``fixture_replay`` is only reachable through the approver's dry-run-only
    test flag. The default live path rejects records bearing a fixture marker.
    """
    url = canonical_url(candidate_url or scope.get("probe_url"))
    selected = next((row for row in reversed(catalogue.get("records", []))
                     if isinstance(row, dict) and row.get("scope_id") == scope.get("scope_id")
                     and row.get("url") == url), None)
    if not scope.get("enabled"):
        return {"ok": False, "status": "not-enabled", "reason": "scope-is-disabled"}
    if selected is None:
        return {"ok": False, "status": "inconclusive", "reason": "no-exact-German-observation"}
    replay_at = None
    if fixture_replay:
        try:
            replay_at = _time(selected["evidence"]["fetched_at"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "status": "inconclusive", "reason": "invalid-fixture-observation-time"}
    return assert_data(selected, scope, selected.get("public_response"), candidate_url=url,
                       now=replay_at, candidate_time=candidate_time, fixture=fixture_replay)


def candidate_rows(value) -> list[dict]:
    """Actual bounded source-learning candidates, not runtime calendar claims."""
    if isinstance(value, str):
        value = json.loads(value)
    rows = value.get("candidates") if isinstance(value, dict) else value
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)
            and row.get("status") == "quarantined" and isinstance(row.get("hits"), int)
            and row["hits"] > 0 and isinstance(row.get("examples"), list)]


def batch(path: Path, config: Path, evidence_path: Path, socks: str,
          limit: int = 5, *, observer=observe, discover=None) -> dict:
    """Bounded future-stage observation; no registry or calendar writes."""
    if not 1 <= limit <= 20:
        raise ValueError("candidate observation limit must be between 1 and 20")
    scopes = load_scopes(config)
    rows = candidate_rows(path.read_text(encoding="utf-8"))
    book = read(evidence_path)
    results = []
    used = set()

    def channel_videos(scope):
        if discover is not None:
            result = discover(scope["channel_handle"], scope["channel_id"])
        else:
            import youtube_live
            import youtube_tab
            if scope["channel_handle"] not in set(youtube_live.load_allowed_handles(ROOT)):
                return set()
            result = youtube_tab.discover(
                scope["channel_handle"], channel_id=scope["channel_id"], max_watch=0)
        return {canonical_url(video.get("url")) for video in result.get("videos", [])
                if isinstance(video, dict) and video_url(video.get("url"))}

    for row in rows:
        if len(used) >= limit:
            break
        channel_name = str(row.get("channel") or "").removeprefix("youtube.com/").lower()
        describing = {**row, "url": next(iter(row["examples"]), ""),
                      "channel_handle": channel_name if channel_name.startswith("@") else ""}
        name = scope_for(scopes, describing)
        if name is None:
            results.append({"status": "unconfigured", "channel": row.get("channel"), "domain": row.get("domain")})
            continue
        scope = scopes[name]
        if scope.get("stage") != "future-stage":
            results.append({"scope_id": name, "status": "not-enabled",
                            "reason": "scope-is-not-an-enabled-future-stage-experiment"})
            continue
        urls = list(dict.fromkeys(canonical_url(url) for url in row["examples"]
                                  if isinstance(url, str) and video_url(url)))
        if channel_name:
            urls = [url for url in urls if url in channel_videos(scope)]
        for url in urls:
            target = video_url(url)
            if target is None or (name, target) in used:
                continue
            used.add((name, target))
            observation = observer(url, chosen(scopes, name), socks)
            if observation.get("status") == "ok" and target[0] != "video":
                raise ValueError("a channel page cannot prove a public player")
            if observation.get("region") == "DE" and observation.get("public_projection"):
                book = add(book, observation, scopes)
            results.append({key: value for key, value in observation.items() if key != "public_response"})
            break  # one bounded observation per candidate
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(book, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"tested": len(used), "attempts": results,
            "note": "An observation is not calendar verification or source approval; unconfigured hosts stay unapproved."}


def observe_games(path: Path, config: Path, evidence_path: Path, socks: str,
                  limit: int = 5, *, observer=observe) -> dict:
    """Observe exact videos from the live-run source-approval handoff.

    Runtime calendar candidates and source-learning quarantine rows have
    different schemas. This input is the former: its ``directLink`` and
    explicitly supplied ``channel_handle`` are checked before any provider
    request. It never uses channel discovery to substitute another video.
    Unsupported providers and disabled/unregistered scopes remain inconclusive;
    the regional gate cannot widen their protocol support.
    """
    if not 1 <= limit <= 20:
        raise ValueError("candidate observation limit must be between 1 and 20")
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("candidates") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("runtime observation candidates must be a list")
    scopes = load_scopes(config)
    book = read(evidence_path)
    attempts = []
    observed = 0
    used = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        game_evidence = row.get("evidence")
        if (not isinstance(game_evidence, dict)
                or game_evidence.get("free_confirmed") is not True
                or game_evidence.get("live_confirmed") is not True
                or not row.get("validationTimestamp")
                or not str(row.get("sourceReference") or "").startswith("https://")):
            attempts.append({"status": "not-eligible",
                             "reason": "ordinary game evidence is incomplete"})
            continue
        direct = row.get("directLink")
        target = video_url(direct)
        if target is None or target[0] != "video":
            attempts.append({"status": "inconclusive",
                             "reason": "an exact supported public-video URL is required"})
            continue
        name = scope_for(scopes, row, row)
        if name is None:
            attempts.append({"status": "inconclusive",
                             "reason": "no enabled publisher scope/adapter"})
            continue
        url = canonical_url(direct)
        if (name, url) in used:
            continue
        if observed >= limit:
            attempts.append({"scope_id": name, "url": url,
                             "status": "inconclusive", "reason": "observation-quota-reached"})
            continue
        used.add((name, url))
        observed += 1
        observation = observer(url, chosen(scopes, name), socks)
        if observation.get("region") == "DE" and observation.get("public_projection"):
            book = add(book, observation, scopes)
        attempts.append({key: value for key, value in observation.items()
                         if key not in ("raw_response", "public_response")})
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(book, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    return {"tested": observed, "attempts": attempts,
            "note": "Only exact public metadata is retained; no registry or calendar writes."}


def approval_fixtures(root: Path = ROOT) -> int:
    """Exercise both sides of approval without a real source or network write.

    A corpus that can only produce a refusal would be the vacuous gate this
    repository forbids. The labelled positive has its own synthetic publisher,
    passes the real approval CLI at a genuinely new identity, and is dry-run
    only. The same CLI in its ordinary mode refuses that fixture. Copied configs
    make the production registry, not just the fixture input, read-only here.
    """
    import shutil
    import tempfile
    fixture = root / "tests/fixtures/regional/approval"
    book = json.loads((fixture / "synthetic-catalogue.json").read_text(encoding="utf-8"))
    scopes = load_scopes(root / "config/source-scopes.json")
    selected = book["fixture_scope"]
    assert selected["scope_id"] not in scopes
    load_scopes_data = load_scopes # keep the executed configuration check visible
    record = book["records"][0]
    assert gate(book, selected, record["url"])["reason"] == "fixture-is-not-live-approval-evidence"
    replay_at = _time(record["evidence"]["fetched_at"])
    assert gate(book, selected, record["url"], fixture_replay=True,
                candidate_time="2026-10-20T10:00:00Z")["ok"] is True
    assert assert_data(record, selected, record["public_response"],
                       now=replay_at, fixture=False)["ok"] is False
    unlabelled = dict(record)
    unlabelled.pop("fixture_kind", None)
    assert assert_data(unlabelled, selected, record["public_response"],
                       now=replay_at, fixture=True)["ok"] is False
    assert assert_data(record, selected, record["public_response"],
                       now=replay_at + timedelta(hours=73), fixture=True)["status"] == "expired"
    tampered = json.loads(json.dumps(book))
    tampered["records"][0]["public_response"] += "tampered"
    assert gate(tampered, selected, record["url"], fixture_replay=True,
                candidate_time="2026-10-20T10:00:00Z")["status"] == "mismatch"

    with tempfile.TemporaryDirectory(prefix="regional-source-replay-") as directory:
        replay_root = Path(directory)
        (replay_root / "config").mkdir()
        for name in ("sources.json", "retired-sources.json", "non-source-domains.json"):
            shutil.copy(root / "config" / name, replay_root / "config" / name)
        selected = load_scopes_data(root / "config/source-scopes.json")
        assert book["fixture_scope"]["scope_id"] not in selected
        (replay_root / "config/source-scopes.json").write_text(
            json.dumps({"scopes": [book["fixture_scope"]]}) + "\n", encoding="utf-8")
        before = (replay_root / "config/sources.json").read_bytes()
        base = [sys.executable, str(root / "scripts/approve_source.py"),
                "--root", str(replay_root), "--candidates", str(fixture / "candidates.json")]
        positive = subprocess.run(
            [*base, "--germany-evidence", str(fixture / "synthetic-catalogue.json"),
             "--dry-run", "--fixture-replay"], capture_output=True, text=True, check=False)
        assert positive.returncode == 0, positive.stderr
        assert "would approve @replaypublisher" in positive.stderr, positive.stderr
        assert (replay_root / "config/sources.json").read_bytes() == before

        refused = subprocess.run(
            [*base, "--germany-evidence", str(fixture / "synthetic-catalogue.json"),
             "--dry-run"], capture_output=True, text=True, check=False)
        assert refused.returncode == 0, refused.stderr
        assert "fixture-is-not-live-approval-evidence" in refused.stderr
        assert "would approve" not in refused.stderr

        missing = subprocess.run([*base, "--dry-run"], capture_output=True, text=True, check=False)
        assert missing.returncode == 0 and "German-exit evidence catalogue is required" in missing.stderr
        assert "would approve" not in missing.stderr
        payload = json.loads((fixture / "candidates.json").read_text(encoding="utf-8"))
        payload[0]["validationTimestamp"] = "2026-10-10T10:00:00Z"
        stale = replay_root / "stale-candidates.json"
        stale.write_text(json.dumps(payload), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(root / "scripts/approve_source.py"), "--root", str(replay_root),
             "--candidates", str(stale), "--germany-evidence",
             str(fixture / "synthetic-catalogue.json"), "--dry-run", "--fixture-replay"],
            capture_output=True, text=True, check=False)
        assert result.returncode == 0 and "observation-does-not-cover-this-validation-run" in result.stderr
        assert "would approve" not in result.stderr
        assert (replay_root / "config/sources.json").read_bytes() == before

        # All refusal variants exercise the actual CLI too. A positive fixture
        # must not become a write just because the caller chose replay mode.
        wrong_region = json.loads(json.dumps(book))
        wrong_region["records"][0]["region"] = "US"
        stale_record = json.loads(json.dumps(book))
        stale_record["records"][0]["evidence"]["fetched_at"] = "2026-10-10T10:00:00+00:00"
        refusals = (("wrong-region", wrong_region, "German-exit-evidence-required"),
                    ("stale-record", stale_record, "regional-evidence-expired"),
                    ("tampered", tampered, "response-is-not-the-bounded-public-projection"))
        for name, catalogue, reason in refusals:
            path = replay_root / f"{name}.json"
            path.write_text(json.dumps(catalogue), encoding="utf-8")
            result = subprocess.run(
                [*base, "--germany-evidence", str(path), "--dry-run", "--fixture-replay"],
                capture_output=True, text=True, check=False)
            assert result.returncode == 0 and reason in result.stderr, (name, result.stderr)
            assert "would approve" not in result.stderr, (name, result.stderr)
            assert (replay_root / "config/sources.json").read_bytes() == before
    print("OK: source-evidence: 7 real approval CLI decisions; positive replay is isolated and dry-run only")
    return 0


def tests(root: Path = ROOT) -> int:
    """Offline replay against committed sanitized provider response examples."""
    check_publisher_registry(root)
    count = 0
    for path in sorted((root / "tests/fixtures/regional").glob("*.json")):
        value = json.loads(path.read_text(encoding="utf-8"))
        scope = value["scope"]
        mode = value.get("observable")
        if mode == "provider-metadata-only":
            # This proves parsing only. No country or freshness claim is made.
            assert not any(key in value for key in ("observable_country", "exit", "fetched_at"))
            actual = metadata(scope, value["response"])
            assert actual["reason"] == value["expected_metadata_reason"]
            assert value["expected_metadata_reason"] != "public-youtube-player"
        elif mode == "bounded-replay":
            result = assert_data(value["record"], scope, value["response"],
                                 now=_time(value["checked_at"]), fixture=True)
            assert result["status"] == value["expected"], f"{path}: {result}"
        else:
            raise ValueError(f"{path}: an explicit fixture observation mode is required")
        count += 1
    assert count >= 3, "regional gate needs positive and negative replay examples"
    approval_fixtures(root)
    print(f"OK: source-evidence: publisher identities, protected production registry, "
          f"and {count} public regional examples validated")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("observe", "record", "gate", "observe-candidates", "check-fixtures"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--scope")
    parser.add_argument("--url")
    parser.add_argument("--socks")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--limit", type=int, default=5, choices=range(1, 21))
    args = parser.parse_args(argv)
    config = args.config or args.root / "config/source-scopes.json"
    try:
        if args.command == "check-fixtures":
            return tests(args.root)
        if args.command == "observe-candidates":
            if args.candidates is None or args.evidence is None:
                raise ValueError("observe-candidates requires --candidates and --evidence")
            result = observe_games(args.candidates, config, args.evidence,
                                   args.socks or "", args.limit)
        elif args.scope and args.url:
            scopes = load_scopes(config)
            if args.command == "gate":
                result = gate(read(args.evidence), chosen(scopes, args.scope), args.url)
            else:
                observation = observe(args.url, chosen(scopes, args.scope), args.socks or "")
                if args.command == "record":
                    if not args.evidence:
                        raise ValueError("record requires --evidence")
                    book = add(read(args.evidence), observation, scopes, allow_disabled=False)
                    args.evidence.parent.mkdir(parents=True, exist_ok=True)
                    args.evidence.write_text(json.dumps(book, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                # A command's stdout is the decision payload, never a provider
                # page. The replayable projection belongs only in the catalogue.
                result = {key: value for key, value in observation.items() if key != "public_response"}
        else:
            parser.error("--scope and --url are required for observe, record and gate")
            return 2  # parser.error exits; make the control flow explicit to static analysis
        print(json.dumps(result, ensure_ascii=False))
        # A bounded observation batch completed even when no observation was
        # playable: an inconclusive result is evidence, not a failed experiment.
        # Promotion remains a separate decision that requires an explicit `ok`.
        completed = args.command == "observe-candidates" or (
            args.command == "record" and result.get("status") == "ok")
        return 0 if completed or result.get("ok") is True else 2
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"FAIL: source-evidence: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

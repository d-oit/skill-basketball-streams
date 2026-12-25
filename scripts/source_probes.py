"""Parse a bounded public YouTube player response for regional evidence.

The publisher scope chooses the adapter; page text never does. No login,
membership, DRM, media URL or alternate-region access is attempted. Regional
playability and the ordinary per-game live/free checks remain separate facts.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from urllib.parse import parse_qs, urlsplit

try:
    from render_ladder import FetchResult
except ImportError:  # package import
    from scripts.render_ladder import FetchResult  # type: ignore[no-redef]


@dataclass(frozen=True)
class ProviderMetadata:
    publisher: str
    playable: bool
    has_player: bool
    stream_live: bool
    reason: str


def _object(value: object) -> dict:
    """Provider JSON is untrusted; a wrong container type is absent data."""
    return value if isinstance(value, dict) else {}


def _renderer(player: dict) -> dict:
    microformat = _object(player.get("microformat"))
    return _object(microformat.get("playerMicroformatRenderer"))


def player_response(body: str) -> dict:
    match = re.search(r"\bytInitialPlayerResponse\s*=\s*", body)
    if match is None:
        return {}
    try:
        value, _ = json.JSONDecoder().raw_decode(body[match.end():])
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def youtube_handle(body: str) -> str | None:
    """Return a consistent owner handle declared by the public player."""
    player = player_response(body)
    micro = _renderer(player)
    handles = set()
    for value in (player.get("vanityChannelUrl"), micro.get("ownerProfileUrl")):
        if not isinstance(value, str):
            continue
        try:
            parts = urlsplit(value)
        except ValueError:
            continue
        path = [part for part in parts.path.split("/") if part]
        host = (parts.hostname or "").lower()
        if (parts.scheme == "https" and host in ("youtube.com", "www.youtube.com")
                and len(path) == 1 and path[0].startswith("@")):
            handles.add(path[0].removeprefix("@").lower())
    return handles.pop() if len(handles) == 1 else None


def public_projection(body: str, scope: dict | None = None) -> str:
    """Keep public decision fields, dropping every token and media/tracking URL.

    This projection is what an observation stores. The original response is
    hashed for the recording's audit note but never written to the catalogue.
    Re-projecting it must be byte-identical, which also prevents a catalogue
    from smuggling arbitrary HTML in as allegedly public metadata.
    """
    player = player_response(body)
    if not player:
        return ""
    details = _object(player.get("videoDetails"))
    video = {key: details[key] for key in (
        "videoId", "channelId", "title", "author", "isLiveContent",
        "isUpcoming", "isLive",
    ) if isinstance(details.get(key), (str, bool))}
    status = _object(player.get("playabilityStatus"))
    micro = _renderer(player)
    countries = micro.get("availableCountries")
    micro_projection = {}
    if isinstance(countries, list):
        micro_projection["availableCountries"] = [
            value.upper() for value in countries
            if isinstance(value, str) and len(value) == 2 and value.isalpha()
        ][:260]
    if isinstance(micro.get("publishDate"), str):
        micro_projection["publishDate"] = micro["publishDate"]
    handle = youtube_handle(body)
    streaming = _object(player.get("streamingData"))
    metadata = {
        "videoDetails": video,
        "playabilityStatus": {
            "status": status.get("status") if isinstance(status.get("status"), str) else "",
            **({"reason": status["reason"][:500]}
               if isinstance(status.get("reason"), str) else {}),
        },
        # Presence/absence only: adaptive stream URLs and signatures are not kept.
        "streamingData": {
            **{key: [{}] for key in ("formats", "adaptiveFormats")
               if isinstance(streaming.get(key), list) and bool(streaming[key])},
            # Keep only the presence of the player manifest; never its signed URL.
            **({"hlsManifestUrl": True}
               if streaming.get("hlsManifestUrl") is True
               or (isinstance(streaming.get("hlsManifestUrl"), str)
                   and streaming["hlsManifestUrl"]) else {}),
        },
        **({"microformat": {"playerMicroformatRenderer": {
            **micro_projection,
            **({"ownerProfileUrl": f"https://www.youtube.com/@{handle}"} if handle else {}),
        }}} if micro_projection or handle else {}),
    }
    return "ytInitialPlayerResponse = " + json.dumps(metadata, ensure_ascii=False) + ";</script>"


def youtube_metadata(body: str, scope: dict) -> ProviderMetadata:
    player = player_response(body)
    if not player:
        return ProviderMetadata("", False, False, False, "public-player-response-required")
    details = _object(player.get("videoDetails"))
    publisher = str(details.get("channelId") or "")
    expected = str(scope.get("channel_id") or "")
    handle = youtube_handle(body)
    expected_handle = str(scope.get("channel_handle") or "").lower().removeprefix("@")
    # A wrong identity is a scope mismatch even when this video is unavailable.
    if publisher and publisher != expected:
        return ProviderMetadata(publisher, False, False, False, "wrong-publisher")
    if handle and handle != expected_handle:
        return ProviderMetadata(publisher, False, False, False, "wrong-publisher")
    playability = str(_object(player.get("playabilityStatus")).get("status") or "")
    if playability != "OK":
        # Provider errors often omit ownership. They are only a negative for
        # the exact URL, never a verdict about the whole channel or region.
        reason = "provider-playback-restriction" if playability else "provider-playability-unproven"
        return ProviderMetadata(publisher, False, False, False, reason)
    micro = _renderer(player)
    countries = micro.get("availableCountries")
    if isinstance(countries, list) and "DE" not in {str(value).upper() for value in countries}:
        return ProviderMetadata(publisher, False, False, False, "unavailable-in-germany")
    # `public_projection` carries presence only; raw media URLs are accepted
    # here solely to derive that marker, never copied into the observation.
    streaming = _object(player.get("streamingData"))
    has_player = any(
        isinstance(streaming.get(key), list) and bool(streaming[key])
        for key in ("formats", "adaptiveFormats")
    ) or bool(streaming.get("hlsManifestUrl"))
    if not publisher or publisher != expected or handle != expected_handle:
        return ProviderMetadata(publisher, False, has_player, False, "publisher-identity-unproven")
    # Reuse the product's existing conjunction rather than inventing "live"
    # from a page keyword. This does not become a prerequisite for regional
    # availability; the ordinary scheduling/live gates still decide the game.
    stream_live = FetchResult(ok=True, status=200, text=body, html=body).has_stream_evidence()
    return ProviderMetadata(publisher, True, has_player, stream_live, "public-youtube-player")


def public_metadata(body: str, scope: dict) -> ProviderMetadata:
    if scope.get("protocol") != "youtube":
        return ProviderMetadata("", False, False, False, "no-regional-protocol-adapter")
    return youtube_metadata(body, scope)


__all__ = [
    "ProviderMetadata", "player_response", "public_metadata", "public_projection",
    "youtube_handle",
]

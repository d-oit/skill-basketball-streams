"""Public provider parsing is narrower than HTTP reachability."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import source_probes as probes


def scope():
    return {"protocol": "youtube", "channel_id": "UC" + "a" * 22,
            "channel_handle": "fiba"}


def page(**changes):
    player = {
        "videoDetails": {"videoId": "abcdefghijk", "channelId": scope()["channel_id"],
                         "title": "Official game", "isLiveContent": True},
        "playabilityStatus": {"status": "OK"},
        "streamingData": {
            "formats": [{"url": "https://media.invalid/signature?secret=drop-me"}],
            "hlsManifestUrl": "https://media.invalid/manifest?secret=drop-me",
        },
        "microformat": {"playerMicroformatRenderer": {
            "ownerProfileUrl": "https://www.youtube.com/@fiba",
            "availableCountries": ["DE", "AT"], "publishDate": "2026-01-01"}},
        "responseContext": {"serviceTrackingParams": [{"value": "drop-me"}]},
    }
    player.update(changes)
    return "<html><script>ytInitialPlayerResponse = " + json.dumps(player) + ";</script></html>"


def test_http_like_page_is_not_playability():
    result = probes.public_metadata("<html>200 OK free live basketball</html>", scope())
    assert result.playable is False
    assert result.has_player is False


def test_player_assignment_spacing_and_trailing_javascript_are_supported():
    player = probes.player_response(page()).copy()
    body = "var ytInitialPlayerResponse=" + json.dumps(player) + ";window.other=1;</script>"
    assert probes.public_metadata(body, scope()).playable is True


def test_public_projection_drops_media_and_tracking_but_is_replayable():
    projection = probes.public_projection(page(), scope())
    assert "drop-me" not in projection
    assert "media.invalid" not in projection
    assert "availableCountries" in projection
    assert probes.public_projection(projection, scope()) == projection


def test_provider_country_list_and_exit_are_not_interchangeable():
    body = page()
    player = probes.player_response(body)
    player["microformat"]["playerMicroformatRenderer"]["availableCountries"] = ["US", "CA"]
    changed = "<script>ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    assert probes.public_metadata(changed, scope()).reason == "unavailable-in-germany"


def test_hls_manifest_presence_is_public_player_metadata_without_its_url():
    projection = probes.public_projection(page(), scope())
    assert '"hlsManifestUrl": true' in projection
    assert "media.invalid" not in projection
    result = probes.public_metadata(projection, scope())
    assert result.playable is True
    assert result.has_player is True
    # Regional availability and an event's live/free qualification are separate.
    assert result.stream_live in (True, False)


def test_wrong_publisher_cannot_be_promoted_by_handle_alone():
    player = probes.player_response(page())
    player["videoDetails"]["channelId"] = "UC" + "b" * 22
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    result = probes.public_metadata(body, scope())
    assert result.reason == "wrong-publisher"
    assert result.playable is False


@pytest.mark.parametrize("status", ["ERROR", "LOGIN_REQUIRED", "UNPLAYABLE"])
def test_unavailable_or_login_is_not_public_playability(status):
    player = probes.player_response(page())
    player["playabilityStatus"] = {"status": status, "reason": "Public player error"}
    player["streamingData"] = {}
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    result = probes.public_metadata(body, scope())
    assert result.playable is False
    assert result.reason == "provider-playback-restriction"


def test_weaker_playable_without_public_player_is_not_admitted():
    player = probes.player_response(page())
    del player["streamingData"]
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    result = probes.public_metadata(body, scope())
    assert result.playable is True and result.has_player is False
    assert probes.youtube_metadata(body, scope()).publisher == scope()["channel_id"]


def test_missing_or_conflicting_owner_handle_is_not_promoted_by_channel_id():
    player = probes.player_response(page())
    del player["microformat"]
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    assert probes.public_metadata(body, scope()).reason == "publisher-identity-unproven"
    player["vanityChannelUrl"] = "https://www.youtube.com/@another-official"
    player["microformat"] = {"playerMicroformatRenderer": {
        "ownerProfileUrl": "https://www.youtube.com/@fiba"}}
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    assert probes.public_metadata(body, scope()).playable is False


@pytest.mark.parametrize("field", [
    "videoDetails", "playabilityStatus", "streamingData", "microformat",
])
def test_malformed_nested_provider_objects_do_not_crash_or_admit(field):
    player = probes.player_response(page())
    player[field] = []
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    projection = probes.public_projection(body, scope())
    result = probes.public_metadata(projection, scope())
    assert not (result.playable and result.has_player)
    assert probes.public_projection(projection, scope()) == projection


def test_malformed_microformat_renderer_does_not_crash_or_admit():
    player = probes.player_response(page())
    player["microformat"]["playerMicroformatRenderer"] = []
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    projection = probes.public_projection(body, scope())
    result = probes.public_metadata(projection, scope())
    assert result.playable is False
    assert result.reason == "publisher-identity-unproven"
    assert probes.public_projection(projection, scope()) == projection


def test_oversized_public_projection_is_rejected():
    player = probes.player_response(page())
    player["videoDetails"]["title"] = "x" * 140_000
    body = "ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    with pytest.raises(ValueError, match="bounded public projection"):
        import source_evidence
        source_evidence.record(
            "https://www.youtube.com/watch?v=abcdefghijk",
            {**scope(), "scope_id": "test-scope", "enabled": True},
            {"country": "DE", "endpoint": "https://ipinfo.io/country",
             "checked_at": "2026-10-20T10:00:00Z"}, body,
        )


def test_only_explicit_adapters_are_supported():
    assert probes.public_metadata(page(), {"protocol": "generic-public-portal"}).reason == "no-regional-protocol-adapter"

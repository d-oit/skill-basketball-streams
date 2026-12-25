"""Regional source admission: replayable provider evidence, not reachability."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/approve_source.py"
sys.path.insert(0, str(ROOT / "scripts"))
import source_evidence as evidence


def scope():
    return {
        "scope_id": "official-channel", "protocol": "youtube", "enabled": True,
        "source_name": "example-official", "channel_id": "UC" + "a" * 22,
        "channel_handle": "hoopsfree",
        "probe_url": "https://www.youtube.com/watch?v=abcdefghijk",
    }


def player(status="OK", channel=None):
    channel = channel if channel is not None else "UC" + "a" * 22
    return json.dumps({
        "videoDetails": {"channelId": channel, "videoId": "abcdefghijk"},
        "microformat": {"playerMicroformatRenderer": {
            "ownerProfileUrl": "https://www.youtube.com/@hoopsfree"}},
        "playabilityStatus": {"status": status},
        "streamingData": {"formats": [{"url": ""}]},
    })


def page(status="OK", channel=None):
    return '<script>ytInitialPlayerResponse = ' + json.dumps(json.loads(player(status, channel))) + ";</script>"


def observed(body=None, region="DE", url="https://www.youtube.com/watch?v=abcdefghijk"):
    return evidence.record(url=url, scope=scope(), proxy={"country": region,
                           "endpoint": "https://ipinfo.io/country", "checked_at": evidence._now().isoformat()}, body=body or page())


@pytest.fixture
def catalogue():
    return {"version": 1, "records": [observed()]}


@pytest.fixture
def fixtures(tmp_path, catalogue):
    file = tmp_path / "regional.json"
    file.write_text(json.dumps(catalogue), encoding="utf-8")
    return file


@pytest.fixture
def source_config(tmp_path):
    file = tmp_path / "scopes.json"
    file.write_text(json.dumps({"scopes": [scope()]}), encoding="utf-8")
    return file


def test_positive_replay_passes(catalogue):
    result = evidence.gate(catalogue, scope())
    assert result["ok"] is True
    assert result["reason"] == "public-youtube-player"


def test_package_imports_do_not_require_scripts_on_sys_path():
    command = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import scripts.extract_candidates as extraction; "
        "import scripts.source_evidence as evidence; "
        "assert evidence.geo_probe.__name__ == 'scripts.geo_probe'; "
        "assert evidence.player_response.__module__ == 'scripts.source_probes'; "
        "assert extraction.video_url is evidence.video_url"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", command, str(ROOT)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_recording_requires_germany_url_and_protocol(source_config):
    scopes = evidence.load_scopes(source_config)
    chosen = evidence.chosen(scopes, "official-channel")
    assert chosen["channel_handle"] == "hoopsfree"
    broken = tmp_scope = source_config.parent / "invalid.json"
    tmp_scope.write_text(json.dumps({"scopes": [dict(scope(), protocol="unknown")]}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported regional protocol"):
        evidence.load_scopes(broken)


def test_invalid_scope_probe_url_names_scope(source_config):
    source_config.write_text(json.dumps({"scopes": [dict(
        scope(), probe_url="https://example.com/watch?v=abcdefghijk",
    )]}), encoding="utf-8")
    with pytest.raises(ValueError, match="public YouTube observation URL required: official-channel"):
        evidence.load_scopes(source_config)


def test_different_region_is_not_evidence(catalogue):
    observation = observed(region="US")
    assert evidence.assert_data(observation, scope(), observation["public_response"])["status"] == "inconclusive"


def test_unavailable_playlist_is_not_reachable_playability(catalogue):
    observation = observed(body=page("ERROR"))
    result = evidence.assert_data(observation, scope(), observation["public_response"])
    assert result["status"] == "unavailable"


def test_playable_public_metadata_is_admitted(catalogue):
    assert observed()["status"] == "ok"


def test_record_time_must_be_current_and_public(catalogue):
    stale = copy.deepcopy(observed())
    stale["evidence"]["fetched_at"] = "2020-01-01T00:00:00+00:00"
    assert evidence.assert_data(stale, scope(), stale["public_response"])["status"] == "expired"


def test_body_is_part_of_response_identity(catalogue):
    observation = observed()
    observation["public_response"] = observation["public_response"] + "changed"
    assert evidence.gate({"records": [observation]}, scope())["status"] == "mismatch"


def test_newest_scope_observation_decides(catalogue):
    catalogue["records"].append(observed(body=page("ERROR")))
    assert evidence.gate(catalogue, scope())["ok"] is False


def test_handle_without_scope_cannot_promote(tmp_path):
    config = tmp_path / "scope.json"
    config.write_text(json.dumps({"scopes": [scope()]}), encoding="utf-8")
    assert evidence.scope_for(evidence.load_scopes(config), {"url": "https://www.youtube.com/@somebodyelse/live", "channel_handle": "@somebodyelse"}) is None


def test_scopes_do_not_cross_the_publisher_boundary():
    registry = evidence.load_scopes(ROOT / "config/source-scopes.json")
    assert evidence.scope_for(registry, {"name": "official-other", "url": "https://www.youtube.com/@unrelated/live"}) is None
    assert evidence.scope_for(registry, {"url": "https://www.youtube.com/@fiba/live"}, source={}) is None
    dbbl = registry["dbbl-basketball"]
    assert dbbl["enabled"] is False
    assert dbbl["competition"] == "2. Damen Basketball Bundesliga"
    assert registry["fiba-youtube"]["channel_handle"] == "fiba"


def test_no_response_is_a_regional_refusal(catalogue):
    observation = {"status": "inconclusive", "scope_id": "official-channel", "region": None, "reason": "Tor bootstrap failed"}
    assert evidence.gate({"records": [observation]}, scope())["status"] == "inconclusive"


def test_source_configuration_needs_enabled_scope(tmp_path):
    entry = dict(scope(), enabled=False)
    file = tmp_path / "scope.json"
    file.write_text(json.dumps({"scopes": [entry]}), encoding="utf-8")
    config = evidence.load_scopes(file)
    assert evidence.gate({"records": []}, evidence.chosen(config, "official-channel", enabled=False))["status"] == "not-enabled"


def test_fixture_replays_are_files(tmp_path):
    assert evidence.tests(ROOT) == 0
    frames = sorted((ROOT / "tests/fixtures/regional").glob("*.json"))
    assert frames
    protected = (ROOT / "config/sources.json").read_bytes()
    for path in frames:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value["record"].get("fixture_kind") == "synthetic":
            assert value["expected"] == ("ok" if path.name == "synthetic-playable-germany.json" else "inconclusive")
        result = evidence.assert_data(
            value["record"], value["scope"], value["response"],
            now=evidence._time(value["checked_at"]), fixture=True,
        )
        assert result["status"] == value["expected"], path
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/approve_source.py"), "--root", str(ROOT),
         "--candidates", str(ROOT / "tests/fixtures/regional/approval/candidates.json"),
         "--germany-evidence", str(ROOT / "tests/fixtures/regional/approval/synthetic-catalogue.json"),
         "--dry-run"],
        capture_output=True, text=True, check=True,
    )
    # At the real root the unknown fixture identity has no enabled publisher
    # scope. approval_fixtures() separately installs a private synthetic scope
    # and proves that its marker itself also blocks ordinary admission.
    assert "no enabled publisher scope" in result.stderr
    assert "would approve" not in result.stderr
    assert (ROOT / "config/sources.json").read_bytes() == protected


def test_positive_fixture_reaches_new_source_admission_in_isolated_replay():
    """Positive and live-refusal outcomes both execute the real approval CLI."""
    assert evidence.approval_fixtures(ROOT) == 0


def test_fixture_replay_cannot_be_used_on_a_live_write(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--fixture-replay",
         "--candidates", str(tmp_path / "missing.json")], capture_output=True, text=True)
    assert result.returncode == 2
    assert "--fixture-replay requires --dry-run" in result.stderr
    assert evidence.assert_data(
        {"scope_id": "official-channel"}, scope(), "body", fixture=True
    )["reason"] == "fixture-replay-requires-an-explicit-fixture-marker"


def test_fixture_cannot_be_relabelled_as_live_approval_evidence():
    path = ROOT / "tests/fixtures/regional/synthetic-playable-germany.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    record = value["record"]
    configured_domain_scope = dict(scope(), scope_id="fiba-youtube")
    assert evidence.assert_data(record, configured_domain_scope, value["response"],
                                now=evidence._time(value["checked_at"])) == {
        "ok": False, "status": "inconclusive", "reason": "fixture-is-not-live-approval-evidence",
    }
    assert evidence.assert_data(record, configured_domain_scope, value["response"],
                                now=evidence._time(value["checked_at"]), fixture=True)["status"] == "mismatch"


def test_transport_error_does_not_force_a_source_verdict(monkeypatch):
    import geo_probe

    def http(address, proxy):
        if address in geo_probe.EXIT_COUNTRY_URLS:
            return {"http_code": 0, "reason": "network timeout"}
        return {"http_code": 200, "body": page()}

    result = evidence.observe("https://www.youtube.com/watch?v=abcdefghijk", scope(), "127.0.0.1:9055", http=http)
    assert result["status"] == "inconclusive"
    assert "observed" not in result

    monkeypatch.setattr(geo_probe, "_curl", lambda address, _: (200, "DE", None) if address in geo_probe.EXIT_COUNTRY_URLS else (200, "", None))
    assert evidence.observe("https://www.youtube.com/watch?v=abcdefghijk", scope(), "127.0.0.1:9050", http=lambda *_: {})["status"] == "inconclusive"


def test_admission_binds_exact_video_and_publisher(catalogue):
    other = "https://www.youtube.com/watch?v=zyxwvutsrq1"
    assert evidence.gate(catalogue, scope(), candidate_url=other)["status"] == "inconclusive"
    wrong = observed(body=page(channel="UC" + "b" * 22))
    assert evidence.gate({"records": [wrong]}, scope(), wrong["url"])["ok"] is False
    replay = catalogue["records"][0]
    assert evidence.assert_data(replay, scope(), None)["ok"] is False
    assert evidence.assert_data(replay, scope(), replay["public_response"], now=datetime.now(timezone.utc) + timedelta(hours=73))["status"] == "expired"


def test_observation_must_bound_the_validation_campaign(catalogue):
    recorded = catalogue["records"][0]["evidence"]["fetched_at"]
    observation_time = evidence._time(recorded)
    later = (observation_time + timedelta(minutes=1)).isoformat()
    stale_campaign = (observation_time - timedelta(days=1)).isoformat()
    replayed_old_evidence = (observation_time + timedelta(hours=13)).isoformat()
    assert evidence.gate(catalogue, scope(), candidate_time=later)["ok"] is True
    assert evidence.gate(catalogue, scope(), candidate_time=stale_campaign)["reason"] == "observation-does-not-cover-this-validation-run"
    assert evidence.gate(catalogue, scope(), candidate_time=replayed_old_evidence)["reason"] == "observation-does-not-cover-this-validation-run"


def test_tampered_record_cannot_be_saved(catalogue):
    changed = copy.deepcopy(catalogue["records"][0])
    changed["public_response"] += "tampered"
    with pytest.raises(ValueError, match="invalid regional observation"):
        evidence.add({"version": 1, "records": []}, changed, {"official-channel": scope()})


def test_bounded_future_experiment_only_uses_exact_publisher_video(tmp_path):
    scope_entry = dict(scope(), stage="future-stage")
    config = tmp_path / "scopes.json"
    config.write_text(json.dumps({"scopes": [scope_entry]}), encoding="utf-8")
    candidates = tmp_path / "candidates.json"
    candidates.write_text(json.dumps([{
        "domain": "www.youtube.com", "channel": "youtube.com/@hoopsfree",
        "hits": 1, "status": "quarantined",
        "examples": ["https://www.youtube.com/watch?v=abcdefghijk&utm_source=tracking"],
    }]), encoding="utf-8")
    calls = []
    observation = observed()
    result = evidence.batch(candidates, config, tmp_path / "book.json", "127.0.0.1:9055",
        observer=lambda url, scoped, socks: calls.append((url, scoped, socks)) or observation,
        discover=lambda handle, channel_id: {"videos": [{"url": scope()["probe_url"]}]})
    assert result["tested"] == 1
    assert calls == [(scope()["probe_url"], scope_entry, "127.0.0.1:9055")]
    # Tracking, transient pages and the ordinary approval config are not output.
    assert "tracking" not in (tmp_path / "book.json").read_text()
    assert "public_response" in (tmp_path / "book.json").read_text()
    catalogue = evidence.read(tmp_path / "book.json")
    assert evidence.gate(catalogue, scope_entry, scope()["probe_url"])["ok"] is True


def test_future_experiment_does_not_promote_channel_or_unregistered_host(tmp_path):
    scope_entry = dict(scope(), stage="future-stage")
    config = tmp_path / "scopes.json"
    config.write_text(json.dumps({"scopes": [scope_entry]}), encoding="utf-8")
    candidates = tmp_path / "candidates.json"
    candidates.write_text(json.dumps([{
        "domain": "www.youtube.com", "channel": "youtube.com/@someoneelse",
        "hits": 1, "status": "quarantined", "examples": [scope()["probe_url"]],
    }]), encoding="utf-8")
    calls = []
    result = evidence.batch(candidates, config, tmp_path / "book.json", "",
        observer=lambda *args: calls.append(args) or observed())
    assert result["tested"] == 0 and not calls
    assert result["attempts"][0]["status"] == "unconfigured"
    assert json.loads(candidates.read_text())[0]["status"] == "quarantined"


def test_fixture_directory_rejects_raw_transient_provider_data():
    for path in (ROOT / "tests/fixtures/regional").glob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert "trackingParams" not in text
        assert "serviceTrackingParams" not in text
        assert "availabilityChecks" not in text
        assert evidence.video_url(json.loads(text)["record"]["url"]) is not None


def test_read_parses_real_records(fixtures):
    book = evidence.read(fixtures)
    assert evidence.gate(book, scope())["ok"] is True


def source_config_for(root: Path) -> Path:
    path = root / "scopes.json"
    path.write_text(json.dumps({"scopes": [scope()]}), encoding="utf-8")
    return path


def test_runtime_observes_and_replays_the_same_exact_video(tmp_path):
    candidates = tmp_path / "candidates.json"
    catalogue = tmp_path / "regional-source-evidence.json"
    description = {
        "directLink": scope()["probe_url"], "channel_handle": "@hoopsfree",
        "sourceReference": "https://official.example/game",
        "validationTimestamp": "2026-10-20T10:00:00Z",
        "evidence": {"free_confirmed": True, "live_confirmed": True},
    }
    candidates.write_text(json.dumps([description]), encoding="utf-8")
    result = evidence.observe_games(
        candidates, source_config_for(tmp_path), catalogue, "127.0.0.1:9050",
        observer=lambda url, scoped, socks: observed(),
    )
    assert result["tested"] == 1
    # The runtime artifact is directly consumable by the approval gate, and
    # carries only the sanitized public response, not the fetched HTML.
    assert evidence.gate(evidence.read(catalogue), scope(), description["directLink"])["ok"] is True
    assert "<script>" not in catalogue.read_text(encoding="utf-8")


def test_live_runtime_artifact_is_required_by_the_approval_job():
    workflow = (ROOT / ".github/workflows/runtime-daily.yml").read_text(encoding="utf-8")
    assert "--candidates .tmp/approvable-candidates.json" in workflow
    assert "--evidence .tmp/regional-source-evidence.json" in workflow
    assert ".tmp/regional-source-evidence.json\n" in workflow
    assert "--germany-evidence .tmp/ledger/regional-source-evidence.json" in workflow
    assert "if [ ! -f .tmp/ledger/regional-source-evidence.json ]" in workflow
    observer = workflow.index("python3 scripts/source_evidence.py observe-candidates")
    upload = workflow.index("name: run-ledger", observer)
    approval = workflow.index("name: Source approval", upload)
    assert observer < upload < approval


def test_replayed_positive_fixture_is_not_a_source_observation():
    fixture = json.loads((ROOT / "tests/fixtures/regional/synthetic-playable-germany.json").read_text(encoding="utf-8"))
    assert fixture["record"]["fixture_kind"] == "synthetic"
    assert fixture["record"]["scope_id"] not in evidence.load_scopes(ROOT / "config/source-scopes.json")

"""Tests for scripts/approve_source.py: the runtime may widen the allow-list,
but only on evidence, and only by the narrow rules pinned here."""

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "approve_source.py"
sys.path.insert(0, str(ROOT / "scripts"))

import approve_source as mod  # noqa: E402


def _candidate(direct, **overrides):
    base = {
        "directLink": direct,
        "sourceReference": "https://league.example/live",
        # Unit fixtures observe now; an unrelated old campaign must not borrow
        # their catalogue. Explicit timestamp tests below still pin old dates.
        "validationTimestamp": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
        "evidence": {"free_confirmed": True, "live_confirmed": True},
        "teams": "A vs B",
    }
    base.update(overrides)
    return base


@pytest.fixture
def regional_setup(monkeypatch):
    import source_evidence
    scope = {"scope_id": "league-example-live", "protocol": "youtube", "enabled": True,
             "channel_id": "UC" + "a" * 22, "channel_handle": "exampleofficial",
             "probe_url": "https://www.youtube.com/watch?v=abcdefghijk"}
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    player = {"videoDetails": {"channelId": scope["channel_id"], "videoId": "abcdefghijk"},
              "playabilityStatus": {"status": "OK"}, "streamingData": {"formats": [{}]},
              "microformat": {"playerMicroformatRenderer": {
                  "ownerProfileUrl": "https://www.youtube.com/@exampleofficial"}}}
    body = "<script>ytInitialPlayerResponse = " + json.dumps(player) + ";</script>"
    observation = source_evidence.record(url=url, scope=scope,
        proxy={"country": "DE", "endpoint": "https://ipinfo.io/country",
               "checked_at": source_evidence._now().isoformat()}, body=body)
    monkeypatch.setattr(mod, "load_scopes", lambda _path: {"league-example-live": scope})
    return {"version": 1, "records": [observation]}


def regional_candidate(**overrides):
    return _candidate("https://www.youtube.com/watch?v=abcdefghijk",
                      channel_handle="@exampleofficial", **overrides)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "sources.json", tmp_path / "config" / "sources.json")
    shutil.copy(ROOT / "config" / "retired-sources.json", tmp_path / "config" / "retired-sources.json")
    shutil.copy(
        ROOT / "config" / "non-source-domains.json",
        tmp_path / "config" / "non-source-domains.json",
    )
    shutil.copy(ROOT / "config" / "source-scopes.json", tmp_path / "config" / "source-scopes.json")
    return tmp_path


def _sources(root):
    return json.loads((root / "config" / "sources.json").read_text(encoding="utf-8"))


APPROVED_DOC = ROOT / "references" / "approved-sources.md"


def _documented_exclusions() -> list[tuple[str, set[str]]]:
    """`(Source cell, hosts named in that cell)` from the doc's excluded table.

    Only the first cell is read: the Reason column may name an approved host
    (`dazn.com` in the DAZN row) while explaining a policy, and treating that as
    a declaration would demand an exclusion that would break per-game approval.
    """
    text = APPROVED_DOC.read_text(encoding="utf-8")
    marker = "## Explicitly Excluded Sources"
    if marker not in text:
        return []
    section = text.split(marker, 1)[1].split("\n## ", 1)[0]
    rows: list[tuple[str, set[str]]] = []
    for line in section.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or cells[0].lower() == "source":
            continue
        if set(cells[0]) <= set("-: "):  # the markdown separator row
            continue
        rows.append((cells[0], set(re.findall(r"`([^`]+)`", cells[0]))))
    return rows


class TestTheDocumentedExclusionsAreEnforced:
    """A doc row is a policy; a registry `domains` entry is the enforced half."""

    def test_every_registry_exclusion_is_in_the_doc_table(self):
        cells = [cell for cell, _ in _documented_exclusions()]
        for entry in _sources(ROOT)["excluded"]:
            assert any(cell.startswith(entry["name"]) for cell in cells), (
                f"{entry['name']} is excluded in config/sources.json but absent "
                "from references/approved-sources.md's excluded table"
            )

    def test_the_hosts_the_doc_names_are_the_hosts_the_registry_refuses(self):
        rows = _documented_exclusions()
        for entry in _sources(ROOT)["excluded"]:
            _cell, hosts = next(
                (cell, named) for cell, named in rows if cell.startswith(entry["name"])
            )
            assert hosts == set(entry.get("domains") or []), (
                f"{entry['name']}: doc names {sorted(hosts)}, registry refuses "
                f"{sorted(entry.get('domains') or [])}"
            )

    def test_a_documented_host_is_not_left_unenforced(self):
        """The trap: a doc row naming a host that no `excluded` entry refuses."""
        names = [entry["name"] for entry in _sources(ROOT)["excluded"]]
        for cell, hosts in _documented_exclusions():
            if not hosts:
                continue
            assert any(cell.startswith(name) for name in names), (
                f"{cell} documents excluded host(s) {sorted(hosts)} that "
                "config/sources.json does not refuse"
            )

    def test_a_host_is_never_both_excluded_and_approved(self):
        data = _sources(ROOT)
        approved = {
            domain.lower()
            for source in data["sources"]
            for domain in (source.get("domain"), *(source.get("domains") or []))
            if isinstance(domain, str)
        }
        excluded = {
            domain.lower()
            for entry in data["excluded"]
            for domain in (entry.get("domain"), *(entry.get("domains") or []))
            if isinstance(domain, str)
        }
        assert excluded, "the excluded list lost every domain: nothing is enforced"
        assert not (excluded & approved)


def test_approves_verified_new_host(repo, regional_setup):
    added = mod.approve(repo, [regional_candidate()], dry_run=False, regional_evidence=regional_setup)
    assert added == ["@exampleofficial"]
    entry = _sources(repo)["sources"][-1]
    assert entry["handles"] == ["@exampleofficial"]
    assert entry["approved_by"] == "runtime"
    assert entry["tier"] == 7


def test_refuses_without_free_or_live_evidence(repo):
    bad = [
        _candidate("https://a.league-example.de/x", evidence={"free_confirmed": False, "live_confirmed": True}),
        _candidate("https://b.league-example.de/x", evidence={"free_confirmed": True, "live_confirmed": False}),
        _candidate("https://c.league-example.de/x", validationTimestamp=None),
        _candidate("http://d.league-example.de/x"),
    ]
    assert mod.approve(repo, bad, dry_run=False) == []


def test_refuses_excluded_evidence_only_and_retired(repo):
    cands = [
        _candidate("https://dyn.sport/x"),
        _candidate("https://fiba.com/x"),
        _candidate("https://sportbild.de/x"),
    ]
    assert mod.approve(repo, cands, dry_run=False) == []
    retired = json.loads((repo / "config" / "retired-sources.json").read_text(encoding="utf-8"))
    if retired["retired"]:
        dead = retired["retired"][0]["domain"]
        assert mod.approve(repo, [_candidate(f"https://{dead}/x")], dry_run=False) == []


def test_refuses_a_host_the_excluded_list_names(repo):
    """`excluded` is enforced through `domains`; the human `name` never matched."""
    before = (repo / "config" / "sources.json").read_bytes()
    added = mod.approve(
        repo,
        [
            _candidate("https://euroleague.tv/watch/1"),
            _candidate("https://secure.fibatv.com/live/1"),
            _candidate("https://www.euroleague.tv/watch/2"),
            _candidate("https://fubo.tv/sports/basketball"),
        ],
        dry_run=False,
    )
    assert added == []
    assert (repo / "config" / "sources.json").read_bytes() == before


def test_refuses_a_host_retired_as_a_non_source(repo):
    """`config/non-source-domains.json` is the reviewable half of the refusal."""
    before = (repo / "config" / "sources.json").read_bytes()
    added = mod.approve(
        repo,
        [
            _candidate("https://netzwelt.de/live/1"),
            _candidate("https://tv.netzwelt.de/live/1"),
        ],
        dry_run=False,
    )
    assert added == []
    assert (repo / "config" / "sources.json").read_bytes() == before


def test_excluded_domains_are_read_from_the_registry(repo):
    hosts, _, excluded = mod._known(_sources(repo))
    assert {
        "euroleague.tv",
        "fibatv.com",
        "secure.fibatv.com",
        "fubo.tv",
        "flohoops.com",
        "tv.youtube.com",
        "foxtel.com.au",
        "kayosports.com.au",
        "beinsports.com",
        "nfhsnetwork.com",
        "ballertv.com",
        "fanseat.com",
    } <= excluded
    assert "sky sport" not in excluded  # a name, not a host: nothing to match
    assert "sport.sky.de" not in excluded  # Sky Sport is approved per game
    assert "skysport.de" not in excluded
    assert "dazn.com" not in excluded  # approved per game, never platform-wide
    assert "sportplus.tv" not in excluded  # checked free, not paid: a real candidate
    assert "staige.tv" not in excluded  # mixed free streams and pay-per-view


def test_sky_sport_is_approved_per_game_not_excluded_as_a_platform():
    """Sky has free games, so reject the game's access, never the brand."""
    data = _sources(ROOT)
    sky = [
        source
        for source in data["sources"]
        if source.get("name") == "Sky Sport (free-to-view basketball)"
    ]
    assert len(sky) == 1
    assert sky[0]["free_access"] == "selected"
    assert set(sky[0]["domains"]) == {"sport.sky.de", "skysport.de"}
    assert sky[0]["handles"] == ["youtube.com/@SkySportDE"]
    assert "Sky Sport paid subscription content" in [
        entry["name"] for entry in data["excluded"]
    ]
    hosts, handles, excluded = mod._known(data)
    assert {"sport.sky.de", "skysport.de"} <= hosts
    assert "@skysportde" in handles
    assert "sky.de" not in excluded  # parent of approved sport.sky.de; paid pages fail Check 1


def test_youtube_is_approved_by_handle_never_by_host(repo, monkeypatch):
    import source_evidence
    scope = {"scope_id": "hoopsfree", "protocol": "youtube", "enabled": True,
             "channel_id": "UC" + "a" * 22, "channel_handle": "hoopsfree",
             "probe_url": "https://www.youtube.com/watch?v=abcdefghijk"}
    payload = {"videoDetails": {"channelId": "UC" + "a" * 22, "videoId": "abcdefghijk"},
               "playabilityStatus": {"status": "OK"}, "streamingData": {"formats": [{}]},
               "microformat": {"playerMicroformatRenderer": {
                   "ownerProfileUrl": "https://www.youtube.com/@hoopsfree"}}}
    body = "<script>ytInitialPlayerResponse = " + json.dumps(payload) + ";</script>"
    record = source_evidence.record(url="https://www.youtube.com/watch?v=abcdefghijk", scope=scope,
                                    proxy={"country": "DE", "endpoint": "https://ipinfo.io/country",
                                           "checked_at": source_evidence._now().isoformat()}, body=body)
    regional = {"version": 1, "records": [record]}
    monkeypatch.setattr(mod, "load_scopes", lambda _path: {"hoopsfree": scope})
    added = mod.approve(repo, [_candidate("https://www.youtube.com/watch?v=abcdefghijk", channel_handle="@hoopsfree")], dry_run=False, regional_evidence=regional)
    assert added == ["@hoopsfree"]
    entry = _sources(repo)["sources"][-1]
    assert entry["handles"] == ["@hoopsfree"]
    assert "youtube.com" not in entry["domains"]


def test_youtube_without_handle_is_refused(repo):
    assert mod.approve(repo, [_candidate("https://www.youtube.com/watch?v=abc")], dry_run=False) == []
    assert mod.approve(repo, [_candidate("https://youtu.be/abc")], dry_run=False) == []


def test_normalized_handle_from_extraction_can_be_approved(repo, regional_setup):
    """Extraction canonicalizes handles without @; approval must accept its own output."""
    candidate = regional_candidate()
    candidate["channel_handle"] = "exampleofficial"
    assert mod.approve(repo, [candidate], dry_run=True, regional_evidence=regional_setup) == ["@exampleofficial"]


def test_idempotent(repo, regional_setup):
    cand = [regional_candidate()]
    mod.approve(repo, cand, dry_run=False, regional_evidence=regional_setup)
    before = (repo / "config" / "sources.json").read_bytes()
    assert mod.approve(repo, cand, dry_run=False, regional_evidence=regional_setup) == []
    assert (repo / "config" / "sources.json").read_bytes() == before


def test_dry_run_writes_nothing(repo, regional_setup):
    before = (repo / "config" / "sources.json").read_bytes()
    added = mod.approve(repo, [regional_candidate()], dry_run=True, regional_evidence=regional_setup)
    assert added == ["@exampleofficial"]
    assert (repo / "config" / "sources.json").read_bytes() == before


def test_insertion_preserves_existing_text(repo, regional_setup):
    original = (repo / "config" / "sources.json").read_bytes()
    mod.approve(repo, [regional_candidate()], dry_run=False, regional_evidence=regional_setup)
    updated = (repo / "config" / "sources.json").read_bytes()
    # Everything before the insertion point is untouched: no reformatting drift.
    cut = original.index(b'\n  ],\n  "excluded"')
    assert updated.startswith(original[:cut])
    assert updated.endswith(original[cut:])


def test_new_handle_without_regional_evidence_is_refused(repo):
    before = (repo / "config/sources.json").read_bytes()
    assert mod.approve(repo, [regional_candidate()], dry_run=False) == []
    assert (repo / "config/sources.json").read_bytes() == before


def test_unsupported_new_host_is_not_held_to_a_lower_regional_standard(repo):
    before = (repo / "config/sources.json").read_bytes()
    candidate = _candidate("https://new-official.example/live/game")
    assert mod.approve(repo, [candidate], dry_run=False) == []
    assert (repo / "config/sources.json").read_bytes() == before


def test_other_video_cannot_borrow_evidence(repo, regional_setup):
    before = (repo / "config/sources.json").read_bytes()
    assert mod.approve(repo, [_candidate("https://www.youtube.com/watch?v=zyxwvutsrq1",
                                        channel_handle="@exampleofficial")],
                       dry_run=False, regional_evidence=regional_setup) == []
    assert (repo / "config/sources.json").read_bytes() == before


def test_wrong_publisher_is_not_approved_by_claimed_handle(repo, monkeypatch):
    import source_evidence
    scope = {"scope_id": "wrong-official", "protocol": "youtube", "enabled": True,
             "channel_id": "UC" + "a" * 22, "channel_handle": "newofficial",
             "probe_url": "https://www.youtube.com/watch?v=abcdefghijk"}
    monkeypatch.setattr(mod, "load_scopes", lambda _path: {"wrong-official": scope})
    body = "ytInitialPlayerResponse = " + json.dumps({
        "videoDetails": {"channelId": "UC" + "b" * 22, "videoId": "abcdefghijk"},
        "microformat": {"playerMicroformatRenderer": {
            "ownerProfileUrl": "https://www.youtube.com/@newofficial"}},
        "playabilityStatus": {"status": "OK"}, "streamingData": {"formats": [{}]},
    }) + ";</script>"
    observation = source_evidence.record(
        "https://www.youtube.com/watch?v=abcdefghijk", scope,
        {"country": "DE", "endpoint": "https://ipinfo.io/country",
         "checked_at": source_evidence._now().isoformat()}, body)
    assert mod.approve(repo, [_candidate(scope["probe_url"], channel_handle="@newofficial")],
                       dry_run=False,
                       regional_evidence={"records": [observation]}) == []


@pytest.mark.parametrize("malformed", [[], "not-an-object", 1, True])
def test_non_object_candidate_evidence_is_refused(repo, regional_setup, malformed):
    candidate = regional_candidate(evidence=malformed)
    assert mod.approve(repo, [candidate], dry_run=True, regional_evidence=regional_setup) == []


def test_candidate_timestamp_requires_utc(repo, regional_setup):
    naive = regional_candidate(validationTimestamp="2026-10-20T10:00:00")
    offset = regional_candidate(validationTimestamp="2026-10-20T12:00:00+02:00")
    assert mod.approve(repo, [naive, offset], dry_run=False, regional_evidence=regional_setup) == []


def test_cli_missing_evidence_file_is_an_explicit_failure(repo, tmp_path):
    candidates = tmp_path / "candidates.json"
    candidates.write_text(json.dumps([{
        "directLink": "https://www.youtube.com/watch?v=abcdefghijk",
        "channel_handle": "@fiba",
        "sourceReference": "https://source.example/official",
        "validationTimestamp": "2026-10-20T10:00:00Z",
        "evidence": {"free_confirmed": True, "live_confirmed": True},
    }]), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(repo), "--candidates", str(candidates),
         "--germany-evidence", str(tmp_path / "missing.json")],
        capture_output=True, text=True)
    assert result.returncode == 2
    assert "FAIL: approve_source:" in result.stderr


def test_cli_rejects_unreadable_input(tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--candidates", str(tmp_path / "missing.json")],
        capture_output=True, text=True,
    )
    assert result.returncode == 2

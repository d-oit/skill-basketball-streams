"""Pytest suite for scripts/check_workflow_pins.py.

The check exists because `.github/workflows/verify.yml` and `AGENTS.md` both
installed the harness with

    curl -fsSL https://raw.githubusercontent.com/d-o-hub/do-harness/main/scripts/install.sh \\
      | sh -s -- --version v0.4.7

A `--version` pin names the binary, not the installer that runs first, and `main`
is a branch: the bytes that executed were chosen by whoever last pushed
upstream. `PRE_FIX_STEP` is that step, kept verbatim, because it is the input the
check must reject — a rewritten copy would only prove the check rejects a
fiction.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.check_workflow_pins import (
    check_file,
    find_digest_checks,
    find_pipes,
    find_remote_urls,
    find_uses_refs,
    logical_lines,
    workflow_files,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_workflow_pins.py"

# The install step as it shipped before this check existed. Kept verbatim.
PRE_FIX_STEP = """\
name: verify
jobs:
  harness:
    steps:
      - name: Install the pinned do-harness binary
        run: |
          curl -fsSL \\
            https://raw.githubusercontent.com/d-o-hub/do-harness/main/scripts/install.sh \\
            | sh -s -- --version "$DO_HARNESS_VERSION"
          echo "$HOME/.local/bin" >> "$GITHUB_PATH"
"""

PINNED_STEP = """\
name: verify
jobs:
  harness:
    steps:
      - name: Install the pinned do-harness binary
        run: |
          curl -fsSL -o /tmp/install.sh \\
            https://raw.githubusercontent.com/d-o-hub/do-harness/{sha}/scripts/install.sh
          echo "{digest}  /tmp/install.sh" | sha256sum --check
          sh /tmp/install.sh --version v0.4.7
"""

SHA = "b3e5b6923f4a825f86e1cf78a2acfdb1dc3799f7"
DIGEST = "d9612f0f8a39c802a28c5b7b902a97ae321c31859175cf7e946765f92c05ebc2"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )


class TestFindRemoteUrls:
    def test_a_raw_url_is_found_with_its_line(self):
        text = "a: 1\nrun: curl https://raw.githubusercontent.com/o/r/main/scripts/x.sh\n"
        assert find_remote_urls(text) == [
            (2, "https://raw.githubusercontent.com/o/r/main/scripts/x.sh")
        ]

    def test_a_commented_url_is_not_a_claim(self):
        text = "# curl https://raw.githubusercontent.com/o/r/main/scripts/x.sh\n"
        assert find_remote_urls(text) == []

    def test_trailing_yaml_punctuation_is_stripped(self):
        text = 'u: "https://raw.githubusercontent.com/o/r/main/scripts/x.sh"\n'
        assert find_remote_urls(text) == [
            (1, "https://raw.githubusercontent.com/o/r/main/scripts/x.sh")
        ]

    def test_a_non_raw_github_url_is_not_a_script_fetch(self):
        assert find_remote_urls("uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262") == []


class TestFindUsesRefs:
    def test_step_and_job_references_include_context(self):
        text = """\
jobs:
  action:
    steps:
      - name: Checkout
        uses: actions/checkout@v4
  reusable:
    uses: octo/repo/.github/workflows/ci.yml@main
"""
        assert find_uses_refs(text) == [
            (5, "step 'Checkout'", "actions/checkout@v4"),
            (7, "job reusable workflow", "octo/repo/.github/workflows/ci.yml@main"),
        ]

    def test_unnamed_and_quoted_steps_are_found(self):
        text = """\
steps:
  - uses: actions/checkout@v4
  - name: 'Setup Python'
    uses: 'actions/setup-python@v5'
"""
        assert find_uses_refs(text) == [
            (2, "unnamed step", "actions/checkout@v4"),
            (4, "step 'Setup Python'", "actions/setup-python@v5"),
        ]

    def test_a_run_block_cannot_invent_a_uses_reference(self):
        text = """\
steps:
  - name: Script
    run: |
      uses: actions/checkout@v4
      echo done
"""
        assert find_uses_refs(text) == []


class TestLogicalLines:
    def test_a_backslash_continuation_joins_into_one_line(self):
        lines = logical_lines("run: |\n  curl -fsSL \\\n    https://x/y \\\n    | sh\n")
        assert any("curl" in line and "| sh" in line for _, line in lines)

    def test_the_joined_line_keeps_its_first_line_number(self):
        lines = logical_lines("a: 1\nb: 2 \\\n  c\n")
        assert [(n, l.split()[1]) for n, l in lines] == [(1, "1"), (2, "2")]


class TestFindPipes:
    def test_a_multi_line_pipe_into_sh_is_found(self):
        assert find_pipes(PRE_FIX_STEP) == [7]

    def test_a_single_line_pipe_into_bash_is_found(self):
        assert find_pipes("run: curl -fsSL https://x/y.sh | bash\n") == [1]

    def test_a_pipe_inside_a_comment_is_not_a_pipe(self):
        assert find_pipes("# curl -fsSL https://x/y.sh | sh\n") == []

    def test_a_pipe_into_something_else_is_not_flagged(self):
        assert find_pipes("run: curl -fsSL https://x/y | tee out.txt\n") == []


class TestFindDigestChecks:
    def test_sha256sum_and_shasum_are_recognised(self):
        text = "echo 'd  f' | sha256sum --check\nshasum -a 256 -c sums.txt\n"
        assert find_digest_checks(text) == [1, 2]

    def test_a_download_without_a_digest_is_not_a_digest_check(self):
        assert find_digest_checks("curl -o f https://x/y.sh\n") == []


class TestCheckFile:
    def test_the_pre_fix_step_is_rejected_for_all_three_reasons(self, tmp_path):
        workflow = tmp_path / "verify.yml"
        workflow.write_text(PRE_FIX_STEP, encoding="utf-8")
        problems = check_file(workflow)
        joined = "\n".join(problems)
        assert "mutable ref 'main'" in joined
        assert "piped into an interpreter" in joined
        assert "never checks a SHA-256 digest" in joined

    def test_a_pinned_and_digest_checked_script_is_clean(self, tmp_path):
        workflow = tmp_path / "verify.yml"
        workflow.write_text(
            PINNED_STEP.format(sha=SHA, digest=DIGEST), encoding="utf-8"
        )
        assert check_file(workflow) == []

    def test_a_tag_is_as_mutable_as_a_branch(self, tmp_path):
        workflow = tmp_path / "verify.yml"
        workflow.write_text(
            PINNED_STEP.format(sha="v0.4.7", digest=DIGEST), encoding="utf-8"
        )
        problems = check_file(workflow)
        assert any("mutable ref 'v0.4.7'" in problem for problem in problems)

    def test_a_pinned_script_with_no_digest_is_reported(self, tmp_path):
        workflow = tmp_path / "verify.yml"
        workflow.write_text(
            "run: curl -fsSL -o i.sh "
            f"https://raw.githubusercontent.com/o/r/{SHA}/scripts/install.sh\n",
            encoding="utf-8",
        )
        problems = check_file(workflow)
        assert len(problems) == 1
        assert "SHA-256" in problems[0]

    def test_an_action_tag_fails_with_file_and_step(self, tmp_path):
        workflow = tmp_path / "action.yml"
        workflow.write_text(
            "jobs:\n"
            "  test:\n"
            "    steps:\n"
            "      - name: Checkout\n"
            "        uses: actions/checkout@v4\n",
            encoding="utf-8",
        )
        problems = check_file(workflow)
        assert len(problems) == 1
        assert "action.yml:5" in problems[0]
        assert "step 'Checkout'" in problems[0]
        assert "actions/checkout@v4" in problems[0]
        assert "mutable ref 'v4'" in problems[0]

    def test_a_short_action_sha_fails(self, tmp_path):
        workflow = tmp_path / "short.yml"
        workflow.write_text(
            "steps:\n  - uses: actions/checkout@11d5960a\n", encoding="utf-8"
        )
        problems = check_file(workflow)
        assert len(problems) == 1
        assert "ambiguous ref '11d5960a'" in problems[0]
        assert "full 40-hex commit" in problems[0]

    def test_a_reusable_workflow_tag_fails(self, tmp_path):
        workflow = tmp_path / "reusable.yml"
        workflow.write_text(
            "jobs:\n"
            "  call:\n"
            "    uses: octo/repo/.github/workflows/ci.yml@main\n",
            encoding="utf-8",
        )
        problems = check_file(workflow)
        assert len(problems) == 1
        assert "job reusable workflow" in problems[0]
        assert "mutable ref 'main'" in problems[0]

    def test_full_commits_and_local_references_pass(self, tmp_path):
        workflow = tmp_path / "clean.yml"
        workflow.write_text(
            "jobs:\n"
            "  action:\n"
            "    steps:\n"
            f"      - uses: actions/checkout@{SHA}\n"
            "      - uses: ./.github/actions/local\n"
            "  reusable:\n"
            f"    uses: octo/repo/.github/workflows/ci.yml@{SHA}\n"
            "  local:\n"
            "    uses: ./.github/workflows/local.yml\n",
            encoding="utf-8",
        )
        assert check_file(workflow) == []

    def test_an_external_reference_without_a_ref_fails(self, tmp_path):
        workflow = tmp_path / "missing.yml"
        workflow.write_text(
            "steps:\n  - uses: actions/checkout\n", encoding="utf-8"
        )
        problems = check_file(workflow)
        assert len(problems) == 1
        assert "owner/repo/path@<40-hex commit>" in problems[0]

    def test_the_committed_install_script_is_not_a_remote_fetch(self, tmp_path):
        workflow = tmp_path / "verify.yml"
        workflow.write_text(
            "run: |\n  python3 scripts/install_harness.py\n", encoding="utf-8"
        )
        assert check_file(workflow) == []


class TestCli:
    def test_missing_workflow_directory_is_a_usage_error(self, tmp_path):
        result = _run("--workflows", str(tmp_path / "nope"))
        assert result.returncode == 2
        assert "not a directory" in result.stderr

    def test_a_clean_directory_passes(self, tmp_path):
        (tmp_path / "w.yml").write_text("run: python3 scripts/x.py\n", encoding="utf-8")
        result = _run("--workflows", str(tmp_path))
        assert result.returncode == 0
        assert "1 workflow(s)" in result.stdout

    def test_a_fixture_with_a_mutable_installer_reference_fails(self, tmp_path):
        """The acceptance contract, as an input: the old step must fail a local run."""
        (tmp_path / "verify.yml").write_text(PRE_FIX_STEP, encoding="utf-8")
        result = _run("--workflows", str(tmp_path))
        assert result.returncode == 1
        assert "verify.yml" in result.stderr
        assert "mutable ref 'main'" in result.stderr

    def test_this_repo_is_clean(self):
        result = _run("--root", ".")
        assert result.returncode == 0, result.stderr

    def test_all_eight_committed_workflows_pass_the_pin_check(self):
        paths = workflow_files(REPO_ROOT / ".github" / "workflows")
        assert len(paths) == 8
        for path in paths:
            assert check_file(path) == [], path.name

    def test_every_workflow_file_is_discovered(self):
        found = [p.name for p in workflow_files(REPO_ROOT / ".github" / "workflows")]
        assert "validate.yml" in found
        assert "verify.yml" in found
        assert len(found) >= 8

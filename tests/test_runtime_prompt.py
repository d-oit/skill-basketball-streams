r"""The agent prompt must reach the model as written, not as the shell rewrote it.

The `Run the skill` step passes the prompt as one **double-quoted** argument to
`opencode run`. Inside double quotes a bare backtick is command substitution, so
every backticked word in the prompt was executed by bash before the model saw
anything. Measured on run 51810153388 (2026-12-25):

    .../7179b154-....sh: line 84: /streams: No such file or directory
    .../7179b154-....sh: line 84: results: command not found
    .../7179b154-....sh: line 84: rss_url: command not found
    .../7179b154-....sh: line 84: streams_url: command not found
    .../7179b154-....sh: line 84: .tmp/: Is a directory
    .../7179b154-....sh: line 84: glob: command not found
    .../7179b154-....sh: line 84: .tmp/phase0-evidence.json: Permission denied
    Usage:
     watch [options] command

The `Usage:` block is `watch(1)` printing its help, because the prompt said
"webfetch a `watch` page". So the model was asked to "webfetch a  watch
[options] command page" and told that "gitignored, so  will never list this
file" — the instruction that was the whole point of the sentence was gone. The
same corruption ran in the 12:30 job that still passed, so it is silent until a
run has nothing else to fall back on.

Fixing it means escaping the backticks (`\``), which is what the two
`` \`\`\`json `` fences already did. This module is the guard: it runs the real
invocation against a stub `opencode` and asserts the prompt survives, so the
next prompt edit that adds a backticked word fails here instead of producing a
25-minute empty transcript in production.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "runtime-daily.yml"
STEP_NAME = "Run the skill"
TEE = "| tee .tmp/transcript.json"
TIMEOUT_FLOOR = "timeout --signal=TERM --kill-after=30s"

# A token from the prompt that is backticked in the source and must arrive with
# its backticks intact. Chosen because it was one of the ones that executed.
SURVIVING_TOKEN = "`/streams`"


def _step_run_block() -> str:
    """The `Run the skill` step's shell, straight out of the workflow."""
    steps = []
    for job in yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"].values():
        steps.extend(job.get("steps", []))
    for step in steps:
        if step.get("name") == STEP_NAME:
            return step["run"]
    raise AssertionError(f"no step named {STEP_NAME!r} in {WORKFLOW.name}")


def _prompt_invocation() -> str:
    """Just the `timeout ... opencode ... | tee` call, not the whole step.

    The rest of the step fetches YouTube, the search ladder and the Phase 0
    evidence file, which needs a network. The invocation is the part that can
    corrupt the prompt, and it is self-contained.
    """
    lines = _step_run_block().splitlines()
    start = next(i for i, line in enumerate(lines) if TIMEOUT_FLOOR in line)
    end = next(i for i in range(start, len(lines)) if TEE in lines[i])
    return "\n".join(lines[start:end + 1])


class TestPromptIsNotInterpreted:
    def test_every_backtick_in_the_prompt_is_escaped(self):
        prompt = _prompt_invocation()
        unescaped = [
            (number, line.strip()[:60])
            for number, line in enumerate(prompt.splitlines(), 1)
            for index, char in enumerate(line)
            if char == "`" and (index == 0 or line[index - 1] != "\\")
        ]
        assert unescaped == [], (
            "a bare backtick inside the double-quoted prompt is command "
            f"substitution; escape it: {unescaped}"
        )

    def test_the_prompt_reaches_the_cli_with_its_backticks_intact(self, tmp_path):
        """The behavioural half: run it and read what the stub was handed."""
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "opencode"
        stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n", encoding="utf-8")
        stub.chmod(0o755)
        (tmp_path / ".tmp").mkdir()

        script = "\n".join(
            [
                "set -o pipefail",
                f'export PATH="{stub_dir}:$PATH"',
                "LLM_MODEL=stub/model",
                "DRY_RUN=false",
                'NOW_UTC="2026-12-25T16:02:38Z"',
                'timeout() { while [ "$1" != "opencode" ]; do shift; done; "$@"; }',
                _prompt_invocation(),
            ]
        )
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
        )

        assert result.stderr == "", (
            "the shell executed part of the prompt instead of passing it "
            f"through: {result.stderr}"
        )
        assert SURVIVING_TOKEN in result.stdout, (
            f"{SURVIVING_TOKEN!r} did not reach the CLI; the prompt was rewritten"
        )
        assert "Usage:" not in result.stdout, "watch(1) help leaked into the prompt"

    def test_the_runtime_values_are_still_substituted(self, tmp_path):
        """Escaping the backticks must not stop `$NOW_UTC` from expanding.

        The prompt asks for `validationTimestamp` verbatim equal to `NOW_UTC`,
        and the planner rejects a candidate stamped in the future, so a prompt
        that carries the literal `$NOW_UTC` is a broken run, not a cosmetic one.
        """
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "opencode"
        stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n", encoding="utf-8")
        stub.chmod(0o755)
        (tmp_path / ".tmp").mkdir()

        script = "\n".join(
            [
                f'export PATH="{stub_dir}:$PATH"',
                "LLM_MODEL=stub/model",
                "DRY_RUN=false",
                'NOW_UTC="2026-12-25T16:02:38Z"',
                'timeout() { while [ "$1" != "opencode" ]; do shift; done; "$@"; }',
                _prompt_invocation(),
            ]
        )
        result = subprocess.run(
            ["bash", "-c", script],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert "NOW_UTC=2026-12-25T16:02:38Z" in result.stdout
        assert "$NOW_UTC" not in result.stdout

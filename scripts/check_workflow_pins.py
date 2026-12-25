#!/usr/bin/env python3
"""check_workflow_pins.py — remote workflow dependencies must be immutable.

Why this exists. `.github/workflows/verify.yml` installed the harness with

    curl -fsSL https://raw.githubusercontent.com/d-o-hub/do-harness/main/scripts/install.sh \\
      | sh -s -- --version v0.4.7

and `AGENTS.md` told a maintainer to run the same line. The `--version` pin
names the binary; it says nothing about the installer that runs *first*. `main`
is a branch, so anyone who can push to it chooses what executes on this
repository's runner and on a maintainer's laptop, and no flag in the pipeline
can reveal that the installer changed. `| sh` removes even the download-then-
inspect step a reader could have used.

The durable fix is not one corrected URL, it is a shape the next edit cannot
quietly undo: the installer is fetched at a 40-hex commit, its digest is
compared before anything runs, and the fetch lives in `scripts/install_harness.py`
rather than in a `run:` block. This check holds the boundary.

Rules, deliberately narrow so the signal stays trustworthy:

* An external action or reusable workflow in `uses:` must name a 40-hex commit.
  Tags are mutable and short SHAs are ambiguous. Local actions and reusable
  workflows whose reference starts with `./` remain valid.
* A `raw.githubusercontent.com` URL must name a 40-hex commit. A branch, a tag,
  `HEAD` or `latest` are all mutable: a tag can be moved, and the point of a pin
  is that the bytes cannot change without changing the pin.
* A `curl`/`wget` result may not be piped into an interpreter. Downloading is
  fine; executing unverified bytes in one pipeline is not.
* A workflow that fetches a remote script must also check a SHA-256 digest of
  it. Without that line the download is decoration — nothing compares it to a
  reviewed value.

Usage:
    python3 scripts/check_workflow_pins.py [--root .] [--workflows DIR]

Exit codes:
    0  every remote reference is immutable, digest-checked and not piped to a shell
    1  at least one workflow runs or trusts a mutable remote dependency
    2  USAGE — the workflow directory is missing
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

RAW_URL = re.compile(r"https?://raw\.githubusercontent\.com/[^\s\"'`]+")
PIPE_TO_INTERPRETER = re.compile(
    r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh|dash|ksh|python3?|node)\b"
)
DIGEST_CHECK = re.compile(r"\b(?:sha256sum|shasum\s+-a\s+256)\b")
SCRIPT_SUFFIXES = (".sh", ".bash", ".py", ".pl", ".rb")
COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
USES_REF = re.compile(
    r"^(?P<indent> *)(?:- +)?uses: *"
    r"(?P<ref>\"[^\"]+\"|'[^']+'|[^ \t#]+)"
)
STEP_START = re.compile(r"^(?P<indent> *)- +")
STEP_NAME = re.compile(r"^ *- +name:(?P<name>.*)$")
BLOCK_SCALAR = re.compile(r":\s*[|>][0-9+-]*\s*$")
TRAILING_PUNCTUATION = ".,;:)]}\\\"'`"


def _strip_comment(line: str) -> str:
    """Drop a shell/YAML comment, so prose about a URL is not read as a claim."""
    if line.lstrip().startswith("#"):
        return ""
    return re.sub(r"(^|\s)#[^\"']*$", " ", line)


def _remote_ref(url: str) -> str:
    """The ref segment of a `raw.githubusercontent.com/owner/repo/<ref>/path` URL."""
    parts = url.rstrip(TRAILING_PUNCTUATION).split("/")
    # ["https:", "", "raw.githubusercontent.com", owner, repo, ref, *path]
    return parts[5] if len(parts) > 5 else ""


def _remote_script(url: str) -> bool:
    path = url.rstrip(TRAILING_PUNCTUATION).split("/")[-1]
    return path.endswith(SCRIPT_SUFFIXES) or "/scripts/" in url


def find_remote_urls(text: str) -> list[tuple[int, str]]:
    """Every `raw.githubusercontent.com` URL with the line it appears on."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in RAW_URL.finditer(_strip_comment(line)):
            found.append((number, match.group(0).rstrip(TRAILING_PUNCTUATION)))
    return found


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def find_uses_refs(text: str) -> list[tuple[int, str, str]]:
    """External and local `uses:` references with line and step context."""
    found: list[tuple[int, str, str]] = []
    step_indent: int | None = None
    step_name = ""
    block_indent: int | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if BLOCK_SCALAR.search(line):
            block_indent = indent
            continue
        step = STEP_START.match(line)
        if step:
            current_indent = len(step.group("indent"))
            if step_indent is None or current_indent <= step_indent:
                step_indent = current_indent
                step_name = ""
            name = STEP_NAME.match(line)
            if name:
                step_name = _unquote(name.group("name"))
        uses = USES_REF.match(line)
        if not uses:
            continue
        uses_indent = len(uses.group("indent"))
        same_step = step is not None and len(step.group("indent")) == uses_indent
        if same_step or (step_indent is not None and uses_indent > step_indent):
            context = f"step {step_name!r}" if step_name else "unnamed step"
        else:
            context = "job reusable workflow"
        found.append((number, context, _unquote(uses.group("ref"))))
    return found


def logical_lines(text: str) -> list[tuple[int, str]]:
    """Shell lines with `\\` continuations joined, keeping the first line number.

    The pipeline this check was written for spans two lines:

        curl -fsSL https://.../install.sh \\
          | sh -s -- --version v0.4.7

    so a per-line scan reads the `curl` and the `| sh` as unrelated and misses
    exactly the shape it exists to catch.
    """
    lines: list[tuple[int, str]] = []
    buffer = ""
    start = 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if not buffer:
            start = number
        if line.rstrip().endswith("\\"):
            buffer += line.rstrip()[:-1] + " "
            continue
        buffer += line
        lines.append((start, buffer))
        buffer = ""
    if buffer:
        lines.append((start, buffer))
    return lines


def find_pipes(text: str) -> list[int]:
    """Line numbers of pipelines that feed a download straight to an interpreter."""
    return [
        number
        for number, line in logical_lines(text)
        if PIPE_TO_INTERPRETER.search(line)
    ]


def find_digest_checks(text: str) -> list[int]:
    """Line numbers of SHA-256 comparisons — what makes a downloaded file trusted."""
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if DIGEST_CHECK.search(_strip_comment(line))
    ]


def check_file(path: Path) -> list[str]:
    """Problems in one workflow. Empty list means it is clean."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{path.name}: unreadable ({exc})"]

    problems: list[str] = []
    urls = find_remote_urls(text)
    for number, url in urls:
        ref = _remote_ref(url)
        if not COMMIT_SHA.fullmatch(ref):
            problems.append(
                f"{path.name}:{number}: remote script pinned to mutable ref "
                f"{ref or '<none>'!r} in {url} — pin the 40-hex commit instead"
            )
    for number in find_pipes(text):
        problems.append(
            f"{path.name}:{number}: a downloaded script is piped into an "
            "interpreter — download it, check its digest, then run the file"
        )
    if any(_remote_script(url) for _, url in urls) and not find_digest_checks(text):
        problems.append(
            f"{path.name}: fetches a remote script but never checks a SHA-256 "
            "digest of it — the download is trusted without being compared"
        )
    for number, context, ref in find_uses_refs(text):
        if ref.startswith("./"):
            continue
        target, separator, version = ref.rpartition("@")
        if separator and target and COMMIT_SHA.fullmatch(version):
            continue
        location = f"{path.name}:{number}: {context} ({ref})"
        if separator and target:
            kind = "ambiguous" if re.fullmatch(r"[0-9a-f]+", version) else "mutable"
            problems.append(
                f"{location}: {kind} ref {version!r} — pin the full 40-hex "
                "commit instead"
            )
        else:
            problems.append(
                f"{location}: external actions and reusable workflows must use "
                "owner/repo/path@<40-hex commit>; local references start with ./"
            )
    return problems


def workflow_files(directory: Path) -> list[Path]:
    return sorted(
        [*directory.glob("*.yml"), *directory.glob("*.yaml")],
        key=lambda p: p.name,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fail when a workflow has a mutable remote dependency.",
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--workflows", default=None)
    args = parser.parse_args()

    root = Path(args.root).resolve()
    directory = Path(args.workflows) if args.workflows else root / ".github" / "workflows"
    if not directory.is_dir():
        print(f"FAIL: check_workflow_pins: {directory}: not a directory", file=sys.stderr)
        sys.exit(2)

    problems: list[str] = []
    checked = 0
    for path in workflow_files(directory):
        checked += 1
        problems.extend(check_file(path))

    if problems:
        for problem in problems:
            print(f"FAIL: check_workflow_pins: {problem}", file=sys.stderr)
        print(
            "FAIL: check_workflow_pins: remote scripts and external action or "
            "reusable workflow references must be immutable. Pin full 40-hex "
            "commits, check script digests, and never pipe a download into a shell",
            file=sys.stderr,
        )
        sys.exit(1)
    print(
        f"OK: check_workflow_pins: {checked} workflow(s) have immutable remote "
        "scripts and uses references"
    )
    sys.exit(0)


if __name__ == "__main__":
    main()

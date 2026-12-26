#!/usr/bin/env python3
"""agent_guard.py — run the agent CLI with silence/stall detection and fallback.

Root cause (GitHub run 51958503317, 2026-12-26). The free OpenCode Zen model
`opencode/deepseek-v4.1-flash-free` intermittently accepts a streaming request
and never sends a first token. Reproduced locally with the exact CI command:
`opencode run --format json` writes nothing and never exits. Debug logs stop
just after `llm runtime selected … modelID=deepseek-v4.1-flash-free`; there is
no error and no exit code. It is not caused by the prompt, the attached files
or `--port`: it happened with a short prompt both with and without `--port`,
and sometimes after a first event. In CI the short probe passes because the
stall is intermittent and per-request; the full run then sits silent until the
shell `timeout` kills it 40 minutes later, leaving an empty transcript that
fails candidate extraction.

This wrapper watches stdout activity. If the child emits no bytes for
`--stall-seconds`, runs past `--max-seconds`, exits non-zero, or exits 0 with
no output, the attempt is killed (whole process group) and retried once with
`--fallback-model`. Both attempts share the total `--max-seconds` budget. Only
the winning attempt is kept in `--transcript`.

The command after `--` must contain the token `{model}`; it is replaced with
each attempt's model id. Other arguments, including the prompt, are passed
through unchanged.

Exit codes:
    0  an attempt wrote output and exited 0
    1  every attempt failed, stalled, timed out or wrote nothing
    2  USAGE (bad flags, no command, or no `{model}` placeholder)
"""
from __future__ import annotations

import argparse
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

MODEL_TOKEN = "{model}"


class _Attempt:
    def __init__(self, ok: bool, reason: str, nbytes: int, elapsed: float):
        self.ok = ok
        self.reason = reason
        self.nbytes = nbytes
        self.elapsed = elapsed


def _kill_group(proc: subprocess.Popen, grace: float) -> None:
    """Terminate the child and everything in its process group."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=max(0.0, grace))
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=max(1.0, grace))
    except subprocess.TimeoutExpired:
        pass


def _run_attempt(
    cmd: list[str],
    transcript: Path,
    stall_seconds: float,
    deadline: float,
    kill_grace: float,
) -> _Attempt:
    """Run one attempt; stream stdout into ``transcript`` until it ends or stalls."""
    start = time.monotonic()
    # Truncate first: a transcript left by an earlier step or attempt must never
    # count as activity for this one.
    with open(transcript, "wb") as out:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=None,
                bufsize=0,
                start_new_session=(os.name == "posix"),
            )
        except OSError as exc:
            return _Attempt(False, f"could not start: {exc}", 0, time.monotonic() - start)

        chunks: queue.Queue = queue.Queue()

        def _reader() -> None:
            try:
                while True:
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        break
                    chunks.put(chunk)
            except (OSError, ValueError):
                pass
            finally:
                chunks.put(None)

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()

        nbytes = 0
        last_activity = start
        killed_reason = ""
        eof = False
        try:
            while True:
                now = time.monotonic()
                remaining = deadline - now
                silent_for = now - last_activity
                if remaining <= 0:
                    killed_reason = f"timed out after {max(deadline - start, 0.0):.1f}s"
                    break
                if silent_for >= stall_seconds:
                    what = "silent" if nbytes == 0 else "stalled"
                    killed_reason = f"{what} for {silent_for:.1f}s ({nbytes} bytes)"
                    break
                wait_for = min(stall_seconds - silent_for, remaining)
                try:
                    item = chunks.get(timeout=max(0.0, wait_for))
                except queue.Empty:
                    continue
                if item is None:
                    eof = True
                    break
                out.write(item)
                out.flush()
                nbytes += len(item)
                last_activity = time.monotonic()

            if killed_reason:
                _kill_group(proc, kill_grace)
                thread.join(timeout=1.0)
                return _Attempt(False, killed_reason, nbytes, time.monotonic() - start)

            # Stdout closed. Give the child a short, bounded window to exit.
            try:
                code = proc.wait(timeout=max(0.05, min(5.0, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                _kill_group(proc, kill_grace)
                thread.join(timeout=1.0)
                return _Attempt(
                    False,
                    f"closed output but did not exit ({nbytes} bytes)",
                    nbytes,
                    time.monotonic() - start,
                )
            thread.join(timeout=1.0)
            elapsed = time.monotonic() - start
            if nbytes == 0:
                if code == 0:
                    return _Attempt(False, "produced no output (exit 0)", 0, elapsed)
                return _Attempt(False, f"exited {code} with no output", 0, elapsed)
            if code != 0:
                return _Attempt(False, f"exited {code} ({nbytes} bytes)", nbytes, elapsed)
            return _Attempt(True, "", nbytes, elapsed)
        except BaseException:
            _kill_group(proc, kill_grace)
            raise
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the agent CLI, detect silent/stalled attempts, and fall back.",
        epilog=(
            "The command after `--` must contain the literal argument "
            f"{MODEL_TOKEN}; it is replaced with each attempt's model id."
        ),
    )
    parser.add_argument("--transcript", required=True, help="path to write the winning stdout to")
    parser.add_argument(
        "--stall-seconds",
        type=float,
        default=180.0,
        help="kill an attempt after this long with no stdout bytes (default: 180)",
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=2400.0,
        help="total budget across all attempts (default: 2400)",
    )
    parser.add_argument(
        "--kill-grace",
        type=float,
        default=3.0,
        help="seconds between SIGTERM and SIGKILL for a killed attempt (default: 3)",
    )
    parser.add_argument("--model", required=True, help="primary model id")
    parser.add_argument(
        "--fallback-model",
        default="",
        help="model id for one retry after a failure or stall (empty: no retry)",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command after `--`")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    command = list(args.command)
    if command and command[0] == "--":
        command.pop(0)
    if not command:
        parser.error("no command given after `--`")
    if not any(arg == MODEL_TOKEN for arg in command):
        parser.error(f"command must contain the {MODEL_TOKEN} placeholder as one argument")
    if args.stall_seconds <= 0:
        parser.error("--stall-seconds must be greater than 0")
    if args.max_seconds <= 0:
        parser.error("--max-seconds must be greater than 0")
    if args.kill_grace < 0:
        parser.error("--kill-grace must be 0 or greater")

    transcript = Path(args.transcript)
    transcript.parent.mkdir(parents=True, exist_ok=True)

    attempts = [args.model]
    fallback = args.fallback_model.strip()
    if fallback:
        attempts.append(fallback)

    deadline = time.monotonic() + args.max_seconds
    last_reason = "no attempt ran"
    for number, model in enumerate(attempts, 1):
        if deadline - time.monotonic() <= 0:
            last_reason = f"total budget of {args.max_seconds:.1f}s exhausted"
            print(f"FAIL: agent_guard: {last_reason}", file=sys.stderr, flush=True)
            break
        cmd = [model if arg == MODEL_TOKEN else arg for arg in command]
        attempt = _run_attempt(
            cmd, transcript, args.stall_seconds, deadline, args.kill_grace
        )
        if attempt.ok:
            print(
                f"OK: agent_guard: model={model} wrote {attempt.nbytes} bytes "
                f"in {attempt.elapsed:.1f}s -> {transcript}",
                file=sys.stderr,
                flush=True,
            )
            return 0
        last_reason = attempt.reason
        print(
            f"FAIL: agent_guard: attempt {number}/{len(attempts)} model={model} "
            f"{attempt.reason} after {attempt.elapsed:.1f}s ({attempt.nbytes} bytes)",
            file=sys.stderr,
            flush=True,
        )
        if number < len(attempts):
            next_model = attempts[number]
            verb = "retrying" if next_model == model else "falling back to"
            print(
                f"::warning::agent_guard: {verb} {next_model} after attempt "
                f"{number} failed ({attempt.reason})",
                file=sys.stderr,
                flush=True,
            )

    print(
        f"FAIL: agent_guard: all {len(attempts)} attempt(s) failed; last: {last_reason}",
        file=sys.stderr,
        flush=True,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

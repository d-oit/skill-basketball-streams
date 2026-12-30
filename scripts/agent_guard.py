#!/usr/bin/env python3
"""agent_guard.py — run the agent CLI with silence/stall detection and fallback.

`opencode run --format json` with some free models intermittently accepts a
request and never sends a byte (run 51958503317, 2026-12-26: zero bytes for 40
minutes, then candidate extraction failed on an empty transcript). The stall is
per request, so the short PONG probe can pass and the full run still hang.

This wrapper streams the child's stdout to `--transcript`. An attempt fails if
it writes nothing for `--stall-seconds`, exceeds the shared `--max-seconds`
budget, exceeds `--max-memory-mb` resident memory across its process group,
exits non-zero, or exits 0 with no output. Its process group is killed and the
command is retried once with `--fallback-model`. Each attempt starts with a
fresh transcript, so output from a failed attempt is never mixed with a later
attempt's. If every attempt fails, the transcript holds the last attempt's
partial output and the guard exits 1.

The memory cap exists because four active runtime runs were stopped by the
GitHub runner 143-173 s into `opencode run` with SIGTERM and "The runner has
received a shutdown signal". Their logs carry no kernel OOM line, so memory
pressure is the working cause, not a proven one. Killing an over-cap attempt
keeps the runner alive and lets the fallback model run.

The command after `--` must contain the literal argument `{model}`; it is
replaced with each attempt's model id. Other arguments, including the prompt,
are passed through unchanged.

Exit codes:
    0  an attempt wrote output and exited 0
    1  no attempt succeeded
    2  usage error (bad flags, no command, or no `{model}` placeholder)

Structured telemetry (issue #148): `--telemetry-out PATH` writes a JSON
document recording every attempt — model, elapsed time, bytes written, failure
reason, cancellation source — so a cancelled or timed-out run is
distinguishable from a valid zero-candidate run in the job summary.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

MODEL_TOKEN = "{model}"
MEMORY_POLL_SECONDS = 1.0


class _Attempt(NamedTuple):
    ok: bool
    reason: str
    nbytes: int
    elapsed: float
    model: str = ""
    outcome: str = ""
    peak_rss_bytes: int = 0


def _classify_outcome(reason: str, nbytes: int) -> str:
    """Map a failure reason to a stable terminal outcome code (issue #148)."""
    if not reason:
        return "SUCCESS"
    lower = reason.lower()
    if "memory limit" in lower:
        return "FAILED_MEMORY"
    if "timed out" in lower or "budget" in lower:
        return "FAILED_TIMEOUT"
    if "silent" in lower or "stalled" in lower:
        return "FAILED_STALL"
    if "could not start" in lower:
        return "FAILED_START"
    if "no output" in lower:
        return "FAILED_NO_OUTPUT"
    if "exited" in lower:
        return "FAILED_EXIT"
    return "FAILED_UNKNOWN"


def _page_size() -> int:
    try:
        return os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        return 4096


def _read_proc_stat(pid: int, page_size: int) -> tuple[int, int, int] | None:
    """Return `(ppid, pgrp, rss_bytes)` for `pid`, or None if it is gone."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    close = raw.rfind(")")
    if close < 0:
        return None
    fields = raw[close + 2 :].split()
    if len(fields) < 22:
        return None
    try:
        ppid = int(fields[1])
        pgrp = int(fields[2])
        pages = max(0, int(fields[21]))
    except ValueError:
        return None
    return ppid, pgrp, pages * page_size


def _process_tree_rss_bytes(root_pid: int) -> int:
    """Resident memory of `root_pid`, its process group and its descendants.

    `opencode` starts in its own session, so server children inherit the
    process group even when they are not direct children. Descendants that
    start another session are still reached through the PPID chain. Returns 0
    where `/proc` is unavailable (non-Linux); the cap is a no-op there.
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return 0
    page_size = _page_size()
    rows: dict[int, tuple[int, int, int]] = {}
    for entry in proc.iterdir():
        if entry.name.isdigit():
            stat = _read_proc_stat(int(entry.name), page_size)
            if stat is not None:
                rows[int(entry.name)] = stat
    children: dict[int, list[int]] = {}
    for pid, (ppid, _pgrp, _rss) in rows.items():
        children.setdefault(ppid, []).append(pid)
    visited = {pid for pid, (_ppid, pgrp, _rss) in rows.items() if pgrp == root_pid}
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        if pid in visited:
            continue
        visited.add(pid)
        stack.extend(children.get(pid, ()))
    return sum(rows.get(pid, (0, 0, 0))[2] for pid in visited)


def _signal_group(proc: subprocess.Popen, graceful: bool) -> None:
    try:
        if os.name == "posix":
            sig = signal.SIGTERM if graceful else signal.SIGKILL
            os.killpg(os.getpgid(proc.pid), sig)
        elif graceful:
            proc.terminate()
        else:
            proc.kill()
    except OSError:
        pass


def _kill_group(proc: subprocess.Popen, grace: float) -> None:
    """Terminate the child and everything in its process group."""
    _signal_group(proc, graceful=True)
    try:
        proc.wait(timeout=max(0.0, grace))
        return
    except subprocess.TimeoutExpired:
        pass
    _signal_group(proc, graceful=False)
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
    *,
    max_memory_bytes: int = 0,
) -> _Attempt:
    """Run one attempt, streaming stdout into ``transcript`` until it ends or stalls."""
    start = time.monotonic()
    with open(transcript, "wb") as out:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                bufsize=0,
                start_new_session=(os.name == "posix"),
            )
        except OSError as exc:
            return _Attempt(False, f"could not start: {exc}", 0, 0.0)

        chunks: queue.Queue[bytes | None] = queue.Queue()

        def _reader() -> None:
            try:
                while chunk := proc.stdout.read(65536):
                    chunks.put(chunk)
            except (OSError, ValueError):
                pass
            finally:
                chunks.put(None)

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()

        nbytes = 0
        last_activity = start
        peak_rss = 0
        last_memory_check = 0.0
        reason = ""
        try:
            while True:
                now = time.monotonic()
                if now - last_memory_check >= MEMORY_POLL_SECONDS:
                    last_memory_check = now
                    rss = _process_tree_rss_bytes(proc.pid)
                    peak_rss = max(peak_rss, rss)
                    if max_memory_bytes and rss > max_memory_bytes:
                        reason = (
                            f"memory limit exceeded: {rss / (1024 * 1024):.1f} MiB "
                            f"> {max_memory_bytes / (1024 * 1024):.0f} MiB"
                        )
                        break
                remaining = deadline - now
                silent_for = now - last_activity
                if remaining <= 0:
                    reason = f"timed out after {max(deadline - start, 0.0):.1f}s"
                    break
                if silent_for >= stall_seconds:
                    state = "silent" if nbytes == 0 else "stalled"
                    reason = f"{state} for {silent_for:.1f}s ({nbytes} bytes)"
                    break
                wait_for = max(0.0, min(stall_seconds - silent_for, remaining))
                until_memory_check = max(
                    0.0, MEMORY_POLL_SECONDS - (now - last_memory_check)
                )
                wait_for = min(wait_for, until_memory_check)
                try:
                    item = chunks.get(timeout=wait_for)
                except queue.Empty:
                    continue
                if item is None:
                    break
                out.write(item)
                out.flush()
                nbytes += len(item)
                last_activity = time.monotonic()

            if reason:
                _kill_group(proc, kill_grace)
                thread.join(timeout=1.0)
                return _Attempt(
                    False,
                    reason,
                    nbytes,
                    time.monotonic() - start,
                    peak_rss_bytes=peak_rss,
                )

            # stdout closed; give the child a short, bounded window to exit.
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
                    peak_rss_bytes=peak_rss,
                )
            thread.join(timeout=1.0)
            elapsed = time.monotonic() - start
            if code != 0:
                if nbytes == 0:
                    reason = f"exited {code} with no output"
                else:
                    reason = f"exited {code} ({nbytes} bytes)"
                return _Attempt(
                    False, reason, nbytes, elapsed, peak_rss_bytes=peak_rss
                )
            if nbytes == 0:
                return _Attempt(
                    False,
                    "produced no output (exit 0)",
                    0,
                    elapsed,
                    peak_rss_bytes=peak_rss,
                )
            return _Attempt(True, "", nbytes, elapsed, peak_rss_bytes=peak_rss)
        except BaseException:
            _kill_group(proc, kill_grace)
            raise
        finally:
            try:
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
    parser.add_argument(
        "--max-memory-mb",
        type=float,
        default=0.0,
        help=(
            "kill an attempt when its process group uses more than this many "
            "MiB of resident memory (default: 0 = no limit)"
        ),
    )
    parser.add_argument("--model", required=True, help="primary model id")
    parser.add_argument(
        "--fallback-model",
        default="",
        help="model id for one retry after a failure or stall (empty: no retry)",
    )
    parser.add_argument(
        "--telemetry-out",
        default="",
        help="write structured attempt telemetry JSON here (issue #148)",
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
    if args.max_memory_mb < 0:
        parser.error("--max-memory-mb must be 0 or greater")
    max_memory_bytes = int(args.max_memory_mb * 1024 * 1024)

    transcript = Path(args.transcript)
    transcript.parent.mkdir(parents=True, exist_ok=True)

    attempts = [args.model]
    fallback = args.fallback_model.strip()
    if fallback:
        attempts.append(fallback)

    deadline = time.monotonic() + args.max_seconds
    last_reason = "no attempt succeeded"
    ran = 0
    telemetry_attempts: list[dict] = []
    started_at = datetime.now(timezone.utc).isoformat()
    final_outcome = "FAILED_UNKNOWN"

    def _write_telemetry() -> None:
        if not args.telemetry_out:
            return
        payload = {
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "outcome": final_outcome,
            "max_seconds": args.max_seconds,
            "stall_seconds": args.stall_seconds,
            "max_memory_mb": args.max_memory_mb if args.max_memory_mb > 0 else None,
            "attempts": telemetry_attempts,
        }
        target = Path(args.telemetry_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    for number, model in enumerate(attempts, 1):
        if time.monotonic() >= deadline:
            last_reason = f"total budget of {args.max_seconds:.1f}s exhausted"
            telemetry_attempts.append({
                "attempt": number,
                "model": model,
                "outcome": "FAILED_BUDGET_EXHAUSTED",
                "reason": last_reason,
                "elapsed_seconds": 0.0,
                "bytes": 0,
                "peak_rss_mb": 0.0,
            })
            final_outcome = "FAILED_BUDGET_EXHAUSTED"
            break
        if number > 1:
            previous = attempts[number - 2]
            verb = "retrying" if model == previous else "falling back to"
            print(
                f"::warning::agent_guard: {verb} {model} after attempt {number - 1} "
                f"failed ({last_reason})",
                file=sys.stderr,
                flush=True,
            )
        ran += 1
        cmd = [model if arg == MODEL_TOKEN else arg for arg in command]
        attempt = _run_attempt(
            cmd,
            transcript,
            args.stall_seconds,
            deadline,
            args.kill_grace,
            max_memory_bytes=max_memory_bytes,
        )
        outcome = "SUCCESS" if attempt.ok else _classify_outcome(attempt.reason, attempt.nbytes)
        telemetry_attempts.append({
            "attempt": number,
            "model": model,
            "outcome": outcome,
            "reason": attempt.reason,
            "elapsed_seconds": round(attempt.elapsed, 1),
            "bytes": attempt.nbytes,
            "peak_rss_mb": round(attempt.peak_rss_bytes / (1024 * 1024), 1),
        })
        if attempt.ok:
            final_outcome = "SUCCESS"
            print(
                f"OK: agent_guard: model={model} wrote {attempt.nbytes} bytes "
                f"in {attempt.elapsed:.1f}s -> {transcript}",
                file=sys.stderr,
                flush=True,
            )
            _write_telemetry()
            return 0
        last_reason = attempt.reason
        print(
            f"FAIL: agent_guard: attempt {number}/{len(attempts)} model={model} "
            f"{attempt.reason} after {attempt.elapsed:.1f}s ({attempt.nbytes} bytes)",
            file=sys.stderr,
            flush=True,
        )

    final_outcome = (
        telemetry_attempts[-1]["outcome"] if telemetry_attempts else "FAILED_NO_ATTEMPTS"
    )
    print(
        f"FAIL: agent_guard: {ran} attempt(s) failed; last: {last_reason}",
        file=sys.stderr,
        flush=True,
    )
    _write_telemetry()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

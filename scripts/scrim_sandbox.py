#!/usr/bin/env python3
"""scrim_sandbox.py — fetch pages through Scrim inside a fail-closed namespace.

Scrim v0.3.0 honours `SCRIM_PROXY` for the document and every subresource, but
its README is explicit that this is only the transport half: it must run where
direct egress is impossible. This module supplies the other half without
adding a new browser stack:

* the parent starts an SSRF-filtering HTTP CONNECT proxy on a Unix socket;
* each URL runs in a fresh `unshare -Urn` network namespace with only loopback;
* a loopback TCP forwarder in the namespace reaches the host proxy socket;
* Scrim gets `SCRIM_PROXY`, `SCRIM_REQUIRE_PROXY=1` and `SCRIM_ENABLE=1`;
* a result is usable only if Scrim exits 0 and produced a readable page; a
  navigation failure is never a success. The caller (`sporteurope_evidence.py`)
  additionally accepts it only when the expected page title is visible and the
  page still carries Basketball plus a media marker.

This is discovery evidence, not stream proof: Scrim does not play media.

Usage:
    python3 scripts/scrim_sandbox.py fetch --binary .tmp/scrim/target/release/scrim \
        --urls .tmp/urls.json --out .tmp/scrim-results.json

The worker subcommand is internal and is invoked inside `unshare`.
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    from render_ladder import (
        SCRIM_PINNED_VERSION,
        _scrim_release_version,
        ssrf_guard_reason,
    )
except ImportError:  # imported as a package module
    from scripts.render_ladder import (  # type: ignore
        SCRIM_PINNED_VERSION,
        _scrim_release_version,
        ssrf_guard_reason,
    )

DEFAULT_TIMEOUT = 45.0
DEFAULT_CONCURRENCY = 2
ALLOWED_PORTS = frozenset({80, 443})
MAX_HEADER = 16_384
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
BASKETBALL_MARKER = "basketball"
# The main Sporteurope asset carries its state in the page header:
#   <p class="mb-0 asset-meta__date"><time ...>...</time>
#     <app-asset-badges ...><span ...> UPCOMING </span>...
# Related asset cards use different classes, so this anchor deliberately does
# not match a sidebar "UPCOMING" badge belonging to another game.
MAIN_EVENT_STATUS_RE = re.compile(
    r'<p[^>]*class="[^"]*\basset-meta__date\b[^"]*"[^>]*>.*?'
    r'<time[^>]*datetime="([^"]+)"[^>]*>.*?</time>.*?'
    r'<app-asset-badges\b.*?<span[^>]*>\s*(?:<!---->\s*)?([A-Za-z]+)\s*</span>',
    re.IGNORECASE | re.DOTALL,
)


def page_title(html: str) -> str:
    match = TITLE_RE.search(html or "")
    if not match:
        return ""
    return re.sub(r"\s+", " ", html_lib.unescape(match.group(1))).strip()


def page_summary(html: str) -> dict:
    body = html or ""
    main_event = MAIN_EVENT_STATUS_RE.search(body)
    return {
        "title": page_title(body),
        "basketball_marker": BASKETBALL_MARKER in body.lower(),
        "event_start": main_event.group(1).strip() if main_event else "",
        "event_status": main_event.group(2).strip().upper() if main_event else "",
        "stream_marker": (
            "video-livestream" in body.lower()
            or "<video" in body.lower()
            or '"videoobject"' in body.lower()
            or ".m3u8" in body.lower() or ".mpd" in body.lower()
        ),
        "navigation_failed": "Navigation failed:" in body,
        "html_bytes": len(body.encode("utf-8", "replace")),
        "html_sha256": hashlib.sha256(body.encode("utf-8", "replace")).hexdigest(),
        "has_stream_evidence": False,
    }


def _is_public(address: str) -> tuple[bool, str]:
    import ipaddress

    try:
        value = ipaddress.ip_address(address)
    except ValueError:
        return False, f"unparseable address {address!r}"
    if (
        value.is_loopback or value.is_private or value.is_link_local
        or value.is_reserved or value.is_multicast or value.is_unspecified
    ):
        return False, f"non-public address {value}"
    return True, "public address policy"


def public_target(host: str, port: int) -> tuple[list[str], str]:
    """Resolve a CONNECT target and refuse any non-public answer."""
    if port not in ALLOWED_PORTS:
        return [], f"port {port} is not 80/443"
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return [], f"DNS resolution failed for {host}: {exc}"
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
        ok, reason = _is_public(address)
        if not ok:
            return addresses, reason
    if not addresses:
        return [], f"{host} resolved to no address"
    return addresses, "public address policy"


def _connect_address(host: str, port: int, addresses: list[str]) -> socket.socket:
    last: OSError | None = None
    for address in addresses:
        try:
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(15)
            sock.connect((address, port))
            return sock
        except OSError as exc:
            last = exc
    raise last or OSError(f"could not connect to {host}:{port}")


def _pipe(left: socket.socket, right: socket.socket) -> None:
    try:
        while True:
            data = left.recv(65536)
            if not data:
                break
            right.sendall(data)
    except OSError:
        pass
    finally:
        try:
            right.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class _ProxyHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server: "PolicyProxy" = self.server.proxy  # type: ignore[attr-defined]
        buffer = b""
        try:
            while b"\r\n\r\n" not in buffer and len(buffer) < MAX_HEADER:
                chunk = self.request.recv(4096)
                if not chunk:
                    return
                buffer += chunk
            header = buffer.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
            lines = header.split("\r\n")
            parts = lines[0].split()
            if len(parts) < 2 or parts[0].upper() != "CONNECT":
                server.log("deny", header[:200], "CONNECT required")
                self.request.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
                return
            target = parts[1]
            host, _, port_text = target.rpartition(":")
            if not host:
                host, port_text = target, "443"
            try:
                port = int(port_text)
            except ValueError:
                server.log("deny", target, "invalid port")
                self.request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                return
            addresses, reason = public_target(host, port)
            if not addresses or reason != "public address policy":
                server.log("deny", target, reason, addresses)
                self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            server.log("allow", target, reason, addresses)
            try:
                upstream = _connect_address(host, port, addresses)
            except OSError as exc:
                server.log("deny", target, f"connect failed: {exc}", addresses)
                self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                return
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            forward = threading.Thread(
                target=_pipe, args=(self.request, upstream), daemon=True
            )
            forward.start()
            _pipe(upstream, self.request)
            forward.join(timeout=5)
            upstream.close()
        except OSError as exc:
            # A client that closed early is not a policy denial. Keeping the two
            # apart is what makes the proxy ledger usable as evidence.
            server.log("error", "handler", f"{type(exc).__name__}: {exc}")
        finally:
            try:
                self.request.close()
            except OSError:
                pass


class ThreadingUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class PolicyProxy:
    """Host-side SSRF-filtering CONNECT proxy over a Unix socket."""

    def __init__(self, socket_path: Path, log_path: Path):
        self.socket_path = socket_path
        self.log_path = log_path
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        self.server = ThreadingUnixServer(str(self.socket_path), _ProxyHandler)
        self.server.proxy = self  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def log(self, decision: str, target: str, reason: str, addresses=None) -> None:
        row = {
            "ts": time.time(),
            "decision": decision,
            "target": target[:300],
            "reason": reason,
            "addresses": addresses or [],
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass


class _ForwardHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        proxy_sock = self.server.proxy_sock  # type: ignore[attr-defined]
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(proxy_sock)
        except OSError as exc:
            raise SystemExit(f"forwarder cannot reach host proxy: {exc}") from exc
        forward = threading.Thread(
            target=_pipe, args=(self.request, upstream), daemon=True
        )
        forward.start()
        _pipe(upstream, self.request)
        forward.join(timeout=5)
        upstream.close()


class ThreadingTcpForwarder(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _start_forwarder(proxy_sock: Path) -> tuple[ThreadingTcpForwarder, int]:
    server = ThreadingTcpForwarder(("127.0.0.1", 0), _ForwardHandler)
    server.proxy_sock = str(proxy_sock)  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    server._thread = thread  # type: ignore[attr-defined]
    return server, port


def worker(url: str, binary: str, proxy_sock: Path, out: Path, timeout: float) -> int:
    """Run one URL inside the already-isolated namespace.

    Scrim is launched directly rather than through `ScrimRung.fetch`: the rung
    performs a hostname SSRF check before launching, and DNS intentionally does
    not work inside this namespace. The parent performs that guard while it
    still has DNS; the proxy checks every resulting CONNECT target again.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    row: dict = {"url": url, "ok": False, "error": "", "skipped": False}
    started = time.monotonic()
    try:
        subprocess.run(
            ["ip", "link", "set", "lo", "up"], check=True,
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        row["error"] = f"cannot bring loopback up: {exc}"
        out.write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
        return 1
    forwarder = None
    try:
        version = _scrim_release_version(binary)
        if version != SCRIM_PINNED_VERSION:
            row["error"] = (
                f"scrim {version or 'unknown'} != pinned {SCRIM_PINNED_VERSION}"
            )
            row["skipped"] = True
            return 1
        forwarder, port = _start_forwarder(proxy_sock)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(out.parent),
            "TMPDIR": str(out.parent),
            "LANG": "C.UTF-8",
            "SSL_CERT_FILE": os.environ.get("SSL_CERT_FILE", ""),
            "SSL_CERT_DIR": os.environ.get("SSL_CERT_DIR", ""),
            "SCRIM_ENABLE": "1",
            "SCRIM_REQUIRE_PROXY": "1",
            "SCRIM_PROXY": f"http://127.0.0.1:{port}",
        }
        env = {key: value for key, value in env.items() if value}
        completed = subprocess.run(
            [binary, "fetch", url, "--dump", "html"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
        )
        html = completed.stdout or ""
        row.update(
            {
                "ok": completed.returncode == 0 and bool(html.strip()),
                "returncode": completed.returncode,
                "error": (completed.stderr or "").strip()[-2000:],
            }
        )
        row.update(page_summary(html))
        (out.parent / "page.html").write_text(html, encoding="utf-8")
    except subprocess.TimeoutExpired:
        row["error"] = f"scrim exceeded {timeout:g}s and was killed"
    except Exception as exc:  # noqa: BLE001 - a failed render is a record
        row["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if forwarder is not None:
            forwarder.shutdown()
            forwarder.server_close()
            forwarder._thread.join(timeout=5)  # type: ignore[attr-defined]
    row["elapsed_seconds"] = round(time.monotonic() - started, 3)
    out.write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if row.get("ok") else 1


@dataclass
class SandboxResult:
    url: str
    ok: bool
    title: str
    basketball_marker: bool
    navigation_failed: bool
    error: str
    elapsed_seconds: float
    html_bytes: int
    stream_marker: bool = False
    event_start: str = ""
    event_status: str = ""

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def fetch_many(
    urls: list[dict],
    *,
    binary: str,
    work_dir: Path,
    timeout: float = DEFAULT_TIMEOUT,
    concurrency: int = DEFAULT_CONCURRENCY,
    runner: Callable[[list[str]], subprocess.CompletedProcess] | None = None,
) -> list[SandboxResult]:
    """Fetch URLs in isolated namespaces; one result per input row."""
    work_dir.mkdir(parents=True, exist_ok=True)
    proxy = PolicyProxy(work_dir / "proxy.sock", work_dir / "proxy-log.jsonl")
    run = runner or (
        lambda command: subprocess.run(
            command, capture_output=True, text=True, timeout=timeout + 40
        )
    )

    def one(item: dict) -> SandboxResult:
        url = str(item.get("url") or "")
        ident = str(item.get("id") or hashlib.sha256(url.encode()).hexdigest()[:12])
        result_dir = work_dir / "workers" / ident
        result_dir.mkdir(parents=True, exist_ok=True)
        out = result_dir / "result.json"
        guard = ssrf_guard_reason(url)
        if guard:
            return SandboxResult(url, False, "", False, False, f"SSRF guard: {guard}", 0.0, 0)
        command = [
            "unshare", "-Urn", sys.executable, str(Path(__file__).resolve()),
            "worker", "--binary", binary, "--url", url,
            "--proxy-sock", str(proxy.socket_path),
            "--out", str(out), "--timeout", str(timeout),
        ]
        try:
            completed = run(command)
            stderr = (completed.stderr or "").strip()[-1000:]
        except subprocess.TimeoutExpired:
            return SandboxResult(url, False, "", False, False, "sandbox timed out", 0.0, 0)
        except OSError as exc:
            return SandboxResult(url, False, "", False, False, f"{type(exc).__name__}: {exc}", 0.0, 0)
        if not out.is_file():
            return SandboxResult(
                url, False, "", False, False,
                f"sandbox produced no result: {stderr or 'no output'}", 0.0, 0,
            )
        try:
            row = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return SandboxResult(url, False, "", False, False, f"unreadable result: {exc}", 0.0, 0)
        navigation_failed = bool(row.get("navigation_failed")) or "Navigation failed:" in str(row.get("error", ""))
        ok = bool(row.get("ok")) and not navigation_failed and bool(row.get("title"))
        return SandboxResult(
            url=url,
            ok=ok,
            title=str(row.get("title") or ""),
            basketball_marker=bool(row.get("basketball_marker")),
            navigation_failed=navigation_failed,
            error=str(row.get("error") or stderr or ""),
            elapsed_seconds=float(row.get("elapsed_seconds") or 0.0),
            html_bytes=int(row.get("html_bytes") or 0),
            stream_marker=bool(row.get("stream_marker")),
            event_start=str(row.get("event_start") or ""),
            event_status=str(row.get("event_status") or ""),
        )

    try:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            return list(pool.map(one, urls))
    finally:
        proxy.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    fetch = sub.add_parser("fetch")
    fetch.add_argument("--binary", required=True)
    fetch.add_argument("--urls", required=True)
    fetch.add_argument("--out", required=True)
    fetch.add_argument("--work-dir", default=None)
    fetch.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    fetch.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    worker_parser = sub.add_parser("worker")
    worker_parser.add_argument("--binary", required=True)
    worker_parser.add_argument("--url", required=True)
    worker_parser.add_argument("--proxy-sock", required=True)
    worker_parser.add_argument("--out", required=True)
    worker_parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args()

    if args.mode == "worker":
        return worker(
            args.url, args.binary, Path(args.proxy_sock), Path(args.out), args.timeout
        )

    urls = json.loads(Path(args.urls).read_text(encoding="utf-8"))
    if not isinstance(urls, list):
        parser.error("--urls must contain a JSON list")
    work = Path(args.work_dir or (Path(args.out).parent / "scrim-sandbox"))
    rows = fetch_many(
        urls, binary=args.binary, work_dir=work,
        timeout=args.timeout, concurrency=args.concurrency,
    )
    payload = {
        "url_count": len(rows),
        "ok": sum(row.ok for row in rows),
        "failed": sum(not row.ok for row in rows),
        "results": [row.as_dict() for row in rows],
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: payload[k] for k in ("url_count", "ok", "failed")}, indent=2))
    return 0 if payload["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

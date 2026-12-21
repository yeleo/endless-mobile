#!/usr/bin/env python3
"""Lightweight local dev HTTP server for WeChat DevTools & Web bundle testing.

Serves <dist_dir> (default: ~/es_build/web_dist):
  - /core.tar            -> auto-negotiates core.tar.br / core.tar.gz / core.tar
  - /asset_index.json    -> auto-negotiates asset_index.json.gz / asset_index.json
  - /assets/*            -> maps to <dist_dir>/cdn_assets/assets/* with Range & CORS
  - /*                   -> falls back to <dist_dir>/* or <dist_dir>/cdn_assets/*
Supports HTTP 206 Partial Content (Range) for streaming MP3/WAV audio and full CORS.
"""

from __future__ import annotations

import argparse
import http.server
import mimetypes
import re
import socketserver
import threading
import time
import urllib.parse
from collections import OrderedDict
from pathlib import Path

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/octet-stream", ".br")
mimetypes.add_type("application/x-tar", ".tar")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("application/json", ".json")

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
MAX_CACHE_FILE_BYTES = 2 * 1024 * 1024


class MemoryLruCache:
    """Thread-safe in-memory LRU cache to eliminate slow WSL/disk reads in local dev."""

    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes
        self.total_bytes = 0
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[int, int, bytes]] = OrderedDict()

    def get(self, key: str, mtime_ns: int, size: int) -> bytes | None:
        if self.max_bytes <= 0:
            return None
        with self._lock:
            item = self._entries.get(key)
            if not item:
                return None
            c_mtime, c_size, data = item
            if c_mtime != mtime_ns or c_size != size:
                self._entries.pop(key, None)
                self.total_bytes -= c_size
                return None
            self._entries.move_to_end(key)
            return data

    def put(self, key: str, mtime_ns: int, data: bytes) -> None:
        size = len(data)
        if self.max_bytes <= 0 or size > MAX_CACHE_FILE_BYTES or size > self.max_bytes:
            return
        with self._lock:
            old = self._entries.pop(key, None)
            if old:
                self.total_bytes -= old[1]
            while self.total_bytes + size > self.max_bytes and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self.total_bytes -= evicted[1]
            self._entries[key] = (mtime_ns, size, data)
            self.total_bytes += size


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(dist_dir: Path, cache_mb: int = 64):
    cdn_dir = dist_dir / "cdn_assets"
    cache = MemoryLruCache(max(0, cache_mb) * 1024 * 1024)
    stats_lock = threading.Lock()
    stats = {"count": 0, "total_ms": 0.0}

    class DevHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def address_string(self) -> str:
            # Never perform reverse DNS lookup (avoids 1-2s stalls on Windows localhost).
            return self.client_address[0]

        def log_message(self, format: str, *args) -> None:
            print(f"[wechat-dev] {self.address_string()} - {format % args}", flush=True)

        def _record_latency(self, status: int, elapsed_ms: float, cache_hit: bool) -> None:
            with stats_lock:
                stats["count"] += 1
                stats["total_ms"] += elapsed_ms
                avg_ms = stats["total_ms"] / stats["count"]
                cnt = stats["count"]
            tag = "HIT" if cache_hit else "IO"
            if cnt <= 10 or cnt % 25 == 0 or elapsed_ms >= 200.0:
                print(
                    f"[wechat-dev] {status} {self.path} [{tag}] {elapsed_ms:.1f}ms (avg {avg_ms:.1f}ms, n={cnt})",
                    flush=True,
                )

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Range, Content-Type, Accept-Encoding")
            self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges, Content-Encoding")
            self.send_header("Accept-Ranges", "bytes")

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self) -> None:
            self._serve(head_only=True)

        def handle(self) -> None:
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError):
                pass

        def do_GET(self) -> None:
            self._serve(head_only=False)

        def _resolve_file(self, url_path: str, accept_enc: str) -> tuple[Path | None, str | None, str | None]:
            clean = urllib.parse.unquote(url_path.split("?", 1)[0])
            if clean in ("", "/"):
                clean = "/index.html"
            rel = clean.lstrip("/")
            if ".." in Path(rel).parts:
                return None, None, None

            # Auto-negotiate precompressed core.tar & asset_index.json (never serve stale compressed copies)
            if rel == "core.tar":
                raw_tar = dist_dir / "core.tar"
                raw_mtime = raw_tar.stat().st_mtime_ns if raw_tar.is_file() else 0
                br_tar = dist_dir / "core.tar.br"
                gz_tar = dist_dir / "core.tar.gz"
                if "br" in accept_enc and br_tar.is_file() and br_tar.stat().st_mtime_ns >= raw_mtime:
                    return br_tar, "br", "application/x-tar"
                if "gzip" in accept_enc and gz_tar.is_file() and gz_tar.stat().st_mtime_ns >= raw_mtime:
                    return gz_tar, "gzip", "application/x-tar"
                if raw_tar.is_file():
                    return raw_tar, None, "application/x-tar"

            if rel == "asset_index.json":
                fresh_raw = None
                for cand in (dist_dir / "asset_index.json", cdn_dir / "asset_index.json"):
                    if cand.is_file():
                        fresh_raw = cand
                        break
                raw_mtime = fresh_raw.stat().st_mtime_ns if fresh_raw else 0
                gz_idx = dist_dir / "asset_index.json.gz"
                if "gzip" in accept_enc and gz_idx.is_file() and gz_idx.stat().st_mtime_ns >= raw_mtime:
                    return gz_idx, "gzip", "application/json; charset=utf-8"
                if fresh_raw:
                    return fresh_raw, None, "application/json; charset=utf-8"

            # Direct /assets/* -> cdn_assets/assets/*
            for root in (dist_dir, cdn_dir):
                cand = (root / rel).resolve()
                try:
                    cand.relative_to(root.resolve())
                except ValueError:
                    continue
                if cand.is_file():
                    ctype, _ = mimetypes.guess_type(str(cand))
                    return cand, None, ctype or "application/octet-stream"

            return None, None, None

        def _serve(self, head_only: bool) -> None:
            t0 = time.perf_counter()
            accept_enc = self.headers.get("Accept-Encoding", "").lower()
            fpath, enc, ctype = self._resolve_file(self.path, accept_enc)
            if not fpath:
                body = b"Not Found"
                self.send_response(404)
                self._send_cors()
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                self._record_latency(404, (time.perf_counter() - t0) * 1000.0, False)
                return

            st = fpath.stat()
            file_size = st.st_size
            cache_hit = False
            cached_data: bytes | None = None
            if not head_only and file_size <= MAX_CACHE_FILE_BYTES:
                cached_data = cache.get(str(fpath), st.st_mtime_ns, file_size)
                if cached_data is not None:
                    cache_hit = True
                else:
                    cached_data = fpath.read_bytes()
                    cache.put(str(fpath), st.st_mtime_ns, cached_data)

            range_hdr = self.headers.get("Range")
            if range_hdr and enc is None:
                m = RANGE_RE.match(range_hdr.strip())
                if m:
                    s_str, e_str = m.groups()
                    start = int(s_str) if s_str else 0
                    end = int(e_str) if e_str else file_size - 1
                    end = min(end, file_size - 1)
                    if 0 <= start <= end < file_size:
                        length = end - start + 1
                        self.send_response(206)
                        self._send_cors()
                        self.send_header("Content-Type", ctype or "application/octet-stream")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                        self.send_header("Content-Length", str(length))
                        self.end_headers()
                        if not head_only:
                            if cached_data is not None:
                                self.wfile.write(cached_data[start : end + 1])
                            else:
                                with fpath.open("rb") as fh:
                                    fh.seek(start)
                                    self.wfile.write(fh.read(length))
                        self._record_latency(206, (time.perf_counter() - t0) * 1000.0, cache_hit)
                        return

            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", ctype or "application/octet-stream")
            if enc:
                self.send_header("Content-Encoding", enc)
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(file_size))
            self.send_header("Cache-Control", "no-cache" if fpath.name in ("asset_index.json", "core.tar", "core.tar.br", "core.tar.gz") else "public, max-age=3600")
            self.end_headers()
            if not head_only:
                if cached_data is not None:
                    self.wfile.write(cached_data)
                else:
                    with fpath.open("rb") as fh:
                        while True:
                            chunk = fh.read(65536)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
            self._record_latency(200, (time.perf_counter() - t0) * 1000.0, cache_hit)

    return DevHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="Local dev HTTP server for WeChat DevTools")
    parser.add_argument("--dist-dir", type=Path, default=Path.home() / "es_build" / "web_dist")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--cache-mb", type=int, default=64, help="In-memory LRU cache size in MB (default: 64)")
    args = parser.parse_args()

    dist_dir = args.dist_dir.expanduser().resolve()
    if not dist_dir.is_dir():
        print(f"[ERROR] dist dir does not exist: {dist_dir}", flush=True)
        return 1

    server = ThreadingHTTPServer((args.host, args.port), make_handler(dist_dir, cache_mb=args.cache_mb))
    print(f"[wechat-dev] serving {dist_dir} at http://{args.host}:{args.port}/ (cache={args.cache_mb}MB)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[wechat-dev] stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

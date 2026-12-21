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
import urllib.parse
from pathlib import Path

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/octet-stream", ".br")
mimetypes.add_type("application/x-tar", ".tar")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("application/json", ".json")

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(dist_dir: Path):
    cdn_dir = dist_dir / "cdn_assets"

    class DevHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            print(f"[wechat-dev] {self.address_string()} - {format % args}", flush=True)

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

        def do_GET(self) -> None:
            self._serve(head_only=False)

        def _resolve_file(self, url_path: str, accept_enc: str) -> tuple[Path | None, str | None, str | None]:
            clean = urllib.parse.unquote(url_path.split("?", 1)[0])
            if clean in ("", "/"):
                clean = "/index.html"
            rel = clean.lstrip("/")
            if ".." in Path(rel).parts:
                return None, None, None

            # Auto-negotiate precompressed core.tar & asset_index.json
            if rel == "core.tar":
                if "br" in accept_enc and (dist_dir / "core.tar.br").is_file():
                    return dist_dir / "core.tar.br", "br", "application/x-tar"
                if "gzip" in accept_enc and (dist_dir / "core.tar.gz").is_file():
                    return dist_dir / "core.tar.gz", "gzip", "application/x-tar"
                if (dist_dir / "core.tar").is_file():
                    return dist_dir / "core.tar", None, "application/x-tar"

            if rel == "asset_index.json":
                if "gzip" in accept_enc and (dist_dir / "asset_index.json.gz").is_file():
                    return dist_dir / "asset_index.json.gz", "gzip", "application/json; charset=utf-8"
                for cand in (dist_dir / "asset_index.json", cdn_dir / "asset_index.json"):
                    if cand.is_file():
                        return cand, None, "application/json; charset=utf-8"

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
                return

            file_size = fpath.stat().st_size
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
                            with fpath.open("rb") as fh:
                                fh.seek(start)
                                self.wfile.write(fh.read(length))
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
                with fpath.open("rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)

    return DevHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="Local dev HTTP server for WeChat DevTools")
    parser.add_argument("--dist-dir", type=Path, default=Path.home() / "es_build" / "web_dist")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()

    dist_dir = args.dist_dir.expanduser().resolve()
    if not dist_dir.is_dir():
        print(f"[ERROR] dist dir does not exist: {dist_dir}", flush=True)
        return 1

    server = ThreadingHTTPServer((args.host, args.port), make_handler(dist_dir))
    print(f"[wechat-dev] serving {dist_dir} at http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[wechat-dev] stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

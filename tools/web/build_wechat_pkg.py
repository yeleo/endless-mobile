#!/usr/bin/env python3
"""Assemble a standalone WeChat Minigame package with zero '../' imports.

Copies:
  - web/minigame/wechat/* (game.js, game.json, project.config.json)
  - web/minigame/shared/weapp_adapter.js  -> js/weapp_adapter.js
  - web/minigame/shared/platform_bridge.js -> js/platform_bridge.js
  - web/js/cdn_loader.js                   -> js/cdn_loader.js
  - web/js/platform_input.js               -> js/platform_input.js
  - web/js/audio_bridge.js                 -> js/audio_bridge.js
  - <minigame-build>/endless-sky-web.js    -> endless-sky-web.js
  - <minigame-build>/endless-sky-web.wasm.br -> wasm/endless-sky-web.wasm.br

Verifies main package size <= 2 MB and zero '../' require() paths.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_PKG_LIMIT_BYTES = 2 * 1024 * 1024


def copy_file(src: Path, dst: Path) -> int:
    if not src.is_file():
        raise FileNotFoundError(f"Missing required file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst.stat().st_size


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble standalone WeChat minigame package")
    parser.add_argument(
        "--wasm-dir",
        type=Path,
        default=Path.home() / "es_build" / "wechat-build",
        help="Directory containing ES_MINIGAME=ON endless-sky-web.js and endless-sky-web.wasm.br",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path.home() / "es_build" / "wechat_pkg",
        help="Output WeChat minigame project directory",
    )
    parser.add_argument("--clean", action="store_true", help="Remove existing output directory first")
    parser.add_argument("--cdn-base", default="", help="Override cdnBaseUrl/coreTarUrl in output game.js only (never modifies repo source)")
    parser.add_argument("--appid", default="", help="Override appid in output project.config.json only (never modifies repo source)")
    args = parser.parse_args()

    wasm_dir = args.wasm_dir.expanduser().resolve()
    out_dir = args.out_dir.expanduser().resolve()

    if args.clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    wechat_src = REPO_ROOT / "web" / "minigame" / "wechat"
    shared_src = REPO_ROOT / "web" / "minigame" / "shared"
    web_js_src = REPO_ROOT / "web" / "js"

    files_to_copy = [
        (wechat_src / "game.js", out_dir / "game.js"),
        (wechat_src / "game.json", out_dir / "game.json"),
        (wechat_src / "project.config.json", out_dir / "project.config.json"),
        (shared_src / "weapp_adapter.js", out_dir / "js" / "weapp_adapter.js"),
        (shared_src / "platform_bridge.js", out_dir / "js" / "platform_bridge.js"),
        (web_js_src / "cdn_loader.js", out_dir / "js" / "cdn_loader.js"),
        (web_js_src / "platform_input.js", out_dir / "js" / "platform_input.js"),
        (web_js_src / "audio_bridge.js", out_dir / "js" / "audio_bridge.js"),
        (wasm_dir / "endless-sky-web.js", out_dir / "endless-sky-web.js"),
        (wasm_dir / "endless-sky-web.wasm.br", out_dir / "wasm" / "endless-sky-web.wasm.br"),
    ]

    total_bytes = 0
    print(f"[wechat_pkg] assembling -> {out_dir}")
    for src, dst in files_to_copy:
        if src.name in ("game.json", "project.config.json") and not src.is_file():
            continue
        size = copy_file(src, dst)
        total_bytes += size
        print(f"  + {dst.relative_to(out_dir).as_posix():<36} {size:>10,} B")

    # Inject optional dev/prod overrides into output directory ONLY (never pollute repo).
    if args.cdn_base:
        base = args.cdn_base.rstrip("/")
        game_js_out = out_dir / "game.js"
        txt = game_js_out.read_text(encoding="utf-8")
        txt_new, n1 = re.subn(
            r'cdnBaseUrl:\s*"[^"]*"',
            f'cdnBaseUrl: "{base}"',
            txt,
            count=1,
        )
        txt_new, n2 = re.subn(
            r'coreTarUrl:\s*"[^"]*"',
            f'coreTarUrl: "{base}/core.tar"',
            txt_new,
            count=1,
        )
        if n1 == 0 or n2 == 0:
            raise RuntimeError(f"Failed to patch cdnBaseUrl/coreTarUrl in {game_js_out} (n1={n1}, n2={n2})")
        game_js_out.write_text(txt_new, encoding="utf-8")
        total_bytes += game_js_out.stat().st_size - len(txt.encode("utf-8"))
        print(f"[wechat_pkg] injected cdnBaseUrl={base} into output game.js")

    if args.appid or (args.cdn_base and ("127.0.0.1" in args.cdn_base or "localhost" in args.cdn_base)):
        cfg_path = out_dir / "project.config.json"
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if args.appid:
                cfg["appid"] = args.appid
            if args.cdn_base and ("127.0.0.1" in args.cdn_base or "localhost" in args.cdn_base):
                cfg.setdefault("setting", {})["urlCheck"] = False
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[wechat_pkg] updated output project.config.json (appid={cfg.get('appid')}, urlCheck={cfg.get('setting', {}).get('urlCheck')})")

    # Verify zero '../' require paths in assembled JS files
    parent_req_re = re.compile(r"""require\s*\(\s*['"]\.\./""")
    bad_refs = []
    for js_file in sorted(out_dir.rglob("*.js")):
        if js_file.name == "endless-sky-web.js":
            continue
        txt = js_file.read_text(encoding="utf-8", errors="ignore")
        if parent_req_re.search(txt):
            bad_refs.append(js_file.relative_to(out_dir).as_posix())

    total_mb = total_bytes / (1024 * 1024)
    print(f"[wechat_pkg] TOTAL MAIN PACKAGE: {total_bytes:,} B ({total_mb:.3f} MB) / limit {MAIN_PKG_LIMIT_BYTES:,} B (2.000 MB)")

    if bad_refs:
        print(f"[ERROR] Found parent '../' require() in: {bad_refs}", file=sys.stderr)
        return 1
    if total_bytes > MAIN_PKG_LIMIT_BYTES:
        print(f"[ERROR] Main package exceeds 2 MB limit: {total_bytes:,} > {MAIN_PKG_LIMIT_BYTES:,}", file=sys.stderr)
        return 1

    print("[wechat_pkg] OK: standalone package ready for WeChat DevTools.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

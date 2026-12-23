#!/usr/bin/env python3
"""Single-origin production release assembler for 《沧茫星穹》.

Assembles two clean production outputs inside ~/es_build/ (never polluting git):
  1. site_dist/       - Complete static Nginx origin root (Web entry + shared asset pool + rendered nginx_site.conf)
  2. wechat_release/  - Standalone WeChat minigame package with injected prod config (urlCheck: true)

Usage:
  python3 tools/web/build_prod_release.py --dry-run
  python3 tools/web/build_prod_release.py --config web/minigame/deploy/deploy_config.local.json
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_PKG_LIMIT_BYTES = 2 * 1024 * 1024
CORE_BR_LIMIT_BYTES = int(3.95 * 1024 * 1024)
REQUIRED_WASM_ZH_MARKERS = ("已选星系：", "信用点", "指挥官", "资产净值：")
# NOTE: "net worth:" intentionally remains once as a CheckHover tooltip lookup key
# at source/PlayerInfoPanel.cpp:680 (display text on line 681 becomes "资产净值：").
FORBIDDEN_WASM_EN_MARKERS = ("Selected system: ", "You jettisoned ", "Nothing Selected", "Show outfits for sale")


def _find_node() -> str | None:
    node = shutil.which("node")
    if node:
        return node
    emsdk_node = Path.home() / "toolchains" / "emsdk" / "node"
    if emsdk_node.is_dir():
        cands = sorted(emsdk_node.glob("*/bin/node"))
        if cands:
            return str(cands[-1])
    return None


def _read_wasm_bytes(path: Path) -> bytes:
    if path.suffix == ".br":
        raw_br = path.read_bytes()
        for mod_name in ("brotli", "brotlicffi"):
            try:
                mod = __import__(mod_name)
                return mod.decompress(raw_br)
            except Exception:
                pass
        brotli_bin = shutil.which("brotli")
        if brotli_bin:
            proc = subprocess.run([brotli_bin, "-dc", str(path)], capture_output=True, check=False)
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        node_bin = _find_node()
        if node_bin:
            proc = subprocess.run(
                [node_bin, "-e", "const fs=require('fs'),z=require('zlib');process.stdout.write(z.brotliDecompressSync(fs.readFileSync(process.argv[1])));", str(path)],
                capture_output=True,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        raise RuntimeError(
            f"Cannot decompress {path} to verify Chinese injection (need brotli, brotlicffi, brotli CLI, or node)"
        )
    return path.read_bytes()


def verify_wasm_cjk_injection(wasm_dir: Path, label: str) -> dict:
    br_path = wasm_dir / "endless-sky-web.wasm.br"
    raw_path = wasm_dir / "endless-sky-web.wasm"
    target = br_path if br_path.is_file() else raw_path
    if not target.is_file():
        raise FileNotFoundError(f"Missing WASM binary for CJK gate ({label}): {br_path} / {raw_path}")
    data = _read_wasm_bytes(target)
    missing = [s for s in REQUIRED_WASM_ZH_MARKERS if s.encode("utf-8") not in data]
    leaked = [s for s in FORBIDDEN_WASM_EN_MARKERS if s.encode("utf-8") in data]
    counts = {s: data.count(s.encode("utf-8")) for s in REQUIRED_WASM_ZH_MARKERS}
    leaked_counts = {s: data.count(s.encode("utf-8")) for s in FORBIDDEN_WASM_EN_MARKERS}
    if missing or leaked:
        raise RuntimeError(
            f"WASM CJK injection gate FAILED for {label} ({target}): "
            f"missing_zh={missing} leaked_en={leaked} counts={counts} leaked_counts={leaked_counts}. "
            f"Rebuild via inject_hardcoded.py --inject -> compile -> --restore!"
        )
    print(
        f"[wasm_cjk_gate] PASS {label}: {target.name} ({len(data):,} B raw) "
        f"zh={counts} leaked_en={leaked_counts}"
    )
    return {"path": str(target), "raw_bytes": len(data), "zh_counts": counts, "leaked_en": leaked_counts}
AD_SLOTS = (
    "PLATINUM_RESCUE",
    "SALVAGE_TUG",
    "VIP_CONTRACT",
    "BANK_MORATORIUM",
    "DIPLOMATIC_IMMUNITY",
    "HYPER_LOGISTICS",
)

DRY_RUN_CONFIG = {
    "cdnBaseUrl": "https://starfield-dryrun.invalid/endless-sky",
    "originServerName": "origin.starfield-dryrun.invalid",
    "originKey": "DRY_RUN_ORIGIN_KEY_9f8e7d6c5b4a3210",
    "wechatAppId": "wx63d60adde0251bed",
    "adUnitIds": {slot: f"adunit-dryrun-{slot.lower()}" for slot in AD_SLOTS},
}


def copy_file(src: Path, dst: Path) -> int:
    if not src.is_file():
        raise FileNotFoundError(f"Missing required file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst.stat().st_size


def file_sha8(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:8]


def copy_if_exists(src: Path, dst: Path) -> int:
    if not src.is_file():
        return 0
    return copy_file(src, dst)


def ensure_gz(src: Path, dst_gz: Path) -> int:
    if not src.is_file():
        return 0
    data = src.read_bytes()
    dst_gz.parent.mkdir(parents=True, exist_ok=True)
    dst_gz.write_bytes(gzip.compress(data, compresslevel=6))
    return dst_gz.stat().st_size


def dir_stats(root: Path) -> tuple[int, int]:
    count = 0
    total = 0
    if not root.exists():
        return (0, 0)
    for p in root.rglob("*"):
        if p.is_file():
            count += 1
            total += p.stat().st_size
    return (count, total)


def validate_config(cfg: dict, dry_run: bool) -> dict:
    cdn_base = str(cfg.get("cdnBaseUrl", "")).strip().rstrip("/")
    origin_host = str(cfg.get("originServerName", "")).strip()
    origin_key = str(cfg.get("originKey", "")).strip()
    appid = str(cfg.get("wechatAppId", "")).strip()
    ad_units = cfg.get("adUnitIds", {})

    parsed = urlparse(cdn_base)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError(f"Invalid cdnBaseUrl: {cdn_base!r}")
    if not dry_run:
        if "example.com" in cdn_base or "your-cdn-domain" in cdn_base:
            raise ValueError(f"Refusing placeholder cdnBaseUrl in prod mode: {cdn_base!r}")
        if "CHANGE_ME" in origin_key:
            raise ValueError("Refusing placeholder originKey in prod mode")
        if not appid or appid == "wx0000000000000000":
            raise ValueError(f"Refusing placeholder wechatAppId in prod mode: {appid!r}")
    if not origin_host:
        origin_host = parsed.netloc
    clean_ads: dict[str, str] = {}
    for slot in AD_SLOTS:
        val = str(ad_units.get(slot, "")).strip()
        if not dry_run and "REPLACE_" in val:
            raise ValueError(f"Refusing placeholder adUnitIds[{slot!r}] in prod mode")
        clean_ads[slot] = val
    return {
        "cdnBaseUrl": cdn_base,
        "coreTarUrl": f"{cdn_base}/core.tar",
        "originServerName": origin_host,
        "originKey": origin_key,
        "wechatAppId": appid,
        "adUnitIds": clean_ads,
    }


def render_nginx_conf(cfg: dict, include_web: bool = False) -> str:
    tpl_path = REPO_ROOT / "web" / "minigame" / "deploy" / "nginx_cdn_origin.conf.example"
    if not include_web:
        origin_key = cfg.get("originKey", "")
        if origin_key:
            auth_block = (
                f'    set $cdn_origin_key "{origin_key}";\n'
                "    if ($http_x_cdn_origin_key != $cdn_origin_key) {\n"
                "        return 403;\n"
                "    }"
            )
        else:
            auth_block = (
                "    # X-CDN-Origin-Key check omitted (originKey is empty).\n"
                "    # Uncomment once CDN injects the matching custom origin header:\n"
                '    # set $cdn_origin_key "YOUR_STRONG_RANDOM_SECRET";\n'
                "    # if ($http_x_cdn_origin_key != $cdn_origin_key) {\n"
                "    #     return 403;\n"
                "    # }"
            )
        return f"""# Single Static Nginx Origin Config for 《沧茫星穹》 (Pure Minigame Static Asset Mode)
# Architecture: WeChat Minigame + 1 Static Nginx Origin + Fronted CDN (no web app entry).
# Serves ONLY /core.tar(.br/.gz), /asset_index.json(.gz), and /assets/<sha8>/...
# Note: Nginx gzip_static / brotli_static / try_files match on $uri (query string ignored),
# so /core.tar?v=<sha8> and /asset_index.json?v=<sha8> always hit pre-compressed .br/.gz files.

server {{
    listen 443 ssl http2;
    server_name {cfg['originServerName']};

    # ssl_certificate     /etc/nginx/ssl/origin.crt;
    # ssl_certificate_key /etc/nginx/ssl/origin.key;

    root /var/www/endless-sky;

{auth_block}

    # Pre-compressed static serving (.gz / .br built during release packaging).
    gzip_static on;
    gzip_vary on;
    # Requires ngx_brotli module (if origin Nginx lacks ngx_brotli, comment out brotli_static and keep gzip_static on;):
    brotli_static on;

    # Security headers for static origin.
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    # Minimal MIME types for minigame static asset pool.
    types {{
        application/json json;
        application/x-tar tar;
        font/otf otf;
        image/png png;
        image/jpeg jpg jpeg;
        image/webp webp;
        audio/mpeg mp3;
        audio/ogg ogg;
        audio/wav wav;
    }}

    # Content-hashed immutable sprites & audio (supports HTTP Range 206 + CORS).
    location /assets/ {{
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Allow-Methods "GET, HEAD, OPTIONS" always;
        add_header Access-Control-Allow-Headers "Range, Origin, Accept" always;
        add_header Access-Control-Expose-Headers "Content-Length, Content-Range, Accept-Ranges" always;

        if ($request_method = OPTIONS) {{
            return 204;
        }}

        try_files $uri =404;
    }}

    # Manifest index (supports ?v=<sha8>; Nginx matches asset_index.json.gz on $uri).
    location = /asset_index.json {{
        add_header Cache-Control "public, max-age=60, must-revalidate" always;
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Expose-Headers "Content-Length, Content-Encoding" always;
        try_files $uri =404;
    }}

    # Solid Core startup package (supports ?v=<sha8>; Nginx matches core.tar.br/.gz on $uri).
    location = /core.tar {{
        add_header Cache-Control "public, max-age=300, must-revalidate" always;
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Expose-Headers "Content-Length, Content-Encoding" always;
        try_files $uri =404;
    }}

    # Merged starter prewarm package (supports ?v=<sha8>; Nginx matches starter.tar.br/.gz on $uri).
    location = /starter.tar {{
        add_header Cache-Control "public, max-age=300, must-revalidate" always;
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Expose-Headers "Content-Length, Content-Encoding" always;
        try_files $uri =404;
    }}

    # Static-only minigame origin: reject everything else.
    location / {{
        return 404;
    }}
}}
"""

    tpl = tpl_path.read_text(encoding="utf-8")
    tpl = re.sub(
        r"server_name\s+[^;]+;",
        f"server_name {cfg['originServerName']};",
        tpl,
        count=1,
    )
    origin_key = cfg.get("originKey", "")
    if origin_key:
        tpl = re.sub(
            r'set\s+\$cdn_origin_key\s+"[^"]*";',
            f'set $cdn_origin_key "{origin_key}";',
            tpl,
            count=1,
        )
    else:
        auth_block_re = re.compile(
            r'    set \$cdn_origin_key "[^"]*";\n'
            r'    if \(\$http_x_cdn_origin_key != \$cdn_origin_key\) \{\n'
            r'        return 403;\n'
            r'    \}'
        )
        tpl, n = auth_block_re.subn(
            '    # X-CDN-Origin-Key check omitted (originKey is empty).\n'
            '    # Uncomment once CDN injects the matching custom origin header:\n'
            '    # set $cdn_origin_key "YOUR_STRONG_RANDOM_SECRET";\n'
            '    # if ($http_x_cdn_origin_key != $cdn_origin_key) {\n'
            '    #     return 403;\n'
            '    # }',
            tpl,
            count=1,
        )
        if n == 0:
            raise RuntimeError("Failed to locate X-CDN-Origin-Key block in nginx template")

    tpl = re.sub(
        r"# Requires ngx_brotli module:\n    brotli_static on;",
        "# Requires ngx_brotli module (if origin Nginx lacks ngx_brotli, comment out brotli_static and keep gzip_static on;):\n"
        "    brotli_static on;",
        tpl,
        count=1,
    )
    return tpl


def build_site_dist(web_dir: Path, bundle_dir: Path, out_dir: Path, cfg: dict, include_web: bool = False) -> dict:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if include_web:
        # 1. Optional Web build entry (index.html + endless-sky-web.* + compressed variants).
        html_src = web_dir / "endless-sky-web.html"
        if not html_src.is_file():
            html_src = web_dir / "index.html"
        copy_file(html_src, out_dir / "index.html")
        ensure_gz(out_dir / "index.html", out_dir / "index.html.gz")

        for name in (
            "endless-sky-web.js",
            "endless-sky-web.js.gz",
            "endless-sky-web.js.br",
            "endless-sky-web.wasm",
            "endless-sky-web.wasm.gz",
            "endless-sky-web.wasm.br",
            "endless-sky-web.data",
            "endless-sky-web.data.gz",
            "endless-sky-web.data.br",
        ):
            copy_if_exists(web_dir / name, out_dir / name)

        # Ensure .gz exists for js/wasm if not pre-generated.
        for base in ("endless-sky-web.js", "endless-sky-web.wasm"):
            if (out_dir / base).is_file() and not (out_dir / f"{base}.gz").is_file():
                ensure_gz(out_dir / base, out_dir / f"{base}.gz")

        # 2. Web JS bridges & shared platform_bridge.js.
        for js_name in ("cdn_loader.js", "platform_input.js", "audio_bridge.js"):
            copy_file(REPO_ROOT / "web" / "js" / js_name, out_dir / "js" / js_name)
        copy_file(
            REPO_ROOT / "web" / "minigame" / "shared" / "platform_bridge.js",
            out_dir / "minigame" / "shared" / "platform_bridge.js",
        )

    # 3. Shared asset pool (core.tar/.gz/.br, asset_index.json/.gz, assets/<sha8>/...).
    # Prefer core.tar(.gz/.br), fall back to core.pack(.gz/.br) if present.
    if (bundle_dir / "core.tar").is_file():
        copy_file(bundle_dir / "core.tar", out_dir / "core.tar")
    elif (bundle_dir / "core.pack").is_file():
        copy_file(bundle_dir / "core.pack", out_dir / "core.tar")
    else:
        raise FileNotFoundError(f"Neither core.tar nor core.pack found in {bundle_dir}")

    for ext in (".gz", ".br"):
        if (bundle_dir / f"core.tar{ext}").is_file():
            copy_file(bundle_dir / f"core.tar{ext}", out_dir / f"core.tar{ext}")
        elif (bundle_dir / f"core.pack{ext}").is_file():
            copy_file(bundle_dir / f"core.pack{ext}", out_dir / f"core.tar{ext}")

    core_br_path = out_dir / "core.tar.br"
    core_br_bytes = core_br_path.stat().st_size if core_br_path.is_file() else 0
    if core_br_bytes > CORE_BR_LIMIT_BYTES:
        raise RuntimeError(
            f"core.tar.br exceeds 3.95 MB limit: {core_br_bytes:,} > {CORE_BR_LIMIT_BYTES:,}"
        )

    asset_idx = bundle_dir / "asset_index.json"
    if not asset_idx.is_file():
        asset_idx = bundle_dir / "cdn_assets" / "asset_index.json"
    copy_file(asset_idx, out_dir / "asset_index.json")
    ensure_gz(out_dir / "asset_index.json", out_dir / "asset_index.json.gz")

    idx_data = json.loads(asset_idx.read_text(encoding="utf-8"))
    sounds = idx_data.get("sounds", {})
    mp3_count = sum(1 for v in sounds.values() if str(v).lower().endswith(".mp3"))
    wav_count = sum(1 for v in sounds.values() if str(v).lower().endswith(".wav"))

    assets_src = bundle_dir / "assets"
    if not assets_src.is_dir():
        assets_src = bundle_dir / "cdn_assets" / "assets"
    if not assets_src.is_dir():
        raise FileNotFoundError(f"Missing assets directory in {bundle_dir} (or cdn_assets/assets)")
    shutil.copytree(assets_src, out_dir / "assets")

    core_tar_out = out_dir / "core.tar"
    core_sha8 = file_sha8(core_tar_out)
    starter_sha8 = ""
    starter_tar_bytes = 0
    starter_tar_br_bytes = 0
    if (bundle_dir / "starter.tar").is_file():
        copy_file(bundle_dir / "starter.tar", out_dir / "starter.tar")
        for ext in (".gz", ".br"):
            copy_if_exists(bundle_dir / f"starter.tar{ext}", out_dir / f"starter.tar{ext}")
        starter_tar_out = out_dir / "starter.tar"
        starter_sha8 = file_sha8(starter_tar_out)
        starter_tar_bytes = starter_tar_out.stat().st_size
        starter_br_out = out_dir / "starter.tar.br"
        starter_tar_br_bytes = starter_br_out.stat().st_size if starter_br_out.is_file() else 0
    asset_idx_out = out_dir / "asset_index.json"
    asset_idx_sha8 = file_sha8(asset_idx_out)

    # 4. Rendered nginx_site.conf ready for deployment.
    nginx_conf = render_nginx_conf(cfg, include_web=include_web)
    (out_dir / "nginx_site.conf").write_text(nginx_conf, encoding="utf-8")

    # Guard against accidental example.com leak in nginx_site.conf.
    if "example.com" in nginx_conf:
        raise RuntimeError("Rendered nginx_site.conf still contains example.com!")

    # Guard against web files leaking into pure-minigame site_dist.
    if not include_web:
        for forbidden in ("index.html", "endless-sky-web.js", "endless-sky-web.wasm", "endless-sky-web.data", "js", "minigame"):
            if (out_dir / forbidden).exists():
                raise RuntimeError(f"Pure-minigame site_dist must not contain {forbidden}!")

    files_count, total_bytes = dir_stats(out_dir)
    assets_count, assets_bytes = dir_stats(out_dir / "assets")
    return {
        "path": str(out_dir),
        "include_web": include_web,
        "total_files": files_count,
        "total_bytes": total_bytes,
        "assets_files": assets_count,
        "assets_bytes": assets_bytes,
        "core_tar_bytes": core_tar_out.stat().st_size,
        "core_tar_br_bytes": core_br_bytes,
        "core_tar_sha8": core_sha8,
        "starter_tar_bytes": starter_tar_bytes,
        "starter_tar_br_bytes": starter_tar_br_bytes,
        "starter_tar_sha8": starter_sha8,
        "asset_index_sha8": asset_idx_sha8,
        "sounds_total": len(sounds),
        "sounds_mp3": mp3_count,
        "sounds_wav": wav_count,
    }


def build_wechat_release(wasm_dir: Path, out_dir: Path, cfg: dict) -> dict:
    if out_dir.exists():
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
    for src, dst in files_to_copy:
        copy_file(src, dst)

    # Inject production CONFIG (including ?v=<sha8> cache-busting query) into output game.js ONLY.
    game_js_out = out_dir / "game.js"
    txt = game_js_out.read_text(encoding="utf-8")
    txt, n1 = re.subn(r'cdnBaseUrl:\s*"[^"]*"', f'cdnBaseUrl: "{cfg["cdnBaseUrl"]}"', txt, count=1)
    txt, n2 = re.subn(r'coreTarUrl:\s*"[^"]*"', f'coreTarUrl: "{cfg["coreTarUrl"]}"', txt, count=1)
    txt, n2s = re.subn(r'starterTarUrl:\s*"[^"]*"', f'starterTarUrl: "{cfg["starterTarUrl"]}"', txt, count=1)
    txt, n3 = re.subn(r'assetIndexUrl:\s*"[^"]*"', f'assetIndexUrl: "{cfg["assetIndexUrl"]}"', txt, count=1)
    ad_json = json.dumps(cfg["adUnitIds"], ensure_ascii=False, indent=4).replace("\n", "\n  ")
    txt, n4 = re.subn(r"adUnitIds:\s*\{[^}]*\}", f"adUnitIds: {ad_json}", txt, count=1)
    if n1 == 0 or n2 == 0 or n2s == 0 or n3 == 0 or n4 == 0:
        raise RuntimeError(f"Failed to patch game.js CONFIG (n1={n1}, n2={n2}, n2s={n2s}, n3={n3}, n4={n4})")
    game_js_out.write_text(txt, encoding="utf-8")

    # Inject appid + urlCheck: true into project.config.json ONLY.
    proj_cfg_path = out_dir / "project.config.json"
    proj_cfg = json.loads(proj_cfg_path.read_text(encoding="utf-8"))
    proj_cfg["appid"] = cfg["wechatAppId"]
    proj_cfg.setdefault("setting", {})["urlCheck"] = True
    proj_cfg_path.write_text(json.dumps(proj_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Strict release assertions: zero example.com, zero 127.0.0.1, zero '../', <= 2.00 MB.
    parent_req_re = re.compile(r"""require\s*\(\s*['"]\.\./""")
    bad_refs: list[str] = []
    example_hits: list[str] = []
    loopback_hits: list[str] = []
    for p in sorted(out_dir.rglob("*")):
        if not p.is_file() or p.suffix not in (".js", ".json"):
            continue
        if p.name == "endless-sky-web.js":
            continue
        content = p.read_text(encoding="utf-8", errors="ignore")
        if parent_req_re.search(content):
            bad_refs.append(p.relative_to(out_dir).as_posix())
        if "example.com" in content:
            example_hits.append(p.relative_to(out_dir).as_posix())
        if "127.0.0.1" in content:
            loopback_hits.append(p.relative_to(out_dir).as_posix())

    if bad_refs:
        raise RuntimeError(f"Found parent '../' require() in: {bad_refs}")
    if example_hits:
        raise RuntimeError(f"Found placeholder 'example.com' in: {example_hits}")
    if loopback_hits:
        raise RuntimeError(f"Found loopback '127.0.0.1' in: {loopback_hits}")

    files_count, total_bytes = dir_stats(out_dir)
    if total_bytes > MAIN_PKG_LIMIT_BYTES:
        raise RuntimeError(
            f"wechat_release exceeds 2.00 MB limit: {total_bytes:,} > {MAIN_PKG_LIMIT_BYTES:,}"
        )

    return {
        "path": str(out_dir),
        "total_files": files_count,
        "total_bytes": total_bytes,
        "urlCheck": proj_cfg["setting"]["urlCheck"],
        "appid": proj_cfg["appid"],
        "coreTarUrl": cfg["coreTarUrl"],
        "starterTarUrl": cfg["starterTarUrl"],
        "assetIndexUrl": cfg["assetIndexUrl"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build single-origin production release bundles")
    parser.add_argument("--config", type=Path, default=None, help="Path to deploy_config.local.json")
    parser.add_argument("--dry-run", action="store_true", help="Use safe placeholder config (no real secrets required)")
    parser.add_argument("--include-web", action="store_true", help="Include Web browser entry (index.html, wasm, js/) in site_dist/")
    parser.add_argument("--web-dir", type=Path, default=Path.home() / "es_build" / "web-build")
    parser.add_argument("--wechat-wasm-dir", type=Path, default=Path.home() / "es_build" / "wechat-build")
    parser.add_argument("--bundle-dir", type=Path, default=Path.home() / "es_build" / "web_dist")
    parser.add_argument("--site-out", type=Path, default=Path.home() / "es_build" / "site_dist")
    parser.add_argument("--wechat-out", type=Path, default=Path.home() / "es_build" / "wechat_release")
    parser.add_argument("--mirror-win", type=Path, default=None, help="Optional mirror path for wechat_release (e.g. /mnt/d/es_build/wechat_release)")
    args = parser.parse_args()

    if args.config is not None:
        raw_cfg = json.loads(args.config.expanduser().resolve().read_text(encoding="utf-8"))
        dry_run = bool(args.dry_run)
    elif args.dry_run:
        raw_cfg = DRY_RUN_CONFIG
        dry_run = True
    else:
        default_local = REPO_ROOT / "web" / "minigame" / "deploy" / "deploy_config.local.json"
        if default_local.is_file():
            raw_cfg = json.loads(default_local.read_text(encoding="utf-8"))
            dry_run = False
        else:
            print("[prod_release] No --config / deploy_config.local.json found; falling back to --dry-run placeholder config.")
            raw_cfg = DRY_RUN_CONFIG
            dry_run = True

    cfg = validate_config(raw_cfg, dry_run=dry_run)

    web_dir = args.web_dir.expanduser().resolve()
    wasm_dir = args.wechat_wasm_dir.expanduser().resolve()
    bundle_dir = args.bundle_dir.expanduser().resolve()
    site_out = args.site_out.expanduser().resolve()
    wechat_out = args.wechat_out.expanduser().resolve()

    # Hard gate: block packaging if endless-sky-web.wasm(.br) missed inject_hardcoded.py --inject.
    wasm_gate_wechat = verify_wasm_cjk_injection(wasm_dir, "wechat-build")
    wasm_gate_web = None
    if args.include_web or (web_dir / "endless-sky-web.wasm.br").is_file() or (web_dir / "endless-sky-web.wasm").is_file():
        wasm_gate_web = verify_wasm_cjk_injection(web_dir, "web-build")

    print(f"[prod_release] mode={'DRY_RUN' if dry_run else 'PROD'} include_web={args.include_web} cdn={cfg['cdnBaseUrl']}")
    site_stats = build_site_dist(web_dir, bundle_dir, site_out, cfg, include_web=bool(args.include_web))
    cfg["coreTarUrl"] = f"{cfg['cdnBaseUrl']}/core.tar?v={site_stats['core_tar_sha8']}"
    cfg["starterTarUrl"] = (
        f"{cfg['cdnBaseUrl']}/starter.tar?v={site_stats['starter_tar_sha8']}"
        if site_stats.get("starter_tar_sha8")
        else ""
    )
    cfg["assetIndexUrl"] = f"{cfg['cdnBaseUrl']}/asset_index.json?v={site_stats['asset_index_sha8']}"
    wechat_stats = build_wechat_release(wasm_dir, wechat_out, cfg)

    mirrored_to = ""
    if args.mirror_win is not None:
        mirror = args.mirror_win.expanduser()
        if mirror.exists():
            shutil.rmtree(mirror)
        shutil.copytree(wechat_out, mirror)
        mirrored_to = str(mirror)

    summary = {
        "mode": "dry_run" if dry_run else "prod",
        "wasm_cjk_gate": {"wechat": wasm_gate_wechat, "web": wasm_gate_web},
        "site_dist": site_stats,
        "wechat_release": wechat_stats,
        "mirrored_wechat_release": mirrored_to,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[prod_release] site_dist/     : {site_stats['total_files']} files, {site_stats['total_bytes']:,} B ({site_stats['total_bytes']/(1024*1024):.3f} MB), core.tar.br={site_stats['core_tar_br_bytes']:,} B, sounds={site_stats['sounds_mp3']}/{site_stats['sounds_total']} mp3")
    print(f"[prod_release] wechat_release/: {wechat_stats['total_files']} files, {wechat_stats['total_bytes']:,} B ({wechat_stats['total_bytes']/(1024*1024):.3f} MB <= 2.000 MB), urlCheck={wechat_stats['urlCheck']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

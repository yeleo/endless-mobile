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
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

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


def verify_wasm_cjk_injection(wasm_path: Path) -> None:
    if wasm_path.suffix == ".br":
        raw_br = wasm_path.read_bytes()
        data = None
        for mod_name in ("brotli", "brotlicffi"):
            try:
                mod = __import__(mod_name)
                data = mod.decompress(raw_br)
                break
            except Exception:
                pass
        if data is None:
            brotli_bin = shutil.which("brotli")
            if brotli_bin:
                proc = subprocess.run([brotli_bin, "-dc", str(wasm_path)], capture_output=True, check=False)
                if proc.returncode == 0 and proc.stdout:
                    data = proc.stdout
        if data is None:
            node_bin = _find_node()
            if node_bin:
                proc = subprocess.run(
                    [node_bin, "-e", "const fs=require('fs'),z=require('zlib');process.stdout.write(z.brotliDecompressSync(fs.readFileSync(process.argv[1])));", str(wasm_path)],
                    capture_output=True,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout:
                    data = proc.stdout
        if data is None:
            raise RuntimeError(
                f"Cannot decompress {wasm_path} to verify Chinese injection (need brotli, brotlicffi, brotli CLI, or node)"
            )
    else:
        data = wasm_path.read_bytes()
    missing = [s for s in REQUIRED_WASM_ZH_MARKERS if s.encode("utf-8") not in data]
    leaked = [s for s in FORBIDDEN_WASM_EN_MARKERS if s.encode("utf-8") in data]
    counts = {s: data.count(s.encode("utf-8")) for s in REQUIRED_WASM_ZH_MARKERS}
    leaked_counts = {s: data.count(s.encode("utf-8")) for s in FORBIDDEN_WASM_EN_MARKERS}
    if missing or leaked:
        raise RuntimeError(
            f"WASM CJK injection gate FAILED ({wasm_path}): missing_zh={missing} leaked_en={leaked} "
            f"counts={counts} leaked_counts={leaked_counts}. Rebuild via inject_hardcoded.py --inject -> compile -> --restore!"
        )
    print(f"[wasm_cjk_gate] PASS {wasm_path.name} ({len(data):,} B raw) zh={counts} leaked_en={leaked_counts}")


def _read_uleb128(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, pos
        shift += 7


def _skip_limits(buf: bytes, pos: int) -> int:
    flags = buf[pos]
    pos += 1
    _, pos = _read_uleb128(buf, pos)
    if flags & 0x01:
        _, pos = _read_uleb128(buf, pos)
    return pos


def parse_wasm_imports_exports(wasm_bytes: bytes) -> tuple[list[tuple[str, str]], list[str]]:
    if wasm_bytes[:8] != b"\x00asm\x01\x00\x00\x00":
        raise RuntimeError("Invalid WASM binary header")
    imports: list[tuple[str, str]] = []
    exports: list[str] = []
    pos = 8
    total = len(wasm_bytes)
    while pos < total:
        sec_id = wasm_bytes[pos]
        pos += 1
        sec_size, pos = _read_uleb128(wasm_bytes, pos)
        sec_end = pos + sec_size
        if sec_id == 2:
            cnt, p = _read_uleb128(wasm_bytes, pos)
            for _ in range(cnt):
                mlen, p = _read_uleb128(wasm_bytes, p)
                mod = wasm_bytes[p:p + mlen].decode("utf-8")
                p += mlen
                nlen, p = _read_uleb128(wasm_bytes, p)
                name = wasm_bytes[p:p + nlen].decode("utf-8")
                p += nlen
                kind = wasm_bytes[p]
                p += 1
                if kind == 0:
                    _, p = _read_uleb128(wasm_bytes, p)
                elif kind == 1:
                    p += 1
                    p = _skip_limits(wasm_bytes, p)
                elif kind == 2:
                    p = _skip_limits(wasm_bytes, p)
                elif kind == 3:
                    p += 2
                elif kind == 4:
                    p += 1
                    _, p = _read_uleb128(wasm_bytes, p)
                else:
                    raise RuntimeError(f"Unknown WASM import kind {kind}")
                imports.append((mod, name))
        elif sec_id == 7:
            cnt, p = _read_uleb128(wasm_bytes, pos)
            for _ in range(cnt):
                nlen, p = _read_uleb128(wasm_bytes, p)
                name = wasm_bytes[p:p + nlen].decode("utf-8")
                p += nlen
                _kind = wasm_bytes[p]
                p += 1
                _, p = _read_uleb128(wasm_bytes, p)
                exports.append(name)
        pos = sec_end
    return imports, exports


def _extract_js_object_keys(js_text: str, anchor: str) -> set[str]:
    idx = js_text.find(anchor)
    if idx < 0:
        raise RuntimeError(f"Could not find {anchor!r} in JS glue")
    start = js_text.index("{", idx)
    depth = 0
    i = start
    n = len(js_text)
    keys: set[str] = set()
    expect_key = False
    prev_sig = ""
    while i < n:
        c = js_text[i]
        if c == "/" and i + 1 < n and js_text[i + 1] == "/":
            nl = js_text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if c == "/" and i + 1 < n and js_text[i + 1] == "*":
            end_c = js_text.find("*/", i + 2)
            i = n if end_c < 0 else end_c + 2
            continue
        if c in ("'", '"', "`"):
            quote = c
            if depth == 1 and expect_key:
                j = i + 1
                while j < n and js_text[j] != quote:
                    if js_text[j] == "\\":
                        j += 2
                    else:
                        j += 1
                key_str = js_text[i + 1:j]
                k = j + 1
                while k < n and js_text[k].isspace():
                    k += 1
                if k < n and js_text[k] == ":":
                    keys.add(key_str)
                    expect_key = False
                i = j + 1
                prev_sig = quote
                continue
            i += 1
            while i < n and js_text[i] != quote:
                if js_text[i] == "\\":
                    i += 2
                else:
                    i += 1
            i += 1
            prev_sig = quote
            continue
        if c == "/" and prev_sig in ("", "(", "[", ",", ":", ";", "!", "&", "|", "?", "{", "}", "~", "^", "+", "-", "*", "%", "<", ">", "="):
            i += 1
            in_class = False
            while i < n:
                rc = js_text[i]
                if rc == "\\":
                    i += 2
                    continue
                if rc == "[":
                    in_class = True
                elif rc == "]":
                    in_class = False
                elif rc == "/" and not in_class:
                    i += 1
                    while i < n and js_text[i].isalpha():
                        i += 1
                    break
                i += 1
            prev_sig = "/"
            continue
        if c == "{":
            depth += 1
            if depth == 1:
                expect_key = True
            prev_sig = "{"
            i += 1
            continue
        if c == "}":
            depth -= 1
            if depth == 0:
                return keys
            prev_sig = "}"
            i += 1
            continue
        if depth == 1:
            if c == ",":
                expect_key = True
                prev_sig = ","
                i += 1
                continue
            if expect_key and not c.isspace():
                if c.isalpha() or c in ("_", "$"):
                    j = i + 1
                    while j < n and (js_text[j].isalnum() or js_text[j] in ("_", "$")):
                        j += 1
                    ident = js_text[i:j]
                    k = j
                    while k < n and js_text[k].isspace():
                        k += 1
                    if k < n and js_text[k] == ":":
                        keys.add(ident)
                        expect_key = False
                    i = j
                    prev_sig = ident[-1]
                    continue
        if not c.isspace():
            prev_sig = c
        i += 1
    raise RuntimeError(f"Unterminated object starting at {anchor!r}")


def _decompress_wasm_file(wasm_path: Path) -> bytes:
    if wasm_path.suffix != ".br":
        return wasm_path.read_bytes()
    raw_br = wasm_path.read_bytes()
    for mod_name in ("brotli", "brotlicffi"):
        try:
            return __import__(mod_name).decompress(raw_br)
        except Exception:
            pass
    brotli_bin = shutil.which("brotli")
    if brotli_bin:
        proc = subprocess.run([brotli_bin, "-dc", str(wasm_path)], capture_output=True, check=False)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    node_bin = _find_node()
    if node_bin:
        proc = subprocess.run(
            [node_bin, "-e", "const fs=require('fs'),z=require('zlib');process.stdout.write(z.brotliDecompressSync(fs.readFileSync(process.argv[1])));", str(wasm_path)],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    raise RuntimeError(f"Cannot decompress {wasm_path}")


def verify_wasm_js_abi_lockstep(wasm_path: Path, js_path: Path) -> None:
    wasm_bytes = _decompress_wasm_file(wasm_path)
    js_text = js_path.read_text(encoding="utf-8")
    wasm_imports, wasm_exports = parse_wasm_imports_exports(wasm_bytes)
    wasm_import_names = {name for _, name in wasm_imports}
    wasm_import_mods = sorted({mod for mod, _ in wasm_imports})
    wasm_export_set = set(wasm_exports)
    js_import_keys = _extract_js_object_keys(js_text, "var wasmImports=")
    missing_in_js = sorted(wasm_import_names - js_import_keys)
    extra_in_js = sorted(js_import_keys - wasm_import_names)
    assign_m = re.search(r"function assignWasmExports\(wasmExports\)\{([^}]*)\}", js_text)
    js_export_refs = set(re.findall(r'wasmExports\["([^"]+)"\]', assign_m.group(1))) if assign_m else set()
    missing_exports = sorted(js_export_refs - wasm_export_set)
    required_named = ("fd_close", "glDisable")
    missing_named = [s for s in required_named if s not in wasm_import_names]
    if missing_in_js or extra_in_js or missing_exports or missing_named:
        raise RuntimeError(
            f"WASM/JS ABI lockstep gate FAILED ({wasm_path.name}): "
            f"missing_in_js={missing_in_js[:10]} extra_in_js={extra_in_js[:10]} "
            f"missing_exports={missing_exports[:10]} missing_named={missing_named}"
        )
    print(
        f"[wasm_abi_gate] PASS {wasm_path.name}: imports={len(wasm_import_names)} (exact 1:1) "
        f"mods={wasm_import_mods} export_refs={len(js_export_refs)}/{len(wasm_export_set)}"
    )


def file_sha8(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:8]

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
    parser.add_argument(
        "--bundle-dir",
        type=Path,
        default=Path.home() / "es_build" / "web_dist",
        help="Bundle directory containing core.tar and asset_index.json for ?v=<sha8> cache-busting",
    )
    parser.add_argument("--cdn-base", default="", help="Override cdnBaseUrl/coreTarUrl/assetIndexUrl in output game.js only (never modifies repo source)")
    parser.add_argument("--appid", default="", help="Override appid in output project.config.json only (never modifies repo source)")
    args = parser.parse_args()

    wasm_dir = args.wasm_dir.expanduser().resolve()
    out_dir = args.out_dir.expanduser().resolve()

    # Hard gate: block packaging if endless-sky-web.wasm.br missed inject_hardcoded.py --inject.
    wasm_target = wasm_dir / "endless-sky-web.wasm.br"
    if not wasm_target.is_file():
        wasm_target = wasm_dir / "endless-sky-web.wasm"
    verify_wasm_cjk_injection(wasm_target)

    if args.clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    wechat_src = REPO_ROOT / "web" / "minigame" / "wechat"
    shared_src = REPO_ROOT / "web" / "minigame" / "shared"
    web_js_src = REPO_ROOT / "web" / "js"

    wasm_br_src = wasm_dir / "endless-sky-web.wasm.br"
    if not wasm_br_src.is_file():
        raise FileNotFoundError(f"Missing required file: {wasm_br_src}")
    wasm_sha8 = file_sha8(wasm_br_src)
    wasm_rel_path = f"wasm/endless-sky-web.{wasm_sha8}.wasm.br"

    # Remove stale legacy/old-hash .wasm.br files inside output wasm/ dir so only the active hash remains.
    wasm_out_dir = out_dir / "wasm"
    if wasm_out_dir.is_dir():
        for stale in list(wasm_out_dir.glob("*.wasm.br")):
            if stale.name != f"endless-sky-web.{wasm_sha8}.wasm.br":
                stale.unlink()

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
        (wasm_br_src, out_dir / wasm_rel_path),
    ]

    total_bytes = 0
    print(f"[wechat_pkg] assembling -> {out_dir}")
    for src, dst in files_to_copy:
        if src.name in ("game.json", "project.config.json") and not src.is_file():
            continue
        size = copy_file(src, dst)
        total_bytes += size
        print(f"  + {dst.relative_to(out_dir).as_posix():<44} {size:>10,} B")

    # Hard build-time ABI lockstep gate between assembled .wasm.br and endless-sky-web.js.
    verify_wasm_js_abi_lockstep(out_dir / wasm_rel_path, out_dir / "endless-sky-web.js")

    # Compute optional ?v=<sha8> hashes & expected uncompressed byte counts from bundle_dir.
    bundle_dir = args.bundle_dir.expanduser().resolve()
    core_sha8 = ""
    core_expected_bytes = 0
    core_transfer_bytes = 0
    for cand in (bundle_dir / "core.tar", bundle_dir / "core.pack"):
        if cand.is_file():
            core_sha8 = file_sha8(cand)
            core_expected_bytes = cand.stat().st_size
            br_cand = cand.with_name(cand.name + ".br")
            if br_cand.is_file():
                core_transfer_bytes = br_cand.stat().st_size
            break
    starter_sha8 = ""
    starter_expected_bytes = 0
    starter_transfer_bytes = 0
    if (bundle_dir / "starter.tar").is_file():
        starter_sha8 = file_sha8(bundle_dir / "starter.tar")
        starter_expected_bytes = (bundle_dir / "starter.tar").stat().st_size
        if (bundle_dir / "starter.tar.br").is_file():
            starter_transfer_bytes = (bundle_dir / "starter.tar.br").stat().st_size
    idx_sha8 = ""
    for cand in (bundle_dir / "asset_index.json", bundle_dir / "cdn_assets" / "asset_index.json", bundle_dir / "core" / "asset_index.json"):
        if cand.is_file():
            idx_sha8 = file_sha8(cand)
            break

    # Inject hashed wasmPath/wasmSha8, expected archive byte counts & optional dev/prod overrides into output game.js ONLY.
    game_js_out = out_dir / "game.js"
    orig_txt = game_js_out.read_text(encoding="utf-8")
    txt_new = orig_txt
    txt_new, nw = re.subn(r'wasmPath:\s*"[^"]*"', f'wasmPath: "{wasm_rel_path}"', txt_new, count=1)
    txt_new, nws = re.subn(r'wasmSha8:\s*"[^"]*"', f'wasmSha8: "{wasm_sha8}"', txt_new, count=1)
    txt_new = re.sub(r'coreTarExpectedBytes:\s*\d+', f'coreTarExpectedBytes: {core_expected_bytes}', txt_new, count=1)
    txt_new = re.sub(r'starterTarExpectedBytes:\s*\d+', f'starterTarExpectedBytes: {starter_expected_bytes}', txt_new, count=1)
    txt_new = re.sub(r'coreTarTransferBytes:\s*\d+', f'coreTarTransferBytes: {core_transfer_bytes}', txt_new, count=1)
    txt_new = re.sub(r'starterTarTransferBytes:\s*\d+', f'starterTarTransferBytes: {starter_transfer_bytes}', txt_new, count=1)
    if nw != 1 or nws != 1:
        raise RuntimeError(f"Failed to patch wasmPath/wasmSha8 in {game_js_out} (nw={nw}, nws={nws})")
    print(f"[wechat_pkg] injected wasmPath={wasm_rel_path} wasmSha8={wasm_sha8} coreExpected={core_expected_bytes:,} starterExpected={starter_expected_bytes:,}")
    if args.cdn_base:
        base = args.cdn_base.rstrip("/")
        core_url = f"{base}/core.tar?v={core_sha8}" if core_sha8 else f"{base}/core.tar"
        starter_url = f"{base}/starter.tar?v={starter_sha8}" if starter_sha8 else f"{base}/starter.tar"
        idx_url = f"{base}/asset_index.json?v={idx_sha8}" if idx_sha8 else f"{base}/asset_index.json"
        txt_new, n1 = re.subn(r'cdnBaseUrl:\s*"[^"]*"', f'cdnBaseUrl: "{base}"', txt_new, count=1)
        txt_new, n2 = re.subn(r'coreTarUrl:\s*"[^"]*"', f'coreTarUrl: "{core_url}"', txt_new, count=1)
        txt_new, n2s = re.subn(r'starterTarUrl:\s*"[^"]*"', f'starterTarUrl: "{starter_url}"', txt_new, count=1)
        txt_new, n3 = re.subn(r'assetIndexUrl:\s*"[^"]*"', f'assetIndexUrl: "{idx_url}"', txt_new, count=1)
        if n1 == 0 or n2 == 0 or n2s == 0 or n3 == 0:
            raise RuntimeError(f"Failed to patch URLs in {game_js_out} (n1={n1}, n2={n2}, n2s={n2s}, n3={n3})")
        print(f"[wechat_pkg] injected cdnBaseUrl={base} coreTarUrl={core_url} starterTarUrl={starter_url} assetIndexUrl={idx_url}")
    elif core_sha8 or starter_sha8 or idx_sha8:
        if core_sha8:
            txt_new = re.sub(
                r'(coreTarUrl:\s*"[^"?]+)(?:\?[^"]*)?(")',
                rf'\g<1>?v={core_sha8}\g<2>',
                txt_new,
                count=1,
            )
        if starter_sha8:
            txt_new = re.sub(
                r'(starterTarUrl:\s*"[^"?]+)(?:\?[^"]*)?(")',
                rf'\g<1>?v={starter_sha8}\g<2>',
                txt_new,
                count=1,
            )
        if idx_sha8:
            txt_new = re.sub(
                r'(assetIndexUrl:\s*"[^"?]+)(?:\?[^"]*)?(")',
                rf'\g<1>?v={idx_sha8}\g<2>',
                txt_new,
                count=1,
            )
        print(f"[wechat_pkg] injected cache-busting hashes core=?v={core_sha8 or 'none'} starter=?v={starter_sha8 or 'none'} index=?v={idx_sha8 or 'none'}")

    if txt_new != orig_txt:
        game_js_out.write_text(txt_new, encoding="utf-8")
        total_bytes += game_js_out.stat().st_size - len(orig_txt.encode("utf-8"))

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

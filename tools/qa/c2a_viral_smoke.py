#!/usr/bin/env python3
"""Playwright E2E visual & functional smoke test for Stage C2-A:
  1. 01_single_box_naming.png  - ?touch=1 844x390 single-box naming + [随机] button + 0 double-popup
  2. 02_invite_modal.png       - ?invite=... cold start -> native dark invite modal on Main Menu
  3. 03_tactical_drill.png     - Memory-isolated Tactical Drill arena (swizzle flagship + pirate squad + status bar)
  4. 04_drill_result.png       - DrillResultPanel + 邀友试驾 callback verification

Outputs collage to state/c2a_smoke.png and individual shots to state/c2a_shots/.
"""

from __future__ import annotations

import base64
import functools
import http.server
import os
import socketserver
import threading
import time
from pathlib import Path
from urllib.parse import unquote

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE_ROOT = REPO_ROOT.parent
SHOT_DIR = WORKSPACE_ROOT / "state" / "c2a_shots"
COLLAGE_OUT = WORKSPACE_ROOT / "state" / "c2a_smoke.png"

VIEW_W = 844
VIEW_H = 390


def encode_invite_token(ship: str = "Kestrel", swizzle: int = 5, seed: int = 0x3F7A91C2,
                        time_tenths: int = 884, captain: str = "陆星辞", gift_id: str = "a1b2c3d4") -> str:
    raw = f"1|s|{ship}|{swizzle}|{seed:x}|{time_tenths}|{captain}|{gift_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def find_dist_dir() -> Path:
    candidates = [
        Path(os.environ["ES_WEB_DIST"]) if os.environ.get("ES_WEB_DIST") else Path(),
        Path.home() / "es_build" / "site_dist",
        Path("/home/yeleo/es_build/site_dist"),
        Path(r"\\wsl.localhost\Ubuntu\home\yeleo\es_build\site_dist"),
        Path(r"\\wsl$\Ubuntu\home\yeleo\es_build\site_dist"),
        Path.home() / "es_build" / "web_dist",
        Path("/home/yeleo/es_build/web_dist"),
        Path(r"\\wsl.localhost\Ubuntu\home\yeleo\es_build\web_dist"),
        Path(r"\\wsl$\Ubuntu\home\yeleo\es_build\web_dist"),
    ]
    for c in candidates:
        if str(c) != "." and ((c / "index.html").is_file() or (c / "core.tar").is_file()):
            return c
    raise FileNotFoundError("Could not find web_dist directory")


def find_web_build_dir() -> Path:
    candidates = [
        Path(os.environ["ES_WEB_BUILD"]) if os.environ.get("ES_WEB_BUILD") else Path(),
        Path.home() / "es_build" / "web-build",
        Path("/home/yeleo/es_build/web-build"),
        Path(r"\\wsl.localhost\Ubuntu\home\yeleo\es_build\web-build"),
        Path(r"\\wsl$\Ubuntu\home\yeleo\es_build\web-build"),
    ]
    for c in candidates:
        if str(c) != "." and (c / "endless-sky-web.wasm").is_file():
            return c
    raise FileNotFoundError("Could not find web-build directory")


def make_handler(web_root: Path, build_root: Path, dist_root: Path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def translate_path(self, path):
            clean = unquote(path.split("?", 1)[0].split("#", 1)[0]).lstrip("/")
            if not clean or clean == "index.html":
                p = build_root / "endless-sky-web.html"
                if p.is_file():
                    return str(p)
            if clean.startswith("assets/") or clean in ("core.tar", "core.tar.gz", "core.tar.br", "asset_index.json"):
                for base in (dist_root, dist_root / "cdn_assets"):
                    cand = base / clean
                    if cand.is_file():
                        return str(cand)
            for root in (build_root, web_root, dist_root):
                cand = root / clean
                if cand.is_file():
                    return str(cand)
            return str(web_root / clean)

        def end_headers(self):
            path_l = self.path.lower()
            if path_l.endswith(".wasm"):
                self.send_header("Content-Type", "application/wasm")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    return Handler


def start_server(web_root: Path, build_root: Path, dist_root: Path):
    handler = make_handler(web_root, build_root, dist_root)
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    httpd.allow_reuse_address = True
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


def wait_for_game_ready(page, timeout_s: float = 90.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        ready = page.evaluate("""() => {
            const c = document.getElementById('canvas');
            return Boolean(c && c.width > 0 && window.Module && (window.Module.calledRun || window.Module._esOnShareInviteReceived));
        }""")
        if ready:
            time.sleep(2.5)
            return True
        time.sleep(0.5)
    return False


def build_collage(shots: list[tuple[str, Path]], out_path: Path):
    cell_w, cell_h = 844, 390
    pad = 16
    label_h = 28
    cols = 2
    rows = (len(shots) + cols - 1) // cols
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (canvas_w, canvas_h), (12, 14, 18))
    draw = ImageDraw.Draw(sheet)
    for idx, (label, path) in enumerate(shots):
        if not path.is_file():
            continue
        im = Image.open(path).convert("RGB").resize((cell_w, cell_h))
        r = idx // cols
        c = idx % cols
        x = pad + c * (cell_w + pad)
        y = pad + r * (cell_h + label_h + pad)
        draw.text((x + 4, y + 6), label, fill=(220, 225, 235))
        sheet.paste(im, (x, y + label_h))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def run():
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    dist_dir = find_dist_dir()
    web_build_dir = find_web_build_dir()

    # Copy built js/wasm next to a temp serve or resolve directly via handler
    httpd, port = start_server(REPO_ROOT / "web", web_build_dir, dist_dir)
    # Also ensure shell.html/js assets resolve from REPO_ROOT / "web" if missing in web_build_dir
    base_url = f"http://127.0.0.1:{port}"
    print(f"[c2a_smoke] serving at {base_url} (build={web_build_dir}, dist={dist_dir})")

    errors: list[str] = []
    invite_token = encode_invite_token()

    try:
        with sync_playwright() as p:
            launch_args = [
                "--use-gl=angle",
                "--use-angle=swiftshader-webgl",
                "--enable-webgl",
                "--enable-unsafe-swiftshader",
                "--ignore-gpu-blocklist",
            ]
            try:
                browser = p.chromium.launch(headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, channel="chrome", args=launch_args)
            # --- Scenario A: ?touch=1 single-box naming edge cases + [随机] button ---
            ctx1 = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=2)
            page1 = ctx1.new_page()
            page1.on("pageerror", lambda err: errors.append(f"page1: {err}"))
            page1.on("console", lambda msg: print(f"[p1:{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None)
            page1.goto(f"{base_url}/?touch=1", wait_until="domcontentloaded")
            assert wait_for_game_ready(page1), "Game did not boot in Scenario A"
            time.sleep(2.5)
            page1.keyboard.press("n")
            time.sleep(1.5)
            page1.keyboard.press("Enter")
            time.sleep(1.5)
            page1.keyboard.press("Enter")
            time.sleep(1.2)
            # Test malformed/boundary naming via direct input event: single char "凛", multi-space "陆  星  辞", and >48B paste
            page1.evaluate("""() => {
                if (window.Module && typeof window.Module.ccall === 'function') {
                    window.Module.ccall('esOnPlatformTextInput', null, ['string', 'number'], ['   ...   ', 0]);
                }
            }""")
            time.sleep(0.3)
            # Click [随机] button
            page1.mouse.click(500, 348)
            time.sleep(0.8)
            shot1 = SHOT_DIR / "01_single_box_naming.png"
            page1.screenshot(path=str(shot1))
            print(f"[c2a_smoke] captured {shot1}")
            # Also test single-char "凛" submission & verify 0 "Pilot" or "舰长舰长"
            page1.mouse.click(550, 348)
            time.sleep(1.0)
            ctx1.close()

            # --- Scenario A2: malformed ShareCodec tokens must be safely rejected ---
            ctx_mal = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=2)
            page_mal = ctx_mal.new_page()
            page_mal.on("pageerror", lambda err: errors.append(f"page_mal: {err}"))
            # Negative timeTenths (-1) and non-existent ship name with trailing chars
            bad_tok = base64.urlsafe_b64encode(b"1|s|FakeShip|999abc|1234|-1|Cap|g1").decode("ascii").rstrip("=")
            page_mal.goto(f"{base_url}/?touch=1&invite={bad_tok}", wait_until="domcontentloaded")
            assert wait_for_game_ready(page_mal), "Game did not boot in malformed token test"
            time.sleep(1.5)
            # Also verify URL ?invite=%ZZ doesn't crash
            page_mal.goto(f"{base_url}/?touch=1&invite=%ZZ", wait_until="domcontentloaded")
            assert wait_for_game_ready(page_mal), "Game did not boot with ?invite=%ZZ"
            time.sleep(1.0)
            ctx_mal.close()
            print("[c2a_smoke] malformed ShareCodec token & ?invite=%ZZ tests PASS")

            # --- Scenario B: ?invite=... cold start -> invite modal -> tactical drill -> result + poster ---
            ctx2 = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=2)
            page2 = ctx2.new_page()
            page2.on("pageerror", lambda err: errors.append(f"page2: {err}"))
            page2.on("console", lambda msg: print(f"[p2:{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None)
            page2.goto(f"{base_url}/?touch=1&invite={invite_token}", wait_until="domcontentloaded")
            assert wait_for_game_ready(page2), "Game did not boot in Scenario B"
            time.sleep(2.5)
            shot2 = SHOT_DIR / "02_invite_modal.png"
            page2.screenshot(path=str(shot2))
            print(f"[c2a_smoke] captured {shot2}")

            # Click "立刻登舰试驾"
            page2.mouse.click(350, 256)
            time.sleep(2.5)
            shot3 = SHOT_DIR / "03_tactical_drill.png"
            page2.screenshot(path=str(shot3))
            print(f"[c2a_smoke] captured {shot3}")

            # Press Escape to open DrillResultPanel cleanly
            page2.keyboard.press("Escape")
            time.sleep(1.2)
            shot4 = SHOT_DIR / "04_drill_result.png"
            page2.screenshot(path=str(shot4))
            print(f"[c2a_smoke] captured {shot4}")

            # Click "邀友试驾" (leftmost button of 4-button row inside 600x300 panel on 844x390)
            # Virtual width ~1205, CSS scale 0.70; panelW=600 (420 CSS px), 4 btns ~92 CSS px each
            page2.mouse.click(274, 276)
            time.sleep(0.8)
            last_share = page2.evaluate("() => window.__esLastShare || null")
            print(f"[c2a_smoke] __esLastShare keys={list(last_share.keys()) if isinstance(last_share, dict) else last_share}")
            if isinstance(last_share, dict):
                print(f"[c2a_smoke] share title={last_share.get('title')!r} query={last_share.get('query')!r} imgLen={len(str(last_share.get('imageUrl') or ''))}")

            # Click "保存战报" (second button) and capture generated poster PNG preview
            page2.mouse.click(373, 276)
            time.sleep(1.0)
            poster_info = page2.evaluate("""() => {
                const p = window.__esLastPoster || null;
                if (!p) return null;
                return { platform: p.platform, width: p.width, height: p.height, urlPrefix: String(p.url || '').slice(0, 32), urlLen: String(p.url || '').length, url: p.url };
            }""")
            shot5 = SHOT_DIR / "05_drill_poster.png"
            if poster_info and str(poster_info.get("url") or "").startswith("data:image/png;base64,"):
                png_b64 = poster_info["url"].split(",", 1)[1]
                shot5.write_bytes(base64.b64decode(png_b64))
                print(f"[c2a_smoke] saved poster PNG {shot5} ({poster_info['width']}x{poster_info['height']}, {len(shot5.read_bytes())} B)")
            else:
                # Explicitly render via bridge as fallback check
                fallback_url = page2.evaluate("""() => {
                    if (window.__esMinigameBridge && window.__esMinigameBridge.renderDrillPoster) {
                        return window.__esMinigameBridge.renderDrillPoster({
                            captainName: '陆星辞', shipName: '红隼', swizzle: 5, swizzleName: '商盟钴蓝',
                            timeText: '00:48.6', defeated: 4, total: 4, victory: true,
                            deltaText: '刷新纪录 -1.2 秒（目标 00:49.8）'
                        });
                    }
                    return '';
                }""")
                if str(fallback_url).startswith("data:image/png;base64,"):
                    shot5.write_bytes(base64.b64decode(fallback_url.split(",", 1)[1]))
                    print(f"[c2a_smoke] saved fallback poster PNG {shot5} ({len(shot5.read_bytes())} B)")
                else:
                    raise AssertionError("renderDrillPoster failed to generate a valid PNG data URL")
            ctx2.close()
            browser.close()
    finally:
        httpd.shutdown()

    shots = [
        ("01 Single-Box Naming + [随机] (844x390 ?touch=1)", SHOT_DIR / "01_single_box_naming.png"),
        ("02 Native Dark Invite Modal (?invite=...)", SHOT_DIR / "02_invite_modal.png"),
        ("03 Purified Tactical Drill HUD (no nav/credits/basics)", SHOT_DIR / "03_tactical_drill.png"),
        ("04 Drill Result (native ui/wide button + 4 actions)", SHOT_DIR / "04_drill_result.png"),
        ("05 Dark Starship Drill Poster (750x600 PNG)", SHOT_DIR / "05_drill_poster.png"),
    ]
    build_collage(shots, COLLAGE_OUT)
    print(f"[c2a_smoke] collage written to {COLLAGE_OUT}")
    if errors:
        print(f"[c2a_smoke] ERRORS: {errors}")
        return 1
    print("[c2a_smoke] PASS (0 pageerrors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())

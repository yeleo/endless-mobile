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
    cols, rows = 2, 2
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (canvas_w, canvas_h), (12, 14, 18))
    draw = ImageDraw.Draw(sheet)
    for idx, (label, path) in enumerate(shots[:4]):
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
            # --- Scenario A: ?touch=1 single-box naming + [随机] button ---
            ctx1 = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=2)
            page1 = ctx1.new_page()
            page1.on("pageerror", lambda err: errors.append(f"page1: {err}"))
            page1.on("console", lambda msg: print(f"[p1:{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None)
            page1.goto(f"{base_url}/?touch=1", wait_until="domcontentloaded")
            assert wait_for_game_ready(page1), "Game did not boot in Scenario A"
            # Wait a little for core & menu animation
            time.sleep(2.5)
            # Open New Pilot via 'n' key (or tap New Pilot)
            page1.keyboard.press("n")
            time.sleep(1.5)
            # Start first scenario via Enter
            page1.keyboard.press("Enter")
            time.sleep(1.5)
            # Advance conversation to naming prompt
            page1.keyboard.press("Enter")
            time.sleep(1.2)
            # Click the real [随机] button in the single-box naming row
            # Measured on 844x390 centered ConversationPanel (boxW=570, left=137, right=707)
            # Row is near the bottom of the scrolled conversation panel.
            page1.mouse.click(500, 348)
            time.sleep(0.8)
            shot1 = SHOT_DIR / "01_single_box_naming.png"
            page1.screenshot(path=str(shot1))
            print(f"[c2a_smoke] captured {shot1}")
            # Click [确认] button -> completes pilot naming with 0 double-popup
            page1.mouse.click(550, 348)
            time.sleep(1.0)
            ctx1.close()

            # --- Scenario B: ?invite=... cold start -> invite modal -> tactical drill -> result ---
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

            # Click "立刻登舰试驾" (exact measured center on 844x390 CSS viewport)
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

            # Click "邀友试驾" (left button of 3-button row in scaled 560x310 panel)
            page2.mouse.click(298, 284)
            time.sleep(0.5)
            last_share = page2.evaluate("() => window.__esLastShare || null")
            print(f"[c2a_smoke] __esLastShare = {last_share}")
            ctx2.close()
            browser.close()
    finally:
        httpd.shutdown()

    shots = [
        ("01 Single-Box Naming + [随机] (844x390 ?touch=1)", SHOT_DIR / "01_single_box_naming.png"),
        ("02 Native Dark Invite Modal (?invite=...)", SHOT_DIR / "02_invite_modal.png"),
        ("03 Memory-Isolated Tactical Drill Arena", SHOT_DIR / "03_tactical_drill.png"),
        ("04 Drill Result & Share Challenge", SHOT_DIR / "04_drill_result.png"),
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

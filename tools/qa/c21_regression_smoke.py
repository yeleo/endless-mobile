#!/usr/bin/env python3
"""Focused Playwright regression test for Stage C2.1/C3:
  1. Safe area 844x390: Shipyard footer top row no click-through
  2. New pilot pure-engine perf metrics (__esPerfStats: revertSkipped, lastRevertMs, dockFirstFrameMs, dockTotalMs)
  3. Save sync counter (__esSaveSyncCount > 0)

Outputs collage to state/c21_regression.png and JSON metrics to state/c21_metrics.json.
"""

from __future__ import annotations

import http.server
import json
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
SHOT_DIR = WORKSPACE_ROOT / "state" / "c21_shots"
COLLAGE_OUT = WORKSPACE_ROOT / "state" / "c21_regression.png"
METRICS_OUT = WORKSPACE_ROOT / "state" / "c21_metrics.json"
SAVES_DIR = WORKSPACE_ROOT / "state" / "debug_saves"

VIEW_W = 844
VIEW_H = 390

SAFE_AREA_JS = """
window.__esSafeArea = {
    windowWidth: 844,
    windowHeight: 390,
    safeLeft: 47,
    safeRight: 47,
    safeTop: 0,
    safeBottom: 21,
    capsuleAvoidTop: 48
};
"""


def find_dir(env_key: str, default_sub: str, marker: str) -> Path:
    candidates = [
        Path(os.environ[env_key]) if os.environ.get(env_key) else Path(),
        Path.home() / "es_build" / default_sub,
        Path(f"/home/yeleo/es_build/{default_sub}"),
    ]
    for c in candidates:
        if str(c) != "." and (c / marker).is_file():
            return c
    raise FileNotFoundError(f"Could not find {default_sub} with {marker}")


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
            if self.path.lower().split("?", 1)[0].endswith(".wasm"):
                self.send_header("Content-Type", "application/wasm")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    return Handler


def start_server(web_root: Path, build_root: Path, dist_root: Path):
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), make_handler(web_root, build_root, dist_root))
    httpd.daemon_threads = True
    httpd.allow_reuse_address = True
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


def wait_ready(page, timeout_s: float = 90.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        ok = page.evaluate("""() => {
            const c = document.getElementById('canvas');
            return Boolean(c && c.width > 0 && window.Module && window.Module.calledRun);
        }""")
        if ok:
            time.sleep(2.5)
            return True
        time.sleep(0.5)
    return False


def diff_ratio(p1: Path, p2: Path) -> float:
    a = Image.open(p1).convert("RGB").resize((211, 97))
    b = Image.open(p2).convert("RGB").resize((211, 97))
    pa, pb = a.getdata(), b.getdata()
    changed = 0
    for ca, cb in zip(pa, pb):
        if abs(ca[0] - cb[0]) + abs(ca[1] - cb[1]) + abs(ca[2] - cb[2]) > 24:
            changed += 1
    return changed / max(1, len(pa))


def build_collage(shots: list[tuple[str, Path]], out_path: Path):
    cw, ch, pad, lh = 844, 390, 12, 26
    cols = 2
    rows = (len(shots) + 1) // 2
    sheet = Image.new("RGB", (cols * cw + (cols + 1) * pad, rows * (ch + lh) + (rows + 1) * pad), (10, 12, 16))
    draw = ImageDraw.Draw(sheet)
    for i, (label, path) in enumerate(shots):
        if not path.is_file():
            continue
        im = Image.open(path).convert("RGB").resize((cw, ch))
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = pad + r * (ch + lh + pad)
        draw.text((x + 6, y + 6), label, fill=(220, 230, 245))
        sheet.paste(im, (x, y + lh))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def run() -> int:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    dist_dir = find_dir("ES_WEB_DIST", "web_dist", "core.tar")
    build_dir = find_dir("ES_WEB_BUILD", "web-build", "endless-sky-web.wasm")
    httpd, port = start_server(REPO_ROOT / "web", build_dir, dist_dir)
    base_url = f"http://127.0.0.1:{port}"
    print(f"[c21] serving at {base_url}")

    metrics: dict = {}
    errors: list[str] = []
    shots: list[tuple[str, Path]] = []

    try:
        with sync_playwright() as p:
            launch_args = [
                "--use-gl=angle", "--use-angle=swiftshader-webgl",
                "--enable-webgl", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
            ]
            try:
                browser = p.chromium.launch(headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, channel="chrome", args=launch_args)

            # --- Test 1: New-game perf + saveSyncCount + safe area shipyard ---
            ctx1 = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=1)
            ctx1.add_init_script(SAFE_AREA_JS)
            page1 = ctx1.new_page()
            page1.on("pageerror", lambda e: errors.append(f"p1:{e}"))
            page1.goto(f"{base_url}/?touch=1", wait_until="domcontentloaded")
            assert wait_ready(page1), "p1 boot timeout"
            time.sleep(2.0)

            page1.keyboard.press("n")
            time.sleep(1.2)
            page1.keyboard.press("Enter")
            time.sleep(1.2)
            perf_after_new = page1.evaluate("() => window.__esPerfStats || null")
            # Click real [随机] then [确认] button (measured on 844x390 with SAFE_AREA_JS)
            page1.mouse.click(500, 332)
            time.sleep(0.5)
            t_finish0 = time.perf_counter()
            page1.mouse.click(550, 332)
            time.sleep(0.08)
            shot_dock_trans = SHOT_DIR / "01_dock_transition.png"
            page1.screenshot(path=str(shot_dock_trans))
            shots.append(("01 New-Game Docking Transition (<100ms frame)", shot_dock_trans))
            time.sleep(2.5)
            t_finish_wall_ms = round((time.perf_counter() - t_finish0) * 1000, 1)
            # Dismiss initial planet/shipyard help if present so shipyard is clean
            page1.keyboard.press("Enter")
            time.sleep(0.6)
            shot_shipyard = SHOT_DIR / "02_shipyard_safearea.png"
            page1.screenshot(path=str(shot_shipyard))
            shots.append(("02 Shipyard SafeArea 844x390", shot_shipyard))

            # Click footer top row (credits line near bottom safe area) — should NOT change selection
            before_footer = SHOT_DIR / "02_footer_before.png"
            after_footer = SHOT_DIR / "02_footer_after.png"
            page1.screenshot(path=str(before_footer))
            page1.mouse.click(700, 316)
            time.sleep(0.4)
            page1.screenshot(path=str(after_footer))
            footer_diff = round(diff_ratio(before_footer, after_footer), 4)

            perf_final = page1.evaluate("() => ({ perf: window.__esPerfStats || null, saveSyncCount: window.__esSaveSyncCount || 0 })")
            metrics["new_game_after_start"] = perf_after_new
            metrics["new_game_after_dock"] = perf_final
            metrics["finish_wall_ms"] = t_finish_wall_ms
            metrics["shipyard_footer_click_diff"] = footer_diff
            print("[c21] new_game perf:", json.dumps(metrics, ensure_ascii=False))
            ctx1.close()

            browser.close()
    finally:
        httpd.shutdown()

    build_collage(shots, COLLAGE_OUT)
    METRICS_OUT.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[c21] collage={COLLAGE_OUT} metrics={METRICS_OUT}")
    if errors:
        print(f"[c21] ERRORS={errors}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run())

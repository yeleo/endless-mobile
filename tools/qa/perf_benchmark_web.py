#!/usr/bin/env python3
"""C1.7 Performance benchmark & 844x390 safe-area UI verification in Playwright WASM.

Measures:
  - Scene A: New pilot creation -> entering Planet Port (wall-clock ms)
  - Scene B: Continuous hyperjumps across 2-3 systems (max frame ms, p95 frame ms, avg FPS)
  - Scene C: 31-ship FleetStress flight/engagement for 10s (avg FPS, p95 frame ms,
             HEAPU8.byteLength MB, window.__esPerfStats particleThrottle)

Also captures 8 key UI screens at 844x390 with simulated WeChat safe area
(safeLeft=47, safeRight=47, safeTop=0, safeBottom=21, capsuleAvoidTop=48)
and composites them into ../state/c17_ui_verify.png.
"""

from __future__ import annotations

import argparse
import http.server
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
STATE_DIR = WORKSPACE_ROOT / "state"
SAVES_DIR = STATE_DIR / "debug_saves"
SHOT_DIR = STATE_DIR / "c17_shots"
MONTAGE_PATH = STATE_DIR / "c17_ui_verify.png"

SCREENS = [
    ("01_planet_port.png", "01 Planet Port (4x4 + Intel)"),
    ("02_bank.png", "02 Bank (No Overlap)"),
    ("03_naming.png", "03 Pilot Naming (Compact)"),
    ("04_livery.png", "04 LiveryPanel (No Free)"),
    ("05_intel.png", "05 IntelPanel (Split)"),
    ("06_shipyard.png", "06 Shipyard (No [V] + Safe)"),
    ("07_outfitter.png", "07 Outfitter (Safe Inset)"),
    ("08_space_hud.png", "08 Space HUD (Safe Inset)"),
]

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


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WslDualServer:
    def __init__(self, wsl_web_dir: str, wsl_cdn_dir: str, port: int):
        self.wsl_web_dir = wsl_web_dir
        self.wsl_cdn_dir = wsl_cdn_dir
        self.port = port
        self._proc = None

    def start(self) -> str:
        server_py = f"""
import http.server, os, urllib.parse
WEB_DIR = {self.wsl_web_dir!r}
CDN_DIR = {self.wsl_cdn_dir!r}
class DualHandler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        clean = urllib.parse.unquote(path.split("?", 1)[0].split("#", 1)[0])
        if clean.startswith("/assets/"):
            rel = clean.lstrip("/")
            return os.path.join(CDN_DIR, *rel.split("/"))
        self.directory = WEB_DIR
        return super().translate_path(path)
    def end_headers(self):
        if self.path.endswith(".wasm"):
            self.send_header("Content-Type", "application/wasm")
        super().end_headers()
    def log_message(self, fmt, *args):
        pass
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", {self.port}), DualHandler)
httpd.serve_forever()
"""
        self._proc = subprocess.Popen(
            ["wsl", "python3", "-u", "-c", server_py],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return f"http://127.0.0.1:{self.port}/endless-sky-web.html?touch=1"
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"WSL server failed to bind on port {self.port}")

    def stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except Exception:
                self._proc.kill()
            self._proc = None


def build_fleet_stress_save(base_save: str, target_ships: int = 31) -> str:
    """Clone an escort block from Fleet Commander.txt until total ship count == target_ships."""
    text = base_save.replace("pilot Fleet Commander", "pilot FleetStress", 1)
    # Find all top-level ship blocks
    parts = re.split(r"(?m)(?=^ship )", text)
    if len(parts) < 3:
        return text
    header = parts[0]
    ship_blocks = parts[1:]
    # Strip trailing non-ship sections from the last block if present
    last = ship_blocks[-1]
    m = re.search(r"(?m)^(?:changes|mission|event|conditions|account|visited|logbook|fleet)\b", last)
    tail = ""
    if m:
        tail = last[m.start():]
        ship_blocks[-1] = last[:m.start()]
    # Clone the 2nd ship block (an escort) to reach target_ships
    escort_template = ship_blocks[1]
    escort_idx = 1
    while len(ship_blocks) < target_ships:
        escort_idx += 1
        cloned = re.sub(
            r'(?m)^(\tname\s+)"?[^"\n]+"?',
            rf'\1"Stress Escort {escort_idx}"',
            escort_template,
            count=1,
        )
        cloned = re.sub(r'(?m)^\tuuid\s+.*\n', '', cloned)
        ship_blocks.append(cloned)
    return header + "".join(ship_blocks) + tail


def make_montage(shot_dir: Path, out_path: Path) -> None:
    cols, rows = 2, 4
    cell_w, cell_h = 844, 390
    label_h = 30
    pad = 14
    w = cols * cell_w + (cols + 1) * pad
    h = rows * (cell_h + label_h) + (rows + 1) * pad
    canvas = Image.new("RGB", (w, h), (16, 20, 26))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 18)
    except Exception:
        font = ImageFont.load_default()

    for idx, (filename, title) in enumerate(SCREENS):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + label_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + label_h], fill=(32, 42, 56))
        draw.text((x0 + 10, y0 + 5), title, fill=(235, 240, 245), font=font)
        p = shot_dir / filename
        if p.exists():
            im = Image.open(p).convert("RGB").resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            # Draw subtle translucent safe-area overlay guides (left 47, right 47, bottom 21, capsule 696..844 x 0..48)
            overlay = Image.new("RGBA", (cell_w, cell_h), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.rectangle([0, 0, 47, cell_h], outline=(255, 100, 100, 120), width=1)
            od.rectangle([cell_w - 47, 0, cell_w, cell_h], outline=(255, 100, 100, 90), width=1)
            od.rectangle([696, 0, cell_w, 48], fill=(255, 80, 80, 60), outline=(255, 120, 120, 180), width=1)
            od.rectangle([0, cell_h - 21, cell_w, cell_h], outline=(100, 180, 255, 120), width=1)
            comp = Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")
            canvas.paste(comp, (x0, y0 + label_h))
        else:
            draw.rectangle([x0, y0 + label_h, x0 + cell_w, y0 + label_h + cell_h], fill=(55, 20, 20))
            draw.text((x0 + 20, y0 + label_h + 170), f"MISSING: {filename}", fill=(255, 160, 160), font=font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)


def wait_for_cdn_idle(page, timeout_s: float = 8.0) -> None:
    deadline = time.time() + timeout_s
    quiet = 0
    while time.time() < deadline:
        stats = page.evaluate("() => window.__esCdnStats || null")
        if not stats:
            break
        if stats.get("inFlight", 0) == 0 and stats.get("queuedL0", 0) == 0 and stats.get("queuedL1", 0) == 0:
            quiet += 1
            if quiet >= 3:
                break
        else:
            quiet = 0
        time.sleep(0.2)
    page.wait_for_timeout(400)


def save_shot(page, name: str) -> None:
    wait_for_cdn_idle(page)
    p = SHOT_DIR / name
    page.screenshot(path=str(p))
    print(f"[shot] {name} ({p.stat().st_size} bytes)")


def start_raf_monitor(page) -> None:
    page.evaluate(
        """() => {
            window.__esRafDeltas = [];
            window.__esRafActive = true;
            let last = performance.now();
            function tick(now) {
                if (!window.__esRafActive) return;
                window.__esRafDeltas.push(now - last);
                last = now;
                requestAnimationFrame(tick);
            }
            requestAnimationFrame(tick);
        }"""
    )


def stop_raf_monitor(page) -> dict:
    return page.evaluate(
        """() => {
            window.__esRafActive = false;
            const d = (window.__esRafDeltas || []).slice(1);
            if (!d.length) return { count: 0, avg_ms: 0, avg_fps: 0, p95_ms: 0, max_ms: 0, heap_mb: 0, perf: window.__esPerfStats || null };
            const sorted = d.slice().sort((a, b) => a - b);
            const sum = d.reduce((a, b) => a + b, 0);
            const avg = sum / d.length;
            const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))];
            const max = sorted[sorted.length - 1];
            let heapBytes = 0;
            try {
                if (typeof Module !== 'undefined' && Module.HEAPU8) heapBytes = Module.HEAPU8.byteLength;
            } catch (e) {}
            if (!heapBytes) {
                try {
                    if (typeof wasmMemory !== 'undefined' && wasmMemory.buffer) heapBytes = wasmMemory.buffer.byteLength;
                } catch (e) {}
            }
            return {
                count: d.length,
                avg_ms: Number(avg.toFixed(2)),
                avg_fps: Number((1000 / Math.max(0.1, avg)).toFixed(1)),
                p95_ms: Number(p95.toFixed(2)),
                max_ms: Number(max.toFixed(2)),
                heap_mb: Number((heapBytes / 1048576).toFixed(2)),
                perf: window.__esPerfStats || null
            };
        }"""
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wsl-web-dir", default="/home/yeleo/es_build/web-test")
    parser.add_argument("--wsl-cdn-dir", default="/home/yeleo/es_build/web_dist/cdn_assets")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    rich_save = (SAVES_DIR / "Rich Explorer.txt").read_text(encoding="utf-8")
    rich_save = rich_save.replace("\tshields 1000\n\thull 1000", "\tshields 17500\n\thull 8600", 1)
    fleet_base = (SAVES_DIR / "Fleet Commander.txt").read_text(encoding="utf-8")
    fleet_stress = build_fleet_stress_save(fleet_base, target_ships=31)
    ship_count = len(re.findall(r"(?m)^ship ", fleet_stress))
    print(f"[prep] FleetStress generated ships={ship_count}")

    port = args.port or find_free_port()
    server = WslDualServer(args.wsl_web_dir, args.wsl_cdn_dir, port)
    url = server.start()
    print(f"[server] {url}")

    page_errors: list[str] = []
    results: dict = {}

    try:
        with sync_playwright() as p:
            launch_kwargs = {
                "headless": True,
                "args": [
                    "--use-gl=angle",
                    "--use-angle=swiftshader",
                    "--enable-webgl",
                    "--enable-webgl2",
                    "--enable-unsafe-swiftshader",
                    "--ignore-gpu-blocklist",
                ],
            }
            win_chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            if win_chrome.is_file():
                launch_kwargs["executable_path"] = str(win_chrome)
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(viewport={"width": 844, "height": 390}, device_scale_factor=1)
            context.add_init_script(SAFE_AREA_JS)
            page = context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("canvas", timeout=60000)
            deadline = time.time() + 90.0
            while time.time() < deadline:
                ready = page.evaluate("() => typeof Module !== 'undefined' && typeof Module.FS !== 'undefined'")
                if ready:
                    break
                time.sleep(0.5)
            page.wait_for_timeout(4500)

            # Inject Rich Explorer + FleetStress saves
            page.evaluate(
                """({richText, stressText}) => {
                    const fs = Module.FS;
                    const mkdirp = (p) => {
                        const parts = p.split('/').filter(Boolean);
                        let cur = '';
                        for (const part of parts) {
                            cur += '/' + part;
                            try { fs.mkdir(cur); } catch (e) {}
                        }
                    };
                    mkdirp('/saves/saves');
                    fs.writeFile('/saves/saves/Rich Explorer.txt', richText);
                    fs.writeFile('/saves/saves/FleetStress.txt', stressText);
                }""",
                {"richText": rich_save, "stressText": fleet_stress},
            )

            # --- Focus canvas & capture Scene A (new pilot naming + start) ---
            page.mouse.click(422, 40)
            page.wait_for_timeout(300)

            t_scene_a0 = time.perf_counter()
            page.keyboard.press("n")
            page.wait_for_timeout(900)
            # Accept default start condition -> ConversationPanel -> naming row
            page.keyboard.press("Enter")
            page.wait_for_timeout(1200)
            # Advance conversation until naming row (press Space a couple times if needed)
            page.keyboard.press("Space")
            page.wait_for_timeout(600)
            save_shot(page, "03_naming.png")
            # Submit name? Wait: let's measure entering planet port via Esc back to menu + Load Rich Explorer cleanly
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            # Also try submitting a new pilot quickly to time Scene A
            page.keyboard.press("n")
            page.wait_for_timeout(500)
            page.keyboard.press("Enter")
            page.wait_for_timeout(700)
            page.evaluate("() => { if (typeof window.__esSubmitTextInput === 'function') window.__esSubmitTextInput('测试', true); }")
            page.wait_for_timeout(700)
            page.keyboard.press("Enter")
            page.wait_for_timeout(800)
            t_scene_a_ms = round((time.perf_counter() - t_scene_a0) * 1000, 1)
            results["scene_a_new_pilot_ms"] = t_scene_a_ms
            print(f"[perf] Scene A (new pilot flow): {t_scene_a_ms} ms")

            # Return to Load menu -> load Rich Explorer for UI shots (inject ONLY Rich Explorer so 'm' -> 'l' always selects it)
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("canvas", timeout=60000)
            deadline = time.time() + 90.0
            while time.time() < deadline:
                if page.evaluate("() => typeof Module !== 'undefined' && typeof Module.FS !== 'undefined'"):
                    break
                time.sleep(0.5)
            page.wait_for_timeout(4500)
            page.evaluate(
                """({richText}) => {
                    const fs = Module.FS;
                    const mkdirp = (p) => {
                        const parts = p.split('/').filter(Boolean);
                        let cur = '';
                        for (const part of parts) {
                            cur += '/' + part;
                            try { fs.mkdir(cur); } catch (e) {}
                        }
                    };
                    mkdirp('/saves/saves');
                    fs.writeFile('/saves/saves/Rich Explorer.txt', richText);
                }""",
                {"richText": rich_save},
            )
            page.mouse.click(422, 40)
            page.wait_for_timeout(300)
            # Open Load menu ('m') and load selected pilot ('l')
            page.keyboard.press("m")
            page.wait_for_timeout(900)
            page.keyboard.press("l")
            page.wait_for_timeout(1600)
            save_shot(page, "01_planet_port.png")

            # 02 Bank
            page.keyboard.press("b")
            page.wait_for_timeout(800)
            page.keyboard.press("Enter")  # dismiss first-time bank help dialog
            page.wait_for_timeout(600)
            save_shot(page, "02_bank.png")
            page.keyboard.press("l")
            page.wait_for_timeout(500)

            # 05 IntelPanel
            page.keyboard.press("g")
            page.wait_for_timeout(800)
            save_shot(page, "05_intel.png")
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)

            # 06 Shipyard & 04 LiveryPanel
            page.keyboard.press("s")
            page.wait_for_timeout(1200)
            page.keyboard.press("Enter")  # dismiss first-time help
            page.wait_for_timeout(600)
            save_shot(page, "06_shipyard.png")
            page.keyboard.press("v")
            page.wait_for_timeout(900)
            save_shot(page, "04_livery.png")
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            page.keyboard.press("l")  # leave shipyard
            page.wait_for_timeout(600)

            # 07 Outfitter
            page.keyboard.press("o")
            page.wait_for_timeout(1200)
            page.keyboard.press("Enter")  # dismiss first-time help
            page.wait_for_timeout(600)
            save_shot(page, "07_outfitter.png")
            page.keyboard.press("l")  # leave outfitter
            page.wait_for_timeout(600)

            # 08 Space HUD + Scene B (Hyperjumps)
            page.keyboard.press("d")
            page.wait_for_timeout(2000)
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
            save_shot(page, "08_space_hud.png")

            start_raf_monitor(page)
            # Trigger jump attempts across neighboring systems
            for _ in range(3):
                page.keyboard.press("j")
                page.wait_for_timeout(2400)
                page.keyboard.press("ArrowUp")
                page.wait_for_timeout(300)
            results["scene_b_hyperjump"] = stop_raf_monitor(page)
            print(f"[perf] Scene B (hyperjump): {json.dumps(results['scene_b_hyperjump'])}")

            # --- Scene C: FleetStress 31 ships ---
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("canvas", timeout=60000)
            deadline = time.time() + 90.0
            while time.time() < deadline:
                if page.evaluate("() => typeof Module !== 'undefined' && typeof Module.FS !== 'undefined'"):
                    break
                time.sleep(0.5)
            page.wait_for_timeout(4500)
            page.evaluate(
                """({stressText}) => {
                    const fs = Module.FS;
                    const mkdirp = (p) => {
                        const parts = p.split('/').filter(Boolean);
                        let cur = '';
                        for (const part of parts) {
                            cur += '/' + part;
                            try { fs.mkdir(cur); } catch (e) {}
                        }
                    };
                    mkdirp('/saves/saves');
                    fs.writeFile('/saves/saves/FleetStress.txt', stressText);
                }""",
                {"stressText": fleet_stress},
            )
            page.mouse.click(422, 40)
            page.wait_for_timeout(300)
            page.keyboard.press("m")
            page.wait_for_timeout(900)
            page.keyboard.press("l")
            page.wait_for_timeout(1800)
            page.keyboard.press("d")
            page.wait_for_timeout(1500)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
            # Engage/fly for 10 seconds with weapons/afterburner input
            start_raf_monitor(page)
            page.keyboard.down("ArrowUp")
            page.keyboard.down("Space")
            page.wait_for_timeout(10000)
            page.keyboard.up("Space")
            page.keyboard.up("ArrowUp")
            results["scene_c_fleet_stress_31"] = stop_raf_monitor(page)
            print(f"[perf] Scene C (31-ship FleetStress 10s): {json.dumps(results['scene_c_fleet_stress_31'])}")

            browser.close()
    finally:
        server.stop()

    make_montage(SHOT_DIR, MONTAGE_PATH)
    print(f"[montage] {MONTAGE_PATH} ({MONTAGE_PATH.stat().st_size} bytes)")
    print(f"[errors] page_errors={len(page_errors)}")
    for e in page_errors[:10]:
        print("  PAGEERROR:", e)
    out_json = STATE_DIR / "c17_perf_results.json"
    out_json.write_text(json.dumps({"results": results, "page_errors": page_errors}, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if not page_errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

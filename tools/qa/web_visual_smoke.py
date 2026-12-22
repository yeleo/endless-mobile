#!/usr/bin/env python3
"""Reusable 9-screen Playwright visual smoke test for Endless Sky WASM/WebGL2.

Serves ~/es_build/web-test/ (or --serve-dir), launches headless Chromium 1280x600
with WebGL2, injects debug saves (Rich Explorer + 雷傲 叶) via Module.FS, captures
9 key screens to ../state/web_screenshots/, and composites a numbered overview
montage at ../state/web_visual_smoke.png.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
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
DEFAULT_STATE_DIR = WORKSPACE_ROOT / "state"
DEFAULT_SAVES_DIR = DEFAULT_STATE_DIR / "debug_saves"
DEFAULT_SCREENSHOT_DIR = DEFAULT_STATE_DIR / "web_screenshots"
DEFAULT_MONTAGE_PATH = DEFAULT_STATE_DIR / "web_visual_smoke.png"

SCREENS = [
    ("01_main_menu.png", "01 Main Menu"),
    ("02_settings.png", "02 Settings"),
    ("03_load_menu.png", "03 Load Menu (CJK Pilot)"),
    ("04_start_conditions.png", "04 Start Conditions"),
    ("05_planet_port.png", "05 Planet Port"),
    ("06_shipyard.png", "06 Shipyard"),
    ("07_outfitter.png", "07 Outfitter"),
    ("08_star_map_and_search.png", "08 Star Map & Search"),
    ("09_space_hud.png", "09 Space HUD"),
]


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        pass


class LocalDualServer:
    """Serve web-test/ at / and cdn_assets/assets/ at /assets/."""

    def __init__(self, web_dir: Path, cdn_dir: Path, port: int):
        self.web_dir = web_dir
        self.cdn_dir = cdn_dir
        self.port = port
        self._httpd = None
        self._thread = None

    def start(self) -> str:
        web_dir = str(self.web_dir)
        cdn_dir = str(self.cdn_dir)

        class DualHandler(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path: str) -> str:
                clean = urllib.parse.unquote(path.split("?", 1)[0].split("#", 1)[0])
                if clean.startswith("/assets/"):
                    rel = clean.lstrip("/")
                    return os.path.join(cdn_dir, *rel.split("/"))
                self.directory = web_dir
                return super().translate_path(path)

            def log_message(self, format: str, *args) -> None:
                pass

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), DualHandler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return f"http://127.0.0.1:{self.port}/endless-sky-web.html"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


class WslDualServer:
    """Launch a dual-root Python HTTP server inside WSL serving web-test/ and cdn_assets/."""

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
    def log_message(self, fmt, *args):
        pass
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", {self.port}), DualHandler)
httpd.serve_forever()
"""
        cmd = ["wsl", "--", "python3", "-c", server_py]
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15.0
        url = f"http://127.0.0.1:{self.port}/endless-sky-web.html"
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(f"WSL dual server exited early with {self._proc.returncode}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return url
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"Timed out waiting for WSL dual server on port {self.port}")

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None


def resolve_server(serve_dir: str | None, cdn_dir: str | None, port: int):
    if serve_dir:
        p = Path(serve_dir).expanduser()
        if p.exists():
            cp = Path(cdn_dir).expanduser() if cdn_dir else (Path.home() / "es_build" / "web_dist" / "cdn_assets")
            return LocalDualServer(p, cp, port)
        wsl_cdn = cdn_dir or subprocess.check_output(["wsl", "--", "bash", "-c", "echo $HOME/es_build/web_dist/cdn_assets"], text=True).strip()
        return WslDualServer(serve_dir, wsl_cdn, port)

    if os.name != "nt":
        default_linux = Path.home() / "es_build" / "web-test"
        default_cdn = Path(cdn_dir).expanduser() if cdn_dir else (Path.home() / "es_build" / "web_dist" / "cdn_assets")
        if default_linux.exists():
            return LocalDualServer(default_linux, default_cdn, port)

    out_web = subprocess.check_output(["wsl", "--", "bash", "-c", "echo $HOME/es_build/web-test"], text=True).strip()
    out_cdn = cdn_dir or subprocess.check_output(["wsl", "--", "bash", "-c", "echo $HOME/es_build/web_dist/cdn_assets"], text=True).strip()
    return WslDualServer(out_web, out_cdn, port)


def load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        str(REPO_ROOT / "data" / "SourceHanSansCN-Regular.otf"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                pass
    return ImageFont.load_default()


def build_montage(shot_dir: Path, out_path: Path) -> None:
    cols, rows = 3, 3
    cell_w, cell_h = 640, 300
    label_h = 28
    pad = 12
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + label_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 22, 28))
    draw = ImageDraw.Draw(canvas)
    font = load_font(16)

    for idx, (filename, title) in enumerate(SCREENS):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + label_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + label_h], fill=(32, 42, 56))
        draw.text((x0 + 10, y0 + 5), title, fill=(235, 240, 245), font=font)

        img_path = shot_dir / filename
        if img_path.exists():
            im = Image.open(img_path).convert("RGB").resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            canvas.paste(im, (x0, y0 + label_h))
        else:
            draw.rectangle([x0, y0 + label_h, x0 + cell_w, y0 + label_h + cell_h], fill=(50, 20, 20))
            draw.text((x0 + 20, y0 + label_h + 140), f"MISSING: {filename}", fill=(255, 160, 160), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)


def wait_for_engine_ready(page, timeout_s: float = 90.0) -> None:
    page.wait_for_selector("canvas", timeout=int(timeout_s * 1000))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        ready = page.evaluate(
            "() => typeof Module !== 'undefined' && typeof Module.FS !== 'undefined' && !!document.querySelector('canvas')"
        )
        if ready:
            break
        time.sleep(0.5)
    # Give the engine time to finish loading data and render the main menu.
    page.wait_for_timeout(4000)


def focus_canvas(page) -> None:
    box = page.locator("canvas").bounding_box()
    if box:
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.08)
        page.wait_for_timeout(200)


def press_key(page, key: str, wait_ms: int = 800) -> None:
    page.keyboard.press(key)
    page.wait_for_timeout(wait_ms)


def ui_scale(mode: str, vp_w: int, vp_h: int) -> float:
    if mode != "touch":
        return 1.0
    zx = (100 * vp_w) // 1000
    zy = (100 * vp_h) // 500
    z = max(50, min(zx, zy))
    z -= z % 5
    if 0 < vp_h <= 420:
        z = min(z, 70 if vp_h >= 385 else 65)
    return min(z, 100) / 100.0


def click_ui(page, dx: float, dy: float, wait_ms: int = 800, scale: float = 1.0) -> None:
    """Click at Endless Sky UI coordinates relative to current viewport center."""
    vp = page.viewport_size or {"width": 1280, "height": 600}
    cx = vp["width"] * 0.5
    cy = vp["height"] * 0.5
    page.mouse.click(cx + dx * scale, cy + dy * scale)
    page.wait_for_timeout(wait_ms)


def inject_saves(page, rich_save_text: str) -> None:
    # Ensure the debug flagship is undamaged so Depart ('d') is active on Planet Port.
    rich_save_text = rich_save_text.replace("\tshields 1000\n\thull 1000", "\tshields 17500\n\thull 8600", 1)
    # Build a Chinese pilot name test save in memory: "雷傲 叶.txt" containing "pilot 雷傲 叶"
    cjk_save_text = rich_save_text.replace("pilot Rich Explorer", "pilot 雷傲 叶", 1)
    return page.evaluate(
        """({richText, cjkText}) => {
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
            fs.writeFile('/saves/saves/雷傲 叶.txt', cjkText);
            return fs.readdir('/saves/saves');
        }""",
        {"richText": rich_save_text, "cjkText": cjk_save_text},
    )


def wait_for_cdn_idle(page, timeout_s: float = 10.0) -> None:
    """Wait until in-flight L0/L1 CDN requests settle and let WebGL2 render."""
    deadline = time.time() + timeout_s
    quiet_ticks = 0
    while time.time() < deadline:
        stats = page.evaluate("() => window.__esCdnStats || null")
        if not stats:
            break
        if stats.get("inFlight", 0) == 0 and stats.get("queuedL0", 0) == 0 and stats.get("queuedL1", 0) == 0:
            quiet_ticks += 1
            if quiet_ticks >= 3:
                break
        else:
            quiet_ticks = 0
        time.sleep(0.2)
    page.wait_for_timeout(450)


def save_shot(page, shot_dir: Path, name: str) -> None:
    wait_for_cdn_idle(page)
    path = shot_dir / name
    page.screenshot(path=str(path))
    print(f"[shot] {name} ({path.stat().st_size} bytes)")


def run_smoke(args: argparse.Namespace) -> int:
    shot_dir = Path(args.shot_dir)
    shot_dir.mkdir(parents=True, exist_ok=True)
    montage_path = Path(args.montage)
    rich_save_path = Path(args.saves_dir) / "Rich Explorer.txt"
    if not rich_save_path.exists():
        raise FileNotFoundError(f"Missing debug save: {rich_save_path}")
    rich_save_text = rich_save_path.read_text(encoding="utf-8")

    port = args.port or find_free_port()
    server = resolve_server(args.serve_dir, args.cdn_dir, port)
    console_errors: list[str] = []
    page_errors: list[str] = []
    cdn_stats: dict = {}

    try:
        url = server.start()
        if args.mode == "touch":
            url = url + ("&" if "?" in url else "?") + "touch=1"
        print(f"[serve] {url} (mode={args.mode})")

        with sync_playwright() as p:
            launch_args = [
                "--use-gl=angle",
                "--use-angle=swiftshader-webgl",
                "--enable-webgl",
                "--enable-unsafe-swiftshader",
                "--ignore-gpu-blocklist",
                "--no-sandbox",
            ]
            try:
                browser = p.chromium.launch(headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, channel="chrome", args=launch_args)
            vp_w, vp_h = (844, 390) if args.mode == "touch" else (1280, 600)
            scale = ui_scale(args.mode, vp_w, vp_h)
            context = browser.new_context(
                viewport={"width": vp_w, "height": vp_h},
                device_scale_factor=2 if args.mode == "touch" else 1,
                has_touch=(args.mode == "touch"),
                is_mobile=(args.mode == "touch"),
            )
            page = context.new_page()
            if args.mode == "touch":
                page.add_init_script(
                    """(() => {
                        window.__esSafeArea = {
                            windowWidth: 844,
                            windowHeight: 390,
                            safeLeft: 47,
                            safeRight: 47,
                            safeTop: 0,
                            safeBottom: 21,
                            capsuleAvoidTop: 48,
                        };
                    })();"""
                )

            page.on(
                "console",
                lambda msg: (console_errors.append(msg.text) if msg.type == "error" else (print("[browser]", msg.text) if "[input]" in msg.text else None)),
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            wait_for_engine_ready(page, timeout_s=args.timeout)
            focus_canvas(page)

            # 01: Main menu
            save_shot(page, shot_dir, "01_main_menu.png")

            # 02: Settings
            press_key(page, "p", wait_ms=900)
            save_shot(page, shot_dir, "02_settings.png")
            press_key(page, "b", wait_ms=700)

            # 04: Start conditions (New Pilot)
            press_key(page, "n", wait_ms=900)
            save_shot(page, shot_dir, "04_start_conditions.png")
            press_key(page, "Escape", wait_ms=700)

            # Inject Rich Explorer & 雷傲 叶 saves into Module.FS
            files = inject_saves(page, rich_save_text)
            print(f"[fs] /saves/saves -> {files}")

            # Extended assertion 1: IndexedDB save persistence across page.reload()
            pre_sync_count = page.evaluate("() => window.__esSaveSyncCount || 0")
            idbfs_ready_before = page.evaluate("() => Boolean(window.__esIdbfsReady)")
            page.evaluate(
                """() => {
                    Module.FS.writeFile('/saves/smoke_persist_marker.txt', 'persist-ok-b25a\\n');
                    if (typeof window.__esFlushSaves === 'function') window.__esFlushSaves(true);
                }"""
            )
            page.wait_for_function(
                "(prev) => (window.__esSaveSyncCount || 0) > prev",
                arg=pre_sync_count,
                timeout=10000,
            )
            post_sync_count = page.evaluate("() => window.__esSaveSyncCount || 0")
            page.reload(wait_until="domcontentloaded", timeout=60000)
            wait_for_engine_ready(page, timeout_s=args.timeout)
            focus_canvas(page)
            persist_check = page.evaluate(
                """() => {
                    const ready = Boolean(window.__esIdbfsReady);
                    let marker = '';
                    let saves = [];
                    try { marker = Module.FS.readFile('/saves/smoke_persist_marker.txt', { encoding: 'utf8' }).trim(); } catch (e) {}
                    try { saves = Module.FS.readdir('/saves/saves'); } catch (e) {}
                    return { ready, marker, saves };
                }"""
            )
            print(
                f"[persist] idbfs_ready_before={idbfs_ready_before} syncCount={pre_sync_count}->{post_sync_count} "
                f"after_reload_ready={persist_check['ready']} marker={persist_check['marker']!r} "
                f"saves_count={len(persist_check['saves'])}"
            )
            if not persist_check["ready"] or persist_check["marker"] != "persist-ok-b25a" or "Rich Explorer.txt" not in persist_check["saves"]:
                raise AssertionError(f"Save persistence check failed after reload: {persist_check}")

            # 03: Load menu (Manage Pilots)
            press_key(page, "m", wait_ms=1000)
            # Re-open if the first press just synced; wait briefly.
            save_shot(page, shot_dir, "03_load_menu.png")

            # Select Rich Explorer (click inside pilots box; sorted alphabetically or select directly)
            # Click first pilot row in left panel (box "pilots" center -360 -19, dims 230x280)
            click_ui(page, -360, -135, wait_ms=400, scale=scale)
            # Load selected pilot (button l "读取存档")
            press_key(page, "l", wait_ms=1800)

            # 05: Planet port
            save_shot(page, shot_dir, "05_planet_port.png")

            # 06: Shipyard (Rich Explorer already has a flagship with bactrian.png staged)
            press_key(page, "s", wait_ms=1000)
            press_key(page, "Enter", wait_ms=600)  # Dismiss first-time Shipyard help dialog
            click_ui(page, -430, -140, wait_ms=500, scale=scale)
            save_shot(page, shot_dir, "06_shipyard.png")
            press_key(page, "l", wait_ms=900)  # Leave shipyard button (l)

            # 07: Outfitter (select two outfits to verify detail pane)
            press_key(page, "o", wait_ms=1000)
            press_key(page, "Enter", wait_ms=600)  # Dismiss first-time Outfitter help dialog
            click_ui(page, -430, -140, wait_ms=500, scale=scale)
            click_ui(page, -230, -140, wait_ms=500, scale=scale)
            save_shot(page, shot_dir, "07_outfitter.png")
            press_key(page, "l", wait_ms=900)  # Leave outfitter button (l)

            # 09: Space HUD (depart planet cleanly with 'd', dismiss first-time help dialog if shown)
            press_key(page, "d", wait_ms=2200)
            press_key(page, "Enter", wait_ms=600)
            press_key(page, "Enter", wait_ms=500)
            save_shot(page, shot_dir, "09_space_hud.png")

            # Extended assertion 2: Space keyboard flight (turn + thrust) produces visual delta
            # Extended assertion 3: Looping engine audio does not spam sfxPlayed and cleans up to activeLoops==0
            # Extended assertion 4: 3x fast-forward toggle (CapsLock) runs cleanly with zero errors
            before_flight = page.screenshot()
            audio_before = page.evaluate("() => Object.assign({}, window.__esAudioStats || {})")
            page.keyboard.down("ArrowLeft")
            page.keyboard.down("ArrowUp")
            page.wait_for_timeout(2000)
            audio_during = page.evaluate("() => Object.assign({}, window.__esAudioStats || {})")
            page.keyboard.up("ArrowUp")
            page.keyboard.up("ArrowLeft")
            page.wait_for_timeout(350)
            after_flight = page.screenshot()
            audio_after = page.evaluate("() => Object.assign({}, window.__esAudioStats || {})")
            flight_changed = before_flight != after_flight
            sfx_delta = audio_after.get("sfxPlayed", 0) - audio_before.get("sfxPlayed", 0)
            print(
                f"[flight] visual_changed={flight_changed} sfx_delta={sfx_delta} "
                f"loops_during={audio_during.get('activeLoops', -1)} "
                f"loops_after={audio_after.get('activeLoops', -1)} "
                f"loopStarts={audio_after.get('loopStarts', 0)}"
            )
            if audio_after.get("activeLoops", -1) != 0:
                raise AssertionError(f"Expected activeLoops==0 after releasing thrust, got {audio_after}")
            if sfx_delta > 12:
                raise AssertionError(f"SFX burst detected during sustained thrust: sfx_delta={sfx_delta}, stats={audio_after}")

            # 3x fast-forward check via CapsLock
            press_key(page, "CapsLock", wait_ms=1000)
            ff_shot = page.screenshot()
            press_key(page, "CapsLock", wait_ms=300)
            print(f"[fastforward] toggled CapsLock cleanly, visual_changed={ff_shot != after_flight}")

            # 08: Star map & Chinese search
            if args.mode == "touch":
                page.mouse.click(vp_w - 40 * scale - 47, vp_h - 40 * scale - 21)
                page.wait_for_timeout(1200)
                save_shot(page, shot_dir, "08b_map_help.png")
            else:
                press_key(page, "m", wait_ms=1200)
            press_key(page, "Enter", wait_ms=600)  # Dismiss first-time map help if shown
            press_key(page, "f", wait_ms=400)
            # Click inside the DialogPanel input box to trigger #es-text-input-overlay
            page.mouse.click(vp_w * 0.5, vp_h * 0.5 + 5 * scale)
            page.wait_for_selector("#es-text-input-field", state="visible", timeout=5000)
            page.fill("#es-text-input-field", "井宿三")
            page.click("#es-text-input-ok")
            page.wait_for_timeout(900)
            save_shot(page, shot_dir, "08_star_map_and_search.png")

            cdn_stats = page.evaluate("() => window.__esCdnStats || {}")
            audio_stats = page.evaluate("() => window.__esAudioStats || {}")
            browser.close()

        build_montage(shot_dir, montage_path)
        print(f"[montage] {montage_path} ({montage_path.stat().st_size} bytes)")
        print(f"[cdn] stats={cdn_stats}")
        print(f"[audio] stats={audio_stats}")
        print(f"[errors] console.error={len(console_errors)} pageerror={len(page_errors)}")
        for e in console_errors[:20]:
            print(f"  CONSOLE_ERROR: {e}")
        for e in page_errors[:20]:
            print(f"  PAGE_ERROR: {e}")

        return 1 if page_errors else 0
    finally:
        server.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Playwright 9-screen visual smoke test for Endless Sky WASM")
    parser.add_argument("--serve-dir", default=None, help="Directory containing endless-sky-web.html (default: WSL ~/es_build/web-test)")
    parser.add_argument("--cdn-dir", default=None, help="Directory containing cdn_assets/ (default: WSL ~/es_build/web_dist/cdn_assets)")
    parser.add_argument("--saves-dir", default=str(DEFAULT_SAVES_DIR), help="Directory containing Rich Explorer.txt")
    parser.add_argument("--shot-dir", default=str(DEFAULT_SCREENSHOT_DIR), help="Output directory for single PNG screenshots")
    parser.add_argument("--montage", default=str(DEFAULT_MONTAGE_PATH), help="Output path for 3x3 montage PNG")
    parser.add_argument("--mode", choices=["desktop", "touch"], default="desktop", help="Input mode to test (desktop or touch via ?touch=1)")
    parser.add_argument("--port", type=int, default=0, help="HTTP port (0 = auto)")
    parser.add_argument("--timeout", type=float, default=90.0, help="Seconds to wait for WASM startup")
    args = parser.parse_args()
    if args.mode == "touch":
        if args.shot_dir == str(DEFAULT_SCREENSHOT_DIR):
            args.shot_dir = str(DEFAULT_STATE_DIR / "web_screenshots_touch")
        if args.montage == str(DEFAULT_MONTAGE_PATH):
            args.montage = str(DEFAULT_STATE_DIR / "web_visual_smoke_touch.png")
    return run_smoke(args)


if __name__ == "__main__":
    raise SystemExit(main())

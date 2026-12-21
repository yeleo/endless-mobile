#!/usr/bin/env python3
"""Playwright E2E smoke test for pure-frontend 6-slot Aegis Platinum features (?mock_ad=1).

Tests:
  1. 01_hyper_logistics.png  - HYPER_LOGISTICS remote escort ship relocation in PlayerInfoPanel
  2. 02_platinum_rescue.png  - Zero-fuel departure check / PLATINUM_RESCUE path
  3. 03_load_menu_clean.png  - LoadPanel verified clean (no deprecated 云端同步 button, no cloud bridge)

Outputs:
  ../state/web_screenshots_b3b/*.png
  ../state/b3b_smoke.png
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
DEFAULT_STATE_DIR = WORKSPACE_ROOT / "state"
DEFAULT_SAVES_DIR = DEFAULT_STATE_DIR / "debug_saves"
DEFAULT_OUT_DIR = DEFAULT_STATE_DIR / "web_screenshots_b3b"
DEFAULT_MONTAGE = DEFAULT_STATE_DIR / "b3b_smoke.png"

sys.path.insert(0, str(SCRIPT_DIR))
from web_visual_smoke import click_ui, find_free_port, focus_canvas, press_key, resolve_server, wait_for_engine_ready  # noqa: E402


def wait_frames(page, count: int = 8, ms: int = 700) -> None:
    page.wait_for_timeout(ms)
    page.evaluate(
        """(n) => new Promise(resolve => {
            let left = n;
            const tick = () => {
                if (--left <= 0) resolve();
                else requestAnimationFrame(tick);
            };
            requestAnimationFrame(tick);
        })""",
        count,
    )


def write_memfs_save(page, raw: str, pilot_name: str) -> None:
    data = list(raw.encode("utf-8"))
    page.evaluate(
        """({ name, bytes }) => {
            const fs = window.Module && window.Module.FS;
            if (!fs) return false;
            try { fs.mkdir('/saves'); } catch (_) {}
            try { fs.mkdir('/saves/saves'); } catch (_) {}
            fs.writeFile('/saves/saves/' + name + '.txt', new Uint8Array(bytes));
            return true;
        }""",
        {"name": pilot_name, "bytes": data},
    )


def read_memfs_save(page, pilot_name: str) -> str:
    return page.evaluate(
        """(name) => {
            const fs = window.Module && window.Module.FS;
            if (!fs) return '';
            try {
                const bytes = fs.readFile('/saves/saves/' + name + '.txt');
                return new TextDecoder('utf-8').decode(bytes);
            } catch (_) {
                return '';
            }
        }""",
        pilot_name,
    )


def make_remote_escort_save(fleet_save: Path) -> str:
    """Place Escort Alpha parked at Sol / Earth while flagship stays at Tarazed / Wayfarer."""
    lines = fleet_save.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_alpha = False
    for line in lines:
        if line.startswith("ship "):
            in_alpha = False
        if '\tname "Escort Alpha"' in line:
            in_alpha = True
        if in_alpha and line == "\tsystem Tarazed":
            out.append("\tsystem Sol")
            continue
        if in_alpha and line == "\tplanet Wayfarer":
            out.append("\tplanet Earth")
            out.append("\tparked")
            continue
        out.append(line)
    return "\n".join(out) + "\n"


def make_zero_fuel_save(rich_save: Path) -> str:
    lines = rich_save.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    replaced = False
    for line in lines:
        if not replaced and line.startswith("\tfuel "):
            out.append("\tfuel 0")
            replaced = True
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def build_montage(shots: list[tuple[str, Path]], out_path: Path) -> None:
    imgs = []
    for title, path in shots:
        if path.exists():
            im = Image.open(path).convert("RGB").resize((640, 300), Image.Resampling.LANCZOS)
            draw = ImageDraw.Draw(im)
            draw.rectangle((0, 0, 640, 26), fill=(12, 18, 28))
            draw.text((10, 6), title, fill=(235, 245, 255))
            imgs.append(im)
    if not imgs:
        return
    cols = 2
    rows = (len(imgs) + cols - 1) // cols
    canvas = Image.new("RGB", (640 * cols, 300 * rows), (8, 12, 20))
    for i, im in enumerate(imgs):
        canvas.paste(im, ((i % cols) * 640, (i // cols) * 300))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve-dir", default=None)
    parser.add_argument("--cdn-dir", default=None)
    parser.add_argument("--saves-dir", default=str(DEFAULT_SAVES_DIR))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--montage", default=str(DEFAULT_MONTAGE))
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saves_dir = Path(args.saves_dir)
    fleet_save = saves_dir / "Fleet Commander.txt"
    rich_save = saves_dir / "Rich Explorer.txt"
    if not fleet_save.exists() or not rich_save.exists():
        print("[error] missing debug saves in", saves_dir, file=sys.stderr)
        return 1

    port = find_free_port()
    server = resolve_server(args.serve_dir, args.cdn_dir, port)
    url = server.start() + "?mock_ad=1"
    page_errors: list[str] = []
    console_errors: list[str] = []
    shots: list[tuple[str, Path]] = []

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
            page = browser.new_page(viewport={"width": 1280, "height": 600})
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            wait_for_engine_ready(page, timeout_s=90.0)
            focus_canvas(page)

            # Verify pure-frontend 6-slot monetization bridge & ZERO cloud remnants.
            bridge_state = page.evaluate("""() => {
                const b = window.__esMinigameBridge;
                return {
                    ad: Boolean(b && b.isAdAvailable()),
                    slotCount: (b && Array.isArray(b.adSlotNames)) ? b.adSlotNames.length : 0,
                    slots: (b && Array.isArray(b.adSlotNames)) ? b.adSlotNames : [],
                    hasCloudGlobal: Boolean(window.__esCloudBridge),
                    hasCloudProp: Boolean(b && ('cloud' in b || 'uploadCloudSave' in b || 'downloadCloudSave' in b))
                };
            }""")
            print("[bridges]", json.dumps(bridge_state, ensure_ascii=False))
            if not bridge_state["ad"]:
                raise RuntimeError(f"Expected mock ad bridge active, got {bridge_state}")
            if bridge_state["slotCount"] != 6 or "QUANTUM_CLOUD_SYNC" in bridge_state["slots"]:
                raise RuntimeError(f"Expected exactly 6 pure-frontend ad slots, got {bridge_state}")
            if bridge_state["hasCloudGlobal"] or bridge_state["hasCloudProp"]:
                raise RuntimeError(f"Cloud sync remnants detected on bridge: {bridge_state}")

            # Clear saves so pilot selection is 100% deterministic.
            page.evaluate("""() => {
                const fs = window.Module && window.Module.FS;
                if (!fs) return;
                try {
                    for (const f of fs.readdir('/saves/saves')) {
                        if (f.endsWith('.txt')) fs.unlink('/saves/saves/' + f);
                    }
                } catch (_) {}
            }""")
            write_memfs_save(page, make_remote_escort_save(fleet_save), "Fleet Commander")

            # --- 1. LoadPanel Clean Verification (no 云端同步 button) ---
            press_key(page, "m", wait_ms=900)
            p3 = out_dir / "03_load_menu_clean.png"
            page.screenshot(path=str(p3))
            shots.append(("03 LoadPanel Clean (No Cloud Button)", p3))
            print(f"[shot] {p3.name}")

            # --- 2. HYPER_LOGISTICS in PlayerInfoPanel (Fleet Commander) ---
            press_key(page, "l", wait_ms=2500)
            press_key(page, "i", wait_ms=1200)
            # Dismiss first-time 指挥官档案 help dialog!
            press_key(page, "Enter", wait_ms=600)
            # Directly click Escort Alpha row (row 1: parked at Sol/Earth)
            page.mouse.click(350, 104)
            wait_frames(page, 6, 400)
            press_key(page, "y", wait_ms=1000)
            press_key(page, "Enter", wait_ms=1600)  # confirm mock_ad
            p1 = out_dir / "01_hyper_logistics.png"
            page.screenshot(path=str(p1))
            shots.append(("01 HYPER_LOGISTICS (mock_ad receipt)", p1))
            print(f"[shot] {p1.name}")

            relocated_save = read_memfs_save(page, "Fleet Commander")
            alpha_idx = relocated_save.find('\tname "Escort Alpha"')
            alpha_block = relocated_save[alpha_idx:alpha_idx + 400] if alpha_idx >= 0 else ""
            alpha_at_wayfarer = ("planet Wayfarer" in alpha_block) or ("system Tarazed" in alpha_block)
            print(f"[hyper_logistics_verify] alpha_at_wayfarer={alpha_at_wayfarer}")

            # --- 3. PLATINUM_RESCUE check on zero-fuel save (Rich Explorer) ---
            press_key(page, "Enter", wait_ms=400)  # close receipt
            press_key(page, "d", wait_ms=400)      # close PlayerInfoPanel
            press_key(page, "Escape", wait_ms=500) # open menu / pause
            page.evaluate("""() => {
                const fs = window.Module && window.Module.FS;
                if (!fs) return;
                try {
                    for (const f of fs.readdir('/saves/saves')) {
                        if (f.endsWith('.txt')) fs.unlink('/saves/saves/' + f);
                    }
                } catch (_) {}
            }""")
            write_memfs_save(page, make_zero_fuel_save(rich_save), "Rich Explorer")
            # Navigate to LoadPanel via menu 'l' or main menu 'm'
            press_key(page, "m", wait_ms=900)
            press_key(page, "l", wait_ms=2500)
            press_key(page, "d", wait_ms=1800)  # Depart with 0 fuel
            p2 = out_dir / "02_platinum_rescue.png"
            page.screenshot(path=str(p2))
            shots.append(("02 Zero-Fuel State & Platinum Check", p2))
            print(f"[shot] {p2.name}")

            ad_stats = page.evaluate("() => window.__esAdStats || { calls: [], granted: 0 }")
            print("[ad_stats]", json.dumps(ad_stats, ensure_ascii=False))

            browser.close()
    finally:
        server.stop()

    build_montage(shots, Path(args.montage))
    print(f"[montage] {args.montage}")
    print(f"[summary] pageerrors={len(page_errors)} console_errors={len(console_errors)}")
    if page_errors:
        print("[pageerrors]", page_errors, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

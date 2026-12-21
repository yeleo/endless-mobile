#!/usr/bin/env python3
"""Playwright E2E smoke test for Phase 4 B3-B features (?mock_ad=1&mock_cloud=1).

Tests:
  1. 01_hyper_logistics.png      - HYPER_LOGISTICS remote escort ship relocation in PlayerInfoPanel
  2. 02_cloud_sync_auth.png      - CloudSyncPanel guest guard + mock account login into 3 slots
  3. 03_cloud_sync_roundtrip.png - Upload .sav.gz to Slot 1, conflict comparison modal, unlock Slot 2, download restore
  4. 04_platinum_rescue_check.png - PLATINUM_RESCUE check on zero-fuel save in flight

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
    url = server.start() + "?mock_ad=1&mock_cloud=1"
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

            # Check bridges active.
            bridge_state = page.evaluate("""() => ({
                ad: Boolean(window.__esMinigameBridge && window.__esMinigameBridge.isAdAvailable()),
                cloud: Boolean(window.__esCloudBridge && window.__esCloudBridge.isAvailable()),
                mockCloud: Boolean(window.__esCloudBridge && window.__esCloudBridge.isMock()),
                guestAuth: window.__esCloudBridge ? window.__esCloudBridge.getAuthState() : null
            })""")
            print("[bridges]", json.dumps(bridge_state, ensure_ascii=False))
            if not bridge_state["ad"] or not bridge_state["cloud"]:
                raise RuntimeError(f"Expected mock ad+cloud bridges active, got {bridge_state}")

            # Reset mock cloud storage cleanly.
            page.evaluate("() => { try { localStorage.removeItem('es_mock_cos_v1'); } catch (_) {} }")

            # Inject both test saves.
            write_memfs_save(page, make_remote_escort_save(fleet_save), "Fleet Commander")
            write_memfs_save(page, make_zero_fuel_save(rich_save), "Rich Explorer")

            # --- 1. HYPER_LOGISTICS in PlayerInfoPanel ---
            press_key(page, "m", wait_ms=900)
            click_ui(page, -360, -135, wait_ms=500)  # Select Fleet Commander (first alphabetically)
            press_key(page, "l", wait_ms=2000)
            press_key(page, "Enter", wait_ms=400)
            # Open PlayerInfoPanel (i), dismiss help dialog, switch to 指挥官档案 tab if needed,
            # select Escort Alpha (ArrowDown x2), invoke HYPER_LOGISTICS (y).
            press_key(page, "i", wait_ms=1000)
            press_key(page, "Enter", wait_ms=500)  # dismiss first-time help
            click_ui(page, -420, -305, wait_ms=600)  # 指挥官档案 tab
            press_key(page, "Enter", wait_ms=400)  # dismiss player info help if any
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(200)
            page.keyboard.press("ArrowDown")
            wait_frames(page, 6, 400)
            press_key(page, "y", wait_ms=900)
            press_key(page, "Enter", wait_ms=1400)  # confirm mock_ad
            p1 = out_dir / "01_hyper_logistics.png"
            page.screenshot(path=str(p1))
            shots.append(("01 HYPER_LOGISTICS (mock_ad receipt)", p1))
            print(f"[shot] {p1.name}")

            # Dismiss receipt and return to LoadPanel (Esc -> Esc -> m)
            press_key(page, "Enter", wait_ms=400)
            press_key(page, "Escape", wait_ms=500)
            press_key(page, "Escape", wait_ms=600)
            press_key(page, "m", wait_ms=700)

            # --- 2. CloudSyncPanel: Guest guard + mock account login ---
            click_ui(page, -360, 195, wait_ms=1000)  # Click 云端同步
            guest_upload_res = page.evaluate("""async () => {
                return await window.__esCloudBridge.uploadSlot(0, 'guest.txt', 'pilot A B', { pilotName: 'A B' });
            }""")
            print("[guest_upload_guard]", json.dumps(guest_upload_res, ensure_ascii=False))
            if guest_upload_res.get("ok"):
                raise RuntimeError("Guest upload should have been blocked!")

            # Simulate account login via mock bridge and refresh panel.
            login_res = page.evaluate("""async () => {
                return await window.__esCloudBridge.registerOrLogin('login', 'captain_b3b', 'star1234');
            }""")
            print("[mock_login]", json.dumps(login_res, ensure_ascii=False))
            # Click 刷新 button (panel right-bottom cx=294, cy=248 relative to center)
            click_ui(page, 294, 248, wait_ms=900)
            p2 = out_dir / "02_cloud_sync_auth.png"
            page.screenshot(path=str(p2))
            shots.append(("02 CloudSyncPanel (3 Slots, Logged In)", p2))
            print(f"[shot] {p2.name}")

            # --- 3. CloudSyncPanel: Upload .sav.gz, Conflict Modal, Unlock Slot 2, Download Restore ---
            # Click 上传当前存档 on Slot 1 (card 0 cx=-319, cy=52)
            click_ui(page, -319, 52, wait_ms=1200)
            slots_after_upload = page.evaluate("async () => await window.__esCloudBridge.listSlots()")
            print("[slots_after_upload]", json.dumps(slots_after_upload, ensure_ascii=False))

            # Construct a divergent cloud timestamp/playTime on Slot 1 to trigger conflict modal.
            page.evaluate("""() => {
                const raw = localStorage.getItem('es_mock_cos_v1');
                if (raw) {
                    const st = JSON.parse(raw);
                    st.slots[0].playTime = 9876;
                    st.slots[0].credits = 999999;
                    localStorage.setItem('es_mock_cos_v1', JSON.stringify(st));
                }
            }""")
            click_ui(page, 294, 248, wait_ms=900)  # Refresh
            click_ui(page, -319, 52, wait_ms=900)  # Upload -> conflict comparison modal!
            p3 = out_dir / "03_cloud_sync_roundtrip.png"
            page.screenshot(path=str(p3))
            shots.append(("03 CloudSync Conflict Comparison Modal", p3))
            print(f"[shot] {p3.name}")

            # Close conflict modal, test unlock Slot 2 & download restore roundtrip.
            press_key(page, "Escape", wait_ms=400)
            roundtrip = page.evaluate("""async () => {
                const dl = await window.__esCloudBridge.downloadSlot(0);
                const ul = await window.__esCloudBridge.unlockSlot(1);
                return { dlOk: dl.ok, dlLen: (dl.text || '').length, ulOk: ul.ok };
            }""")
            print("[cloud_roundtrip]", json.dumps(roundtrip, ensure_ascii=False))

            # Close CloudSyncPanel
            press_key(page, "Escape", wait_ms=500)

            # --- 4. PLATINUM_RESCUE check on zero-fuel save ---
            # Select Rich Explorer (2nd pilot in alphabetical list: Fleet Commander, Rich Explorer)
            click_ui(page, -360, -115, wait_ms=500)
            press_key(page, "l", wait_ms=2000)
            press_key(page, "Enter", wait_ms=400)
            press_key(page, "d", wait_ms=1400)  # Depart with 0 fuel
            p4 = out_dir / "04_platinum_rescue_check.png"
            page.screenshot(path=str(p4))
            shots.append(("04 Zero-Fuel State & Platinum Check", p4))
            print(f"[shot] {p4.name}")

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

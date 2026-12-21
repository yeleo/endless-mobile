#!/usr/bin/env python3
"""Playwright E2E smoke test for Phase 4 B3-A features (?mock_ad=1).

Tests:
  1. 01_livery_panel.png    - Free Shipyard Livery Dock (29 native swizzles, live preview, apply)
  2. 02_intel_panel.png     - Free Deep Space Intel Station (status badges, Chinese clues, locate)
  3. 03_vip_contract.png    - VIP_CONTRACT express jobs via ?mock_ad=1 confirmation & receipt
  4. 04_bank_moratorium.png - BANK_MORATORIUM 15-day interest freeze via ?mock_ad=1
Outputs:
  ../state/web_screenshots_b3a/*.png
  ../state/b3a_smoke.png
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
DEFAULT_STATE_DIR = WORKSPACE_ROOT / "state"
DEFAULT_SAVES_DIR = DEFAULT_STATE_DIR / "debug_saves"
DEFAULT_OUT_DIR = DEFAULT_STATE_DIR / "web_screenshots_b3a"
DEFAULT_MONTAGE = DEFAULT_STATE_DIR / "b3a_smoke.png"

sys.path.insert(0, str(SCRIPT_DIR))
from web_visual_smoke import click_ui, find_free_port, focus_canvas, press_key, resolve_server, wait_for_engine_ready  # noqa: E402


def wait_frames(page, count: int = 8, ms: int = 900) -> None:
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


def inject_save_with_mortgage(page, save_path: Path, pilot_name: str) -> None:
    raw = save_path.read_text(encoding="utf-8")
    if "\tmortgage " not in raw and "\tmortgage\n" not in raw:
        marker = "\tscore "
        mortgage_block = (
            "\tmortgage Mortgage\n"
            "\t\tprincipal 250000\n"
            "\t\tinterest 0.004\n"
            "\t\tterm 365\n"
        )
        if marker in raw:
            idx = raw.index(marker)
            line_end = raw.index("\n", idx) + 1
            raw = raw[:line_end] + mortgage_block + raw[line_end:]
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


def click_norm(page, nx: float, ny: float) -> None:
    box = page.locator("#canvas").bounding_box()
    if not box:
        raise RuntimeError("canvas bounding_box is None")
    page.mouse.click(box["x"] + box["width"] * nx, box["y"] + box["height"] * ny)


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
    rich_save = saves_dir / "Rich Explorer.txt"
    if not rich_save.exists():
        print(f"[error] missing save: {rich_save}", file=sys.stderr)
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

            # Inject Rich Explorer save WITH a mortgage so all 4 features can be verified cleanly.
            inject_save_with_mortgage(page, rich_save, "Rich Explorer")

            # Verify mock_ad bridge is active.
            ad_avail = page.evaluate(
                "() => Boolean(window.__esMinigameBridge && window.__esMinigameBridge.isAdAvailable())"
            )
            print(f"[check] mock_ad isAdAvailable() = {ad_avail}")
            if not ad_avail:
                raise RuntimeError("mock_ad bridge is NOT available under ?mock_ad=1")

            # Enter game: Manage pilots (m) -> select Rich Explorer -> Load (l)
            press_key(page, "m", wait_ms=900)
            click_ui(page, -360, -135, wait_ms=500)
            press_key(page, "l", wait_ms=2200)
            # Dismiss any first-time planet help dialog cleanly if present
            press_key(page, "Enter", wait_ms=500)

            # 1. Shipyard -> Livery Dock (s -> v -> pick swatch 6 -> apply)
            press_key(page, "s", wait_ms=1100)
            press_key(page, "Enter", wait_ms=500)  # Dismiss first-time Shipyard help
            press_key(page, "v", wait_ms=1000)
            # Pick a distinct swatch (6 = 海盗暗红)
            for _ in range(6):
                page.keyboard.press("ArrowRight")
            wait_frames(page, 6, 400)
            press_key(page, "Enter", wait_ms=800)
            p1 = out_dir / "01_livery_panel.png"
            page.screenshot(path=str(p1))
            shots.append(("01 Livery Dock (Free, Swizzle #6)", p1))
            print(f"[shot] {p1.name}")

            # 1b. Verify LiveryPanel at small screen (854x480) has zero overlap
            page.set_viewport_size({"width": 854, "height": 480})
            wait_frames(page, 6, 400)
            p1_small = out_dir / "01b_livery_854x480.png"
            page.screenshot(path=str(p1_small))
            shots.append(("01b Livery Dock (854x480 responsive)", p1_small))
            print(f"[shot] {p1_small.name}")
            page.set_viewport_size({"width": 1280, "height": 600})
            wait_frames(page, 6, 400)

            # Close Livery (l) & Leave Shipyard (l)
            press_key(page, "l", wait_ms=600)
            press_key(page, "l", wait_ms=900)

            # 2. Deep Space Intel Station (g)
            press_key(page, "g", wait_ms=1000)
            p2 = out_dir / "02_intel_panel.png"
            page.screenshot(path=str(p2))
            shots.append(("02 Deep Space Intel Station (Free)", p2))
            print(f"[shot] {p2.name}")

            # Close Intel (g toggles close without opening MenuPanel)
            press_key(page, "g", wait_ms=600)

            # 3. VIP Contract on Job Board (j -> click 密使专单 -> Enter confirm -> wait mock_ad)
            press_key(page, "j", wait_ms=1200)
            press_key(page, "Enter", wait_ms=500)  # Dismiss first-time Job Board help
            # Click button R "密使专单" (bottom-anchored center 155 -25 -> (795, 575))
            page.mouse.click(795, 575)
            wait_frames(page, 8, 800)
            press_key(page, "Enter", wait_ms=1400)
            p3 = out_dir / "03_vip_contract.png"
            page.screenshot(path=str(p3))
            shots.append(("03 VIP Contract (mock_ad receipt)", p3))
            print(f"[shot] {p3.name}")

            # Close receipt & return from Job Board to planet (d / click 完成[D])
            press_key(page, "Enter", wait_ms=600)
            page.mouse.click(1235, 575)  # 完成[D] button in bottom right
            wait_frames(page, 8, 800)

            # 4. Bank Moratorium with 2000ms delayed mock_ad to verify modal lock & single grant
            page.evaluate("() => { window.__esMockAdDelayMs = 2000; }")
            click_ui(page, -400, 69, wait_ms=900)
            press_key(page, "Enter", wait_ms=500)  # Dismiss first-time Bank help
            click_ui(page, 40, 214, wait_ms=800)  # 债务冻结 button (key 'f')
            press_key(page, "Enter", wait_ms=250)  # Confirm -> AdPendingPanel active for 2000ms
            p4_pending = out_dir / "04a_ad_pending.png"
            page.screenshot(path=str(p4_pending))
            shots.append(("04a AdPendingPanel (Font 18 title)", p4_pending))
            print(f"[shot] {p4_pending.name}")
            # Spam Esc & clicks during active 2000ms ad lock: must NOT dismiss or double-grant!
            press_key(page, "Escape", wait_ms=150)
            click_ui(page, 40, 214, wait_ms=150)
            press_key(page, "Escape", wait_ms=150)
            page.wait_for_timeout(1900)  # Wait for 2000ms ad callback to finish & pop AdPendingPanel
            press_key(page, "Enter", wait_ms=700)  # Dismiss receipt so 15-day status is visible
            p4 = out_dir / "04_bank_moratorium.png"
            page.screenshot(path=str(p4))
            shots.append(("04 Bank Moratorium (15d, 2s ad lock)", p4))
            print(f"[shot] {p4.name}")

            ad_stats = page.evaluate("() => window.__esAdStats || { calls: [], granted: 0 }")
            print("[ad_stats]", json.dumps(ad_stats, ensure_ascii=False))
            if ad_stats.get("granted", 0) != 2:
                print(f"[warn] expected exactly granted==2 (single grant per ad), got {ad_stats}", file=sys.stderr)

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

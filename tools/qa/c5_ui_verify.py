#!/usr/bin/env python3
"""C5 6-screen 844x390@DPR2 visual verification & [ES-BootPerf] capture script.

Verifies:
  1. Dark starship boot progress bar (01_boot_loader.png, non-conflicting overlay)
  2. Space HUD compact horizontal bars tucked right beneath ship ring (02_space_hud.png)
  3. MissionPanel bottom buttons zero overlap, left list clipped above legend, closed top-right border (03/04)
  4. MapPanel & LogbookPanel closed top-right orbits frame beneath capsule (05/06)
  5. Collects and prints [ES-BootPerf] timing diagnostics.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
STATE_DIR = WORKSPACE_ROOT / "state"
SHOT_DIR = STATE_DIR / "c5_shots"
MONTAGE_PATH = STATE_DIR / "c5_ui_verify.png"
SAVES_DIR = STATE_DIR / "debug_saves"

sys.path.insert(0, str(SCRIPT_DIR))
import web_visual_smoke as wvs  # noqa: E402
import c4b_ergonomics_verify as c4b  # noqa: E402

VP_W, VP_H = 844, 390
SAFE_L, SAFE_R, SAFE_T, SAFE_B = 47, 47, 0, 21
CAP_W, CAP_H = 148, 48

SCREENS = [
    ("01_boot_loader.png", "01 Boot Loader: Dark Starship Progress Bar"),
    ("02_space_hud.png", "02 Space HUD (@70%): Sleek Bars Under Ship Ring"),
    ("03_mission_panel.png", "03 MissionPanel: Zero Overlap / Legend Clip / Closed Top"),
    ("04_mission_selected.png", "04 MissionPanel Selected: Buttons & Desc Fit Cleanly"),
    ("05_map_panel.png", "05 MapPanel: Closed Orbits Frame Under Capsule"),
    ("06_logbook_panel.png", "06 LogbookPanel: Closed Orbits Frame Under Capsule"),
]


def build_collage(shot_dir: Path, out_path: Path) -> None:
    cols, rows = 2, 3
    cell_w, cell_h = 844, 390
    label_h = 30
    pad = 12
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + label_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (canvas_w, canvas_h), (14, 18, 24))
    draw = ImageDraw.Draw(canvas)
    font = wvs.load_font(16)

    for idx, (filename, title) in enumerate(SCREENS):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + label_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + label_h], fill=(28, 36, 48))
        draw.text((x0 + 10, y0 + 6), title, fill=(235, 242, 248), font=font)

        img_path = shot_dir / filename
        if img_path.exists():
            im = Image.open(img_path).convert("RGB")
            im_guided = c4b.draw_safe_guides(im).resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            canvas.paste(im_guided, (x0, y0 + label_h))
        else:
            draw.rectangle([x0, y0 + label_h, x0 + cell_w, y0 + label_h + cell_h], fill=(60, 20, 20))
            draw.text((x0 + 20, y0 + label_h + 180), f"MISSING: {filename}", fill=(255, 160, 160), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    print(f"[collage] saved {out_path} ({out_path.stat().st_size} bytes)")


def capture_all() -> int:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    rich_path = SAVES_DIR / "Rich Explorer.txt"
    if not rich_path.exists():
        print(f"ERROR: missing debug save {rich_path}", file=sys.stderr)
        return 1
    save_text = c4b.make_augmented_save(rich_path.read_text(encoding="utf-8"))

    port = wvs.find_free_port()
    server = wvs.resolve_server(None, None, port)
    base_url = server.start() + "?touch=1"
    page_errors: list[str] = []
    boot_perf_logs: list[str] = []
    console_errors: list[str] = []
    zoom_scale = 0.70

    try:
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
            context = browser.new_context(
                viewport={"width": VP_W, "height": VP_H},
                device_scale_factor=2,
                has_touch=True,
                is_mobile=True,
            )
            context.add_init_script(f"""
                (() => {{
                    window.__esSafeArea = {{
                        windowWidth: {VP_W},
                        windowHeight: {VP_H},
                        safeLeft: {SAFE_L},
                        safeRight: {SAFE_R},
                        safeTop: {SAFE_T},
                        safeBottom: {SAFE_B},
                        capsuleAvoidTop: {CAP_H},
                    }};
                }})();
            """)
            page = context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            def on_console(msg):
                txt = msg.text
                if "[ES-BootPerf]" in txt:
                    boot_perf_logs.append(txt)
                if msg.type == "error":
                    console_errors.append(txt)

            page.on("console", on_console)

            print(f"[nav] {base_url} @ {VP_W}x{VP_H} DPR=2")
            page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
            # Capture dark starship boot progress bar while visible (before fade-out completes)
            try:
                page.evaluate("""() => {
                    const el = document.getElementById('es-boot-loader');
                    if (el) {
                        el.classList.remove('es-hidden');
                        el.style.opacity = '1';
                    }
                    if (window.__esBootProgress) {
                        window.__esBootProgress(0.54, '正在下载核心资源包 2.1 / 3.9 MB (54%)');
                    }
                }""")
            except Exception:
                pass
            page.wait_for_timeout(80)
            wvs.save_shot(page, SHOT_DIR, "01_boot_loader.png")
            # Restore auto-dismiss transition so normal boot completes cleanly
            try:
                page.evaluate("""() => {
                    const el = document.getElementById('es-boot-loader');
                    if (el) el.style.opacity = '';
                }""")
            except Exception:
                pass

            wvs.wait_for_engine_ready(page, timeout_s=90.0)
            page.evaluate("""() => {
                if (typeof Module !== 'undefined' && typeof Module._esSetSafeArea === 'function') {
                    const sa = window.__esSafeArea;
                    Module._esSetSafeArea(sa.windowWidth, sa.windowHeight, sa.safeLeft, sa.safeRight, sa.safeTop, sa.safeBottom, sa.capsuleAvoidTop);
                }
            }""")
            wvs.inject_saves(page, save_text)
            page.wait_for_timeout(400)

            # Load Rich Explorer
            wvs.focus_canvas(page)
            wvs.press_key(page, "m", 1000)
            wvs.click_ui(page, -360, -135, wait_ms=500, scale=zoom_scale)
            wvs.press_key(page, "l", 2200)
            wvs.wait_for_cdn_idle(page, timeout_s=15.0)
            page.wait_for_timeout(500)

            # 03: MissionPanel (job board)
            wvs.press_key(page, "j", 1300)
            wvs.press_key(page, "Enter", 500)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "03_mission_panel.png")

            # 04: Press 'j' closed -> open MapPanel ('m')
            wvs.press_key(page, "d", 800)
            wvs.press_key(page, "m", 1300)
            wvs.press_key(page, "Enter", 500)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "05_map_panel.png")
            wvs.press_key(page, "d", 800)

            # 06: LogbookPanel ('i' -> Enter to dismiss help -> 'l')
            wvs.press_key(page, "i", 1000)
            wvs.press_key(page, "Enter", 400)
            wvs.press_key(page, "l", 1300)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "06_logbook_panel.png")
            wvs.press_key(page, "d", 700)
            wvs.press_key(page, "d", 700)

            # 02: Space HUD (depart 'd' -> Enter to dismiss any help popups)
            wvs.press_key(page, "d", 2400)
            wvs.press_key(page, "Enter", 450)
            wvs.press_key(page, "Enter", 450)
            wvs.wait_for_cdn_idle(page, timeout_s=15.0)
            wvs.press_key(page, "n", 700)
            wvs.save_shot(page, SHOT_DIR, "02_space_hud.png")

            # 04: Re-use slot 04 for MissionPanel in space (or verify MissionPanel with active accepted mission)
            wvs.press_key(page, "m", 1000)
            wvs.press_key(page, "Enter", 400)
            wvs.press_key(page, "i", 1000)
            wvs.press_key(page, "Enter", 400)
            wvs.wait_for_cdn_idle(page, timeout_s=8.0)
            wvs.save_shot(page, SHOT_DIR, "04_mission_selected.png")

            # Wait briefly so 15s [ES-BootPerf] timer has a chance to fire
            if len(boot_perf_logs) < 2:
                page.wait_for_timeout(16000)

            browser.close()
    finally:
        server.stop()

    build_collage(SHOT_DIR, MONTAGE_PATH)
    print(f"[summary] page_errors={len(page_errors)} console_errors={len(console_errors)}")
    print("[ES-BootPerf] logs captured:")
    for b in boot_perf_logs:
        print(" ", b)
    for e in page_errors[:10]:
        print("  PAGEERROR:", e)
    for ce in console_errors[:10]:
        print("  CONSOLE ERROR:", ce)
    return 1 if page_errors else 0


if __name__ == "__main__":
    raise SystemExit(capture_all())

#!/usr/bin/env python3
"""C4-B 8-screen 844x390@DPR2 ergonomics & SafeRect visual verification script.

Injects real iPhone 12/13 Pro safeArea (left=47, right=47, top=0, bottom=21,
capsuleAvoidTop=48) and overlays semi-transparent safe-area/capsule/Home-bar
reference lines onto every panel in state/c4b_ergonomics_verify.png.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
STATE_DIR = WORKSPACE_ROOT / "state"
SHOT_DIR = STATE_DIR / "c4b_shots"
MONTAGE_PATH = STATE_DIR / "c4b_ergonomics_verify.png"
SAVES_DIR = STATE_DIR / "debug_saves"

sys.path.insert(0, str(SCRIPT_DIR))
import web_visual_smoke as wvs  # noqa: E402

VP_W, VP_H = 844, 390
SAFE_L, SAFE_R, SAFE_T, SAFE_B = 47, 47, 0, 21
CAP_W, CAP_H = 148, 48  # x >= 696, y <= 48

SCREENS = [
    ("01_space_hud.png", "01 Space HUD (@70%): Horiz Bars / Thumb Arc / Joystick"),
    ("02_message_log.png", "02 MessageLogPanel: SafeLeft / Clear vs Close / Home"),
    ("03_mission_panel.png", "03 MissionPanel: 4-Edge Safe / Sort Icons / Zero Overlap"),
    ("04_map_panel.png", "04 MapPanel: Safe Orbits / Capsule / Zoom Buttons"),
    ("05_logbook_panel.png", "05 LogbookPanel: Sidebar Clears Dynamic Island"),
    ("06_player_info.png", "06 PlayerInfoPanel: 4-Edge Safe & Capsule Clear"),
    ("07_shipyard.png", "07 ShipyardPanel (@70%): Unclipped Details / Big Hitbox"),
    ("08_planet_spaceport.png", "08 Planet / Spaceport: 4x4 Symmetry & News Clear"),
]


def draw_safe_guides(im: Image.Image) -> Image.Image:
    """Draw semi-transparent red safe-area / Dynamic Island / Capsule / Home-bar guides."""
    base = im.convert("RGBA")
    sx = base.width / float(VP_W)
    sy = base.height / float(VP_H)

    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    fill_red = (255, 48, 48, 34)
    line_red = (255, 64, 64, 190)
    fill_cap = (255, 160, 0, 48)
    line_cap = (255, 180, 0, 220)

    # Left Dynamic Island
    d.rectangle([0, 0, int(SAFE_L * sx), base.height], fill=fill_red)
    d.line([(int(SAFE_L * sx), 0), (int(SAFE_L * sx), base.height)], fill=line_red, width=2)

    # Right safe margin
    rx = int((VP_W - SAFE_R) * sx)
    d.rectangle([rx, 0, base.width, base.height], fill=fill_red)
    d.line([(rx, 0), (rx, base.height)], fill=line_red, width=2)

    # Bottom Home bar
    by = int((VP_H - SAFE_B) * sy)
    d.rectangle([0, by, base.width, base.height], fill=fill_red)
    d.line([(0, by), (base.width, by)], fill=line_red, width=2)

    # Top-right WeChat capsule + gamepad avoid box
    cx0 = int((VP_W - CAP_W) * sx)
    cy1 = int(CAP_H * sy)
    d.rectangle([cx0, 0, base.width, cy1], fill=fill_cap, outline=line_cap, width=2)

    return Image.alpha_composite(base, ov).convert("RGB")


def build_collage(shot_dir: Path, out_path: Path) -> None:
    cols, rows = 2, 4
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
            im_guided = draw_safe_guides(im).resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            canvas.paste(im_guided, (x0, y0 + label_h))
        else:
            draw.rectangle([x0, y0 + label_h, x0 + cell_w, y0 + label_h + cell_h], fill=(60, 20, 20))
            draw.text((x0 + 20, y0 + label_h + 180), f"MISSING: {filename}", fill=(255, 160, 160), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    print(f"[collage] saved {out_path} ({out_path.stat().st_size} bytes)")


def make_augmented_save(raw: str) -> str:
    raw = raw.replace("\tshields 1000\n\thull 1000", "\tshields 17500\n\thull 8600", 1)
    if "\nlogbook\n" not in raw:
        raw += (
            "\nlogbook\n"
            "\t16 11 3013\n"
            '\t\t"自太阳系启航，完成全舰星图与跃迁系统例行校准，准备前往前线星域执行护航委托。"\n'
            "\t18 11 3013\n"
            '\t\t"抵达塔拉泽德星港补给燃料并检视整备库，当地航路繁忙，海盗活动有抬头迹象。"\n'
            "\t20 11 3013\n"
            '\t\t"完成首批深空货运合约，船体状况良好，能量与散热系统均处于标称区间。"\n'
        )
    return raw


def capture_all() -> int:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    rich_path = SAVES_DIR / "Rich Explorer.txt"
    if not rich_path.exists():
        print(f"ERROR: missing debug save {rich_path}", file=sys.stderr)
        return 1
    save_text = make_augmented_save(rich_path.read_text(encoding="utf-8"))

    port = wvs.find_free_port()
    server = wvs.resolve_server(None, None, port)
    base_url = server.start() + "?touch=1"
    page_errors: list[str] = []
    console_logs: list[str] = []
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
            page.on("console", lambda msg: console_logs.append(f"[{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None)

            print(f"[nav] {base_url} @ {VP_W}x{VP_H} DPR=2")
            page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
            wvs.wait_for_engine_ready(page, timeout_s=90.0)

            # Force safeArea refresh & verify JS-side values
            page.evaluate("""() => {
                if (typeof Module !== 'undefined' && typeof Module._esSetSafeArea === 'function') {
                    const sa = window.__esSafeArea;
                    Module._esSetSafeArea(sa.windowWidth, sa.windowHeight, sa.safeLeft, sa.safeRight, sa.safeTop, sa.safeBottom, sa.capsuleAvoidTop);
                }
            }""")
            wvs.inject_saves(page, save_text)
            page.wait_for_timeout(400)

            # Load Rich Explorer save via Load Menu ('m' -> select first pilot -> 'l')
            wvs.focus_canvas(page)
            wvs.press_key(page, "m", 1000)
            wvs.click_ui(page, -360, -135, wait_ms=500, scale=zoom_scale)
            wvs.press_key(page, "l", 2200)
            wvs.wait_for_cdn_idle(page, timeout_s=15.0)
            page.wait_for_timeout(600)

            # 08: Planet Port -> Spaceport ('p') to verify 4x4 symmetry & news zero overlap
            wvs.press_key(page, "p", 1200)
            wvs.save_shot(page, SHOT_DIR, "08_planet_spaceport.png")

            # 07: Shipyard ('s') @ 70% zoom
            wvs.press_key(page, "s", 1200)
            wvs.press_key(page, "Enter", 600)
            wvs.click_ui(page, -430, -140, wait_ms=600, scale=zoom_scale)
            wvs.wait_for_cdn_idle(page, timeout_s=15.0)
            wvs.save_shot(page, SHOT_DIR, "07_shipyard.png")
            wvs.press_key(page, "l", 900)  # Leave shipyard back to planet

            # 06: PlayerInfoPanel ('i')
            wvs.press_key(page, "i", 1100)
            wvs.press_key(page, "Enter", 400)
            wvs.save_shot(page, SHOT_DIR, "06_player_info.png")

            # 05: LogbookPanel ('l' from PlayerInfoPanel)
            wvs.press_key(page, "l", 1400)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "05_logbook_panel.png")
            wvs.press_key(page, "d", 800)  # Close Logbook -> back to PlayerInfoPanel
            wvs.press_key(page, "d", 800)  # Close PlayerInfoPanel -> back to PlanetPort

            # 03: MissionPanel / Job Board ('j')
            wvs.press_key(page, "j", 1300)
            wvs.press_key(page, "Enter", 500)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "03_mission_panel.png")
            wvs.press_key(page, "d", 800)  # Close MissionPanel

            # 04: MapPanel ('m')
            wvs.press_key(page, "m", 1300)
            wvs.press_key(page, "Enter", 500)
            wvs.wait_for_cdn_idle(page, timeout_s=10.0)
            wvs.save_shot(page, SHOT_DIR, "04_map_panel.png")
            wvs.press_key(page, "d", 800)  # Close MapPanel

            # 01: Space HUD (depart 'd')
            wvs.press_key(page, "d", 2400)
            wvs.press_key(page, "Enter", 500)
            wvs.press_key(page, "Enter", 500)
            wvs.wait_for_cdn_idle(page, timeout_s=15.0)
            # Target nearest ship ('n') so target ring & right-side target text populate
            wvs.press_key(page, "n", 700)
            wvs.save_shot(page, SHOT_DIR, "01_space_hud.png")

            # 02: MessageLogPanel ('/' = keycode 47)
            wvs.press_key(page, "/", 1000)
            wvs.save_shot(page, SHOT_DIR, "02_message_log.png")

            browser.close()
    finally:
        server.stop()

    build_collage(SHOT_DIR, MONTAGE_PATH)
    print(f"[summary] page_errors={len(page_errors)}")
    for e in page_errors[:10]:
        print("  PAGEERROR:", e)
    for l in console_logs[:10]:
        print("  CONSOLE:", l)
    return 1 if page_errors else 0


if __name__ == "__main__":
    raise SystemExit(capture_all())

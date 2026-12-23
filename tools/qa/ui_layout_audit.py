#!/usr/bin/env python3
"""Automated C++ Geometry Collision & Layout Audit Crawler (Phase 4 C6-A).

Uses Module._esDumpUiAudit() exported from the WASM engine to collect exact
rendered button boxes, text rects, enabled/colorRole states, and card/legend/
description rects across 20+ real views at both:
  - 844x390 (iPhone 12/13 Pro landscape safe area + WeChat capsule)
  - 792x364 (Android real device landscape safe area + WeChat capsule)

Hard mathematical assertions (any violation -> exit code 1):
  1. Any two visible interactive buttons' boxRect intersect (area > 0) -> FAIL
  2. Any info card / legend / description box intersects a button boxRect (area > 0) -> FAIL
  3. Any button textRect center deviates from boxRect center by > 4.0 UI px -> FAIL
  4. Any interactive button boxRect lies outside SafeRect or hits Capsule/Home bar -> FAIL
  5. Boot splash offscreen 2D canvas aspect ratio mismatches main canvas aspect ratio -> FAIL
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
STATE_DIR = WORKSPACE_ROOT / "state"
SAVES_DIR = STATE_DIR / "debug_saves"
DEFAULT_SHOT_DIR = STATE_DIR / "c7b_audit_shots"
DEFAULT_REPORT = STATE_DIR / "c7b_audit_report.json"

sys.path.insert(0, str(SCRIPT_DIR))
import web_visual_smoke as wvs  # noqa: E402

VIEWPORTS = [
    {
        "name": "667x375",
        "w": 667,
        "h": 375,
        "dpr": 2,
        "safeLeft": 0,
        "safeRight": 0,
        "safeTop": 0,
        "safeBottom": 0,
        "capsuleAvoidTop": 0,
        "expectedZoom": 65,
    },
    {
        "name": "792x364",
        "w": 792,
        "h": 364,
        "dpr": 2,
        "safeLeft": 36,
        "safeRight": 0,
        "safeTop": 0,
        "safeBottom": 16,
        "capsuleAvoidTop": 44,
        "expectedZoom": 60,
    },
    {
        "name": "844x390",
        "w": 844,
        "h": 390,
        "dpr": 2,
        "safeLeft": 47,
        "safeRight": 47,
        "safeTop": 0,
        "safeBottom": 21,
        "capsuleAvoidTop": 48,
        "expectedZoom": 65,
    },
    {
        "name": "926x428",
        "w": 926,
        "h": 428,
        "dpr": 2,
        "safeLeft": 47,
        "safeRight": 47,
        "safeTop": 0,
        "safeBottom": 21,
        "capsuleAvoidTop": 48,
        "expectedZoom": 75,
    },
]

# Cards that intentionally wrap/background buttons (checked for layout separately,
# NOT treated as button-occluding info cards).
CONTAINER_CARDS = {
    "ui/mission",
    "ui/mission empty",
    "ui/message log key",
    "map_sales_left_list",
    "mission_left_list",
    "mission_right_list",
}

# Explicit card-vs-card collisions to verify (e.g. mission list vs legend key).
CARD_PAIR_CHECKS = [
    ("mission_left_list", "ui/mission key"),
    ("mission_right_list", "map_orbits_panel"),
]

# Child cards that are intentionally rendered INSIDE a parent card.
CHILD_CARD_CONTAINMENT = [
    ("map_key_legend", "map_orbits_panel"),
]

EPS = 0.5  # tolerate sub-pixel rounding (0.5 UI px)
CENTER_TOL_PX = 4.0


def rect_intersect_area(a: dict[str, float], b: dict[str, float]) -> float:
    ix0 = max(a["l"], b["l"])
    iy0 = max(a["t"], b["t"])
    ix1 = min(a["r"], b["r"])
    iy1 = min(a["b"], b["b"])
    w = ix1 - ix0
    h = iy1 - iy0
    if w <= EPS or h <= EPS:
        return 0.0
    return w * h


def make_audit_save(raw: str) -> str:
    """Enrich Rich Explorer save with mortgage, logbook, missions, and credits."""
    raw = raw.replace("\tshields 1000\n\thull 1000", "\tshields 17500\n\thull 8600", 1)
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
    if "\nlogbook\n" not in raw:
        raw += (
            "\nlogbook\n"
            "\t16 11 3013\n"
            '\t\t"自太阳系启航，完成全舰星图与跃迁系统例行校准，准备前往前线星域执行护航委托。"\n'
            "\t18 11 3013\n"
            '\t\t"抵达塔拉泽德星港补给燃料并检视整备库，当地航路繁忙，海盗活动有抬头迹象。"\n'
        )
    # Give abundant credits so Shipyard/Outfitter/Buy flows always work cleanly.
    raw = re.sub(r"\tcredits \d+", "\tcredits 50000000", raw, count=1)
    # Seed a realistic accepted mission so MissionPanel selected/description/abort
    # state is always audited with real multi-line text.
    if "\nmission " not in raw:
        raw += (
            '\nmission "Audit Escort Run"\n'
            '\tname "深空护航委托：塔拉泽德至太阳系"\n'
            '\tdescription "护送联合商会货运编队安全抵达太阳系地球港，沿途警戒海盗袭扰。'
            '抵达目的地后请向港务调度官回报交接，报酬将直接汇入指挥官账户。'
            '航程预计 4 次跃迁，务必确认旗舰燃料与武器弹药储备充足。"\n'
            '\tdestination Earth\n'
            '\tcargo "精密光学组件" 12\n'
            '\tpassengers 4\n'
            '\ton complete\n'
            '\t\tpayment 120000\n'
        )
    return raw


def check_boot_loader_aspect_ratio() -> list[dict[str, Any]]:
    """Static + simulated check of web/minigame/wechat/game.js offscreen canvas aspect ratio."""
    game_js = REPO_ROOT / "web" / "minigame" / "wechat" / "game.js"
    issues: list[dict[str, Any]] = []
    if not game_js.exists():
        issues.append({"rule": "boot_aspect_missing", "detail": str(game_js)})
        return issues

    src = game_js.read_text(encoding="utf-8")
    m_block = re.search(
        r"(if\s*\(offscreen\s*&&\s*offscreen\s*!==\s*mainCanvas[^\{]*\{)(.*?)(ctx2d\s*=)",
        src,
        re.S,
    )
    if not m_block:
        issues.append({"rule": "boot_aspect_unparseable", "detail": "offscreen sizing block not found"})
        return issues

    sizing_code = m_block.group(2)
    # Evaluate using Node for exact JS semantics across both target viewports.
    import subprocess
    for vp in VIEWPORTS:
        mw = vp["w"] * vp["dpr"]
        mh = vp["h"] * vp["dpr"]
        js = (
            f"const mainCanvas = {{ width: {mw}, height: {mh} }};"
            f"const offscreen = {{}};"
            f"{sizing_code}"
            f"console.log(JSON.stringify({{ ow: offscreen.width, oh: offscreen.height, mw: {mw}, mh: {mh} }}));"
        )
        proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            issues.append({
                "rule": "boot_aspect_eval_error",
                "viewport": vp["name"],
                "detail": proc.stderr.strip(),
            })
            continue
        data = json.loads(proc.stdout.strip())
        ar_main = data["mw"] / float(data["mh"])
        ar_off = data["ow"] / float(data["oh"])
        rel_err = abs(ar_off - ar_main) / ar_main
        if rel_err > 0.01:
            issues.append({
                "rule": "boot_aspect_mismatch",
                "viewport": vp["name"],
                "main": f"{data['mw']}x{data['mh']} ({ar_main:.4f})",
                "offscreen": f"{data['ow']}x{data['oh']} ({ar_off:.4f})",
                "rel_err_pct": round(rel_err * 100.0, 2),
            })
    return issues


def dump_audit(page) -> dict[str, Any]:
    raw = page.evaluate("""() => {
        if (!window.Module || typeof Module._esDumpUiAudit !== 'function') {
            return null;
        }
        const ptr = Module._esDumpUiAudit();
        if (!ptr) return null;
        return UTF8ToString(ptr);
    }""")
    if not raw:
        return {"error": "_esDumpUiAudit unavailable", "buttons": [], "cards": [], "inputs": []}
    return json.loads(raw)


def filter_top_panel_items(audit: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    top = audit.get("topPanel", "")
    traps = bool(audit.get("topTrapsAll", False))
    btns = audit.get("buttons", [])
    cards = audit.get("cards", [])
    if traps and top:
        btns = [b for b in btns if b.get("panel") == top]
        cards = [c for c in cards if c.get("panel") == top]
    return btns, cards


def validate_audit(view_name: str, vp_name: str, audit: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if "error" in audit:
        return [{"viewport": vp_name, "view": view_name, "rule": "audit_unavailable", "detail": audit["error"]}]

    btns, cards = filter_top_panel_items(audit)
    safe = audit["safeRect"]
    cap = audit["capsuleRect"]
    home = audit["homeBarRect"]

    # Skip zero-size or clearly off-screen scroll-clipped items.
    vis_btns = [b for b in btns if b["boxRect"]["w"] > 1 and b["boxRect"]["h"] > 1]

    # 1. Button-vs-Button intersection
    for i in range(len(vis_btns)):
        a = vis_btns[i]
        for j in range(i + 1, len(vis_btns)):
            b = vis_btns[j]
            area = rect_intersect_area(a["boxRect"], b["boxRect"])
            if area > 0:
                issues.append({
                    "viewport": vp_name,
                    "view": view_name,
                    "rule": "btn_overlap",
                    "a": a["label"],
                    "b": b["label"],
                    "area": round(area, 1),
                    "aBox": a["boxRect"],
                    "bBox": b["boxRect"],
                })

    # 2. Info card / legend / description box vs Button intersection
    info_cards = [c for c in cards if c["id"] not in CONTAINER_CARDS and c["rect"]["w"] > 1 and c["rect"]["h"] > 1]
    for c in info_cards:
        for b in vis_btns:
            area = rect_intersect_area(c["rect"], b["boxRect"])
            if area > 0:
                issues.append({
                    "viewport": vp_name,
                    "view": view_name,
                    "rule": "card_btn_overlap",
                    "card": c["id"],
                    "button": b["label"],
                    "area": round(area, 1),
                    "cardRect": c["rect"],
                    "btnBox": b["boxRect"],
                })

    # 2b. Specific card-vs-card collisions
    by_id: dict[str, dict[str, float]] = {}
    for c in cards:
        if c["rect"]["w"] > 1 and c["rect"]["h"] > 1:
            by_id[c["id"]] = c["rect"]
    for id_a, id_b in CARD_PAIR_CHECKS:
        if id_a in by_id and id_b in by_id:
            area = rect_intersect_area(by_id[id_a], by_id[id_b])
            if area > 0:
                issues.append({
                    "viewport": vp_name,
                    "view": view_name,
                    "rule": "card_overlap",
                    "a": id_a,
                    "b": id_b,
                    "area": round(area, 1),
                    "aRect": by_id[id_a],
                    "bRect": by_id[id_b],
                })

    # 2c. Child card strictly contained inside parent card (e.g. legend inside orbits panel)
    for child_id, parent_id in CHILD_CARD_CONTAINMENT:
        if child_id in by_id and parent_id in by_id:
            ch = by_id[child_id]
            pa = by_id[parent_id]
            if (ch["l"] < pa["l"] - EPS or ch["r"] > pa["r"] + EPS
                    or ch["t"] < pa["t"] - EPS or ch["b"] > pa["b"] + EPS):
                issues.append({
                    "viewport": vp_name,
                    "view": view_name,
                    "rule": "card_overflow_parent",
                    "child": child_id,
                    "parent": parent_id,
                    "childRect": ch,
                    "parentRect": pa,
                })

    # 3. Button text center offset > 4 UI px
    for b in vis_btns:
        tr = b.get("textRect")
        if not tr:
            continue
        br = b["boxRect"]
        dx = abs(tr["cx"] - br["cx"])
        dy = abs(tr["cy"] - br["cy"])
        # PlanetPanel's 8 side buttons intentionally align labels left/right with pad 10.
        if b.get("panel") == "PlanetPanel" and b.get("source") == "interface":
            if dy > CENTER_TOL_PX:
                issues.append({
                    "viewport": vp_name,
                    "view": view_name,
                    "rule": "text_offset",
                    "button": b["label"],
                    "dx": round(dx, 2),
                    "dy": round(dy, 2),
                    "boxRect": br,
                    "textRect": tr,
                })
            continue
        if dx > CENTER_TOL_PX or dy > CENTER_TOL_PX:
            issues.append({
                "viewport": vp_name,
                "view": view_name,
                "rule": "text_offset",
                "button": b["label"],
                "dx": round(dx, 2),
                "dy": round(dy, 2),
                "boxRect": br,
                "textRect": tr,
            })

    # 4. SafeRect / Capsule / Home bar bounds for interactive buttons
    for b in vis_btns:
        br = b["boxRect"]
        out_msgs = []
        if br["l"] < safe["left"] - EPS:
            out_msgs.append(f"left {br['l']} < {safe['left']}")
        if br["r"] > safe["right"] + EPS:
            out_msgs.append(f"right {br['r']} > {safe['right']}")
        if br["t"] < safe["top"] - EPS:
            out_msgs.append(f"top {br['t']} < {safe['top']}")
        if br["b"] > safe["bottom"] + EPS:
            out_msgs.append(f"bottom {br['b']} > {safe['bottom']}")
        if cap["b"] > cap["t"] and rect_intersect_area(br, cap) > 0:
            out_msgs.append("hits capsule")
        if home["b"] > home["t"] and rect_intersect_area(br, home) > 0:
            out_msgs.append("hits home bar")
        if out_msgs:
            issues.append({
                "viewport": vp_name,
                "view": view_name,
                "rule": "safe_area_violation",
                "button": b["label"],
                "detail": "; ".join(out_msgs),
                "boxRect": br,
            })

    return issues


def draw_debug_overlay(img_path: Path, audit: dict[str, Any], vp: dict[str, Any]) -> None:
    if not img_path.exists() or "viewport" not in audit:
        return
    im = Image.open(img_path).convert("RGBA")
    ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    v = audit["viewport"]
    sx = im.width / float(v["uiW"])
    sy = im.height / float(v["uiH"])

    def to_px(r: dict[str, float]) -> list[int]:
        return [
            int((r["l"] - v["uiLeft"]) * sx),
            int((r["t"] - v["uiTop"]) * sy),
            int((r["r"] - v["uiLeft"]) * sx),
            int((r["b"] - v["uiTop"]) * sy),
        ]

    # Safe edges (red)
    sr = audit["safeRect"]
    d.line([(int((sr["left"] - v["uiLeft"]) * sx), 0), (int((sr["left"] - v["uiLeft"]) * sx), im.height)], fill=(255, 64, 64, 140), width=1)
    d.line([(int((sr["right"] - v["uiLeft"]) * sx), 0), (int((sr["right"] - v["uiLeft"]) * sx), im.height)], fill=(255, 64, 64, 140), width=1)
    d.line([(0, int((sr["bottom"] - v["uiTop"]) * sy)), (im.width, int((sr["bottom"] - v["uiTop"]) * sy))], fill=(255, 64, 64, 140), width=1)

    # Capsule (orange)
    cap = audit["capsuleRect"]
    if cap["b"] > cap["t"]:
        d.rectangle(to_px(cap), fill=(255, 160, 0, 35), outline=(255, 180, 0, 180), width=1)

    btns, cards = filter_top_panel_items(audit)
    for c in cards:
        if c["rect"]["w"] > 1 and c["rect"]["h"] > 1:
            col = (80, 160, 255, 160) if c["id"] not in CONTAINER_CARDS else (120, 120, 140, 110)
            d.rectangle(to_px(c["rect"]), outline=col, width=1)
    for b in btns:
        if b["boxRect"]["w"] > 1 and b["boxRect"]["h"] > 1:
            d.rectangle(to_px(b["boxRect"]), outline=(0, 240, 120, 200), width=1)
            if b.get("textRect"):
                d.rectangle(to_px(b["textRect"]), outline=(255, 240, 0, 180), width=1)

    Image.alpha_composite(im, ov).convert("RGB").save(img_path)


def capture_viewport(p, server_url: str, vp: dict[str, Any], save_text: str, shot_dir: Path, annotate: bool) -> tuple[list[dict], dict[str, Any]]:
    vp_name = vp["name"]
    vp_shot_dir = shot_dir / vp_name
    vp_shot_dir.mkdir(parents=True, exist_ok=True)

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
        viewport={"width": vp["w"], "height": vp["h"]},
        device_scale_factor=vp["dpr"],
        has_touch=True,
        is_mobile=True,
    )
    context.add_init_script(f"""
        (() => {{
            window.__esSafeArea = {{
                windowWidth: {vp["w"]},
                windowHeight: {vp["h"]},
                safeLeft: {vp["safeLeft"]},
                safeRight: {vp["safeRight"]},
                safeTop: {vp["safeTop"]},
                safeBottom: {vp["safeBottom"]},
                capsuleAvoidTop: {vp["capsuleAvoidTop"]},
            }};
        }})();
    """)

    page = context.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    all_issues: list[dict[str, Any]] = []
    audits: dict[str, Any] = {}

    def record(view_name: str, settle_ms: int = 350, save_png: bool = True) -> dict[str, Any]:
        if settle_ms > 0:
            page.wait_for_timeout(settle_ms)
        wvs.wait_for_cdn_idle(page, timeout_s=8.0)
        audit = dump_audit(page)
        audits[view_name] = {
            "topPanel": audit.get("topPanel"),
            "buttons": len(audit.get("buttons", [])),
            "cards": len(audit.get("cards", [])),
            "inputs": len(audit.get("inputs", [])),
            "buttonList": [
                {
                    "label": b["label"],
                    "enabled": b["enabled"],
                    "colorRole": b["colorRole"],
                    "panel": b["panel"],
                }
                for b in filter_top_panel_items(audit)[0]
            ],
        }
        view_issues = validate_audit(view_name, vp_name, audit)
        all_issues.extend(view_issues)
        if save_png:
            out_png = vp_shot_dir / f"{view_name}.png"
            page.screenshot(path=str(out_png))
            if annotate:
                draw_debug_overlay(out_png, audit, vp)
        print(f"  [{vp_name}] {view_name:22s} top={audit.get('topPanel','?'):20s} btns={len(filter_top_panel_items(audit)[0]):2d} issues={len(view_issues)}")
        return audit

    def dismiss_dialogs(max_tries: int = 8) -> int:
        dismissed = 0
        for _ in range(max_tries):
            a = dump_audit(page)
            if a.get("topPanel") != "DialogPanel":
                break
            btns = [b for b in a.get("buttons", []) if b.get("panel") == "DialogPanel"]
            ok_btn = next(
                (b for b in btns if any(k in b.get("label", "") for k in ("确定", "确认", "OK", "Confirm", "好"))),
                btns[-1] if btns else None,
            )
            if ok_btn and "viewport" in a:
                v = a["viewport"]
                cx_px = (ok_btn["boxRect"]["cx"] - v["uiLeft"]) * vp["w"] / v["uiW"]
                cy_px = (ok_btn["boxRect"]["cy"] - v["uiTop"]) * vp["h"] / v["uiH"]
                page.mouse.click(cx_px, cy_px)
                page.wait_for_timeout(400)
            else:
                wvs.press_key(page, "Enter", 400)
            dismissed += 1
        return dismissed

    try:
        print(f"\n=== Auditing viewport {vp_name} (safe L={vp['safeLeft']} R={vp['safeRight']} B={vp['safeBottom']} cap={vp['capsuleAvoidTop']}) ===")
        page.goto(server_url + "?touch=1&mock_ad=1", wait_until="domcontentloaded", timeout=60000)
        wvs.wait_for_engine_ready(page, timeout_s=90.0)
        page.evaluate("""() => {
            if (typeof Module !== 'undefined' && typeof Module._esSetSafeArea === 'function') {
                const sa = window.__esSafeArea;
                Module._esSetSafeArea(sa.windowWidth, sa.windowHeight, sa.safeLeft, sa.safeRight, sa.safeTop, sa.safeBottom, sa.capsuleAvoidTop);
            }
        }""")
        wvs.focus_canvas(page)
        page.wait_for_timeout(400)

        # 01: Main menu
        menu_audit = record("01_menu", settle_ms=400)
        actual_zoom = int(round(float(menu_audit.get("viewport", {}).get("zoom", 0))))
        audits["_meta"] = {
            "zoom": actual_zoom,
            "viewport": menu_audit.get("viewport", {}),
            "safeRect": menu_audit.get("safeRect", {}),
        }
        exp_zoom = vp.get("expectedZoom")
        if exp_zoom is not None and actual_zoom != exp_zoom:
            all_issues.append({
                "viewport": vp_name,
                "view": "01_menu",
                "rule": "zoom_mismatch",
                "detail": f"expected zoom={exp_zoom}%, got {actual_zoom}%",
            })

        # 02: New pilot / StartConditionsPanel
        wvs.press_key(page, "n", 900)
        record("02_new_pilot", settle_ms=500)
        # Leave StartConditionsPanel cleanly before loading rich save.
        wvs.press_key(page, "Escape", 500)

        # Inject rich save & load pilot
        wvs.inject_saves(page, save_text)
        wvs.press_key(page, "m", 900)
        # Compute first pilot row click using live safeArea/zoom from audit
        load_audit = dump_audit(page)
        v = load_audit.get("viewport", {})
        scale = float(v.get("zoom", 70)) / 100.0
        wvs.click_ui(page, -360, -135, wait_ms=450, scale=scale)
        wvs.press_key(page, "l", 2000)
        wvs.press_key(page, "Enter", 400)  # dismiss any help dialog

        # 03: Planet port
        record("03_planet", settle_ms=500)

        # 04: Spaceport
        wvs.press_key(page, "p", 1000)
        record("04_spaceport", settle_ms=500)

        # 05: Trading
        wvs.press_key(page, "t", 900)
        wvs.press_key(page, "Enter", 300)
        record("05_trading", settle_ms=400)

        # 06: Bank
        wvs.press_key(page, "b", 900)
        wvs.press_key(page, "Enter", 300)
        record("06_bank", settle_ms=400)

        # 07: Hiring
        wvs.press_key(page, "h", 900)
        wvs.press_key(page, "Enter", 300)
        record("07_hiring", settle_ms=400)

        # 08: Shipyard
        wvs.press_key(page, "s", 1100)
        wvs.press_key(page, "Enter", 400)
        # Select first ship in catalog via audit box or UI click
        wvs.click_ui(page, -430, -140, wait_ms=500, scale=scale)
        record("08_shipyard", settle_ms=500)

        # 09: Ship name dialog (empty)
        wvs.press_key(page, "b", 700)
        empty_audit = record("09_ship_name_empty", settle_ms=400)

        # 10: Ship name dialog (after clicking Random!)
        rnd_btn = next((b for b in empty_audit.get("buttons", []) if b.get("panel") == "ShipNameDialogPanel" and ("随机" in b["label"] or "Random" in b["label"])), None)
        if rnd_btn:
            v = empty_audit["viewport"]
            cx_px = (rnd_btn["boxRect"]["cx"] - v["uiLeft"]) * vp["w"] / v["uiW"]
            cy_px = (rnd_btn["boxRect"]["cy"] - v["uiTop"]) * vp["h"] / v["uiH"]
            page.mouse.click(cx_px, cy_px)
        else:
            wvs.press_key(page, "r", 300)
        rnd_audit = record("10_ship_name_random", settle_ms=400)
        # Assert button highlight consistency: Buy MUST remain bright, Random MUST be medium!
        rnd_btns = {b["label"]: b for b in rnd_audit.get("buttons", []) if b.get("panel") == "ShipNameDialogPanel"}
        buy_b = rnd_btns.get("购入") or rnd_btns.get("Buy")
        rand_b = rnd_btns.get("随机") or rnd_btns.get("Random")
        if buy_b and buy_b["colorRole"] != "bright":
            all_issues.append({"viewport": vp_name, "view": "10_ship_name_random", "rule": "btn_highlight_bug", "detail": f"Buy colorRole={buy_b['colorRole']} expected bright"})
        if rand_b and rand_b["colorRole"] == "bright":
            all_issues.append({"viewport": vp_name, "view": "10_ship_name_random", "rule": "btn_highlight_bug", "detail": f"Random stayed bright after click!"})
        # Dismiss dialog (Cancel)
        wvs.press_key(page, "Escape", 500)
        # Also test empty-input Buy actually closes dialog & purchases ship!
        wvs.press_key(page, "b", 600)
        eb = dump_audit(page)
        buy_btn = next((b for b in eb.get("buttons", []) if b.get("panel") == "ShipNameDialogPanel" and ("购入" in b["label"] or "Buy" in b["label"])), None)
        if buy_btn:
            v = eb["viewport"]
            cx_px = (buy_btn["boxRect"]["cx"] - v["uiLeft"]) * vp["w"] / v["uiW"]
            cy_px = (buy_btn["boxRect"]["cy"] - v["uiTop"]) * vp["h"] / v["uiH"]
            page.mouse.click(cx_px, cy_px)
            page.wait_for_timeout(500)
            after_buy = dump_audit(page)
            if after_buy.get("topPanel") == "ShipNameDialogPanel":
                all_issues.append({"viewport": vp_name, "view": "09_ship_name_empty", "rule": "empty_buy_failed", "detail": "Clicking Buy with empty name did not close dialog"})
        # Dismiss any post-buy help dialog before leaving shipyard
        for _ in range(3):
            if dump_audit(page).get("topPanel") == "DialogPanel":
                wvs.press_key(page, "Enter", 300)
        # Leave shipyard (and confirm we returned to PlanetPanel)
        wvs.press_key(page, "l", 800)
        if dump_audit(page).get("topPanel") == "ShipyardPanel":
            wvs.press_key(page, "Escape", 600)

        # 11: Outfitter
        wvs.press_key(page, "o", 1100)
        for _ in range(3):
            if dump_audit(page).get("topPanel") == "DialogPanel":
                wvs.press_key(page, "Enter", 300)
        wvs.click_ui(page, -430, -140, wait_ms=500, scale=scale)
        record("11_outfitter", settle_ms=500)
        wvs.press_key(page, "l", 800)

        # 12: MissionPanel (none selected / initial)
        wvs.press_key(page, "j", 1200)
        wvs.press_key(page, "Enter", 400)
        record("12_mission_none", settle_ms=500)

        # 13: MissionPanel (selected mission, showing description + VIP contract button)
        wvs.press_key(page, "ArrowDown", 450)
        record("13_mission_selected", settle_ms=500)

        # 14: MapDetailPanel (ports + trade prices legend)
        wvs.press_key(page, "p", 1000)
        wvs.press_key(page, "Enter", 300)
        wvs.press_key(page, "ArrowDown", 400)  # select first commodity so trade price legend renders!
        record("14_map_detail_trade", settle_ms=500)

        # 15: MapShipyardPanel (select a ship -> right detail card)
        wvs.press_key(page, "s", 1100)
        wvs.press_key(page, "Enter", 300)
        wvs.press_key(page, "ArrowDown", 450)
        wvs.press_key(page, "ArrowDown", 300)
        record("15_map_shipyard", settle_ms=500)

        # 16: MapOutfitterPanel (select a weapon via find 'f' or arrow down)
        wvs.press_key(page, "o", 1100)
        wvs.press_key(page, "Enter", 300)
        wvs.press_key(page, "ArrowDown", 400)
        wvs.press_key(page, "ArrowDown", 300)
        record("16_map_outfitter_item", settle_ms=500)

        # Try searching for Sidewinder Missile Rack ('响尾蛇')
        wvs.press_key(page, "f", 500)
        page.evaluate("""() => {
            if (window.Module && typeof Module._esOnPlatformTextInput === 'function') {
                const s = '响尾蛇导弹挂弹架';
                const len = lengthBytesUTF8(s) + 1;
                const ptr = _malloc(len);
                stringToUTF8(s, ptr, len);
                Module._esOnPlatformTextInput(ptr, 1);
                _free(ptr);
            }
        }""")
        page.wait_for_timeout(500)
        record("17_map_outfitter_rack", settle_ms=400)

        # Close Map back to planet
        wvs.press_key(page, "d", 800)

        # 18: PlayerInfoPanel
        wvs.press_key(page, "i", 1000)
        dismiss_dialogs(4)
        record("18_player_info", settle_ms=400)

        # 18b: ShipInfoPanel (verify short-screen stats scissor + scrollbar)
        wvs.press_key(page, "s", 900)
        dismiss_dialogs(4)
        if dump_audit(page).get("topPanel") == "ShipInfoPanel":
            record("18b_ship_info", settle_ms=400)
            wvs.press_key(page, "i", 600)
            dismiss_dialogs(3)

        # 19: LogbookPanel
        wvs.press_key(page, "l", 1100)
        dismiss_dialogs(4)
        record("19_logbook", settle_ms=500)
        # Close LogbookPanel -> PlayerInfoPanel / ShipInfoPanel -> PlanetPanel deterministically.
        for _ in range(6):
            dismiss_dialogs(3)
            top = dump_audit(page).get("topPanel", "")
            if top in ("LogbookPanel", "PlayerInfoPanel", "ShipInfoPanel"):
                wvs.press_key(page, "d", 650)
            else:
                break
        dismiss_dialogs(6)

        # 20: Space HUD (depart planet from PlanetPanel or any planet subpanel, then dismiss ALL dialogs)
        a_before_dep = dump_audit(page)
        depart_btn = next(
            (b for b in a_before_dep.get("buttons", []) if any(k in b.get("label", "") for k in ("离港", "Depart"))),
            None,
        )
        if depart_btn and "viewport" in a_before_dep:
            v = a_before_dep["viewport"]
            cx_px = (depart_btn["boxRect"]["cx"] - v["uiLeft"]) * vp["w"] / v["uiW"]
            cy_px = (depart_btn["boxRect"]["cy"] - v["uiTop"]) * vp["h"] / v["uiH"]
            page.mouse.click(cx_px, cy_px)
        else:
            wvs.press_key(page, "d", 500)
        # Wait for takeoff transition and any delayed first-flight help DialogPanel,
        # dismissing until topPanel settles on MainPanel cleanly.
        page.wait_for_timeout(2400)
        for _ in range(10):
            dismiss_dialogs(6)
            page.wait_for_timeout(550)
            if dump_audit(page).get("topPanel") != "DialogPanel":
                break
        hud_audit = record("20_space_hud", settle_ms=400)
        if hud_audit.get("topPanel") not in ("", "MainPanel"):
            all_issues.append({
                "viewport": vp_name,
                "view": "20_space_hud",
                "rule": "wrong_top_panel",
                "detail": f"Expected space HUD (MainPanel/empty), got {hud_audit.get('topPanel')}",
            })

        # 21: MessageLogPanel (open via '/' only after confirming we're in MainPanel)
        wvs.press_key(page, "/", 900)
        msg_audit = record("21_message_log", settle_ms=400)
        if msg_audit.get("topPanel") != "MessageLogPanel":
            all_issues.append({
                "viewport": vp_name,
                "view": "21_message_log",
                "rule": "wrong_top_panel",
                "detail": f"Expected MessageLogPanel, got {msg_audit.get('topPanel')}",
            })

        # 22: Clean ConversationPanel reading shot (fresh reload -> New Pilot -> Enter)
        page.goto(server_url + "?touch=1&mock_ad=1", wait_until="domcontentloaded", timeout=60000)
        wvs.wait_for_engine_ready(page, timeout_s=90.0)
        page.evaluate("""() => {
            if (typeof Module !== 'undefined' && typeof Module._esSetSafeArea === 'function') {
                const sa = window.__esSafeArea;
                Module._esSetSafeArea(sa.windowWidth, sa.windowHeight, sa.safeLeft, sa.safeRight, sa.safeTop, sa.safeBottom, sa.capsuleAvoidTop);
            }
        }""")
        wvs.focus_canvas(page)
        wvs.press_key(page, "n", 900)
        wvs.press_key(page, "Enter", 1200)
        if dump_audit(page).get("topPanel") == "ConversationPanel":
            record("22_conversation", settle_ms=500)

    finally:
        browser.close()

    if page_errors:
        for e in page_errors:
            all_issues.append({"viewport": vp_name, "view": "runtime", "rule": "pageerror", "detail": e})
    return all_issues, audits


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve-dir", default=None)
    parser.add_argument("--cdn-dir", default=None)
    parser.add_argument("--shot-dir", default=str(DEFAULT_SHOT_DIR))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--no-annotate", action="store_true")
    parser.add_argument("--only-vp", default=None, help="Run only one viewport (e.g. 844x390)")
    args = parser.parse_args()

    rich_path = SAVES_DIR / "Rich Explorer.txt"
    if not rich_path.exists():
        print(f"[error] missing save: {rich_path}", file=sys.stderr)
        return 2
    save_text = make_audit_save(rich_path.read_text(encoding="utf-8"))

    shot_dir = Path(args.shot_dir)
    shot_dir.mkdir(parents=True, exist_ok=True)

    all_issues: list[dict[str, Any]] = []
    boot_issues = check_boot_loader_aspect_ratio()
    all_issues.extend(boot_issues)
    print(f"[boot_loader] aspect_ratio issues={len(boot_issues)}")
    for bi in boot_issues:
        print("  ", bi)

    vps = [vp for vp in VIEWPORTS if not args.only_vp or vp["name"] == args.only_vp]
    port = wvs.find_free_port()
    server = wvs.resolve_server(args.serve_dir, args.cdn_dir, port)
    server_url = server.start()

    report_data: dict[str, Any] = {"boot_issues": boot_issues, "viewports": {}}
    try:
        with sync_playwright() as p:
            for vp in vps:
                vp_issues, vp_audits = capture_viewport(
                    p, server_url, vp, save_text, shot_dir, annotate=not args.no_annotate
                )
                all_issues.extend(vp_issues)
                report_data["viewports"][vp["name"]] = {
                    "zoom": vp_audits.get("_meta", {}).get("zoom"),
                    "viewport": vp_audits.get("_meta", {}).get("viewport"),
                    "safeRect": vp_audits.get("_meta", {}).get("safeRect"),
                    "issues": vp_issues,
                    "views": {k: v for k, v in vp_audits.items() if k != "_meta"},
                }
    finally:
        server.stop()

    report_data["total_issues"] = len(all_issues)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")

    # Summary table
    by_rule: dict[str, int] = {}
    for iss in all_issues:
        by_rule[iss["rule"]] = by_rule.get(iss["rule"], 0) + 1
    print(f"\n=== AUDIT SUMMARY: total_issues={len(all_issues)} ===")
    for rule, count in sorted(by_rule.items()):
        print(f"  {rule}: {count}")
    for iss in all_issues[:40]:
        print("  -", json.dumps(iss, ensure_ascii=False))
    if len(all_issues) > 40:
        print(f"  ... and {len(all_issues) - 40} more (see {report_path})")

    return 1 if all_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())

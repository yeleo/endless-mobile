#!/usr/bin/env python3
"""Generate 4 jump-start debug save files for on-device QA testing.

Strictly uses native English internal keys (never Chinese display names)
and validates 100% of referenced ship, outfit, system, and planet names
against endless-mobile/data/.
"""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
DEFAULT_OUT_DIR = REPO_ROOT.parent / "state" / "debug_saves"

HUMAN_GOVS = {"Republic", "Free Worlds", "Syndicate", "Pirate", "Independent", "Neutral"}
ALIEN_TOUR_GOVS = ["Hai", "Remnant", "Wanderer", "Coalition", "Korath", "Kor Efret", "Kor Mereti", "Kor Sestor"]


def _unquote(token: str) -> str:
    if len(token) >= 2 and ((token[0] == '"' and token[-1] == '"') or (token[0] == "`" and token[-1] == "`")):
        return token[1:-1]
    return token


def _quote_if_needed(name: str) -> str:
    if " " in name or "'" in name or "\t" in name:
        return f'"{name}"'
    return name


def _parse_first_arg(rest: str) -> str:
    rest = rest.strip()
    if not rest:
        return ""
    if rest[0] in ('"', "`"):
        q = rest[0]
        end = rest.find(q, 1)
        return rest[1:end] if end != -1 else rest[1:]
    return rest.split()[0]


def load_game_catalog(data_dir: Path) -> dict:
    """Parse ships, outfits, systems (with gov & planets), and planets from data/."""
    ships: dict[str, list[str]] = {}
    outfits: set[str] = set()
    planets: set[str] = set()
    systems: dict[str, dict] = {}

    for txt in sorted(data_dir.rglob("*.txt")):
        lines = txt.read_text(encoding="utf-8", errors="ignore").splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line or line.startswith("#") or line[0] in (" ", "\t"):
                i += 1
                continue

            if line.startswith("outfit "):
                name = _parse_first_arg(line[7:])
                if name:
                    outfits.add(name)
                i += 1
            elif line.startswith("planet "):
                name = _parse_first_arg(line[7:])
                if name:
                    planets.add(name)
                i += 1
            elif line.startswith("system "):
                sys_name = _parse_first_arg(line[7:])
                sys_info = systems.setdefault(sys_name, {"government": "", "planets": []})
                i += 1
                while i < len(lines) and (not lines[i] or lines[i][0] in (" ", "\t") or lines[i].startswith("#")):
                    sline = lines[i]
                    if sline.startswith("\tgovernment "):
                        sys_info["government"] = _parse_first_arg(sline[12:])
                    elif sline.startswith("\tobject "):
                        pname = _parse_first_arg(sline[8:])
                        if pname:
                            sys_info["planets"].append(pname)
                    i += 1
            elif line.startswith("ship "):
                # Base ship definition has exactly one argument after "ship " (variants have 2)
                rest = line[5:].strip()
                try:
                    parts = shlex.split(rest)
                except ValueError:
                    parts = [ _parse_first_arg(rest) ]
                if len(parts) == 1:
                    ship_name = parts[0]
                    block = [line]
                    i += 1
                    while i < len(lines) and (not lines[i] or lines[i][0] in (" ", "\t") or lines[i].startswith("#")):
                        if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                            block.append(lines[i])
                        i += 1
                    if ship_name not in ships:
                        ships[ship_name] = block
                else:
                    i += 1
            else:
                i += 1

    return {
        "ships": ships,
        "outfits": outfits,
        "planets": planets,
        "systems": systems,
    }


def build_ship_block(
    catalog: dict,
    model: str,
    custom_name: str,
    system_name: str,
    planet_name: str,
    add_jump_drive: bool = True,
) -> list[str]:
    """Convert a data/ ship definition into a valid savegame ship block."""
    raw_block = catalog["ships"][model]
    out: list[str] = [f"\tship {_quote_if_needed(model)}", f"\t\tname {_quote_if_needed(custom_name)}"]

    crew = "1"
    fuel = "500"
    shields = "1000"
    hull = "1000"

    in_outfits = False
    has_jump_drive = False
    skip_indent_block = False
    skip_depth = 0

    for raw in raw_block[1:]:
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip("\t"))

        if skip_indent_block:
            if indent > skip_depth:
                continue
            skip_indent_block = False

        # Top-level ship fields in data/ have indent == 1
        if indent == 1:
            in_outfits = False
            if stripped.startswith(("description ", "add ", "remove ", "noun ", "plural ", "swizzle ")):
                continue
            if stripped in ("uncapturable", "description", "add", "remove"):
                skip_indent_block = True
                skip_depth = 1
                continue
            if stripped == "outfits":
                in_outfits = True
                out.append("\t\toutfits")
                continue

        if in_outfits and indent == 2:
            if stripped.startswith('"Jump Drive"') or stripped == "Jump Drive":
                has_jump_drive = True

        # Capture stats from attributes block
        if stripped.startswith('"required crew" '):
            crew = stripped.split()[-1]
        elif stripped.startswith('"fuel capacity" '):
            fuel = stripped.split()[-1]
        elif stripped.startswith("shields "):
            shields = stripped.split()[-1]
        elif stripped.startswith("hull "):
            hull = stripped.split()[-1]

        out.append("\t" + raw)
        if in_outfits and indent == 1 and add_jump_drive and not has_jump_drive:
            pass

    if add_jump_drive and not has_jump_drive:
        # Insert "Jump Drive" right after "\t\toutfits"
        for idx, line in enumerate(out):
            if line == "\t\toutfits":
                out.insert(idx + 1, '\t\t\t"Jump Drive"')
                break

    out.extend([
        f"\t\tcrew {crew}",
        f"\t\tfuel {fuel}",
        f"\t\tshields {shields}",
        f"\t\thull {hull}",
        "\t\tposition 0 0",
        f"\t\tsystem {_quote_if_needed(system_name)}",
        f"\t\tplanet {_quote_if_needed(planet_name)}",
    ])
    return out


def render_save(
    catalog: dict,
    pilot: str,
    system_name: str,
    planet_name: str,
    credits: int,
    ships_spec: list[tuple[str, str, bool]],
    visited_systems: list[str],
    visited_planets: list[str],
    conditions: list[str] | None = None,
) -> str:
    pilot_parts = pilot.split(" ", 1)
    if len(pilot_parts) == 2:
        pilot_line = f"pilot {_quote_if_needed(pilot_parts[0])} {_quote_if_needed(pilot_parts[1])}"
    else:
        pilot_line = f"pilot {_quote_if_needed(pilot)} Debug"
    lines: list[str] = [
        pilot_line,
        "date 16 11 3013",
        f"system {_quote_if_needed(system_name)}",
        f"planet {_quote_if_needed(planet_name)}",
        "clearance",
        "playtime 0",
    ]
    for model, cname, add_jd in ships_spec:
        # Ship lines are indented by 0 in top-level save (build_ship_block uses 1 leading tab; strip 1 tab)
        sblock = build_ship_block(catalog, model, cname, system_name, planet_name, add_jump_drive=add_jd)
        lines.extend(l[1:] for l in sblock)

    lines.extend([
        "account",
        f"\tcredits {credits}",
        "\tscore 1000",
        "\thistory",
    ])
    for s in sorted(set(visited_systems)):
        lines.append(f"visited {_quote_if_needed(s)}")
    for p in sorted(set(visited_planets)):
        lines.append(f'"visited planet" {_quote_if_needed(p)}')

    if conditions:
        lines.append("conditions")
        for c in conditions:
            lines.append(f"\t{_quote_if_needed(c)}")

    return "\n".join(lines) + "\n"


def validate_save_text(save_path: Path, catalog: dict) -> list[str]:
    """Validate every ship, outfit, system, and planet reference in a generated save."""
    errors: list[str] = []
    lines = save_path.read_text(encoding="utf-8").splitlines()
    in_outfits = False
    for lineno, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip("\t"))
        stripped = line.strip()

        if indent == 0:
            in_outfits = False
            if stripped.startswith("system "):
                sname = _parse_first_arg(stripped[7:])
                if sname not in catalog["systems"]:
                    errors.append(f"{save_path.name}:{lineno} unknown system '{sname}'")
            elif stripped.startswith("planet "):
                pname = _parse_first_arg(stripped[7:])
                if pname not in catalog["planets"]:
                    errors.append(f"{save_path.name}:{lineno} unknown planet '{pname}'")
            elif stripped.startswith("visited "):
                sname = _parse_first_arg(stripped[8:])
                if sname not in catalog["systems"]:
                    errors.append(f"{save_path.name}:{lineno} unknown visited system '{sname}'")
            elif stripped.startswith('"visited planet" '):
                pname = _parse_first_arg(stripped[17:])
                if pname not in catalog["planets"]:
                    errors.append(f"{save_path.name}:{lineno} unknown visited planet '{pname}'")
            elif stripped.startswith("ship "):
                shname = _parse_first_arg(stripped[5:])
                if shname not in catalog["ships"]:
                    errors.append(f"{save_path.name}:{lineno} unknown ship '{shname}'")
        elif indent == 1:
            in_outfits = (stripped == "outfits")
            if stripped.startswith("system "):
                sname = _parse_first_arg(stripped[7:])
                if sname not in catalog["systems"]:
                    errors.append(f"{save_path.name}:{lineno} unknown ship system '{sname}'")
            elif stripped.startswith("planet "):
                pname = _parse_first_arg(stripped[7:])
                if pname not in catalog["planets"]:
                    errors.append(f"{save_path.name}:{lineno} unknown ship planet '{pname}'")
        elif indent == 2 and in_outfits:
            # Format: "Outfit Name" or "Outfit Name" 2
            oname = _parse_first_arg(stripped)
            # If unquoted with trailing count, handle multi-word unquoted outfit names
            if not stripped.startswith('"'):
                parts = stripped.rsplit(" ", 1)
                if len(parts) == 2 and parts[1].isdigit():
                    oname = parts[0]
                else:
                    oname = stripped
            if oname not in catalog["outfits"]:
                errors.append(f"{save_path.name}:{lineno} unknown outfit '{oname}'")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate and validate 4 QA debug saves")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    catalog = load_game_catalog(DATA_DIR)
    systems = catalog["systems"]
    planets = catalog["planets"]

    # Collect human systems & inhabited planets
    human_systems = [s for s, info in systems.items() if info["government"] in HUMAN_GOVS]
    human_planets = [
        p for s in human_systems for p in systems[s]["planets"] if p in planets
    ]

    # Collect alien tour systems & planets per faction
    alien_systems: list[str] = []
    alien_planets: list[str] = []
    for gov in ALIEN_TOUR_GOVS:
        matched = [
            (s, [p for p in info["planets"] if p in planets])
            for s, info in systems.items()
            if info["government"] == gov
        ]
        # Prefer systems that have at least one landable planet
        matched_with_p = [(s, ps) for s, ps in matched if ps]
        for s, ps in (matched_with_p[:4] if matched_with_p else matched[:4]):
            alien_systems.append(s)
            alien_planets.extend(ps)

    args.out_dir.mkdir(parents=True, exist_ok=True)

    saves = {
        "Rich Explorer.txt": render_save(
            catalog=catalog,
            pilot="Rich Explorer",
            system_name="Tarazed",
            planet_name="Wayfarer",
            credits=500_000_000,
            ships_spec=[("Bactrian", "Starlight Explorer", True)],
            visited_systems=human_systems,
            visited_planets=human_planets,
        ),
        "FW Compliance.txt": render_save(
            catalog=catalog,
            pilot="FW Compliance",
            system_name="Alcyone",
            planet_name="Freedom",
            credits=50_000_000,
            ships_spec=[("Falcon", "Free Horizon", True)],
            visited_systems=["Alcyone", "Sargas", "Men", "Delta Velorum", "Sol", "Tarazed", "Vega"],
            visited_planets=["Freedom", "Clink", "Skillet", "Foundry", "Earth", "Wayfarer"],
            conditions=["Pookie, Part 2: done"],
        ),
        "Alien Tour.txt": render_save(
            catalog=catalog,
            pilot="Alien Tour",
            system_name="Ya Hai",
            planet_name="Greenwater",
            credits=100_000_000,
            ships_spec=[("Bactrian", "Xenology Vessel", True)],
            visited_systems=alien_systems + ["Sol"],
            visited_planets=alien_planets + ["Earth"],
        ),
        "Fleet Commander.txt": render_save(
            catalog=catalog,
            pilot="Fleet Commander",
            system_name="Tarazed",
            planet_name="Wayfarer",
            credits=200_000_000,
            ships_spec=[
                ("Bactrian", "Flagship Sovereign", True),
                ("Leviathan", "Escort Alpha", True),
                ("Leviathan", "Escort Beta", True),
                ("Falcon", "Escort Gamma", True),
                ("Falcon", "Escort Delta", True),
                ("Osprey", "Escort Epsilon", True),
                ("Osprey", "Escort Zeta", True),
            ],
            visited_systems=["Tarazed", "Sol", "Alnitak", "Sargas", "Alcyone", "Vega"],
            visited_planets=["Wayfarer", "Earth", "Clink", "Freedom"],
        ),
    }

    all_errors: list[str] = []
    for fname, content in saves.items():
        fpath = args.out_dir / fname
        fpath.write_text(content, encoding="utf-8")
        errs = validate_save_text(fpath, catalog)
        all_errors.extend(errs)
        print(f"Generated {fname}: {len(content.splitlines())} lines, validation_errors={len(errs)}")

    readme = """# Endless Sky Mobile (《沧茫星穹》) 真机直跳调试存档使用说明

## 存档清单
1. `Rich Explorer.txt`: 5亿信用点 + Bactrian 旗舰（含 Jump Drive）+ 人类全星区已探索（测星图中文标签、UI 宽度、船坞/装备店）。
2. `FW Compliance.txt`: 停靠于 Freedom（可直接去太空港触发 `Pookie, Part 3` 合规改写支线），旗舰配 Jump Drive，南下 Sargas/Clink 可触发自由世界序章 `Pact Recon 0`。
3. `Alien Tour.txt`: 停靠于 Hai 星区 Ya Hai / Greenwater，已标记 Hai / Remnant / Wanderer / Coalition / Korath 关键星系（10 分钟跃迁验收异星文本与显示名）。
4. `Fleet Commander.txt`: 1 艘 Bactrian 旗舰 + 6 艘护航舰（2x Leviathan, 2x Falcon, 2x Osprey），专门真机实测 `additional.command.buttons.radial` 环状舰队指令按钮与团战流畅度。

## Android 导入方法（游戏内导入 / ADB / 文件管理器）
1. **推荐（游戏内导入）**：在主菜单进入「读取存档」界面，点击左下角「导入」按钮，在系统文件选择器中直接选取上述任意 `.txt` 存档文件即可自动导入并刷新列表。
2. **ADB 推送**（包名以实际安装为准，通常为 `com.github.thewierdnut.endless_mobile`）：
   ```powershell
   adb push "Rich Explorer.txt" /sdcard/Android/data/com.github.thewierdnut.endless_mobile/files/saves/
   adb push "FW Compliance.txt" /sdcard/Android/data/com.github.thewierdnut.endless_mobile/files/saves/
   adb push "Alien Tour.txt" /sdcard/Android/data/com.github.thewierdnut.endless_mobile/files/saves/
   adb push "Fleet Commander.txt" /sdcard/Android/data/com.github.thewierdnut.endless_mobile/files/saves/
   ```
"""
    (args.out_dir / "README.txt").write_text(readme, encoding="utf-8")

    if all_errors:
        for e in all_errors[:20]:
            print("ERROR:", e)
        return 1

    print("ALL 4 DEBUG SAVES VALIDATED: 0 errors across ships, outfits, systems, and planets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

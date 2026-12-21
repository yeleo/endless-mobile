#!/usr/bin/env python3
"""Multi-dimensional localization audit for 《沧茫星穹》.

Checks:
1. Structural & hardcoded injection integrity (verify_zh_data.py + inject_hardcoded.py --check)
2. Game title consistency (沧茫星穹; no 无垠星天 or player-facing Endless Sky)
3. Domestic compliance redlines (politics, religion, gore, sexual content, contraband, gambling, profanity)
4. Liu Cixin sci-fi style & terminology consistency (anti-wuxia, anti-slang, faction/region terms, translationese)
5. Punctuation, quote pairing (outside `word`拼接 blocks), and variant/traditional glyph checks
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
LOC_DIR = REPO_ROOT / "localization"
ZH_DATA_DIR = LOC_DIR / "zh_data"
ZH_UI_DIR = LOC_DIR / "zh_ui"
HARDCODED_PATH = LOC_DIR / "hardcoded_zh.json"

COMPLIANCE_RULES: dict[str, list[str]] = {
    "politics_cult_separatism": [
        "法轮", "新西藏", "朝鲜号", "宪法号", "入党", "党籍", "法西斯",
        "毛泽东", "习近平", "邓小平", "蒋介石", "华盛顿号", "拿破仑号",
        "丘吉尔号", "戴高乐号", "斯大林", "希特勒", "孔子号", "孟子号",
        "老子号", "庄子号",
    ],
    "religion_direct": [
        "撒旦", "邪神", "邪教", "耶稣", "基督", "真主", "安拉", "穆罕默德",
        "古兰经", "可兰经", "清真寺", "大教堂", "犹太会堂", "圣经", "十字架",
        "剃度", "活菩萨", "菩萨", "佛祖", "释迦牟尼",
    ],
    "gore_cannibalism_corpse": [
        "人肉", "碎尸", "分尸", "食人", "吃人", "残肢", "断肢", "横尸",
        "血泊", "尸体", "尸首", "死尸", "血迹", "头颅", "骷髅", "骸骨",
        "血柱", "血浆", "长矛挑", "砍下头", "皮肉扯得支离破碎",
    ],
    "sexual_prostitution_nudity": [
        "奸污", "强奸", "轮奸", "性侵", "性骚扰", "猥亵", "暗娼", "卖淫",
        "嫖娼", "妓女", "妓院", "娼妓", "卖身", "皮肉生意", "红灯区",
        "裸体", "赤裸身体", "一丝不挂", "人工子宫", "淫秽", "色情",
    ],
    "drugs_organs_slavery_terror": [
        "毒品", "鸦片", "海洛因", "可卡因", "冰毒", "大麻", "致幻", "瘾君子",
        "吸毒", "贩奴", "买奴", "卖奴", "奴隶", "童工", "娃娃兵",
        "盗取肾脏", "器官摘除", "器官黑市", "人类骸骨", "人类大脑", "人类肾脏",
        "冷冻胚胎", "刑讯", "酷刑", "沙林", "神经毒气", "毒气罐",
        "核恐袭", "恐怖袭击", "恐怖分子", "自杀式袭击", "核弹头", "战略核弹",
    ],
    "gambling": [
        "二十一点", "21点", "德州扑克", "百家乐", "轮盘赌", "扎金花", "梭哈",
        "老虎机", "赌马", "斗狗", "赌场", "赌博", "赌局", "赌注", "下注",
        "押注", "赌徒", "彩票",
    ],
    "profanity": [
        "他妈", "妈的", "狗娘", "婊子", "王八蛋", "混蛋", "杂种", "畜生",
        "狗屎", "蠢猪", "滚蛋",
    ],
}

# Benign context exceptions where a substring match is NOT a compliance violation.
COMPLIANCE_WHITELIST: dict[str, list[str]] = {
    "人类大脑": ["人类大脑廓形", "人类大脑沟回", "大脑沟回般的枝干"],
    "骷髅": [],
    "尸体": [],
    "头颅": [],
}

STYLE_RULES: dict[str, list[str]] = {
    "wuxia_archaic": [
        "始省", "究系", "吾邦", "彼境", "彼等", "彼辈", "庆幸见君", "凭君",
        "任君", "大驾", "老夫", "老朽", "在下", "某家", "官佐", "女督",
        "匪巢", "匪奴", "贼邦", "贼星", "贼寇", "贼子", "敌舟", "法器",
        "大宝", "这厮", "那厮", "赏银", "盘缠", "王法", "江湖", "掌柜",
        "客官", "酒肆", "食档", "署衙", "衙门", "差役", "天恩", "叩谢",
        "拜谢", "暨", "罢。”", "罢？”", "罢！”", "妖魔", "清修禅僧",
        "良家", "拔起出空", "详禀", "催航", "切莫", "莫要", "休要", "岂敢",
        "何干", "恕罪", "妇人", "老汉", "壮士", "大侠", "少侠",
    ],
    "internet_slang": [
        "硬核", "小姐姐", "小哥哥", "大叔", "老铁", "打工人", "破防", "吐槽",
        "吃货", "奇葩", "逆天", "吊打", "拉风", "套路", "苦逼", "抓狂",
        "脑洞", "棺材板", "爆表", "秒杀", "接地气", "掉链子", "一脚油门",
        "大赚特赚", "几个子儿", "当猴耍", "包走啦", "塞爆了", "爽笑", "吃人鲨",
    ],
    "wrong_terms": [
        "皇家海军", "帝国海军", "联邦海军", "联邦当局", "联邦议会",
        "联邦政府", "联邦铁舰", "尘土带", "天国世界", "天国星团",
        "天国星域", "星币", "亚空间",
    ],
    "translationese": [
        "允许你", "的快慢", "加力燃烧室", "状态叠加",
    ],
}

TRADITIONAL_VARIANT_CHARS = "杓裏後發臺鬱"


def run_structural_checks() -> list[str]:
    errors: list[str] = []
    for script, extra in [
        (REPO_ROOT / "scripts" / "verify_zh_data.py", []),
        (REPO_ROOT / "scripts" / "inject_hardcoded.py", ["--check"]),
    ]:
        proc = subprocess.run(
            [sys.executable, str(script), *extra],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode != 0:
            errors.append(
                f"{script.name} failed (rc={proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[:400]}"
            )
    return errors


def iter_txt_files() -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for p in sorted(list(ZH_UI_DIR.glob("*.txt")) + list(ZH_DATA_DIR.rglob("*.txt"))):
        files.append((p.relative_to(LOC_DIR).as_posix(), p))
    plugins_root = REPO_ROOT / "android/app/src/main/assets/endless-sky-data/plugins"
    for plugin_name in ("no.more.mereti.mines", "too.many.asteroids", "compact_layout"):
        pdir = plugins_root / plugin_name
        if not pdir.is_dir():
            continue
        data_dir = pdir / "data"
        if data_dir.is_dir():
            for p in sorted(data_dir.rglob("*.txt")):
                files.append((f"plugins/{plugin_name}/{p.relative_to(pdir).as_posix()}", p))
        for meta in ("about.txt", "plugin.txt"):
            mp = pdir / meta
            if mp.is_file():
                files.append((f"plugins/{plugin_name}/{meta}", mp))
    for cpp_name in (
        "AegisPlatinum.cpp",
        "LiveryPanel.cpp",
        "IntelPanel.cpp",
        "TacticalDrill.cpp",
        "DrillResultPanel.cpp",
        "ShareCodec.cpp",
        "MenuPanel.cpp",
        "ConversationPanel.cpp",
        "ShipyardPanel.cpp",
        "PlanetPanel.cpp",
    ):
        cp = REPO_ROOT / "source" / cpp_name
        if cp.is_file():
            files.append((f"source/{cpp_name}", cp))
    return files


def check_game_title() -> list[str]:
    issues: list[str] = []
    strings_xml = REPO_ROOT / "android/app/src/main/res/values/strings.xml"
    if strings_xml.is_file():
        txt = strings_xml.read_text(encoding="utf-8")
        if "<string name=\"app_name\">沧茫星穹</string>" not in txt:
            issues.append("android/app/src/main/res/values/strings.xml: app_name is not 沧茫星穹")

    about_txt = REPO_ROOT / "android/app/src/main/assets/endless-sky-data/plugins/compact_layout/about.txt"
    if about_txt.is_file():
        txt = about_txt.read_text(encoding="utf-8").strip()
        if txt == "Alternate layouts for small screens.":
            issues.append("compact_layout/about.txt: still untranslated English")

    credits_txt = REPO_ROOT / "credits.txt"
    if credits_txt.is_file():
        credit_lines = credits_txt.read_text(encoding="utf-8").splitlines()
        first_line = credit_lines[0].strip() if credit_lines else ""
        if "沧茫星穹" not in first_line:
            issues.append(f"credits.txt:1: expected 沧茫星穹 in welcome line, got {first_line!r}")
        domain_re = re.compile(r"https?://|\b[a-z0-9-]+\.(?:com|org|net|io|github\.io|cn)\b", re.IGNORECASE)
        for ln, raw in enumerate(credit_lines, 1):
            if domain_re.search(raw):
                issues.append(f"credits.txt:{ln}: bare domain/URL found: {raw.strip()[:80]!r}")

    hc = json.loads(HARDCODED_PATH.read_text(encoding="utf-8"))
    for idx, entry in enumerate(hc.get("entries", [])):
        zh = entry.get("zh", "")
        if "无垠星天" in zh or "Endless Sky" in zh:
            issues.append(f"hardcoded_zh.json[{idx}] ({entry.get('file')}): leftover title in {zh.strip()[:80]!r}")

    gw_entries = [e for e in hc.get("entries", []) if e.get("file") == "source/GameWindow.cpp"]
    if len(gw_entries) < 4:
        issues.append(f"hardcoded_zh.json: expected >=4 GameWindow.cpp entries for 沧茫星穹, found {len(gw_entries)}")

    for rel, p in iter_txt_files():
        if rel.endswith(".cpp"):
            continue
        for ln, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if raw.lstrip().startswith("#"):
                continue
            if "无垠星天" in raw or "Endless Sky" in raw:
                issues.append(f"{rel}:{ln}: leftover title in {raw.strip()[:90]!r}")
    return issues


def iter_localized_lines():
    for rel, p in iter_txt_files():
        lines = p.read_text(encoding="utf-8").splitlines()
        for ln, raw in enumerate(lines, 1):
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            yield rel, ln, raw

    hc = json.loads(HARDCODED_PATH.read_text(encoding="utf-8"))
    for idx, entry in enumerate(hc.get("entries", [])):
        yield f"hardcoded_zh.json[{idx}] ({entry.get('file')})", idx + 1, entry.get("zh", "")


def match_with_whitelist(line: str, term: str) -> bool:
    if term not in line:
        return False
    for allowed in COMPLIANCE_WHITELIST.get(term, []):
        if allowed in line:
            stripped = line.replace(allowed, "")
            if term not in stripped:
                return False
    return True


def check_rules(rules: dict[str, list[str]], apply_whitelist: bool) -> dict[str, list[str]]:
    findings: dict[str, list[str]] = defaultdict(list)
    compiled = {
        cat: re.compile("|".join(re.escape(w) for w in words))
        for cat, words in rules.items()
    }
    for rel, ln, raw in iter_localized_lines():
        for cat, rx in compiled.items():
            hits = rx.findall(raw)
            if not hits:
                continue
            if apply_whitelist:
                real_hits = sorted({h for h in hits if match_with_whitelist(raw, h)})
            else:
                real_hits = sorted(set(hits))
            if real_hits:
                findings[cat].append(f"{rel}:{ln} {real_hits}: {raw.strip()[:95]}")
    return findings


def check_quotes_and_glyphs() -> dict[str, list[str]]:
    findings: dict[str, list[str]] = defaultdict(list)
    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    trad_re = re.compile(f"[{TRADITIONAL_VARIANT_CHARS}]")

    for rel, p in iter_txt_files():
        lines = p.read_text(encoding="utf-8").splitlines()
        in_word = False
        word_indent = -1
        for ln, raw in enumerate(lines, 1):
            s = raw.lstrip("\t ")
            indent = len(raw) - len(s)
            if not s or s.startswith("#"):
                continue
            if in_word and indent <= word_indent:
                in_word = False
            if s == "word" or s.startswith("word "):
                in_word = True
                word_indent = indent
                continue

            if cjk_re.search(s) and trad_re.search(s):
                chars = sorted(set(trad_re.findall(s)))
                findings["traditional_variant_glyphs"].append(f"{rel}:{ln} {chars}: {s[:90]}")

            if in_word:
                continue
            if s.count("\u201c") != s.count("\u201d"):
                findings["unpaired_double_quotes"].append(
                    f"{rel}:{ln} (open={s.count(chr(0x201c))}, close={s.count(chr(0x201d))}): {s[:95]}"
                )
            if s.count("\u2018") != s.count("\u2019"):
                findings["unpaired_single_quotes"].append(
                    f"{rel}:{ln} (open={s.count(chr(0x2018))}, close={s.count(chr(0x2019))}): {s[:95]}"
                )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit 《沧茫星穹》 localization quality and compliance.")
    parser.add_argument("--skip-structure", action="store_true", help="Skip verify_zh_data.py and inject_hardcoded.py")
    parser.add_argument("--limit", type=int, default=15, help="Max sample lines printed per category")
    args = parser.parse_args()

    total_issues = 0

    if not args.skip_structure:
        struct_errs = run_structural_checks()
        print(f"[1. Structure & Hardcoded] {len(struct_errs)} issue(s)")
        for e in struct_errs[:args.limit]:
            print("  -", e)
        total_issues += len(struct_errs)

    title_errs = check_game_title()
    print(f"[2. Game Title (沧茫星穹)] {len(title_errs)} issue(s)")
    for e in title_errs[:args.limit]:
        print("  -", e)
    total_issues += len(title_errs)

    comp_hits = check_rules(COMPLIANCE_RULES, apply_whitelist=True)
    comp_total = sum(len(v) for v in comp_hits.values())
    print(f"[3. Domestic Compliance] {comp_total} issue(s)")
    for cat, items in sorted(comp_hits.items()):
        print(f"  * {cat}: {len(items)}")
        for e in items[:args.limit]:
            print("    -", e)
    total_issues += comp_total

    style_hits = check_rules(STYLE_RULES, apply_whitelist=False)
    style_total = sum(len(v) for v in style_hits.values())
    print(f"[4. Liu Cixin Style & Terms] {style_total} issue(s)")
    for cat, items in sorted(style_hits.items()):
        print(f"  * {cat}: {len(items)}")
        for e in items[:args.limit]:
            print("    -", e)
    total_issues += style_total

    punct_hits = check_quotes_and_glyphs()
    punct_total = sum(len(v) for v in punct_hits.values())
    print(f"[5. Quotes & Variant Glyphs] {punct_total} issue(s)")
    for cat, items in sorted(punct_hits.items()):
        print(f"  * {cat}: {len(items)}")
        for e in items[:args.limit]:
            print("    -", e)
    total_issues += punct_total

    print(f"\nTOTAL AUDIT ISSUES: {total_issues}")
    return 1 if total_issues > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())

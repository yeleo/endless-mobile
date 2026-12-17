#!/usr/bin/env python3
"""Structured text extraction & zero-token l10n leak / C++ hardcode audit.

Outputs:
  - ../state/l10n_catalog.json
  - ../state/l10n_leaks_report.md
  - ../state/l10n_actionable_summary.json
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
ZH_DATA_DIR = REPO_ROOT / "localization" / "zh_data"
ZH_UI_DIR = REPO_ROOT / "localization" / "zh_ui"
GLOSSARY_PATH = REPO_ROOT / "localization" / "glossary.json"
HARDCODED_ZH_PATH = REPO_ROOT / "localization" / "hardcoded_zh.json"
SOURCE_DIR = REPO_ROOT / "source"
STATE_DIR = REPO_ROOT.parent / "state"

CATALOG_OUT = STATE_DIR / "l10n_catalog.json"
REPORT_OUT = STATE_DIR / "l10n_leaks_report.md"
SUMMARY_OUT = STATE_DIR / "l10n_actionable_summary.json"

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ASCII_WORD_RE = re.compile(r"\b[A-Za-z]{2,}\b")
PLACEHOLDER_RE = re.compile(r"<[^>]+>")
KEYBIND_RE = re.compile(r"\[_?[A-Za-z0-9]+\]")
UNEXPANDED_VAR_RE = re.compile(r"\$\{[^}]*\}")

# English compliance / sensitive words to audit in localized files
COMPLIANCE_EN_WORDS = [
    "drugs", "drug", "contraband", "narcotics", "cocaine", "heroin",
    "meth", "opium", "cannabis", "marijuana", "gambling", "casino",
    "slavery", "slave", "brothel", "prostitute",
]
COMPLIANCE_EN_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in COMPLIANCE_EN_WORDS) + r")\b",
    re.IGNORECASE,
)

# Common English mission/UI prefixes that indicate half-translated strings
PARTIAL_EN_PREFIX_RE = re.compile(
    r"^\s*(Transport|Deliver|Carry|Bring|Escort|Destroy|Scan|Visit|Go to|Return to|"
    r"Find|Deliver|Take|Help|Assist|Defeat|Capture|Investigate|Explore|Survey|"
    r"You |The |A |An |This |There |When |If |As )",
    re.IGNORECASE,
)

STANDARD_COMMODITIES = {
    "random", "Food", "Clothing", "Metal", "Plastic", "Equipment",
    "Medical", "Industrial", "Electronics", "Heavy Metals", "Luxury Goods",
}

L1_FILES = {
    "interfaces.txt", "help.txt", "tips.txt", "commodities.txt",
    "starts.txt", "landing messages.txt", "ratings.txt", "tooltips.txt",
    "governments.txt", "map.txt",
}

L1_KEYS = {
    "name", "display name", "plural", "title", "label",
    "action", "confirm", "blocked", "fail", "clearance",
}


def tokenize_line(line: str) -> tuple[int, list[str], str | None]:
    """Tokenize one Endless Sky DataFile line into (indent, tokens, error)."""
    s = line.lstrip("\t ")
    indent = len(line) - len(s)
    if not s or s.startswith("#"):
        return indent, [], None

    tokens: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "#":
            break
        if ch in ('"', "`"):
            q = ch
            i += 1
            buf = []
            closed = False
            while i < n:
                c = s[i]
                if c == q:
                    closed = True
                    i += 1
                    break
                buf.append(c)
                i += 1
            if not closed:
                return indent, tokens, f"Unclosed {q} quote"
            tokens.append("".join(buf))
        else:
            j = i
            while j < n and not s[j].isspace():
                j += 1
            tokens.append(s[i:j])
            i = j
    return indent, tokens, None


def extract_visible_nodes(path: Path, rel_posix: str) -> list[dict[str, Any]]:
    """Parse a DataFile and extract player-visible text nodes with exact line numbers."""
    entries: list[dict[str, Any]] = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    # Track block state via indentation
    cur_root = ""
    cur_root_id = ""
    mission_info: dict[str, Any] | None = None

    in_translatable_block = False
    translatable_indent = -1
    translatable_key = ""

    in_word_block = False
    word_indent = -1

    in_conv_block = False
    conv_indent = -1

    in_cargo_items = False
    allow_comm = rel_posix in (
        "commodities.txt",
        "remnant/remnant commodities.txt",
        "human/free worlds war jobs.txt",
        "avgi/avgi.txt",
        "coalition/coalition.txt",
        "successors/successors.txt",
    )

    path_occ: Counter[str] = Counter()

    def flush_mission() -> None:
        nonlocal mission_info
        if mission_info is not None and not mission_info["has_name"]:
            # Engine falls back to displaying the English mission ID when `name` is absent
            m_id = mission_info["id"]
            npath = f"mission:{m_id}/name[fallback]"
            entries.append({
                "node_path": npath,
                "line": mission_info["line"],
                "root": "mission",
                "field": "name",
                "is_fallback_name": True,
                "text": m_id,
            })
        mission_info = None

    def add_entry(node_base: str, line_no: int, field: str, text: str) -> None:
        if not text:
            return
        idx = path_occ[node_base]
        path_occ[node_base] += 1
        npath = node_base if idx == 0 else f"{node_base}#{idx}"
        entries.append({
            "node_path": npath,
            "line": line_no,
            "root": cur_root,
            "field": field,
            "is_fallback_name": False,
            "text": text,
        })

    for line_no, raw in enumerate(lines, 1):
        indent, toks, err = tokenize_line(raw)
        if err or not toks:
            continue

        if indent <= translatable_indent:
            in_translatable_block = False
            translatable_indent = -1
            translatable_key = ""
        if indent <= word_indent:
            in_word_block = False
            word_indent = -1
        if indent <= conv_indent:
            in_conv_block = False
            conv_indent = -1

        head = toks[0]

        if indent == 0:
            flush_mission()
            in_cargo_items = False
            cur_root = head
            cur_root_id = toks[1] if len(toks) > 1 else ""
            if cur_root == "mission" and cur_root_id:
                mission_info = {
                    "id": cur_root_id,
                    "line": line_no,
                    "has_name": False,
                }
            if cur_root in ("conversation", "news", "phrase"):
                in_conv_block = True
                conv_indent = 0
            continue

        root_prefix = f"{cur_root}:{cur_root_id}" if cur_root_id else cur_root

        # Commodities
        if cur_root == "trade" and head == "commodity":
            in_cargo_items = True
            if len(toks) >= 2:
                add_entry(f"{root_prefix}/commodity:{toks[1]}", line_no, "commodity", toks[1])
            continue
        if in_cargo_items and allow_comm and indent >= 2 and len(toks) == 1:
            add_entry(f"{root_prefix}/commodity_item", line_no, "commodity_item", toks[0])
            continue

        # Nested conversation / dialog block headers
        if head in ("conversation", "dialog") and len(toks) == 1:
            in_conv_block = True
            conv_indent = indent
            continue

        if in_conv_block:
            if in_word_block:
                add_entry(f"{root_prefix}/{translatable_key or 'word'}", line_no, translatable_key or "word", " ".join(toks))
                continue
            if head in ("label", "goto", "branch", "scene", "action", "apply", "condition",
                        "has", "not", "set", "clear", "event", "give", "take", "fail", "name"):
                # Inside conversation, these are control-flow ops (not player-visible prose)
                continue
            if head in ("word", "sentence") and len(toks) == 1:
                in_translatable_block = True
                translatable_indent = indent
                translatable_key = head
                in_word_block = True
                word_indent = indent
                continue
            if head in ("word", "sentence", "choice"):
                in_translatable_block = True
                translatable_indent = indent
                translatable_key = head
                if len(toks) >= 2:
                    add_entry(f"{root_prefix}/{head}", line_no, head, " ".join(toks[1:]))
                continue
            if head == "log":
                in_translatable_block = True
                translatable_indent = indent
                translatable_key = "log"
                if len(toks) >= 4:
                    add_entry(f"{root_prefix}/log", line_no, "log", " ".join(toks[3:]))
                elif len(toks) == 2:
                    add_entry(f"{root_prefix}/log", line_no, "log", toks[1])
                continue
            if in_translatable_block or len(toks) == 1:
                fld = translatable_key or "dialog"
                add_entry(f"{root_prefix}/{fld}", line_no, fld, " ".join(toks))
                continue

        # Interface / UI labels, titles, buttons
        if cur_root == "interface" and head in ("label", "title", "button"):
            if len(toks) >= 2:
                add_entry(f"{root_prefix}/{head}", line_no, head, toks[1])
            continue

        # Standard prose keys
        if head in ("description", "spaceport", "dialog", "fail", "blocked", "plural", "display name", "text", "title"):
            if len(toks) >= 2 and not (head in ("description", "spaceport", "dialog") and toks[1] == "phrase"):
                add_entry(f"{root_prefix}/{head}", line_no, head, " ".join(toks[1:]))
            if head in ("description", "spaceport", "dialog") and (len(toks) == 1 or toks[1] != "phrase"):
                in_translatable_block = True
                translatable_indent = indent
                translatable_key = head
            continue

        if head == "clearance":
            if toks != ["clearance", "auto"] and len(toks) >= 2:
                add_entry(f"{root_prefix}/clearance", line_no, "clearance", " ".join(toks[1:]))
            continue

        if head == "name" and cur_root in ("mission", "start"):
            if cur_root == "mission" and mission_info is not None:
                mission_info["has_name"] = True
            if len(toks) >= 2:
                add_entry(f"{root_prefix}/name", line_no, "name", " ".join(toks[1:]))
            continue

        if head == "cargo" and len(toks) >= 3:
            if toks[1] not in STANDARD_COMMODITIES:
                add_entry(f"{root_prefix}/cargo", line_no, "cargo", toks[1])
            continue

        if head == "illegal" and len(toks) >= 3:
            add_entry(f"{root_prefix}/illegal", line_no, "illegal", " ".join(toks[2:]))
            continue

        if head == "log":
            in_translatable_block = True
            translatable_indent = indent
            translatable_key = "log"
            if len(toks) >= 4:
                add_entry(f"{root_prefix}/log", line_no, "log", " ".join(toks[3:]))
            elif len(toks) == 2:
                add_entry(f"{root_prefix}/log", line_no, "log", toks[1])
            continue

        if head.startswith("<") and head.endswith(">") and len(toks) >= 2:
            add_entry(f"{root_prefix}/sub:{head}", line_no, "sub", " ".join(toks[1:]))
            continue

        if head in ("word", "sentence"):
            in_translatable_block = True
            translatable_indent = indent
            translatable_key = head
            if len(toks) >= 2:
                add_entry(f"{root_prefix}/{head}", line_no, head, " ".join(toks[1:]))
            continue

        if in_translatable_block:
            fld = translatable_key or "text"
            add_entry(f"{root_prefix}/{fld}", line_no, fld, " ".join(toks))
            continue

    flush_mission()
    return entries


def classify_tier(rel_posix: str, root: str, field: str) -> str:
    """Classify an entry into L1 (core UI/items), L2 (missions/story), or L3 (ambient/alien)."""
    fname = rel_posix.split("/")[-1]
    if rel_posix in L1_FILES or fname in L1_FILES:
        return "L1"
    if root in ("interface", "start", "trade", "tip"):
        return "L1"
    if field in L1_KEYS:
        return "L1"
    if root in ("ship", "outfit", "planet", "system") and field in ("description", "spaceport", "display name", "plural"):
        return "L1" if root in ("ship", "outfit") else "L2"
    if root in ("news", "phrase", "person"):
        return "L3"
    if rel_posix.startswith("human/") or "/" not in rel_posix:
        return "L2"
    return "L3"


def classify_status(en: str, zh: str) -> str:
    """Classify translation status as untranslated, partial_en, or translated."""
    if not zh or not zh.strip():
        return "untranslated"
    if zh.strip() == en.strip():
        # Pure numbers or symbols (e.g., "100") don't need translation, but if it has ASCII letters it's untranslated
        if ASCII_WORD_RE.search(en):
            return "untranslated"
        return "translated"

    has_cjk = bool(CJK_RE.search(zh))
    if not has_cjk:
        if ASCII_WORD_RE.search(zh):
            return "untranslated"
        return "translated"

    # Strip <placeholders> and [_X] keybinds before checking for leftover English prose
    cleaned = PLACEHOLDER_RE.sub(" ", zh)
    cleaned = KEYBIND_RE.sub(" ", cleaned)
    if PARTIAL_EN_PREFIX_RE.search(cleaned):
        return "partial_en"
    # Check for multi-word English phrases (3+ consecutive ASCII words) left inside Chinese text
    if re.search(r"\b[A-Za-z]{2,}\s+[A-Za-z]{2,}\s+[A-Za-z]{2,}\b", cleaned):
        return "partial_en"
    return "translated"


def build_catalog() -> tuple[list[dict[str, Any]], Counter]:
    """Extract all player-visible text from data/ and pair with localization/zh_data/."""
    en_files = sorted(DATA_DIR.rglob("*.txt"))
    catalog: list[dict[str, Any]] = []
    tier_counts: Counter = Counter()

    for en_path in en_files:
        rel_posix = en_path.relative_to(DATA_DIR).as_posix()
        zh_path = ZH_DATA_DIR / rel_posix

        en_nodes = extract_visible_nodes(en_path, rel_posix)
        if not en_nodes:
            continue

        zh_by_path: dict[str, str] = {}
        zh_line_by_path: dict[str, int] = {}
        if zh_path.is_file():
            zh_nodes = extract_visible_nodes(zh_path, rel_posix)
            for zn in zh_nodes:
                zh_by_path[zn["node_path"]] = zn["text"]
                zh_line_by_path[zn["node_path"]] = zn["line"]

        for en_node in en_nodes:
            npath = en_node["node_path"]
            en_text = en_node["text"]
            zh_text = zh_by_path.get(npath, "")
            tier = classify_tier(rel_posix, en_node["root"], en_node["field"])
            status = classify_status(en_text, zh_text)
            tier_counts[tier] += 1

            catalog.append({
                "file": rel_posix,
                "node_path": npath,
                "line": en_node["line"],
                "zh_line": zh_line_by_path.get(npath),
                "en": en_text,
                "en_sha256": hashlib.sha256(en_text.encode("utf-8")).hexdigest(),
                "zh": zh_text,
                "tier": tier,
                "status": status,
            })

    return catalog, tier_counts


def audit_compliance_and_vars(banned_patterns: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Scan zh_data/, zh_ui/, and hardcoded_zh.json for banned terms and unexpanded ${...}."""
    hits: dict[str, list[dict[str, Any]]] = {
        "compliance_en": [],
        "banned_zh": [],
        "unexpanded_var": [],
    }

    scan_roots: list[tuple[Path, str]] = []
    if ZH_DATA_DIR.is_dir():
        for p in sorted(ZH_DATA_DIR.rglob("*.txt")):
            scan_roots.append((p, f"localization/zh_data/{p.relative_to(ZH_DATA_DIR).as_posix()}"))
    if ZH_UI_DIR.is_dir():
        for p in sorted(ZH_UI_DIR.rglob("*.txt")):
            scan_roots.append((p, f"localization/zh_ui/{p.relative_to(ZH_UI_DIR).as_posix()}"))

    for path, label in scan_roots:
        for line_no, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for m in COMPLIANCE_EN_RE.finditer(raw):
                hits["compliance_en"].append({
                    "file": label, "line": line_no, "term": m.group(0), "snippet": stripped[:120]
                })
            for pat in banned_patterns:
                if pat in raw:
                    hits["banned_zh"].append({
                        "file": label, "line": line_no, "term": pat, "snippet": stripped[:120]
                    })
            for m in UNEXPANDED_VAR_RE.finditer(raw):
                hits["unexpanded_var"].append({
                    "file": label, "line": line_no, "term": m.group(0), "snippet": stripped[:120]
                })

    if HARDCODED_ZH_PATH.is_file():
        hc = json.loads(HARDCODED_ZH_PATH.read_text(encoding="utf-8"))
        for idx, entry in enumerate(hc.get("entries", []), 1):
            zh_val = entry.get("zh", "")
            for m in COMPLIANCE_EN_RE.finditer(zh_val):
                hits["compliance_en"].append({
                    "file": f"localization/hardcoded_zh.json ({entry.get('file')})",
                    "line": idx,
                    "term": m.group(0),
                    "snippet": zh_val.strip()[:120],
                })
            for pat in banned_patterns:
                if pat in zh_val:
                    hits["banned_zh"].append({
                        "file": f"localization/hardcoded_zh.json ({entry.get('file')})",
                        "line": idx,
                        "term": pat,
                        "snippet": zh_val.strip()[:120],
                    })
            for m in UNEXPANDED_VAR_RE.finditer(zh_val):
                hits["unexpanded_var"].append({
                    "file": f"localization/hardcoded_zh.json ({entry.get('file')})",
                    "line": idx,
                    "term": m.group(0),
                    "snippet": zh_val.strip()[:120],
                })

    return hits


UI_LINE_HINT_RE = re.compile(
    r"(Draw|Messages::Add|Dialog|SetString|SetText|Label|Title|emplace_back|push_back|"
    r"Info|Status|Warning|Error|Tooltip|WrappedText|table\.|Information|Format::)"
)
NON_UI_LINE_RE = re.compile(
    r"(^\s*#|Token\(|HasCondition|GetCondition|SetCondition|Audio::|SpriteSet::|"
    r"Shader|OpenGL|GL_|gl[A-Z]|SDL_|DataNode|DataWriter|\.png|\.jpg|\.wav|\.mp3)"
)
CPP_STR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


def audit_cpp_hardcoded() -> tuple[int, list[tuple[str, int]], list[tuple[str, int, list[str]]]]:
    """Audit hardcoded_zh.json distribution and uncovered UI string literals in source/."""
    hc_entries = []
    covered_lines_by_file: dict[str, set[str]] = defaultdict(set)
    hc_file_counts: Counter = Counter()

    if HARDCODED_ZH_PATH.is_file():
        hc = json.loads(HARDCODED_ZH_PATH.read_text(encoding="utf-8"))
        hc_entries = hc.get("entries", [])
        for entry in hc_entries:
            f = entry.get("file", "")
            hc_file_counts[f] += 1
            covered_lines_by_file[f].add(entry.get("line", "").strip())

    literal_counts: Counter = Counter()
    literal_locs: dict[str, list[str]] = defaultdict(list)

    if SOURCE_DIR.is_dir():
        src_files = sorted(
            p for p in SOURCE_DIR.rglob("*")
            if p.suffix in (".cpp", ".h", ".hpp")
        )
        for p in src_files:
            rel = f"source/{p.relative_to(SOURCE_DIR).as_posix()}"
            covered = covered_lines_by_file.get(rel, set())
            for line_no, raw in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                stripped = raw.strip()
                if not stripped or stripped in covered:
                    continue
                if "CjkDisplay::Label" in raw or "CjkDisplay::" in raw:
                    continue
                if NON_UI_LINE_RE.search(raw):
                    continue
                if not UI_LINE_HINT_RE.search(raw):
                    continue
                for m in CPP_STR_RE.finditer(raw):
                    lit = m.group(1)
                    if len(lit) < 3 or "/" in lit or "\\" in lit:
                        continue
                    if not re.search(r"[A-Za-z]{2,}", lit):
                        continue
                    # Skip likely internal keys (all_snake_case without spaces and no uppercase)
                    if "_" in lit and " " not in lit and lit.islower():
                        continue
                    literal_counts[lit] += 1
                    if len(literal_locs[lit]) < 5:
                        literal_locs[lit].append(f"{rel}:{line_no}")

    top_literals = [
        (lit, cnt, literal_locs[lit])
        for lit, cnt in literal_counts.most_common(40)
    ]
    return len(hc_entries), hc_file_counts.most_common(10), top_literals


def write_report(
    catalog: list[dict[str, Any]],
    tier_counts: Counter,
    compliance_hits: dict[str, list[dict[str, Any]]],
    hc_total: int,
    hc_top10: list[tuple[str, int]],
    cpp_top_literals: list[tuple[str, int, list[str]]],
) -> tuple[int, list[tuple[str, int]]]:
    """Write state/l10n_leaks_report.md and return (leak_total, top10_leak_files)."""
    leaks = [r for r in catalog if r["status"] in ("untranslated", "partial_en")]
    leaks_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in leaks:
        leaks_by_file[r["file"]].append(r)

    top10_leak_files = sorted(
        ((f, len(items)) for f, items in leaks_by_file.items()),
        key=lambda x: (-x[1], x[0]),
    )[:10]

    lines: list[str] = [
        "# Endless Sky Mobile 中文文本漏翻与隐患审计报告",
        "",
        "## 1. 抽取总览",
        f"- 总玩家可见条目: **{len(catalog)}**",
        f"- Tier 分布: L1={tier_counts['L1']}, L2={tier_counts['L2']}, L3={tier_counts['L3']}",
        f"- 已翻译 (`translated`): **{sum(1 for r in catalog if r['status'] == 'translated')}**",
        f"- 未翻译 (`untranslated`): **{sum(1 for r in catalog if r['status'] == 'untranslated')}**",
        f"- 半中半英 (`partial_en`): **{sum(1 for r in catalog if r['status'] == 'partial_en')}**",
        f"- 漏翻总计: **{len(leaks)}** (涉及 {len(leaks_by_file)} 个文件)",
        "",
        "### 漏翻 Top 10 文件",
        "| 文件 | 漏翻条数 |",
        "|---|---:|",
    ]
    for f, cnt in top10_leak_files:
        lines.append(f"| `{f}` | {cnt} |")

    lines.extend([
        "",
        "## 2. 合规与变量残留复扫",
        f"- 英文合规敏感词命中 (`drugs`/`contraband` 等): **{len(compliance_hits['compliance_en'])}**",
        f"- 中文术语表禁用词命中 (`banned_patterns`): **{len(compliance_hits['banned_zh'])}**",
        f"- 未展开变量命中 (`${{...}}`): **{len(compliance_hits['unexpanded_var'])}**",
        "",
    ])

    for key, title in (
        ("compliance_en", "### 2.1 英文合规敏感词明细"),
        ("banned_zh", "### 2.2 中文禁用词明细"),
        ("unexpanded_var", "### 2.3 未展开变量明细"),
    ):
        items = compliance_hits[key]
        lines.append(title)
        if not items:
            lines.append("- 无命中。")
        else:
            for it in items[:200]:
                lines.append(f"- `{it['file']}:{it['line']}` [`{it['term']}`]: `{it['snippet']}`")
            if len(items) > 200:
                lines.append(f"- ... 其余 {len(items) - 200} 条已省略。")
        lines.append("")

    lines.extend([
        "## 3. 可见文本漏翻清单（按文件分组）",
        "",
    ])
    for f in sorted(leaks_by_file.keys()):
        items = leaks_by_file[f]
        lines.append(f"### `{f}` ({len(items)} 条)")
        for it in items:
            en_preview = it["en"].replace("\n", " ")[:80]
            zh_preview = it["zh"].replace("\n", " ")[:80] if it["zh"] else "<EMPTY>"
            lines.append(
                f"- L{it['line']} [{it['tier']}][{it['status']}] `{it['node_path']}` | EN: `{en_preview}` | ZH: `{zh_preview}`"
            )
        lines.append("")

    lines.extend([
        "## 4. C++ 硬编码普查与 `hardcoded_zh.json` 分布",
        f"- `hardcoded_zh.json` 规则总数: **{hc_total}**",
        "",
        "### 4.1 `hardcoded_zh.json` 按文件分布 Top 10",
        "| 文件 | 规则数 |",
        "|---|---:|",
    ])
    for f, cnt in hc_top10:
        lines.append(f"| `{f}` | {cnt} |")

    lines.extend([
        "",
        "### 4.2 `source/` 中未覆盖的高频疑似 UI 英文字符串 Top 40",
        "| 字符串字面量 | 出现次数 | 示例位置 |",
        "|---|---:|---|",
    ])
    for lit, cnt, locs in cpp_top_literals:
        safe_lit = lit.replace("|", "\\|")[:60]
        loc_str = ", ".join(f"`{l}`" for l in locs[:3])
        lines.append(f"| `{safe_lit}` | {cnt} | {loc_str} |")

    REPORT_OUT.write_text("\n".join(lines), encoding="utf-8")
    return len(leaks), top10_leak_files


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    glossary = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    banned_patterns = [
        p for p in glossary.get("style_rules", {}).get("banned_patterns", [])
        if "(" not in p
    ]

    catalog, tier_counts = build_catalog()
    CATALOG_OUT.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    compliance_hits = audit_compliance_and_vars(banned_patterns)
    hc_total, hc_top10, cpp_top_literals = audit_cpp_hardcoded()
    leak_total, top10_leak_files = write_report(
        catalog, tier_counts, compliance_hits, hc_total, hc_top10, cpp_top_literals
    )

    print(f"Catalog: {len(catalog)} entries (L1={tier_counts['L1']}, L2={tier_counts['L2']}, L3={tier_counts['L3']})")
    print(f"Leaks: {leak_total} entries")
    print(f"Top10 leak files: {top10_leak_files}")
    print(
        f"Compliance/Vars: compliance_en={len(compliance_hits['compliance_en'])}, "
        f"banned_zh={len(compliance_hits['banned_zh'])}, "
        f"unexpanded_var={len(compliance_hits['unexpanded_var'])}"
    )
    print(f"Hardcoded_zh: {hc_total} entries, top10={hc_top10}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

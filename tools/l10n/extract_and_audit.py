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

DATAFILE_CONTROL_KEYWORDS = {
    "decline", "accept", "defer", "launch", "die", "flee", "depart",
    "split", "phrase", "replace", "or", "to display", "to offer",
    "to complete", "to fail", "on offer", "on accept", "on complete",
    "on fail", "on enter", "on visit", "on daily", "location", "message",
}

CONV_CONTROL_KEYWORDS = {
    "label", "goto", "branch", "scene", "action", "apply", "condition",
    "has", "not", "set", "clear", "event", "give", "take", "fail", "name",
    "accept", "decline", "defer", "launch", "flee", "depart", "die",
}

INTERFACE_KEYBIND_WORDS = {
    "Return", "Escape", "Space", "Tab", "Backspace", "Delete",
    "Up", "Down", "Left", "Right", "Page Up", "Page Down", "Home", "End",
}

ROMAN_NUMERAL_RE = re.compile(
    r"^(?=[MDCLXVI]+$)M{0,4}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$"
)
MODEL_CODE_RE = re.compile(r"^[A-Za-z]{0,4}[-_]?\d+[A-Za-z0-9._-]*$|^[A-Z]{1,4}-\d+[A-Za-z0-9-]*$")
UNIT_ABBR_SET = {
    "km", "m/s", "kg", "MW", "GW", "kW", "kJ", "MJ", "HP", "XP",
    "FPS", "CPU", "GPU", "MEM", "RAM", "HUD", "UI", "API", "ID",
    "OK", "N/A", "ETA", "vs", "etc",
}
PUNCT_ONLY_RE = re.compile(r"^[\s.,!?:;\-–—'\"()\[\]/\\+*#]+$")
ALIEN_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'-]{1,28}[!.?]?$")
ALIEN_PATH_PREFIXES = (
    "korath/", "kahet/", "gegno/", "bunrodea/", "successors/",
    "coalition/", "hai/", "wanderer/", "pug/", "quarg/",
    "remnant/", "avgi/", "sheragi/", "drak/", "rulei/", "whisper/",
)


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
    mission_entry_indices: list[int] = []

    def flush_mission() -> None:
        nonlocal mission_info
        if mission_info is not None:
            inv = mission_info["invisible"]
            has_prose = mission_info["has_desc_or_dialog"]
            if not mission_info["has_name"] and not inv:
                # Engine falls back to displaying the English mission ID when `name` is absent
                m_id = mission_info["id"]
                npath = f"mission:{m_id}/name[fallback]"
                mission_entry_indices.append(len(entries))
                entries.append({
                    "node_path": npath,
                    "line": mission_info["line"],
                    "root": "mission",
                    "field": "name",
                    "is_fallback_name": True,
                    "text": m_id,
                })
            if inv and mission_entry_indices:
                start_idx = mission_entry_indices[0]
                entries[start_idx:] = [e for e in entries[start_idx:] if e["field"] != "name"]
                mission_entry_indices[:] = list(range(start_idx, len(entries)))
            for idx in mission_entry_indices:
                entries[idx]["mission_invisible"] = inv
                entries[idx]["mission_has_prose"] = has_prose
            mission_entry_indices.clear()
        mission_info = None

    def add_entry(node_base: str, line_no: int, field: str, text: str) -> None:
        if text is None:
            return
        idx = path_occ[node_base]
        path_occ[node_base] += 1
        npath = node_base if idx == 0 else f"{node_base}#{idx}"
        if cur_root == "mission" and mission_info is not None:
            mission_entry_indices.append(len(entries))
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
                    "invisible": False,
                    "has_desc_or_dialog": False,
                }
            if cur_root in ("conversation", "news", "phrase"):
                in_conv_block = True
                conv_indent = 0
            continue

        root_prefix = f"{cur_root}:{cur_root_id}" if cur_root_id else cur_root

        if cur_root == "mission" and mission_info is not None:
            if head == "invisible":
                mission_info["invisible"] = True
            elif head in ("description", "dialog"):
                mission_info["has_desc_or_dialog"] = True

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
                if cur_root in ("phrase", "news") and len(toks) >= 2 and toks[-1].isdigit():
                    add_entry(f"{root_prefix}/{translatable_key or 'word'}", line_no, translatable_key or "word", " ".join(toks[:-1]))
                else:
                    add_entry(f"{root_prefix}/{translatable_key or 'word'}", line_no, translatable_key or "word", " ".join(toks))
                continue
            if head in CONV_CONTROL_KEYWORDS:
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
        if head in ("description", "spaceport", "dialog", "blocked", "plural", "display name", "text", "title"):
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
            is_fb = en_node.get("is_fallback_name", False)
            match_path = npath
            if is_fb and npath not in zh_by_path:
                alt_path = npath[:-len("[fallback]")]
                if alt_path in zh_by_path:
                    match_path = alt_path
            zh_text = zh_by_path.get(match_path, "")
            tier = classify_tier(rel_posix, en_node["root"], en_node["field"])
            status = classify_status(en_text, zh_text)
            tier_counts[tier] += 1

            catalog.append({
                "file": rel_posix,
                "node_path": npath,
                "line": en_node["line"],
                "zh_line": zh_line_by_path.get(match_path),
                "root": en_node["root"],
                "field": en_node["field"],
                "is_fallback_name": is_fb,
                "mission_invisible": en_node.get("mission_invisible", False),
                "mission_has_prose": en_node.get("mission_has_prose", False),
                "en": en_text,
                "en_sha256": hashlib.sha256(en_text.encode("utf-8")).hexdigest(),
                "zh": zh_text,
                "tier": tier,
                "status": status,
            })

    return catalog, tier_counts


def triage_leak(entry: dict[str, Any]) -> tuple[bool, str]:
    """Classify a leak entry into (is_actionable, category_or_fp_reason)."""
    en = entry["en"].strip()
    rel = entry["file"]
    root = entry.get("root", "")
    field = entry.get("field", "")
    is_fb = entry.get("is_fallback_name", False)
    m_inv = entry.get("mission_invisible", False)
    m_prose = entry.get("mission_has_prose", False)

    if not en or PUNCT_ONLY_RE.match(en):
        return False, "datafile_control_keyword"
    if en in DATAFILE_CONTROL_KEYWORDS:
        return False, "datafile_control_keyword"

    # Invisible background missions without description/dialog (or their fallback ID)
    if root == "mission" and m_inv and (not m_prose or is_fb):
        return False, "invisible_mission_no_prose"

    # interfaces.txt keybinds / layout / anchor keys
    if root == "interface":
        if field == "button" and (len(en) == 1 or en in INTERFACE_KEYBIND_WORDS):
            return False, "interface_layout_or_keybind"
        if field in ("anchor", "from", "to"):
            return False, "interface_layout_or_keybind"

    # Pure Roman numerals, model codes, or unit abbreviations
    if ROMAN_NUMERAL_RE.match(en) or MODEL_CODE_RE.match(en) or en in UNIT_ABBR_SET:
        return False, "roman_model_unit_code"

    # Alien untranslatable transliterated/onomatopoeic short words & procedural syllables
    is_alien_or_names = rel.startswith(ALIEN_PATH_PREFIXES) or rel.endswith("hails.txt") or rel.endswith("names.txt")
    if is_alien_or_names and field == "word" and len(en.split()) <= 2 and not CJK_RE.search(en):
        return False, "alien_untranslatable_word"
    if rel.startswith(ALIEN_PATH_PREFIXES) and rel.endswith("hails.txt") and ALIEN_WORD_RE.match(en):
        return False, "alien_untranslatable_word"

    # Actionable high-priority category 1: visible mission title
    if root == "mission" and field == "name" and not m_inv:
        return True, "visible_mission_title"

    return True, "other_visible_leak"


_SCRIPT_LINE_RE = re.compile(
    r"^\s*(mission|phrase|has|not|set|clear|goto|label|branch|event|give|take|fail|require|condition|"
    r"(?:dialog|description|spaceport)\s+phrase)\b"
)
_SCRIPT_OP_RE = re.compile(r"(\+\+|--|\s[<>!=]=?\s)")
_VALID_PHRASE_VAR_RE = re.compile(r"^\$\{[A-Za-z0-9 _'/-]+\}$")


def _classify_compliance_en(raw: str, match_start: int, match_end: int) -> tuple[bool, str]:
    """Return (is_real_visible_leak, reason)."""
    stripped = raw.strip()
    if _SCRIPT_LINE_RE.match(stripped) or _SCRIPT_OP_RE.search(stripped):
        return False, "internal_script_key"
    # Inside ${...} phrase reference
    before = raw[:match_start]
    after = raw[match_end:]
    if "${" in before and "}" in after and before.rfind("${") > before.rfind("}"):
        return False, "phrase_var_reference"
    # Standalone quoted phrase call like `"contraband"` or `"drugs"`
    if re.fullmatch(r'"[A-Za-z0-9 _-]+"(\s+\d+)?', stripped):
        return False, "standalone_phrase_call"
    return True, "real_visible_compliance_en"


def _classify_unexpanded_var(label: str, term: str) -> tuple[bool, str]:
    """Return (is_real_broken_var, reason)."""
    if not label.startswith("localization/zh_data/"):
        return True, "non_datafile_var"
    if _VALID_PHRASE_VAR_RE.match(term):
        return False, "valid_native_phrase_var"
    return True, "malformed_var"


def audit_compliance_and_vars(banned_patterns: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Scan zh_data/, zh_ui/, and hardcoded_zh.json for banned terms and unexpanded ${...}."""
    hits: dict[str, list[dict[str, Any]]] = {
        "compliance_en": [],
        "compliance_en_fp": [],
        "banned_zh": [],
        "unexpanded_var": [],
        "unexpanded_var_fp": [],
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
                is_real, reason = _classify_compliance_en(raw, m.start(), m.end())
                bucket = "compliance_en" if is_real else "compliance_en_fp"
                hits[bucket].append({
                    "file": label, "line": line_no, "term": m.group(0),
                    "reason": reason, "snippet": stripped[:120],
                })
            for pat in banned_patterns:
                if pat in raw:
                    hits["banned_zh"].append({
                        "file": label, "line": line_no, "term": pat, "snippet": stripped[:120]
                    })
            for m in UNEXPANDED_VAR_RE.finditer(raw):
                is_real, reason = _classify_unexpanded_var(label, m.group(0))
                bucket = "unexpanded_var" if is_real else "unexpanded_var_fp"
                hits[bucket].append({
                    "file": label, "line": line_no, "term": m.group(0),
                    "reason": reason, "snippet": stripped[:120],
                })

    if HARDCODED_ZH_PATH.is_file():
        hc = json.loads(HARDCODED_ZH_PATH.read_text(encoding="utf-8"))
        for idx, entry in enumerate(hc.get("entries", []), 1):
            zh_val = entry.get("zh", "")
            hc_label = f"localization/hardcoded_zh.json ({entry.get('file')})"
            for m in COMPLIANCE_EN_RE.finditer(zh_val):
                hits["compliance_en"].append({
                    "file": hc_label, "line": idx, "term": m.group(0),
                    "reason": "real_visible_compliance_en", "snippet": zh_val.strip()[:120],
                })
            for pat in banned_patterns:
                if pat in zh_val:
                    hits["banned_zh"].append({
                        "file": hc_label, "line": idx, "term": pat, "snippet": zh_val.strip()[:120],
                    })
            for m in UNEXPANDED_VAR_RE.finditer(zh_val):
                hits["unexpanded_var"].append({
                    "file": hc_label, "line": idx, "term": m.group(0),
                    "reason": "non_datafile_var", "snippet": zh_val.strip()[:120],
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
) -> dict[str, Any]:
    """Write ../state/l10n_leaks_report.md and ../state/l10n_actionable_summary.json."""
    leaks = [r for r in catalog if r["status"] in ("untranslated", "partial_en")]

    visible_mission_titles: list[dict[str, Any]] = []
    other_visible_leaks: list[dict[str, Any]] = []
    fp_by_reason: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for r in leaks:
        is_act, cat = triage_leak(r)
        if is_act:
            if cat == "visible_mission_title":
                visible_mission_titles.append(r)
            else:
                other_visible_leaks.append(r)
        else:
            fp_by_reason[cat].append(r)

    other_tier_counts = Counter(r["tier"] for r in other_visible_leaks)
    other_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in other_visible_leaks:
        other_by_file[r["file"]].append(r)
    other_top10_files = sorted(
        ((f, len(items)) for f, items in other_by_file.items()),
        key=lambda x: (-x[1], x[0]),
    )[:10]

    vmt_fallback = sum(1 for r in visible_mission_titles if r.get("is_fallback_name"))
    vmt_untranslated = sum(
        1 for r in visible_mission_titles
        if not r.get("is_fallback_name") and r["status"] == "untranslated"
    )
    vmt_partial = sum(
        1 for r in visible_mission_titles
        if not r.get("is_fallback_name") and r["status"] == "partial_en"
    )
    vmt_by_file = Counter(r["file"] for r in visible_mission_titles).most_common(10)

    real_comp = compliance_hits["compliance_en"]
    fp_comp = compliance_hits["compliance_en_fp"]
    real_vars = compliance_hits["unexpanded_var"]
    fp_vars = compliance_hits["unexpanded_var_fp"]
    banned_zh = compliance_hits["banned_zh"]

    fp_total = sum(len(v) for v in fp_by_reason.values())
    actionable_total = len(visible_mission_titles) + len(other_visible_leaks)

    summary: dict[str, Any] = {
        "catalog_total": len(catalog),
        "raw_leaks_total": len(leaks),
        "actionable_text_leaks_total": actionable_total,
        "false_positive_text_leaks_total": fp_total,
        "high_priority_actionable": {
            "visible_mission_titles": {
                "total": len(visible_mission_titles),
                "missing_name_fallback": vmt_fallback,
                "untranslated_name": vmt_untranslated,
                "partial_en_name": vmt_partial,
                "top10_files": [{"file": f, "count": c} for f, c in vmt_by_file],
            },
            "real_compliance_en": {
                "total": len(real_comp),
                "filtered_false_positives": len(fp_comp),
                "items": real_comp,
            },
            "real_unexpanded_var": {
                "total": len(real_vars),
                "filtered_valid_native_phrase_vars": len(fp_vars),
                "items": real_vars,
            },
            "other_visible_leaks": {
                "total": len(other_visible_leaks),
                "by_tier": {
                    "L1": other_tier_counts["L1"],
                    "L2": other_tier_counts["L2"],
                    "L3": other_tier_counts["L3"],
                },
                "files_affected": len(other_by_file),
                "top10_files": [{"file": f, "count": c} for f, c in other_top10_files],
            },
        },
        "banned_zh_total": len(banned_zh),
        "false_positives_breakdown": {
            reason: len(items) for reason, items in sorted(fp_by_reason.items())
        },
        "false_positives_compliance_and_vars": {
            "compliance_internal_keys_or_refs": len(fp_comp),
            "valid_native_phrase_vars": len(fp_vars),
        },
    }
    SUMMARY_OUT.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines: list[str] = [
        "# Endless Sky Mobile 中文文本漏翻与隐患审计报告（分流版）",
        "",
        "## 1. 抽取与分流总览",
        f"- 总玩家可见条目: **{len(catalog)}** (L1={tier_counts['L1']}, L2={tier_counts['L2']}, L3={tier_counts['L3']})",
        f"- 已翻译 (`translated`): **{sum(1 for r in catalog if r['status'] == 'translated')}**",
        f"- 原始漏翻命中 (`untranslated` + `partial_en`): **{len(leaks)}**",
        f"- 分流后 **真实待修文本漏翻**: **{actionable_total}**（可见任务标题 {len(visible_mission_titles)} + 其余可见文本 {len(other_visible_leaks)}）",
        f"- 分流后 **疑似假阳性/无需翻译**: **{fp_total}**",
        "",
        "### 四类高优真实待修项总览",
        f"1. **可见任务标题漏翻**: **{len(visible_mission_titles)}** (缺失 `name` 回退英文 ID: {vmt_fallback}, 未翻译: {vmt_untranslated}, 半中半英: {vmt_partial})",
        f"2. **真实英文合规敏感词泄漏**: **{len(real_comp)}** (已剔除代码/内部键/phrase 引用假阳性 {len(fp_comp)} 条)",
        f"3. **真实未展开变量异常**: **{len(real_vars)}** (已剔除原生合法 `${{phrase}}` 语法 {len(fp_vars)} 条)",
        f"4. **其余真实玩家可见文本漏翻**: **{len(other_visible_leaks)}** (L1={other_tier_counts['L1']}, L2={other_tier_counts['L2']}, L3={other_tier_counts['L3']}, 涉及 {len(other_by_file)} 个文件)",
        f"- 中文术语表禁用词命中 (`banned_patterns`): **{len(banned_zh)}**",
        "",
        "---",
        "",
        "## 2. 真实待修清单（Actionable）",
        "",
        f"### 2.1 可见任务标题漏翻 ({len(visible_mission_titles)} 条)",
    ]
    if not visible_mission_titles:
        lines.append("- 无命中。")
    else:
        for it in visible_mission_titles[:300]:
            en_p = it["en"].replace("\n", " ")[:80]
            zh_p = it["zh"].replace("\n", " ")[:80] if it["zh"] else "<MISSING_NAME_FALLBACK>"
            lines.append(f"- `{it['file']}:L{it['line']}` [{it['tier']}][{it['status']}] `{it['node_path']}` | EN: `{en_p}` | ZH: `{zh_p}`")
        if len(visible_mission_titles) > 300:
            lines.append(f"- ... 其余 {len(visible_mission_titles) - 300} 条见 `l10n_catalog.json`。")
    lines.append("")

    lines.append(f"### 2.2 真实英文合规敏感词泄漏 ({len(real_comp)} 条)")
    if not real_comp:
        lines.append("- 无真实玩家可见泄漏。")
    else:
        for it in real_comp[:200]:
            lines.append(f"- `{it['file']}:{it['line']}` [`{it['term']}`]: `{it['snippet']}`")
    lines.append("")

    lines.append(f"### 2.3 真实未展开变量异常 ({len(real_vars)} 条)")
    if not real_vars:
        lines.append("- 无异常变量。")
    else:
        for it in real_vars[:200]:
            lines.append(f"- `{it['file']}:{it['line']}` [`{it['term']}`] ({it['reason']}): `{it['snippet']}`")
    lines.append("")

    if banned_zh:
        lines.append(f"### 2.3b 中文术语表禁用词命中 ({len(banned_zh)} 条)")
        for it in banned_zh[:100]:
            lines.append(f"- `{it['file']}:{it['line']}` [`{it['term']}`]: `{it['snippet']}`")
        lines.append("")

    lines.extend([
        f"### 2.4 其余真实玩家可见文本漏翻 ({len(other_visible_leaks)} 条)",
        f"- Tier 分布: L1={other_tier_counts['L1']}, L2={other_tier_counts['L2']}, L3={other_tier_counts['L3']}",
        "",
        "#### Top 10 文件",
        "| 文件 | 真实漏翻条数 |",
        "|---|---:|",
    ])
    for f, cnt in other_top10_files:
        lines.append(f"| `{f}` | {cnt} |")
    lines.append("")

    for f in sorted(other_by_file.keys()):
        items = other_by_file[f]
        lines.append(f"#### `{f}` ({len(items)} 条)")
        for it in items:
            en_preview = it["en"].replace("\n", " ")[:80]
            zh_preview = it["zh"].replace("\n", " ")[:80] if it["zh"] else "<EMPTY>"
            lines.append(
                f"- L{it['line']} [{it['tier']}][{it['status']}] `{it['node_path']}` | EN: `{en_preview}` | ZH: `{zh_preview}`"
            )
        lines.append("")

    lines.extend([
        "---",
        "",
        "## 3. 疑似假阳性 / 无需翻译（False Positives）",
        "| 类别 | 条数 | 说明 |",
        "|---|---:|---|",
        f"| `invisible_mission_no_prose` | {len(fp_by_reason['invisible_mission_no_prose'])} | 含 `invisible` 标记且无 `description`/`dialog` 的后台任务（含其回退 ID） |",
        f"| `datafile_control_keyword` | {len(fp_by_reason['datafile_control_keyword'])} | DataFile 流程控制关键字/标点空白（如 `accept`/`decline`/`to display`/`phrase`） |",
        f"| `interface_layout_or_keybind` | {len(fp_by_reason['interface_layout_or_keybind'])} | `interfaces.txt` 单键快捷键或布局/锚点键 |",
        f"| `roman_model_unit_code` | {len(fp_by_reason['roman_model_unit_code'])} | 纯罗马数字、型号代码或单位缩写 |",
        f"| `alien_untranslatable_word` | {len(fp_by_reason['alien_untranslatable_word'])} | 外星不可译音译/拟声短词或程序化词根 |",
        f"| `compliance_internal_key` | {len(fp_comp)} | 合规词命中但属于代码/条件键/`${{...}}` 引用 |",
        f"| `valid_native_phrase_var` | {len(fp_vars)} | `zh_data/` 中合法原生 `${{phrase}}` 替换语法 |",
        "",
    ])

    for reason in sorted(fp_by_reason.keys()):
        items = fp_by_reason[reason]
        lines.append(f"### 3.x `{reason}` ({len(items)} 条，仅展示前 30 条示例)")
        for it in items[:30]:
            en_p = it["en"].replace("\n", " ")[:60]
            lines.append(f"- `{it['file']}:L{it['line']}` `{it['node_path']}` | EN: `{en_p}`")
        lines.append("")

    lines.extend([
        "---",
        "",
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
    return summary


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
    summary = write_report(
        catalog, tier_counts, compliance_hits, hc_total, hc_top10, cpp_top_literals
    )

    hp = summary["high_priority_actionable"]
    print(f"Catalog: {summary['catalog_total']} entries (raw leaks={summary['raw_leaks_total']})")
    print(
        f"Actionable={summary['actionable_text_leaks_total']}, "
        f"FalsePositives={summary['false_positive_text_leaks_total']}"
    )
    print(f"1. Visible mission titles: {hp['visible_mission_titles']}")
    print(f"2. Real compliance_en: {hp['real_compliance_en']['total']} (fp={hp['real_compliance_en']['filtered_false_positives']})")
    print(f"3. Real unexpanded_var: {hp['real_unexpanded_var']['total']} (fp={hp['real_unexpanded_var']['filtered_valid_native_phrase_vars']})")
    print(f"4. Other visible leaks: {hp['other_visible_leaks']['total']} {hp['other_visible_leaks']['by_tier']}")
    print(f"   Top10: {hp['other_visible_leaks']['top10_files']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

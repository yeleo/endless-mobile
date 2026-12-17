#!/usr/bin/env python3
"""Structural, placeholder, and terminology verifier for Phase 3 data localization overlays."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"
ZH_DATA_DIR = REPO_ROOT / "localization" / "zh_data"
ZH_UI_DIR = REPO_ROOT / "localization" / "zh_ui"
GLOSSARY_PATH = REPO_ROOT / "localization" / "glossary.json"

IMMUTABLE_ROOT_KEYS = {
    "ship", "outfit", "planet", "system", "government", "minable",
    "mission", "person", "fleet", "event", "conversation", "phrase",
    "news", "start", "shipyard", "outfitter", "galaxy", "star", "effect",
    "hazard", "formation", "category", "gamerules preset", "trade",
}

TRANSLATABLE_KEYS = {
    "description", "spaceport", "dialog", "word", "sentence",
    "fail", "blocked", "name", "display name", "plural",
    "action", "confirm", "label", "text",
}

PLACEHOLDER_RE = re.compile(r"<[a-z0-9 _'-]+>")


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
                return indent, tokens, f"Unclosed {q} quote: {line!r}"
            tokens.append("".join(buf))
        else:
            j = i
            while j < n and not s[j].isspace():
                j += 1
            tokens.append(s[i:j])
            i = j
    return indent, tokens, None


def extract_records(path: Path) -> tuple[list[tuple[int, int, str, list[str]]], list[str]]:
    """Parse DataFile lines into (line_no, indent, root_key, tokens) and collect syntax errors."""
    records = []
    errors = []
    cur_root = ""
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        indent, toks, err = tokenize_line(raw)
        if err:
            errors.append(f"{path}:{line_no}: {err}")
            continue
        if not toks:
            continue
        if indent == 0:
            cur_root = toks[0]
        records.append((line_no, indent, cur_root, toks))
    return records, errors


def strip_non_translatable(records: list[tuple[int, int, str, list[str]]], path: Path,
                           allow_commodity_items: bool, banned: list[str]) -> tuple[list, Counter, list[str]]:
    """Return structural signature (excluding allowed prose tokens), placeholders, and errors."""
    sig = []
    placeholders: Counter[str] = Counter()
    errors: list[str] = []

    in_translatable_block = False
    translatable_indent = -1
    in_word_block = False
    word_indent = -1
    in_conv_block = False
    conv_indent = -1
    in_cargo_items = False

    for line_no, indent, root_key, toks in records:
        if indent <= translatable_indent:
            in_translatable_block = False
            translatable_indent = -1
        if indent <= word_indent:
            in_word_block = False
            word_indent = -1
        if indent <= conv_indent:
            in_conv_block = False
            conv_indent = -1

        head = toks[0]
        line_joined = " ".join(toks)

        for ph in PLACEHOLDER_RE.findall(line_joined):
            placeholders[ph] += 1

        for bad in banned:
            if bad in line_joined:
                errors.append(f"{path}:{line_no}: Banned term {bad!r} in {line_joined!r}")

        # Pure structural immutable roots keep exact header tokens.
        if indent == 0:
            in_cargo_items = False
            sig.append(("ROOT", toks[:2] if root_key in IMMUTABLE_ROOT_KEYS else toks))
            if root_key in ("conversation", "news", "phrase"):
                in_conv_block = True
                conv_indent = 0
            continue

        # Inside trade/commodity block (data/commodities.txt): keep top-level commodity names intact.
        if root_key == "trade" and head == "commodity":
            in_cargo_items = True
            sig.append(("COMMODITY", indent, toks))
            continue
        if in_cargo_items and allow_commodity_items and indent >= 2 and len(toks) == 1:
            # Individual item example under commodity ("acorns" -> "橡实")
            sig.append(("COMMODITY_ITEM", indent))
            continue

        # Nested conversation / dialog / phrase blocks inside missions, events, or persons
        if head in ("conversation", "dialog") and len(toks) == 1:
            in_conv_block = True
            conv_indent = indent
            sig.append(("CONV_HDR", indent, head))
            continue

        if in_conv_block:
            if in_word_block:
                sig.append(("TEXT_LINE", indent))
                continue
            if head in ("label", "goto", "branch", "scene", "action", "apply", "condition",
                        "has", "not", "set", "clear", "event", "give", "take", "fail", "name"):
                # Inside conversation: bare `name` takes 0 args; flow ops stay identical
                if head == "log":
                    sig.append(("LOG", indent, toks[: min(3, len(toks) - (1 if len(toks) > 2 else 0))]))
                else:
                    sig.append(("FLOW", indent, toks))
                continue
            if head in ("word", "sentence") and len(toks) == 1:
                sig.append(("PROSE_HDR", indent, head))
                in_translatable_block = True
                translatable_indent = indent
                in_word_block = True
                word_indent = indent
                continue
            if head in ("word", "sentence", "choice"):
                sig.append(("PROSE_HDR", indent, head))
                in_translatable_block = True
                translatable_indent = indent
                continue
            if head == "log":
                sig.append(("LOG", indent, toks[:3] if len(toks) >= 4 else [head], len(toks)))
                in_translatable_block = True
                translatable_indent = indent
                continue
            if in_translatable_block or len(toks) == 1:
                sig.append(("TEXT_LINE", indent))
                continue

        # Standard prose keys under missions/ships/outfits/planets/starts/persons
        if head in ("description", "spaceport", "dialog", "fail", "blocked", "plural", "display name", "text"):
            sig.append(("TEXT_KEY", indent, head))
            if head in ("description", "spaceport", "dialog") and len(toks) >= 2 and toks[1] != "phrase":
                in_translatable_block = True
                translatable_indent = indent
            continue
        if head == "clearance":
            if toks == ["clearance", "auto"]:
                sig.append(("CLEARANCE_AUTO", indent))
            else:
                sig.append(("TEXT_KEY", indent, head))
            continue
        if head == "name" and root_key in ("mission", "start"):
            sig.append(("TEXT_KEY", indent, head))
            continue
        if head == "cargo" and len(toks) >= 3:
            # Keep numeric bounds exact; allow custom mission cargo string translation unless it's "random"/commodity
            fixed_tail = toks[2:]
            tag = toks[1] if toks[1] in ("random", "Food", "Clothing", "Metal", "Plastic", "Equipment",
                                         "Medical", "Industrial", "Electronics", "Heavy Metals", "Luxury Goods") else "<cargo_label>"
            sig.append(("CARGO", indent, tag, fixed_tail))
            continue
        if head == "illegal" and len(toks) >= 2:
            # `illegal <fine> [<message>]` keeps fine numeric exact
            sig.append(("ILLEGAL", indent, toks[:2], len(toks) >= 3))
            continue
        if head == "log":
            prefix = toks[:3] if len(toks) >= 4 else (toks[:1] if len(toks) == 2 else toks[:2])
            if len(toks) == 4:
                prefix = [head, toks[1], toks[2]]
            sig.append(("LOG", indent, prefix, len(toks)))
            in_translatable_block = True
            translatable_indent = indent
            continue
        if head.startswith("<") and head.endswith(">") and len(toks) >= 2:
            # Localized substitution value (e.g., <campaign> "Free Worlds")
            sig.append(("SUB", indent, head))
            continue
        if head == "word" or head == "sentence":
            sig.append(("WORD_HDR", indent, head))
            in_translatable_block = True
            translatable_indent = indent
            continue
        if in_translatable_block:
            sig.append(("TEXT_LINE", indent))
            continue

        # Default: strict structural parity!
        sig.append(("RAW", indent, toks))

    return sig, placeholders, errors


def strip_added_mission_names(en_sig: list, zh_sig: list) -> tuple[list, Counter]:
    """Allow newly inserted `\\tname "..."` child lines inside `mission` blocks when absent in EN.

    Returns (filtered_zh_sig, allowed_extra_placeholders_from_mission_headers).
    """
    filtered: list = []
    extra_phs: Counter[str] = Counter()
    ei = 0
    in_mission = False
    cur_mission_id = ""
    for item in zh_sig:
        if item[0] == "ROOT":
            in_mission = len(item[1]) >= 1 and item[1][0] == "mission"
            cur_mission_id = item[1][1] if in_mission and len(item[1]) >= 2 else ""
        if (
            in_mission
            and item == ("TEXT_KEY", 1, "name")
            and (ei >= len(en_sig) or en_sig[ei] != item)
        ):
            for ph in PLACEHOLDER_RE.findall(cur_mission_id):
                extra_phs[ph] += 1
            continue
        filtered.append(item)
        ei += 1
    return filtered, extra_phs


def check_display_names(banned: list[str]) -> list[str]:
    """Verify tip syntax and glossary compliance for all display names*.txt files."""
    errors = []
    files = sorted(ZH_UI_DIR.glob("display names*.txt"))
    seen: dict[str, Path] = {}
    for f in files:
        lines = f.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            raw = lines[i]
            s = raw.strip()
            if not s or s.startswith("#"):
                i += 1
                continue
            _, toks, err = tokenize_line(raw)
            if err:
                errors.append(f"{f}:{i+1}: {err}")
                i += 1
                continue
            if toks[:1] != ["tip"] or len(toks) != 2 or not toks[1].startswith("display name: "):
                errors.append(f"{f}:{i+1}: Expected `tip \"display name: ...\"`, got {raw!r}")
                i += 1
                continue
            key = toks[1]
            if key in seen:
                errors.append(f"{f}:{i+1}: Duplicate key {key!r} (already in {seen[key].name})")
            seen[key] = f
            if i + 1 >= len(lines):
                errors.append(f"{f}:{i+1}: Missing value line after {key!r}")
                break
            val_raw = lines[i + 1]
            v_indent, v_toks, v_err = tokenize_line(val_raw)
            if v_err or v_indent == 0 or len(v_toks) != 1 or not v_toks[0].strip():
                errors.append(f"{f}:{i+2}: Invalid translation value line {val_raw!r}")
            else:
                for bad in banned:
                    if bad in v_toks[0]:
                        errors.append(f"{f}:{i+2}: Banned term {bad!r} in {v_toks[0]!r}")
            i += 2
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Endless Sky Phase 3 localization overlays.")
    parser.add_argument("files", nargs="*", help="Optional paths relative to localization/zh_data/")
    args = parser.parse_args()

    glossary = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    banned = [
        p for p in glossary.get("style_rules", {}).get("banned_patterns", [])
        if "(" not in p
    ]

    all_errors = check_display_names(banned)

    if args.files:
        targets = [ZH_DATA_DIR / f for f in args.files]
    elif ZH_DATA_DIR.is_dir():
        targets = sorted(ZH_DATA_DIR.rglob("*.txt"))
    else:
        targets = []

    checked = 0
    for zh_path in targets:
        if not zh_path.is_file():
            all_errors.append(f"Missing target: {zh_path}")
            continue
        rel = zh_path.relative_to(ZH_DATA_DIR)
        en_path = DATA_DIR / rel
        if not en_path.is_file():
            all_errors.append(f"{zh_path}: No matching English source {en_path}")
            continue

        en_rec, en_err = extract_records(en_path)
        zh_rec, zh_err = extract_records(zh_path)
        all_errors.extend(en_err + zh_err)
        if en_err or zh_err:
            continue

        allow_comm = rel.as_posix() in (
            "commodities.txt",
            "remnant/remnant commodities.txt",
            "human/free worlds war jobs.txt",
            "avgi/avgi.txt",
            "coalition/coalition.txt",
            "successors/successors.txt",
        )
        en_sig, en_ph, _ = strip_non_translatable(en_rec, en_path, allow_comm, [])
        zh_sig, zh_ph, ban_err = strip_non_translatable(zh_rec, zh_path, allow_comm, banned)
        all_errors.extend(ban_err)

        zh_sig_cmp, extra_phs = strip_added_mission_names(en_sig, zh_sig)
        if en_sig != zh_sig_cmp:
            # Locate first divergence for clear diagnostics
            limit = min(len(en_sig), len(zh_sig_cmp))
            diff_idx = next((idx for idx in range(limit) if en_sig[idx] != zh_sig_cmp[idx]), limit)
            all_errors.append(
                f"{rel.as_posix()}: Structural mismatch at item #{diff_idx}: "
                f"EN={en_sig[diff_idx] if diff_idx < len(en_sig) else '<EOF>'} vs "
                f"ZH={zh_sig_cmp[diff_idx] if diff_idx < len(zh_sig_cmp) else '<EOF>'} "
                f"(EN total={len(en_sig)}, ZH total={len(zh_sig_cmp)})"
            )
        zh_ph_adj = zh_ph - extra_phs
        if en_ph != zh_ph_adj:
            all_errors.append(
                f"{rel.as_posix()}: Placeholder mismatch: EN-ZH={en_ph - zh_ph_adj}, ZH-EN={zh_ph_adj - en_ph}"
            )
        checked += 1

    if all_errors:
        print(f"Verification FAILED with {len(all_errors)} issue(s):", file=sys.stderr)
        for err in all_errors[:30]:
            print("  -", err, file=sys.stderr)
        return 1

    dn_count = sum(
        line.startswith('tip "display name: ')
        for f in ZH_UI_DIR.glob("display names*.txt")
        for line in f.read_text(encoding="utf-8").splitlines()
    )
    print(f"verify_zh_data OK: {checked} zh_data overlay file(s), {dn_count} display name entries, 0 errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

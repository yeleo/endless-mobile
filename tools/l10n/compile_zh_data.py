#!/usr/bin/env python3
"""Deterministic lossless compiler: data/ + ../state/l10n_catalog.json -> localization/zh_data/.

Supports:
  --out-dir <dir>    Target output directory (default: localization/zh_data)
  --dry-run          Compile in memory and report stats without writing files
  --check-upstream   Compare data/ against l10n_catalog.json en_sha256 for upstream updates
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

TOOLS_L10N_DIR = Path(__file__).resolve().parent
if str(TOOLS_L10N_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_L10N_DIR))

from extract_and_audit import (  # noqa: E402
    CATALOG_OUT,
    DATA_DIR,
    ZH_DATA_DIR,
    extract_visible_nodes,
    tokenize_line,
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_token(text: str, preferred_quote: str = '"') -> str:
    """Quote an Endless Sky DataFile string token safely."""
    if preferred_quote == "`":
        if "`" not in text:
            return f"`{text}`"
        if '"' not in text:
            return f'"{text}"'
    else:
        if '"' not in text:
            return f'"{text}"'
        if "`" not in text:
            return f"`{text}`"
    # Fallback: replace conflicting backticks/quotes if both appear
    return f"`{text.replace('`', chr(39))}`"


def detect_preferred_quote(raw_line: str, en_text: str) -> str:
    """Detect whether the original DataFile line used ` or " for en_text."""
    stripped = raw_line.rstrip("\r\n")
    if f"`{en_text}`" in stripped:
        return "`"
    if f'"{en_text}"' in stripped:
        return '"'
    if "`" in stripped and '"' not in stripped:
        return "`"
    return '"'


def replace_line_text(
    raw_line: str,
    node: dict[str, Any],
    zh_text: str,
    cur_root: str,
) -> str:
    """Replace the translatable payload on raw_line with zh_text, preserving indentation and prefix."""
    indent_len, toks, err = tokenize_line(raw_line)
    if err or not toks:
        return raw_line

    leading = raw_line[:indent_len]
    field = node["field"]
    en_text = node["text"]
    pref_q = detect_preferred_quote(raw_line, en_text)
    head = toks[0]

    # Case 1: standalone string line inside dialog/description/word/sentence/phrase/news
    if len(toks) == 1:
        if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
            return raw_line
        return f"{leading}{format_token(zh_text, pref_q)}"

    # Case 1b: weighted phrase/news line (<words...> <int_weight>)
    if cur_root in ("phrase", "news") and len(toks) >= 2 and toks[-1].isdigit():
        if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
            return raw_line
        return f"{leading}{format_token(zh_text, pref_q)} {toks[-1]}"

    # Case 2: log "Category" "Name" "Text..."
    if head == "log" and len(toks) >= 4:
        cat_tok = format_token(toks[1], '"')
        name_tok = format_token(toks[2], '"')
        return f"{leading}log {cat_tok} {name_tok} {format_token(zh_text, pref_q)}"

    # Case 3: cargo <name> <count> ... | illegal <amount> <msg>
    if field == "cargo" and len(toks) >= 3:
        rest = " ".join(toks[2:])
        if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
            return raw_line
        return f"{leading}{head} {format_token(zh_text, pref_q)} {rest}"

    if field == "illegal" and len(toks) >= 3:
        if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
            return raw_line
        return f"{leading}illegal {toks[1]} {format_token(zh_text, pref_q)}"

    # Case 4: trade -> commodity <name> [<price> ...]
    if field == "commodity" and head == "commodity" and len(toks) >= 2:
        tail = (" " + " ".join(toks[2:])) if len(toks) > 2 else ""
        if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
            return raw_line
        return f"{leading}commodity {format_token(zh_text, pref_q)}{tail}"

    # Case 5: interface label/title/button <text> [suffix...]
    if node["root"] == "interface" and field in ("label", "title", "button") and len(toks) >= 2:
        if zh_text == en_text:
            return raw_line
        for q in ('"', "`"):
            pat = f"{q}{en_text}{q}"
            if pat in raw_line:
                return raw_line.replace(pat, format_token(zh_text, q), 1)
        return f"{leading}{head} {format_token(zh_text, pref_q)}"

    # Case 6: standard <key> <text...> (preserve head quoting if originally quoted)
    if zh_text == en_text and f'"{en_text}"' not in raw_line and f"`{en_text}`" not in raw_line:
        return raw_line

    head_tok = format_token(head, '"') if f'"{head}"' in raw_line else (format_token(head, '`') if f'`{head}`' in raw_line else head)
    return f"{leading}{head_tok} {format_token(zh_text, pref_q)}"


def load_catalog(catalog_path: Path) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[int, dict[str, Any]]]]:
    """Load l10n_catalog.json indexed by (file, node_path) and (file, line)."""
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    by_npath: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    by_line: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for entry in data:
        rel = entry["file"]
        by_npath[rel][entry["node_path"]] = entry
        if not entry.get("is_fallback_name", False):
            by_line[rel][entry["line"]] = entry
    return by_npath, by_line


def compile_file(
    data_file: Path,
    rel_posix: str,
    cat_npath: dict[str, dict[str, Any]],
    cat_line: dict[int, dict[str, Any]],
) -> tuple[str, dict[str, int]]:
    """Compile one DataFile from data_file + catalog entries."""
    raw_text = data_file.read_text(encoding="utf-8", errors="replace")
    trailing_nl = raw_text.endswith("\n")
    lines = raw_text.splitlines()
    nodes = extract_visible_nodes(data_file, rel_posix)

    nodes_by_line: dict[int, dict[str, Any]] = {}
    fallback_missions: dict[int, dict[str, Any]] = {}
    for n in nodes:
        if n["is_fallback_name"]:
            fallback_missions[n["line"]] = n
        else:
            nodes_by_line[n["line"]] = n

    stats = {"nodes": len(nodes), "translated": 0, "untranslated": 0, "fallback_names_added": 0}
    out_lines: list[str] = []
    cur_root = ""

    for line_no, raw_line in enumerate(lines, 1):
        indent, toks, _ = tokenize_line(raw_line)
        if indent == 0 and toks:
            cur_root = toks[0]

        node = nodes_by_line.get(line_no)
        if node is not None:
            en_text = node["text"]
            en_hash = sha256_text(en_text)
            # Prefer exact (line, en_sha256) match, then node_path match
            entry = cat_line.get(line_no)
            if entry is None or entry.get("en_sha256") != en_hash:
                cand = cat_npath.get(node["node_path"])
                if cand is not None:
                    entry = cand

            if entry is not None and entry.get("zh") is not None:
                zh_text = entry["zh"]
                if zh_text != en_text:
                    stats["translated"] += 1
                    new_line = replace_line_text(raw_line, node, zh_text, cur_root)
                else:
                    stats["untranslated"] += 1
                    new_line = raw_line
            else:
                stats["untranslated"] += 1
                new_line = raw_line
            out_lines.append(new_line)
        else:
            # Handle empty string lines in phrase blocks (" " -> "", ` ` -> ``)
            if cur_root == "phrase" and len(toks) == 1 and toks[0].strip() == "" and ('" "' in raw_line or "` `" in raw_line):
                pref_q = "`" if "` `" in raw_line else '"'
                out_lines.append(f"{raw_line[:indent]}{pref_q}{pref_q}")
            else:
                out_lines.append(raw_line)

        # Insert translated mission name line if fallback name has a translation
        fb = fallback_missions.get(line_no)
        if fb is not None:
            entry = cat_npath.get(fb["node_path"])
            if entry is not None and entry.get("zh") and entry["zh"] != fb["text"]:
                out_lines.append(f'\tname {format_token(entry["zh"], chr(34))}')
                stats["fallback_names_added"] += 1

    compiled = "\n".join(out_lines) + ("\n" if trailing_nl else "")
    return compiled, stats


def check_upstream(
    target_files: list[str],
    by_npath: dict[str, dict[str, dict[str, Any]]],
) -> int:
    added = 0
    changed = 0
    removed = 0
    sample_changes: list[str] = []

    for rel_posix in target_files:
        data_file = DATA_DIR / rel_posix
        if not data_file.is_file():
            continue
        nodes = extract_visible_nodes(data_file, rel_posix)
        cat_map = by_npath.get(rel_posix, {})
        seen_paths: set[str] = set()
        for n in nodes:
            np = n["node_path"]
            seen_paths.add(np)
            h = sha256_text(n["text"])
            if np not in cat_map:
                added += 1
                if len(sample_changes) < 20:
                    sample_changes.append(f"[ADDED]   {rel_posix} :: {np}")
            elif cat_map[np].get("en_sha256") != h:
                changed += 1
                if len(sample_changes) < 20:
                    sample_changes.append(f"[CHANGED] {rel_posix} :: {np}")
        for np in cat_map:
            if np not in seen_paths:
                removed += 1
                if len(sample_changes) < 20:
                    sample_changes.append(f"[REMOVED] {rel_posix} :: {np}")

    print(f"Upstream diff summary: added={added}, changed={changed}, removed={removed}")
    for line in sample_changes:
        print(" ", line)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic compiler for localization/zh_data/")
    parser.add_argument("--catalog", type=Path, default=CATALOG_OUT, help="Path to l10n_catalog.json")
    parser.add_argument("--out-dir", type=Path, default=ZH_DATA_DIR, help="Output directory")
    parser.add_argument("--dry-run", action="store_true", help="Compile without writing files")
    parser.add_argument("--check-upstream", action="store_true", help="Check data/ against catalog en_sha256")
    args = parser.parse_args()

    if not args.catalog.is_file():
        raise SystemExit(f"Catalog not found: {args.catalog}")

    by_npath, by_line = load_catalog(args.catalog)
    target_files = sorted(
        p.relative_to(ZH_DATA_DIR).as_posix()
        for p in ZH_DATA_DIR.rglob("*.txt")
    )

    if args.check_upstream:
        return check_upstream(target_files, by_npath)

    totals = {"files": 0, "nodes": 0, "translated": 0, "untranslated": 0, "fallback_names_added": 0}
    for rel_posix in target_files:
        data_file = DATA_DIR / rel_posix
        if not data_file.is_file():
            continue
        compiled, stats = compile_file(
            data_file,
            rel_posix,
            by_npath.get(rel_posix, {}),
            by_line.get(rel_posix, {}),
        )
        totals["files"] += 1
        for k in ("nodes", "translated", "untranslated", "fallback_names_added"):
            totals[k] += stats[k]
        if not args.dry_run:
            out_path = args.out_dir / rel_posix
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(compiled, encoding="utf-8")

    mode = "DRY-RUN" if args.dry_run else f"WROTE -> {args.out_dir}"
    print(f"[{mode}] files={totals['files']} nodes={totals['nodes']} translated={totals['translated']} untranslated={totals['untranslated']} fallback_names_added={totals['fallback_names_added']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

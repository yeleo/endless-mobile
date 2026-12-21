#!/usr/bin/env python3
"""Production font subset builder for Web / Mini-Game packaging.

Collects:
  1. All characters used in localization/ (*.txt, *.json)
  2. All characters in credits.txt
  3. All printable ASCII (0x20..0x7E) and common CJK punctuation/symbols
  4. GB2312 Level-1 Hanzi (3,755 chars, covering the 3,500 most common
     modern Simplified Chinese characters for pilot names and search input)

Subsets data/SourceHanSansCN-Regular.otf using fontTools.subset into
~/es_build/web_stage/data/SourceHanSansCN-Regular.otf by default (override
with --out). Prints exact character counts and before/after sizes.
"""

from __future__ import annotations

import argparse
import json
import string
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

REPO_ROOT = Path(__file__).resolve().parents[2]
L10N_DIR = REPO_ROOT / "localization"
SOURCE_DIR = REPO_ROOT / "source"
CREDITS_FILE = REPO_ROOT / "credits.txt"
SRC_FONT = REPO_ROOT / "data" / "SourceHanSansCN-Regular.otf"
DEFAULT_OUT = Path.home() / "es_build" / "web_stage" / "data" / "SourceHanSansCN-Regular.otf"

EXTRA_PUNCT = (
    " ，。、；：？！“”‘’（）【】《》〈〉「」『』—…·～￥％℃°＋－×÷＝≠≤≥±"
    "•●○■□▲△▼▽★☆→←↑↓×÷°±·—"
)


def collect_gb2312_level1() -> set[str]:
    """Return GB2312 Level-1 Hanzi (3,755 chars covering common 3,500 chars)."""
    chars: set[str] = set()
    for row in range(0xB0, 0xD8):
        for col in range(0xA1, 0xFF):
            try:
                ch = bytes((row, col)).decode("gb2312")
            except UnicodeDecodeError:
                continue
            if len(ch) == 1 and ord(ch) >= 0x4E00:
                chars.add(ch)
    return chars


def collect_text_chars(path: Path, chars: set[str]) -> None:
    text = path.read_text(encoding="utf-8", errors="ignore")
    chars.update(c for c in text if ord(c) >= 0x20)


def collect_json_strings(obj: object, chars: set[str]) -> None:
    if isinstance(obj, str):
        chars.update(c for c in obj if ord(c) >= 0x20)
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_json_strings(v, chars)
    elif isinstance(obj, list):
        for item in obj:
            collect_json_strings(item, chars)


def collect_all_chars(l10n_dir: Path, credits_file: Path, source_dir: Path | None = SOURCE_DIR) -> dict[str, int | set[str]]:
    base_chars: set[str] = {c for c in string.printable if ord(c) >= 0x20} | set(EXTRA_PUNCT)

    l10n_chars: set[str] = set()
    if l10n_dir.is_dir():
        for txt in sorted(l10n_dir.rglob("*.txt")):
            collect_text_chars(txt, l10n_chars)
        for jf in sorted(l10n_dir.rglob("*.json")):
            try:
                collect_json_strings(json.loads(jf.read_text(encoding="utf-8")), l10n_chars)
            except Exception:
                collect_text_chars(jf, l10n_chars)

    source_chars: set[str] = set()
    if source_dir and source_dir.is_dir():
        for ext in ("*.h", "*.cpp"):
            for sf in sorted(source_dir.rglob(ext)):
                text = sf.read_text(encoding="utf-8", errors="ignore")
                source_chars.update(c for c in text if ord(c) >= 0x80)

    credits_chars: set[str] = set()
    if credits_file.is_file():
        collect_text_chars(credits_file, credits_chars)

    gb2312_chars = collect_gb2312_level1()
    all_chars = base_chars | l10n_chars | source_chars | credits_chars | gb2312_chars
    return {
        "all_chars": all_chars,
        "base_count": len(base_chars),
        "l10n_count": len(l10n_chars),
        "source_non_ascii_count": len(source_chars),
        "credits_count": len(credits_chars),
        "common_3500_count": len(gb2312_chars),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build production subset font for Endless Sky Web / Mini-Game")
    parser.add_argument("--src", type=Path, default=SRC_FONT, help="Source OTF/TTF font path")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output subset font path")
    parser.add_argument("--drop-layout-features", action="store_true", help="Keep only essential OpenType layout features")
    args = parser.parse_args()

    if not args.src.is_file():
        raise SystemExit(f"Source font not found: {args.src}")

    orig_size = args.src.stat().st_size
    stats = collect_all_chars(L10N_DIR, CREDITS_FILE)
    used_chars: set[str] = stats["all_chars"]  # type: ignore[assignment]

    with TTFont(str(args.src)) as tf:
        cmap = tf.getBestCmap() or {}
        src_cmap_count = len(cmap)

    covered = sorted(ord(c) for c in used_chars if ord(c) in cmap)
    missing = sorted(c for c in used_chars if ord(c) not in cmap)

    options = subset.Options()
    options.layout_features = ["kern", "mark", "mkmk"] if args.drop_layout_features else ["*"]
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6]
    options.notdef_outline = True
    options.desubroutinize = False

    font = subset.load_font(str(args.src), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=covered)
    subsetter.subset(font)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    subset.save_font(font, str(args.out), options)
    font.close()

    out_size = args.out.stat().st_size
    report = {
        "source_font": str(args.src),
        "output_font": str(args.out),
        "source_cmap_chars": src_cmap_count,
        "base_ascii_punct_chars": stats["base_count"],
        "localization_chars": stats["l10n_count"],
        "source_non_ascii_chars": stats["source_non_ascii_count"],
        "credits_chars": stats["credits_count"],
        "gb2312_level1_common_chars": stats["common_3500_count"],
        "total_unique_requested": len(used_chars),
        "covered_chars": len(covered),
        "missing_chars_count": len(missing),
        "missing_chars_sample": "".join(missing[:30]),
        "original_bytes": orig_size,
        "original_mb": round(orig_size / (1024 * 1024), 3),
        "subset_bytes": out_size,
        "subset_mb": round(out_size / (1024 * 1024), 3),
        "ratio_pct": round(out_size * 100.0 / orig_size, 2),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

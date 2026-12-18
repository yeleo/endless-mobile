#!/usr/bin/env python3
"""Benchmark font subsetting for Web / Mini-Game packaging.

Extracts all unique characters used across localization/ (zh_data, zh_ui,
hardcoded_zh.json) plus printable ASCII and common CJK punctuation, then
subsets data/SourceHanSansCN-Regular.otf using fontTools.subset into
../state/tmp_font_subset/ (never committed to git).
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
SRC_FONT = REPO_ROOT / "data" / "SourceHanSansCN-Regular.otf"
DEFAULT_OUT_DIR = REPO_ROOT.parent / "state" / "tmp_font_subset"

EXTRA_PUNCT = (
    " ，。、；：？！“”‘’（）【】《》〈〉「」『』—…·～￥％℃°＋－×÷＝≠≤≥±"
    "•●○■□▲△▼▽★☆→←↑↓"
)


def collect_used_chars(l10n_dir: Path) -> set[str]:
    chars: set[str] = set(string.printable) | set(EXTRA_PUNCT)
    # Remove control characters except space/newline/tab
    chars = {c for c in chars if ord(c) >= 0x20}

    for txt in sorted(l10n_dir.rglob("*.txt")):
        text = txt.read_text(encoding="utf-8", errors="ignore")
        chars.update(c for c in text if ord(c) >= 0x20)

    hardcoded = l10n_dir / "hardcoded_zh.json"
    if hardcoded.is_file():
        data = json.loads(hardcoded.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, str):
                    chars.update(c for c in v if ord(c) >= 0x20)
                elif isinstance(v, dict):
                    for sv in v.values():
                        if isinstance(sv, str):
                            chars.update(c for c in sv if ord(c) >= 0x20)
    return chars


def run_subset(src_font: Path, unicodes: list[int], out_path: Path, flavor: str | None = None) -> int:
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6]
    options.notdef_outline = True
    options.flavor = flavor

    font = subset.load_font(str(src_font), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=unicodes)
    subsetter.subset(font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subset.save_font(font, str(out_path), options)
    font.close()
    return out_path.stat().st_size


def main() -> int:
    parser = argparse.ArgumentParser(description="Subset SourceHanSansCN-Regular.otf for Mini-Game size benchmark")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory (outside repo)")
    args = parser.parse_args()

    if not SRC_FONT.is_file():
        raise SystemExit(f"Source font not found: {SRC_FONT}")

    orig_size = SRC_FONT.stat().st_size
    used_chars = collect_used_chars(L10N_DIR)

    with TTFont(str(SRC_FONT)) as tf:
        cmap = tf.getBestCmap() or {}
        total_cmap_chars = len(cmap)

    covered = sorted(ord(c) for c in used_chars if ord(c) in cmap)
    missing = sorted(c for c in used_chars if ord(c) not in cmap)

    otf_out = args.out_dir / "SourceHanSansCN-Subset.otf"
    otf_size = run_subset(SRC_FONT, covered, otf_out, flavor=None)

    woff_out = args.out_dir / "SourceHanSansCN-Subset.woff"
    woff_size = run_subset(SRC_FONT, covered, woff_out, flavor="woff")

    woff2_size: int | None = None
    woff2_note = "ok"
    try:
        import brotli  # noqa: F401
        woff2_out = args.out_dir / "SourceHanSansCN-Subset.woff2"
        woff2_size = run_subset(SRC_FONT, covered, woff2_out, flavor="woff2")
    except Exception as exc:
        woff2_note = f"skipped ({exc})"

    report = {
        "source_font": str(SRC_FONT.relative_to(REPO_ROOT).as_posix()),
        "original_bytes": orig_size,
        "original_mb": round(orig_size / (1024 * 1024), 3),
        "source_cmap_chars": total_cmap_chars,
        "extracted_unique_chars": len(used_chars),
        "covered_chars": len(covered),
        "missing_chars_count": len(missing),
        "missing_chars_sample": "".join(missing[:30]),
        "subset_otf_bytes": otf_size,
        "subset_otf_mb": round(otf_size / (1024 * 1024), 3),
        "otf_ratio_pct": round(otf_size * 100.0 / orig_size, 2),
        "subset_woff_bytes": woff_size,
        "subset_woff_mb": round(woff_size / (1024 * 1024), 3),
        "woff_ratio_pct": round(woff_size * 100.0 / orig_size, 2),
        "subset_woff2_bytes": woff2_size,
        "woff2_status": woff2_note,
    }

    report_path = args.out_dir / "subset_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

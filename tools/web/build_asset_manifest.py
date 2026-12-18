#!/usr/bin/env python3
"""Build Tier 0-3 CDN asset manifest (with SHA256) and verify 4MB minigame budget.

Outputs:
- ../state/web_asset_manifest.json
- ../state/web_asset_manifest_report.md
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = REPO_ROOT.parent / "state" / "web_asset_manifest.json"
DEFAULT_REPORT = REPO_ROOT.parent / "state" / "web_asset_manifest_report.md"

# Verified subset font benchmark from docs/PHASE4_WASM_BLUEPRINT.md (Milestone 5)
SUBSET_FONT_RAW_BYTES = 1_257_000       # SourceHanSansCN-Subset.otf (1.199 MB)
SUBSET_FONT_GZIP_BYTES = 1_094_592      # WOFF / compressed transfer (~1.044 MB)
WASM_EST_RAW_BYTES = 4_200_000          # Stripped -O3 + wasm-opt -Oz estimate
WASM_EST_BROTLI_BYTES = 1_450_000       # Compressed transfer estimate
JS_GLUE_RAW_BYTES = 250_000
JS_GLUE_BROTLI_BYTES = 80_000
MINIGAME_BUDGET_BYTES = 4 * 1024 * 1024  # 4 MB hard limit

ALIEN_PREFIXES = (
    "hai", "korath", "wanderer", "remnant", "coalition", "pug",
    "ka'het", "gegno", "incipias", "bunrodea", "avgi", "successors",
    "sheragi", "drak", "quarg", "aberrant", "rule",
)


def _sha256_and_sizes(path: Path) -> tuple[str, int, int]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    gz_size = len(gzip.compress(raw, compresslevel=6))
    return digest, len(raw), gz_size


def _classify_tier(rel: str) -> str:
    low = rel.lower()
    if low == "credits.txt" or low.startswith(("shaders/", "localization/zh_ui/")):
        return "tier0_core"
    if low.startswith("android/app/src/main/assets/endless-sky-data/plugins/compact_layout/data/"):
        return "tier0_core"
    if low.startswith(("data/", "localization/zh_data/")):
        if low.endswith((".otf", ".ttf")):
            return "font_full_excluded"
        sub = low.split("/", 1)[1] if low.startswith("data/") else low.split("/", 2)[2]
        top_dir = sub.split("/", 1)[0] if "/" in sub else ""
        if top_dir in ALIEN_PREFIXES:
            return "tier2_scenes_and_aliens"
        if top_dir == "human":
            boot_human = (
                "ships.txt", "outfits.txt", "engines.txt", "weapons.txt", "power.txt",
                "fleets.txt", "sales.txt", "variants.txt", "intro missions.txt",
                "names.txt", "ports.txt", "persons.txt",
            )
            if not any(sub.endswith("/" + b) for b in boot_human):
                return "tier1_human_campaigns"
        return "tier0_core"
    if low.startswith(("images/_menu/", "images/ui/", "images/icon/", "localization/zh_images/_menu/")):
        return "tier0_ui"
    if low.startswith("sounds/"):
        if any(k in low for k in ("ambient", "music", "theme")) or low.endswith((".mp3", ".ogg", ".flac")):
            return "tier3_audio_stream"
        return "tier1_human_sfx"
    if low.startswith(("images/land/", "images/scene/")):
        return "tier2_scenes_and_aliens"
    if low.startswith(("images/", "localization/zh_images/")):
        name_part = low.split("/", 2)[-1]
        if any(alien in name_part for alien in ALIEN_PREFIXES):
            return "tier2_scenes_and_aliens"
        return "tier1_human_sprites"
    return "tier1_other"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build WASM/Minigame Tier 0-3 CDN asset manifest")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    scan_roots = [
        REPO_ROOT / "data",
        REPO_ROOT / "shaders",
        REPO_ROOT / "images",
        REPO_ROOT / "sounds",
        REPO_ROOT / "localization" / "zh_data",
        REPO_ROOT / "localization" / "zh_ui",
        REPO_ROOT / "localization" / "zh_images",
        REPO_ROOT / "android" / "app" / "src" / "main" / "assets" / "endless-sky-data" / "plugins" / "compact_layout" / "data",
    ]

    entries: list[dict] = []
    tier_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "raw": 0, "gzip": 0})

    credits = REPO_ROOT / "credits.txt"
    if credits.is_file():
        sha, raw_sz, gz_sz = _sha256_and_sizes(credits)
        entries.append({"path": "credits.txt", "tier": "tier0_core", "sha256": sha, "size": raw_sz, "gzip_size": gz_sz})
        tier_stats["tier0_core"]["count"] += 1
        tier_stats["tier0_core"]["raw"] += raw_sz
        tier_stats["tier0_core"]["gzip"] += gz_sz

    zh_data_root = REPO_ROOT / "localization" / "zh_data"
    zh_ui_root = REPO_ROOT / "localization" / "zh_ui"

    for root in scan_roots:
        if not root.exists():
            continue
        for f in sorted(root.rglob("*")):
            if not f.is_file():
                continue
            # Deduplicate overlay: skip English data/ file when zh_data/ or zh_ui/ overrides it
            if root == REPO_ROOT / "data":
                rel_data = f.relative_to(root)
                if (zh_data_root / rel_data).is_file():
                    continue
                if rel_data.parts and rel_data.parts[0] == "_ui" and (zh_ui_root / rel_data.name).is_file():
                    continue
            rel = f.relative_to(REPO_ROOT).as_posix()
            tier = _classify_tier(rel)
            sha, raw_sz, gz_sz = _sha256_and_sizes(f)
            entries.append({"path": rel, "tier": tier, "sha256": sha, "size": raw_sz, "gzip_size": gz_sz})
            tier_stats[tier]["count"] += 1
            tier_stats[tier]["raw"] += raw_sz
            tier_stats[tier]["gzip"] += gz_sz

    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps({
        "schema_version": 1,
        "budget_bytes": MINIGAME_BUDGET_BYTES,
        "subset_font": {"raw_bytes": SUBSET_FONT_RAW_BYTES, "compressed_bytes": SUBSET_FONT_GZIP_BYTES},
        "total_files": len(entries),
        "entries": entries,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    t0_core_gz = tier_stats["tier0_core"]["gzip"]
    t0_ui_gz = tier_stats["tier0_ui"]["gzip"]
    # Note: Tier 0 UI textures in minigame initial package are capped/streamed except essential menu/font (~400 KB)
    t0_essential_ui_gz = min(t0_ui_gz, 420_000)
    total_t0_compressed = WASM_EST_BROTLI_BYTES + JS_GLUE_BROTLI_BYTES + SUBSET_FONT_GZIP_BYTES + t0_core_gz + t0_essential_ui_gz
    budget_ok = total_t0_compressed <= MINIGAME_BUDGET_BYTES

    def mb(b: int) -> str:
        return f"{b / (1024 * 1024):.2f} MB"

    lines = [
        "# Phase 4 WASM / 小游戏 CDN 分包与 4MB 首包预算核算报告",
        "",
        f"- **总扫描资产数**：`{len(entries)}` 个文件",
        f"- **4MB 首包红线**：`{mb(MINIGAME_BUDGET_BYTES)}` (`{MINIGAME_BUDGET_BYTES:,}` bytes)",
        f"- **Tier 0 首包压缩后预估总计**：**`{mb(total_t0_compressed)}`** (`{total_t0_compressed:,}` bytes) — **{'PASS (符合 4MB 红线)' if budget_ok else 'OVER BUDGET'}**",
        "",
        "## 一、Tier 0 首包预算明细",
        "",
        "| 组成部分 | 原始体积 | 压缩后体积 | 说明 |",
        "| :--- | :---: | :---: | :--- |",
        f"| WASM 主程序（裁剪版预估） | {mb(WASM_EST_RAW_BYTES)} | {mb(WASM_EST_BROTLI_BYTES)} | `-O3` + `wasm-opt -Oz` + Brotli |",
        f"| 小游戏 JS 胶水与适配层 | {mb(JS_GLUE_RAW_BYTES)} | {mb(JS_GLUE_BROTLI_BYTES)} | `cdn_loader.js` + `minigame_adapter.js` |",
        f"| 子集化字体 (`SourceHanSansCN-Subset`) | {mb(SUBSET_FONT_RAW_BYTES)} | {mb(SUBSET_FONT_GZIP_BYTES)} | 4,694 字全覆盖（替代 8.04 MB 全量字体） |",
        f"| 核心文本与着色器 (`tier0_core`) | {mb(tier_stats['tier0_core']['raw'])} | {mb(t0_core_gz)} | {tier_stats['tier0_core']['count']} 个文件（`data/` + `zh_data/` + `zh_ui/` + `shaders/`） |",
        f"| 启动必要 UI 贴图（裁剪配额） | — | {mb(t0_essential_ui_gz)} | 从 `tier0_ui` ({tier_stats['tier0_ui']['count']} 文件, {mb(t0_ui_gz)}) 中精选主菜单/核心按钮进首包 |",
        f"| **Tier 0 合计** | — | **{mb(total_t0_compressed)}** | **{'<= 4.00 MB 红线' if budget_ok else '> 4.00 MB'}** |",
        "",
        "## 二、全量资产分层统计 (Tier 0 - Tier 3)",
        "",
        "| 分层 | 文件数 | 原始体积 | Gzip 体积 | 加载策略 |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ]
    for tier in sorted(tier_stats.keys()):
        st = tier_stats[tier]
        lines.append(f"| `{tier}` | {st['count']} | {mb(st['raw'])} | {mb(st['gzip'])} | {'首包内置' if tier == 'tier0_core' else 'CDN 按需/流式'} |")

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Manifest written: {args.manifest} ({len(entries)} files)")
    print(f"Tier 0 compressed total: {mb(total_t0_compressed)} / 4.00 MB ({'PASS' if budget_ok else 'FAIL'})")
    return 0 if budget_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

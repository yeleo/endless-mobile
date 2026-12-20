#!/usr/bin/env python3
"""Build production Web / Mini-Game release bundle split into:
  1. <out_dir>/core/        -- Minimal boot package (data + zh overlays + subset font +
                               shaders + compact_layout + essential UI + asset_index.json)
  2. <out_dir>/cdn_assets/  -- Full hash-addressed image pool (assets/<sha8>/<rel_path>)
                               plus reference asset_index.json for Nginx + CDN hosting.

Prints exact raw/gzip size breakdown for core/, asset_index.json, and cdn_assets/.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = Path.home() / "es_build" / "web_dist"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga"}
BLEND_CHARS = {"-", "+", "^", "=", "~"}

# Large background images in images/_menu/ and images/ui/ that are streamed from CDN
# rather than bloating the Core boot package.
STREAMED_MENU_EXCLUDES_PREFIX = ("haze-",)
STREAMED_MENU_KEEP = {"haze-none+.png", "buttonless side panel@1x.png", "compass@1x.png",
                      "scenario panel@1x.png", "side panel@1x.png", "title@1x.png",
                      "g5.png", "oberon.png", "forest2.png"}
STREAMED_UI_EXCLUDES = {"milky way.jpg", "patir cluster.jpg", "pleiades.jpg"}

COMPACT_LAYOUT_SRC = (
    REPO_ROOT
    / "android"
    / "app"
    / "src"
    / "main"
    / "assets"
    / "endless-sky-data"
    / "plugins"
    / "compact_layout"
)


def parse_sprite_meta(rel_after_images: str) -> tuple[str, bool, bool, bool, int]:
    """Mirror source/image/ImageFileData.cpp parsing rules.

    Returns: (sprite_name, is2x, no_reduction, is_swizzle_mask, frame_number)
    """
    p = Path(rel_after_images)
    stem = p.stem
    parent = p.parent.as_posix()
    name = f"{parent}/{stem}" if parent and parent != "." else stem

    is2x = False
    no_reduction = False
    is_swizzle_mask = False
    frame_number = 0

    if name.endswith("@2x"):
        is2x = True
        no_reduction = True
        name = name[:-3]
    if name.endswith("@1x"):
        no_reduction = True
        name = name[:-3]
    if name.endswith("@sw"):
        is_swizzle_mask = True
        name = name[:-3]

    idx = len(name)
    while idx > 0 and "0" <= name[idx - 1] <= "9":
        idx -= 1
    if idx > 0 and name[idx - 1] in BLEND_CHARS:
        digits = name[idx:]
        frame_number = int(digits) if digits else 0
        name = name[: idx - 1]

    return name, is2x, no_reduction, is_swizzle_mask, frame_number


def sha8_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:8]


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def dir_size_stats(directory: Path) -> tuple[int, int, int]:
    """Return (file_count, raw_bytes, gzip_bytes)."""
    count = 0
    raw_total = 0
    gz_total = 0
    for f in sorted(directory.rglob("*")):
        if not f.is_file():
            continue
        data = f.read_bytes()
        count += 1
        raw_total += len(data)
        gz_total += len(gzip.compress(data, compresslevel=6))
    return count, raw_total, gz_total


def build_core(core_dir: Path, skip_font: bool) -> None:
    data_src = REPO_ROOT / "data"
    zh_data_src = REPO_ROOT / "localization" / "zh_data"
    zh_ui_src = REPO_ROOT / "localization" / "zh_ui"
    shaders_src = REPO_ROOT / "shaders"
    credits_src = REPO_ROOT / "credits.txt"
    images_src = REPO_ROOT / "images"
    zh_images_src = REPO_ROOT / "localization" / "zh_images"

    core_data = core_dir / "data"
    core_data.mkdir(parents=True, exist_ok=True)

    # 1. data/ (exclude full fonts; apply zh_data and zh_ui overrides)
    for f in sorted(data_src.rglob("*")):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext in (".otf", ".ttf"):
            continue
        rel = f.relative_to(data_src)
        copy_file(f, core_data / rel)

    if zh_data_src.is_dir():
        for f in sorted(zh_data_src.rglob("*")):
            if f.is_file():
                copy_file(f, core_data / f.relative_to(zh_data_src))

    if zh_ui_src.is_dir():
        core_ui_data = core_data / "_ui"
        for f in sorted(zh_ui_src.rglob("*")):
            if f.is_file():
                copy_file(f, core_ui_data / f.relative_to(zh_ui_src))

    # 2. Fonts: subset SourceHanSansCN-Regular.otf + Ubuntu-Regular.ttf
    ubuntu_src = data_src / "Ubuntu-Regular.ttf"
    if ubuntu_src.is_file():
        copy_file(ubuntu_src, core_data / "Ubuntu-Regular.ttf")

    subset_out = core_data / "SourceHanSansCN-Regular.otf"
    if skip_font and subset_out.is_file():
        print(f"[font] keeping existing {subset_out}")
    else:
        script = REPO_ROOT / "tools" / "web" / "build_subset_font.py"
        print(f"[font] building subset font -> {subset_out}")
        subprocess.run(
            [sys.executable, str(script), "--out", str(subset_out)],
            check=True,
        )

    # 3. shaders/ + credits.txt + plugins/compact_layout + plugins.txt
    if shaders_src.is_dir():
        shutil.copytree(shaders_src, core_dir / "shaders", dirs_exist_ok=True)
    if credits_src.is_file():
        copy_file(credits_src, core_dir / "credits.txt")

    if COMPACT_LAYOUT_SRC.is_dir():
        shutil.copytree(
            COMPACT_LAYOUT_SRC,
            core_dir / "plugins" / "compact_layout",
            dirs_exist_ok=True,
        )
        (core_dir / "plugins.txt").write_text("compact_layout 1\n", encoding="utf-8")
    else:
        print(f"[warn] compact_layout not found at {COMPACT_LAYOUT_SRC}")

    # 4. Essential boot UI images only (_menu chrome + compact ui/ frames)
    core_images = core_dir / "images"
    menu_src = images_src / "_menu"
    if menu_src.is_dir():
        for f in sorted(menu_src.rglob("*")):
            if not f.is_file() or f.suffix.lower() == ".ktx":
                continue
            rel_name = f.relative_to(menu_src).as_posix()
            if rel_name in STREAMED_MENU_KEEP or (
                not rel_name.startswith(STREAMED_MENU_EXCLUDES_PREFIX)
            ):
                copy_file(f, core_images / "_menu" / rel_name)

    zh_menu_src = zh_images_src / "_menu"
    if zh_menu_src.is_dir():
        for f in sorted(zh_menu_src.rglob("*")):
            if f.is_file() and f.suffix.lower() != ".ktx":
                copy_file(f, core_images / "_menu" / f.relative_to(zh_menu_src))

    ui_src = images_src / "ui"
    if ui_src.is_dir():
        for f in sorted(ui_src.rglob("*")):
            if not f.is_file() or f.suffix.lower() == ".ktx":
                continue
            rel_name = f.relative_to(ui_src).as_posix()
            if rel_name in STREAMED_UI_EXCLUDES:
                continue
            copy_file(f, core_images / "ui" / rel_name)

    zh_ui_img_src = zh_images_src / "ui"
    if zh_ui_img_src.is_dir():
        for f in sorted(zh_ui_img_src.rglob("*")):
            if f.is_file() and f.suffix.lower() != ".ktx":
                copy_file(f, core_images / "ui" / f.relative_to(zh_ui_img_src))


def build_cdn_assets_and_index(cdn_dir: Path, core_dir: Path, verbose: bool) -> dict:
    images_src = REPO_ROOT / "images"
    zh_images_src = REPO_ROOT / "localization" / "zh_images"

    # Merge images/ with zh_images/ overrides (skip .ktx)
    merged: dict[str, Path] = {}
    if images_src.is_dir():
        for f in sorted(images_src.rglob("*")):
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if ext == ".ktx" or ext not in IMAGE_EXTS:
                continue
            rel = f.relative_to(images_src).as_posix()
            merged[rel] = f

    if zh_images_src.is_dir():
        for f in sorted(zh_images_src.rglob("*")):
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if ext == ".ktx" or ext not in IMAGE_EXTS:
                continue
            rel = f.relative_to(zh_images_src).as_posix()
            merged[rel] = f

    sprites_raw: dict[str, dict] = defaultdict(lambda: {"w": 0, "h": 0, "dim_priority": 99, "frames": []})
    total_cdn_files = 0
    total_cdn_bytes = 0

    for rel_after_images in sorted(merged.keys()):
        src = merged[rel_after_images]
        data = src.read_bytes()
        digest8 = sha8_bytes(data)
        url_path = f"assets/{digest8}/{rel_after_images}"
        dst = cdn_dir / url_path
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

        total_cdn_files += 1
        total_cdn_bytes += len(data)

        try:
            with Image.open(src) as im:
                w, h = im.size
        except Exception as exc:
            if verbose:
                print(f"[warn] failed to read dimensions for {rel_after_images}: {exc}")
            w, h = 0, 0

        sprite_name, is2x, _no_red, is_sw, frame_no = parse_sprite_meta(rel_after_images)
        entry = sprites_raw[sprite_name]
        # Prefer 1x non-mask frame 0 for canonical dimensions
        if not is2x and not is_sw and frame_no == 0:
            prio = 0
        elif not is2x and not is_sw:
            prio = 1
        elif not is2x:
            prio = 2
        else:
            prio = 3
        if w > 0 and h > 0 and prio < entry["dim_priority"]:
            entry["w"] = int(w)
            entry["h"] = int(h)
            entry["dim_priority"] = prio

        entry["frames"].append({
            "rel": f"images/{rel_after_images}",
            "url": url_path,
            "size": len(data),
        })

    # Clean internal priority field
    sprites_out: dict[str, dict] = {}
    for name in sorted(sprites_raw.keys()):
        val = sprites_raw[name]
        sprites_out[name] = {
            "w": val["w"],
            "h": val["h"],
            "frames": val["frames"],
        }

    index_obj = {
        "v": 1,
        "sprites": sprites_out,
    }
    index_json = json.dumps(index_obj, ensure_ascii=False, separators=(",", ":"))
    index_bytes = index_json.encode("utf-8")

    core_index_path = core_dir / "asset_index.json"
    core_index_path.write_bytes(index_bytes)
    cdn_index_path = cdn_dir / "asset_index.json"
    cdn_index_path.parent.mkdir(parents=True, exist_ok=True)
    cdn_index_path.write_bytes(index_bytes)

    return {
        "sprite_count": len(sprites_out),
        "cdn_files": total_cdn_files,
        "cdn_raw_bytes": total_cdn_bytes,
        "index_raw_bytes": len(index_bytes),
        "index_gzip_bytes": len(gzip.compress(index_bytes, compresslevel=6)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Endless Sky Web/Minigame release bundle (core + cdn_assets)")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory (default: ~/es_build/web_dist)")
    parser.add_argument("--skip-font", action="store_true", help="Reuse existing core subset font if present")
    parser.add_argument("--clean", action="store_true", help="Remove existing core/ and cdn_assets/ before building")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    out_dir = args.out_dir.expanduser().resolve()
    core_dir = out_dir / "core"
    cdn_dir = out_dir / "cdn_assets"

    if args.clean:
        if core_dir.exists():
            shutil.rmtree(core_dir)
        if cdn_dir.exists():
            shutil.rmtree(cdn_dir)

    core_dir.mkdir(parents=True, exist_ok=True)
    cdn_dir.mkdir(parents=True, exist_ok=True)

    print(f"[bundle] building core -> {core_dir}")
    build_core(core_dir, skip_font=args.skip_font)

    print(f"[bundle] building cdn_assets + asset_index.json -> {cdn_dir}")
    cdn_stats = build_cdn_assets_and_index(cdn_dir, core_dir, verbose=args.verbose)

    core_count, core_raw, core_gz = dir_size_stats(core_dir)

    def mb(b: int) -> str:
        return f"{b / (1024 * 1024):.3f} MB"

    summary = {
        "out_dir": str(out_dir),
        "core_files": core_count,
        "core_raw_bytes": core_raw,
        "core_raw_mb": round(core_raw / (1024 * 1024), 3),
        "core_gzip_bytes": core_gz,
        "core_gzip_mb": round(core_gz / (1024 * 1024), 3),
        "asset_index_raw_bytes": cdn_stats["index_raw_bytes"],
        "asset_index_gzip_bytes": cdn_stats["index_gzip_bytes"],
        "asset_index_gzip_kb": round(cdn_stats["index_gzip_bytes"] / 1024, 1),
        "sprite_count": cdn_stats["sprite_count"],
        "cdn_assets_files": cdn_stats["cdn_files"],
        "cdn_assets_raw_bytes": cdn_stats["cdn_raw_bytes"],
        "cdn_assets_raw_mb": round(cdn_stats["cdn_raw_bytes"] / (1024 * 1024), 3),
    }
    print("\n=== RELEASE BUNDLE SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Core raw: {mb(core_raw)} | Core gzip: {mb(core_gz)} (target <= 4.500 MB)")
    print(f"asset_index.json raw: {cdn_stats['index_raw_bytes']:,} B | gzip: {cdn_stats['index_gzip_bytes']:,} B ({summary['asset_index_gzip_kb']} KB)")
    print(f"cdn_assets: {cdn_stats['cdn_files']} files, {cdn_stats['sprite_count']} sprites, {mb(cdn_stats['cdn_raw_bytes'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

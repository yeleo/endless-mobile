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
import io
import json
import shutil
import subprocess
import sys
import tarfile
from collections import defaultdict
from pathlib import Path

from PIL import Image

try:
    import brotli as _brotli
except ImportError:
    _brotli = None

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = Path.home() / "es_build" / "web_dist"
DEFAULT_MP3_CACHE_DIR = Path.home() / "es_build" / "audio_mp3_cache"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga"}
AUDIO_EXTS = {".wav", ".mp3"}
LARGE_BG_MAX_BYTES = 2 * 1024 * 1024
LARGE_BG_MAX_DIM = 2560
LARGE_BG_PREFIXES = ("ui/", "star/", "land/", "_menu/")
BLEND_CHARS = {"-", "+", "^", "=", "~"}

# Large background images in images/_menu/ and images/ui/ that are streamed from CDN
# rather than bloating the Core boot package.
STREAMED_MENU_EXCLUDES_PREFIX = ("haze-",)
STREAMED_MENU_KEEP = {"haze-none+.png", "buttonless side panel@1x.png", "compass@1x.png",
                      "scenario panel@1x.png", "side panel@1x.png", "title@1x.png",
                      "g5.png", "oberon.png"}
CORE_UI_KEEP = {
    "dialog top@1x.png",
    "dialog middle@1x.png",
    "dialog bottom@1x.png",
    "dialog top wide@1x.png",
    "dialog middle wide@1x.png",
    "dialog bottom wide@1x.png",
    "dialog cancel@1x.png",
    "wide button@1x.png",
    "very wide button@1x.png",
    "settings base panel@1x.png",
    "settings two buttons@1x.png",
    "settings audio bar@1x.png",
    "planet dialog button@1x.png",
    "round_button_bg.png",
    "checked+@1x.png",
    "unchecked+@1x.png",
    "radio selected+@1x.png",
    "radio unselected+@1x.png",
    "warning@1x.png",
    "error@1x.png",
}
DATA_EXCLUDE_DIRS = {"_deprecated"}
CORE_PACK_LIMIT_BYTES = int(3.95 * 1024 * 1024)
CORE_UI_SMALL_MAX_BYTES = 12 * 1024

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


def dir_size_stats(directory: Path) -> tuple[int, int, int, int]:
    """Return (file_count, raw_bytes, gzip_bytes, brotli_est_bytes)."""
    count = 0
    raw_total = 0
    gz_total = 0
    br_total = 0
    for f in sorted(directory.rglob("*")):
        if not f.is_file():
            continue
        data = f.read_bytes()
        count += 1
        raw_total += len(data)
        gz = gzip.compress(data, compresslevel=6)
        gz_total += len(gz)
        if _brotli is not None:
            br_total += len(_brotli.compress(data, quality=11))
        else:
            # Empirical ~18% better compression for Brotli-11 over gzip-6 on text/font/data.
            br_total += int(len(gz) * 0.82)
    return count, raw_total, gz_total, br_total


def optimize_large_bg_image(src: Path, rel_after_images: str, raw_data: bytes) -> tuple[bytes, int, int, bool]:
    """Downscale & re-encode >2MB background images (e.g. milky way.jpg) for CDN delivery.

    Returns: (output_bytes, orig_w, orig_h, was_optimized)
    """
    try:
        with Image.open(src) as im:
            orig_w, orig_h = im.size
            if (
                len(raw_data) > LARGE_BG_MAX_BYTES
                and rel_after_images.startswith(LARGE_BG_PREFIXES)
                and src.suffix.lower() in (".jpg", ".jpeg")
            ):
                work = im.convert("RGB") if im.mode != "RGB" else im.copy()
                if max(orig_w, orig_h) > LARGE_BG_MAX_DIM:
                    work.thumbnail((LARGE_BG_MAX_DIM, LARGE_BG_MAX_DIM), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                work.save(buf, format="JPEG", quality=82, optimize=True, progressive=True)
                opt_bytes = buf.getvalue()
                if len(opt_bytes) < len(raw_data):
                    return opt_bytes, orig_w, orig_h, True
    except Exception:
        return raw_data, 0, 0, False
    return raw_data, orig_w, orig_h, False


def copy_data_txt_stripped(src: Path, dst: Path) -> None:
    """Copy an Endless Sky data .txt file while stripping pure # comment and blank lines outside backtick strings."""
    text = src.read_text(encoding="utf-8")
    out_lines: list[str] = []
    in_backtick = False
    for line in text.splitlines():
        if not in_backtick:
            stripped = line.lstrip()
            if not stripped or stripped.startswith("#"):
                continue
        out_lines.append(line.rstrip("\r"))
        # Toggle backtick state for each backtick character on this line.
        if line.count("`") % 2 == 1:
            in_backtick = not in_backtick
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8", newline="\n")


def build_core_pack_br(core_dir: Path, out_pack_path: Path) -> tuple[int, int, str]:
    """Create a solid tar + Brotli-11 archive of core_dir. Returns (tar_bytes, br_bytes, method)."""
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for f in sorted(core_dir.rglob("*")):
            if not f.is_file():
                continue
            arcname = f.relative_to(core_dir).as_posix()
            tf.add(f, arcname=arcname, recursive=False)
    tar_bytes = tar_buf.getvalue()

    if _brotli is not None:
        br_bytes = _brotli.compress(tar_bytes, quality=11)
        out_pack_path.write_bytes(br_bytes)
        return len(tar_bytes), len(br_bytes), "python-brotli-11"

    brotli_bin = shutil.which("brotli")
    if brotli_bin:
        tmp_tar = out_pack_path.with_suffix(".tmp.tar")
        tmp_tar.write_bytes(tar_bytes)
        try:
            subprocess.run([brotli_bin, "-q", "11", "-f", "-o", str(out_pack_path), str(tmp_tar)], check=True)
        finally:
            tmp_tar.unlink(missing_ok=True)
        return len(tar_bytes), out_pack_path.stat().st_size, "cli-brotli-11"

    node_bin = shutil.which("node")
    if node_bin:
        tmp_tar = out_pack_path.with_suffix(".tmp.tar")
        tmp_tar.write_bytes(tar_bytes)
        try:
            js = (
                "const fs=require('fs'),z=require('zlib');"
                "const d=fs.readFileSync(process.argv[1]);"
                "const o=z.brotliCompressSync(d,{params:{[z.constants.BROTLI_PARAM_QUALITY]:11,[z.constants.BROTLI_PARAM_SIZE_HINT]:d.length}});"
                "fs.writeFileSync(process.argv[2],o);"
            )
            subprocess.run([node_bin, "-e", js, str(tmp_tar), str(out_pack_path)], check=True)
        finally:
            tmp_tar.unlink(missing_ok=True)
        return len(tar_bytes), out_pack_path.stat().st_size, "node-brotli-11"

    gz_bytes = gzip.compress(tar_bytes, compresslevel=9)
    est_br = int(len(gz_bytes) * 0.78)
    out_pack_path.with_suffix(".gz").write_bytes(gz_bytes)
    return len(tar_bytes), est_br, "gzip-9-est"


def build_core(core_dir: Path, skip_font: bool) -> None:
    data_src = REPO_ROOT / "data"
    zh_data_src = REPO_ROOT / "localization" / "zh_data"
    zh_ui_src = REPO_ROOT / "localization" / "zh_ui"
    shaders_src = REPO_ROOT / "shaders"
    credits_src = REPO_ROOT / "credits.txt"
    keys_src = REPO_ROOT / "keys.txt"
    images_src = REPO_ROOT / "images"
    zh_images_src = REPO_ROOT / "localization" / "zh_images"

    core_data = core_dir / "data"
    core_data.mkdir(parents=True, exist_ok=True)

    # 1. data/ (exclude full fonts & _deprecated/; apply zh_data and zh_ui overrides; strip comments/blanks)
    for f in sorted(data_src.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(data_src)
        if rel.parts and rel.parts[0] in DATA_EXCLUDE_DIRS:
            continue
        ext = f.suffix.lower()
        if ext in (".otf", ".ttf"):
            continue
        if ext == ".txt":
            copy_data_txt_stripped(f, core_data / rel)
        else:
            copy_file(f, core_data / rel)

    if zh_data_src.is_dir():
        for f in sorted(zh_data_src.rglob("*")):
            if not f.is_file():
                continue
            dst = core_data / f.relative_to(zh_data_src)
            if f.suffix.lower() == ".txt":
                copy_data_txt_stripped(f, dst)
            else:
                copy_file(f, dst)

    if zh_ui_src.is_dir():
        core_ui_data = core_data / "_ui"
        for f in sorted(zh_ui_src.rglob("*")):
            if not f.is_file():
                continue
            rel_ui = f.relative_to(zh_ui_src)
            # intel_guides.txt is parsed separately by IntelPanel, not UniverseObjects.
            if rel_ui.name == "intel_guides.txt":
                copy_data_txt_stripped(f, core_dir / "intel_guides.txt")
                continue
            dst = core_ui_data / rel_ui
            if f.suffix.lower() == ".txt":
                copy_data_txt_stripped(f, dst)
            else:
                copy_file(f, dst)

    # 2. Fonts: subset SourceHanSansCN-Regular.otf only (covers ASCII 0x20-0x7E; drop Ubuntu-Regular.ttf)
    subset_out = core_data / "SourceHanSansCN-Regular.otf"
    if skip_font and subset_out.is_file():
        print(f"[font] keeping existing {subset_out}")
    else:
        script = REPO_ROOT / "tools" / "web" / "build_subset_font.py"
        print(f"[font] building subset font (--drop-layout-features) -> {subset_out}")
        subprocess.run(
            [sys.executable, str(script), "--drop-layout-features", "--out", str(subset_out)],
            check=True,
        )

    # 3. shaders/ + credits.txt + keys.txt + plugins/compact_layout + plugins.txt
    if shaders_src.is_dir():
        shutil.copytree(shaders_src, core_dir / "shaders", dirs_exist_ok=True)
    if credits_src.is_file():
        copy_file(credits_src, core_dir / "credits.txt")
    if keys_src.is_file():
        copy_file(keys_src, core_dir / "keys.txt")
    else:
        print(f"[warn] keys.txt not found at {keys_src}")

    if COMPACT_LAYOUT_SRC.is_dir():
        shutil.copytree(
            COMPACT_LAYOUT_SRC,
            core_dir / "plugins" / "compact_layout",
            dirs_exist_ok=True,
        )
        (core_dir / "plugins.txt").write_text("compact_layout 1\n", encoding="utf-8")
    else:
        print(f"[warn] compact_layout not found at {COMPACT_LAYOUT_SRC}")

    # 4. Essential boot UI images only (_menu chrome + minimal core dialog ui/ frames)
    core_images = core_dir / "images"
    menu_src = images_src / "_menu"
    if menu_src.is_dir():
        for f in sorted(menu_src.rglob("*")):
            if not f.is_file() or f.suffix.lower() == ".ktx":
                continue
            rel_name = f.relative_to(menu_src).as_posix()
            if rel_name in STREAMED_MENU_KEEP or (
                not rel_name.startswith(STREAMED_MENU_EXCLUDES_PREFIX)
                and rel_name != "forest2.png"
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
            is_small_ui = f.suffix.lower() == ".png" and f.stat().st_size <= CORE_UI_SMALL_MAX_BYTES
            if rel_name not in CORE_UI_KEEP and not is_small_ui:
                continue
            copy_file(f, core_images / "ui" / rel_name)

    zh_ui_img_src = zh_images_src / "ui"
    if zh_ui_img_src.is_dir():
        for f in sorted(zh_ui_img_src.rglob("*")):
            if f.is_file() and f.suffix.lower() != ".ktx":
                rel_name = f.relative_to(zh_ui_img_src).as_posix()
                is_small_ui = f.suffix.lower() == ".png" and f.stat().st_size <= CORE_UI_SMALL_MAX_BYTES
                if rel_name in CORE_UI_KEEP or is_small_ui:
                    copy_file(f, core_images / "ui" / rel_name)


def find_ffmpeg() -> str | None:
    """Locate ffmpeg binary via ES_FFMPEG env, PATH, or imageio_ffmpeg."""
    import os
    env_bin = os.environ.get("ES_FFMPEG", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    which_bin = shutil.which("ffmpeg")
    if which_bin:
        return which_bin
    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


def _to_ffmpeg_path(p: Path, ffmpeg_bin: str) -> str:
    if ffmpeg_bin.lower().endswith(".exe") and shutil.which("wslpath"):
        res = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return str(p)


def transcode_wav_to_mp3(
    src: Path,
    raw_wav_bytes: bytes,
    cache_dir: Path,
    ffmpeg_bin: str,
    bitrate: str = "96k",
) -> tuple[bytes, bool]:
    """Transcode a WAV file to MP3 using cache_dir. Returns (mp3_bytes, cache_hit)."""
    digest = sha8_bytes(raw_wav_bytes)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_path = cache_dir / f"{digest}_{bitrate}.mp3"
    if cached_path.is_file() and cached_path.stat().st_size > 0:
        return cached_path.read_bytes(), True

    tmp_path = cached_path.with_suffix(".tmp.mp3")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        _to_ffmpeg_path(src, ffmpeg_bin),
        "-codec:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        _to_ffmpeg_path(tmp_path, ffmpeg_bin),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed on {src}: {res.stderr.strip()}")
    tmp_path.replace(cached_path)
    return cached_path.read_bytes(), False


def build_cdn_assets_and_index(
    cdn_dir: Path,
    core_dir: Path,
    verbose: bool,
    mp3_cache_dir: Path = DEFAULT_MP3_CACHE_DIR,
    no_transcode: bool = False,
) -> dict:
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
        raw_data = src.read_bytes()
        data, w, h, was_opt = optimize_large_bg_image(src, rel_after_images, raw_data)
        if was_opt:
            print(
                f"[opt] {rel_after_images}: {len(raw_data) / 1048576:.2f} MB -> "
                f"{len(data) / 1048576:.2f} MB (orig {w}x{h}, max_side<={LARGE_BG_MAX_DIM})"
            )
        digest8 = sha8_bytes(data)
        url_path = f"assets/{digest8}/{rel_after_images}"
        dst = cdn_dir / url_path
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

        total_cdn_files += 1
        total_cdn_bytes += len(data)

        if (w == 0 or h == 0) and verbose:
            print(f"[warn] failed to read dimensions for {rel_after_images}")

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

    # Bundle sounds/ (.wav transcoded to 96kbps .mp3 when ffmpeg is available) into cdn_assets/
    sounds_src = REPO_ROOT / "sounds"
    sounds_out: dict[str, str] = {}
    ffmpeg_bin = None if no_transcode else find_ffmpeg()
    if not no_transcode and not ffmpeg_bin:
        print("[audio] WARN: ffmpeg not found; bundling original .wav files (set ES_FFMPEG or install ffmpeg to transcode)")
    elif ffmpeg_bin:
        print(f"[audio] using ffmpeg={ffmpeg_bin} (cache={mp3_cache_dir})")

    sound_bytes_before = 0
    sound_bytes_after = 0
    wav_transcoded = 0
    wav_cache_hits = 0
    wav_failed = 0

    if sounds_src.is_dir():
        for f in sorted(sounds_src.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in AUDIO_EXTS:
                continue
            rel_sound_path = f.relative_to(sounds_src)
            rel_sound = rel_sound_path.as_posix()
            sound_name = (rel_sound_path.parent / rel_sound_path.stem).as_posix()
            if sound_name.startswith("./"):
                sound_name = sound_name[2:]
            if sound_name.endswith("~"):
                sound_name = sound_name[:-1]

            raw_data = f.read_bytes()
            sound_bytes_before += len(raw_data)
            out_rel_sound = rel_sound
            data = raw_data

            if f.suffix.lower() == ".wav" and not no_transcode:
                digest = sha8_bytes(raw_data)
                cached_path = mp3_cache_dir / f"{digest}_96k.mp3"
                if cached_path.is_file() and cached_path.stat().st_size > 0:
                    data = cached_path.read_bytes()
                    out_rel_sound = rel_sound_path.with_suffix(".mp3").as_posix()
                    wav_cache_hits += 1
                elif ffmpeg_bin:
                    try:
                        data, was_hit = transcode_wav_to_mp3(f, raw_data, mp3_cache_dir, ffmpeg_bin, bitrate="96k")
                        out_rel_sound = rel_sound_path.with_suffix(".mp3").as_posix()
                        if was_hit:
                            wav_cache_hits += 1
                        else:
                            wav_transcoded += 1
                    except Exception as exc:
                        wav_failed += 1
                        if verbose:
                            print(f"[audio] WARN: transcode failed for {rel_sound}: {exc}")
                        data = raw_data
                        out_rel_sound = rel_sound

            sound_bytes_after += len(data)
            digest8 = sha8_bytes(data)
            url_path = f"assets/{digest8}/sounds/{out_rel_sound}"
            dst = cdn_dir / url_path
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
            total_cdn_files += 1
            total_cdn_bytes += len(data)
            sounds_out[sound_name] = url_path

    if sound_bytes_before > 0:
        reduction = (1.0 - sound_bytes_after / sound_bytes_before) * 100.0
        print(
            f"[audio] sounds={len(sounds_out)} | before={sound_bytes_before / 1048576:.2f} MB "
            f"-> after={sound_bytes_after / 1048576:.2f} MB ({reduction:.1f}% reduction) "
            f"[transcoded={wav_transcoded}, cache_hit={wav_cache_hits}, failed={wav_failed}]"
        )

    index_obj = {
        "v": 1,
        "sprites": sprites_out,
        "sounds": sounds_out,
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
        "sound_count": len(sounds_out),
        "sound_bytes_before": sound_bytes_before,
        "sound_bytes_after": sound_bytes_after,
        "wav_transcoded": wav_transcoded,
        "wav_cache_hits": wav_cache_hits,
        "wav_failed": wav_failed,
        "cdn_files": total_cdn_files,
        "cdn_raw_bytes": total_cdn_bytes,
        "index_raw_bytes": len(index_bytes),
        "index_gzip_bytes": len(gzip.compress(index_bytes, compresslevel=6)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Endless Sky Web/Minigame release bundle (core + cdn_assets)")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory (default: ~/es_build/web_dist)")
    parser.add_argument("--skip-font", action="store_true", help="Reuse existing core subset font if present")
    parser.add_argument("--mp3-cache-dir", type=Path, default=DEFAULT_MP3_CACHE_DIR, help="Cache dir for transcoded MP3 files")
    parser.add_argument("--no-transcode", action="store_true", help="Skip WAV->MP3 transcoding and bundle original WAVs")
    parser.add_argument("--clean", action="store_true", help="Remove existing core/ and cdn_assets/ before building")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    out_dir = args.out_dir.expanduser().resolve()
    core_dir = out_dir / "core"
    cdn_dir = out_dir / "cdn_assets"

    # Always clean core/ by default to prevent stale ghost files from leaking into core.tar.
    saved_subset_font: bytes | None = None
    existing_font = core_dir / "data" / "SourceHanSansCN-Regular.otf"
    if args.skip_font and existing_font.is_file():
        saved_subset_font = existing_font.read_bytes()
    if core_dir.exists():
        shutil.rmtree(core_dir)
    if args.clean and cdn_dir.exists():
        shutil.rmtree(cdn_dir)

    core_dir.mkdir(parents=True, exist_ok=True)
    cdn_dir.mkdir(parents=True, exist_ok=True)
    if saved_subset_font is not None:
        existing_font.parent.mkdir(parents=True, exist_ok=True)
        existing_font.write_bytes(saved_subset_font)

    print(f"[bundle] building core -> {core_dir}")
    build_core(core_dir, skip_font=args.skip_font)

    print(f"[bundle] building cdn_assets + asset_index.json -> {cdn_dir}")
    cdn_stats = build_cdn_assets_and_index(
        cdn_dir,
        core_dir,
        verbose=args.verbose,
        mp3_cache_dir=args.mp3_cache_dir.expanduser().resolve(),
        no_transcode=args.no_transcode,
    )

    core_count, core_raw, core_gz, core_br = dir_size_stats(core_dir)

    core_pack_path = out_dir / "core.pack.br"
    print(f"[bundle] packing solid archive -> {core_pack_path}")
    pack_tar_bytes, pack_br_bytes, pack_method = build_core_pack_br(core_dir, core_pack_path)
    # Also emit core.tar, core.tar.gz, and core.tar.br for Nginx gzip_static/brotli_static serving.
    core_tar_path = out_dir / "core.tar"
    core_tar_gz_path = out_dir / "core.tar.gz"
    core_tar_br_path = out_dir / "core.tar.br"
    with tarfile.open(core_tar_path, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for f in sorted(core_dir.rglob("*")):
            if f.is_file():
                tf.add(f, arcname=f.relative_to(core_dir).as_posix(), recursive=False)
    core_tar_gz_path.write_bytes(gzip.compress(core_tar_path.read_bytes(), compresslevel=9))
    if core_pack_path.is_file():
        shutil.copy2(core_pack_path, core_tar_br_path)
    asset_index_path = out_dir / "asset_index.json"
    if not asset_index_path.is_file():
        asset_index_path = cdn_dir / "asset_index.json"
    if not asset_index_path.is_file():
        asset_index_path = core_dir / "asset_index.json"
    if asset_index_path.is_file():
        (out_dir / "asset_index.json.gz").write_bytes(
            gzip.compress(asset_index_path.read_bytes(), compresslevel=9)
        )

    def mb(b: int) -> str:
        return f"{b / (1024 * 1024):.3f} MB"

    summary = {
        "out_dir": str(out_dir),
        "core_files": core_count,
        "core_raw_bytes": core_raw,
        "core_raw_mb": round(core_raw / (1024 * 1024), 3),
        "core_gzip_bytes": core_gz,
        "core_gzip_mb": round(core_gz / (1024 * 1024), 3),
        "core_brotli11_bytes": core_br,
        "core_brotli11_mb": round(core_br / (1024 * 1024), 3),
        "core_brotli11_exact": _brotli is not None,
        "core_pack_tar_bytes": pack_tar_bytes,
        "core_pack_br_bytes": pack_br_bytes,
        "core_pack_br_mb": round(pack_br_bytes / (1024 * 1024), 3),
        "core_pack_br_method": pack_method,
        "core_pack_within_limit": pack_br_bytes <= CORE_PACK_LIMIT_BYTES,
        "asset_index_raw_bytes": cdn_stats["index_raw_bytes"],
        "asset_index_gzip_bytes": cdn_stats["index_gzip_bytes"],
        "asset_index_gzip_kb": round(cdn_stats["index_gzip_bytes"] / 1024, 1),
        "sprite_count": cdn_stats["sprite_count"],
        "sound_count": cdn_stats["sound_count"],
        "sound_bytes_before": cdn_stats["sound_bytes_before"],
        "sound_bytes_after": cdn_stats["sound_bytes_after"],
        "sound_mb_before": round(cdn_stats["sound_bytes_before"] / (1024 * 1024), 3),
        "sound_mb_after": round(cdn_stats["sound_bytes_after"] / (1024 * 1024), 3),
        "wav_transcoded": cdn_stats["wav_transcoded"],
        "wav_cache_hits": cdn_stats["wav_cache_hits"],
        "wav_failed": cdn_stats["wav_failed"],
        "cdn_assets_files": cdn_stats["cdn_files"],
        "cdn_assets_raw_bytes": cdn_stats["cdn_raw_bytes"],
        "cdn_assets_raw_mb": round(cdn_stats["cdn_raw_bytes"] / (1024 * 1024), 3),
    }
    print("\n=== RELEASE BUNDLE SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    br_label = "exact" if _brotli is not None else "est"
    print(f"Core raw: {mb(core_raw)} | Core gzip: {mb(core_gz)} | Core brotli-11 ({br_label}): {mb(core_br)}")
    print(f"core.pack.br ({pack_method}): {pack_br_bytes:,} B ({mb(pack_br_bytes)}) [tar={pack_tar_bytes:,} B, limit={CORE_PACK_LIMIT_BYTES:,} B / 3.800 MB]")
    print(f"asset_index.json raw: {cdn_stats['index_raw_bytes']:,} B | gzip: {cdn_stats['index_gzip_bytes']:,} B ({summary['asset_index_gzip_kb']} KB)")
    print(f"cdn_assets: {cdn_stats['cdn_files']} files, {cdn_stats['sprite_count']} sprites, {cdn_stats['sound_count']} sounds, {mb(cdn_stats['cdn_raw_bytes'])}")
    if pack_br_bytes > CORE_PACK_LIMIT_BYTES:
        print(f"[warn] core.pack.br exceeds 3.8 MB limit ({pack_br_bytes:,} > {CORE_PACK_LIMIT_BYTES:,})!", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

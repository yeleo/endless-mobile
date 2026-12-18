#!/usr/bin/env python3
"""Stage version-matched Remis data and the Android assets in an isolated checkout."""

import argparse
import hashlib
import os
import re
import tarfile
import urllib.request
import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parents[1]
ASSETS = APP_DIR / "src" / "main" / "assets" / "endless-sky-data"

# Directories that are copied verbatim from the repo root into the assets tree.
ASSET_DIRS = ["shaders"]
ASSET_FILES = ["credits.txt"]

# Placeholders that only need materializing once, from a git checkout that stored
# them as one-line text files. Maps destination -> target, relative to APP_DIR.
LINK_PLACEHOLDERS = {
    "jni/src/SDL2": "jni/src/SDL2-2.0.20/include",
    "src/main/java/org/libsdl":
        "jni/src/SDL2-2.0.20/android-project/app/src/main/java/org/libsdl",
    "src/main/res/mipmap-hdpi/ic_launcher.png": "icons/icon_128x128.png",
    "src/main/res/mipmap-mdpi/ic_launcher.png": "icons/icon_48x48.png",
    "src/main/res/mipmap-xhdpi/ic_launcher.png": "icons/icon_128x128.png",
    "src/main/res/mipmap-xxhdpi/ic_launcher.png": "icons/icon_256x256.png",
    "src/main/res/mipmap-xxxhdpi/ic_launcher.png": "icons/icon_256x256.png",
}

SKIP_DIRS = {".translation_memory_backups", ".git"}


DEPENDENCIES = {
    "libjpeg-turbo": ("https://downloads.sourceforge.net/project/libjpeg-turbo/2.1.3/libjpeg-turbo-2.1.3.tar.gz",
                      "467b310903832b033fe56cd37720d1b73a6a3bd0171dbf6ff0b620385f4f76d0"),
    "libpng": ("https://download.sourceforge.net/libpng/libpng-1.6.37.tar.gz",
               "daeb2620d829575513e35fecc83f0d3791a620b9b93d800b763542ece9390fb4"),
    "SDL2": ("https://www.libsdl.org/release/SDL2-2.0.20.tar.gz",
             "c56aba1d7b5b0e7e999e4a7698c70b63a3394ff9704b5f6e1c57e0c16f04dd06"),
    "freetype": ("https://downloads.sourceforge.net/project/freetype/freetype2/2.13.2/freetype-2.13.2.tar.gz",
                 "1ac27e16c134a7f2ccea177faba19801131116fd682efc1f5737037c5db224b5"),
}


def prepare_dependencies() -> None:
    cache = Path(os.environ.get("ES_ANDROID_DEPENDENCY_CACHE", APP_DIR / "dependencies"))
    for name, (url, expected) in DEPENDENCIES.items():
        archive = cache / f"{name}.tar.gz"
        if archive.is_file():
            content = archive.read_bytes()
        else:
            with urllib.request.urlopen(url, timeout=90) as response:
                content = response.read()
        if hashlib.sha256(content).hexdigest() != expected:
            raise SystemExit(f"依赖校验失败：{archive}")
        if not archive.is_file():
            cache.mkdir(parents=True, exist_ok=True)
            archive.write_bytes(content)
        extract_kwargs = {"filter": "data"} if sys.version_info >= (3, 12) else {}
        with tarfile.open(archive) as source:
            source.extractall(APP_DIR / "jni" / "src", **extract_kwargs)


def is_placeholder(path: Path) -> bool:
    """True for a git symlink stored as a short one-line text file.

    Binary files that happen to be small (a 48px PNG) must not be mistaken for
    one, so the content has to be plain ASCII text.
    """
    if not path.is_file() or path.stat().st_size >= 512:
        return False
    try:
        text = path.read_bytes().decode("ascii")
    except UnicodeDecodeError:
        return False
    return len(text.splitlines()) == 1 and ("/" in text or "\\" in text)


def resolve_target(target: str) -> Path:
    """A placeholder target is relative to its own directory; ours are all
    reachable from either the app directory or the repository root."""
    under_app = APP_DIR / target
    return under_app if under_app.exists() else REPO_ROOT / target


def copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for entry in sorted(src.iterdir()):
        if entry.name == "release_package_manifest.json":
            continue
        if entry.is_dir():
            if entry.name in SKIP_DIRS:
                continue
            count += copy_tree(entry, dst / entry.name)
        else:
            (dst / entry.name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, dst / entry.name)
            count += 1
    return count


def _image_base_key(filename: str) -> str:
    """Strip extension, @2x suffix, frame index (-0..N), and blending suffix (+/-/=/~)."""
    stem = Path(filename).stem
    stem = re.sub(r"@\dx$", "", stem)
    stem = re.sub(r"[+-=~]?\d+$", lambda m: "" if m.group(0)[0] in "+-=~" else m.group(0), stem)
    return stem.rstrip("+-=~")


def overlay_zh_images(src: Path, dst: Path, dry_run: bool = False) -> tuple[int, int]:
    """Overlay localized images from localization/zh_images/ onto assets/images/.

    Removes shadowed .ktx/.png/.jpg siblings sharing the same sprite base key
    (e.g. label/arachi=.ktx when overlaying label/arachi+.png).
    Returns (overlaid_count, removed_shadow_count).
    """
    overlaid = 0
    removed = 0
    for entry in sorted(src.rglob("*")):
        if not entry.is_file():
            continue
        rel = entry.relative_to(src)
        target = dst / rel
        base_key = _image_base_key(entry.name)
        shadows: list[Path] = []
        if target.parent.is_dir():
            for sib in sorted(target.parent.iterdir()):
                if sib.is_file() and sib != target and _image_base_key(sib.name) == base_key:
                    shadows.append(sib)
        if dry_run:
            shadow_names = ", ".join(s.name for s in shadows) if shadows else "none"
            print(f"  [dry-run] zh_images/{rel.as_posix()} -> {target.relative_to(REPO_ROOT).as_posix()} (replaces: {shadow_names})")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            for sib in shadows:
                sib.unlink()
            shutil.copy2(entry, target)
        overlaid += 1
        removed += len(shadows)
    return overlaid, removed


def replace_with_dir(src: Path, dst: Path) -> int:
    if dst.is_symlink():
        dst.unlink()
    elif dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    return copy_tree(src, dst)


def materialize_placeholders() -> None:
    for rel, target in LINK_PLACEHOLDERS.items():
        dest = APP_DIR / rel
        if dest.exists() and not is_placeholder(dest):
            continue
        src = resolve_target(target)
        if not src.exists():
            raise SystemExit(f"无法装配 {rel}，缺少 {target}，请先安装编译依赖")
        if dest.exists():
            dest.unlink()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        print(f"  {rel} <- {target}")


BUILTIN_PLUGIN_DEFAULTS = {
    "android": {
        "compact_layout": 1,
        "additional.command.buttons.radial": 0,
        "too.many.asteroids": 0,
        "no.more.mereti.mines": 0,
    },
    "desktop": {
        "compact_layout": 0,
        "additional.command.buttons.radial": 0,
        "too.many.asteroids": 0,
        "no.more.mereti.mines": 0,
    },
    "web": {
        "compact_layout": 0,
        "additional.command.buttons.radial": 0,
        "too.many.asteroids": 0,
        "no.more.mereti.mines": 0,
    },
}


def write_default_plugins_txt(dst: Path, platform: str) -> None:
    defaults = BUILTIN_PLUGIN_DEFAULTS[platform]
    lines = ["state"] + [f"\t{name} {state}" for name, state in defaults.items()]
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="组装打进 APK 的资源")
    parser.add_argument("--zh", type=Path, default=None, help="可选：外部译文 data 覆盖目录")
    parser.add_argument("--platform", choices=sorted(BUILTIN_PLUGIN_DEFAULTS), default="android",
                        help="目标平台，用于生成默认内置插件开关 plugins.txt（默认 android）")
    parser.add_argument("--skip-deps", action="store_true", help="跳过依赖包下载与解压，仅装配资源与占位符")
    parser.add_argument("--dry-run", action="store_true", help="仅校验并打印资源装配与 zh_images 覆盖路径，不修改工作区")
    args = parser.parse_args()

    zh_images = REPO_ROOT / "localization" / "zh_images"
    if args.dry_run:
        print(f"[dry-run] skeleton={REPO_ROOT / 'data'} -> {ASSETS / 'data'}")
        print(f"[dry-run] zh_data={REPO_ROOT / 'localization' / 'zh_data'}")
        print(f"[dry-run] zh_ui={REPO_ROOT / 'localization' / 'zh_ui'}")
        if zh_images.is_dir():
            overlaid, removed = overlay_zh_images(zh_images, ASSETS / "images", dry_run=True)
            print(f"[dry-run] zh_images: {overlaid} 张命中覆盖, {removed} 个旧纹理将被替换")
        else:
            print("[dry-run] zh_images: 目录不存在")
        return 0

    if not args.skip_deps:
        prepare_dependencies()
    print("物化 git 符号链接占位：")
    materialize_placeholders()

    skeleton = REPO_ROOT / "data"
    out_data = ASSETS / "data"
    replace_with_dir(skeleton, out_data)

    zh_data = REPO_ROOT / "localization" / "zh_data"
    if zh_data.is_dir():
        copy_tree(zh_data, out_data)

    if args.zh is not None:
        overlay = args.zh.resolve()
        if not overlay.is_dir() or overlay == skeleton.resolve() or skeleton.resolve() in overlay.parents:
            raise SystemExit(f"无效的译文覆盖目录：{overlay}")
        copy_tree(overlay, out_data)

    zh_ui = REPO_ROOT / "localization" / "zh_ui"
    if zh_ui.is_dir():
        copy_tree(zh_ui, out_data / "_ui")

    if zh_images.is_dir():
        overlaid, removed = overlay_zh_images(zh_images, ASSETS / "images", dry_run=False)
        print(f"zh_images: 已覆盖 {overlaid} 张（清理旧纹理 {removed} 个）")

    for name in ASSET_DIRS:
        replace_with_dir(REPO_ROOT / name, ASSETS / name)
        print(f"{name}: 已刷新")
    for name in ASSET_FILES:
        dst_file = ASSETS / name
        if dst_file.is_symlink() or dst_file.exists():
            dst_file.unlink()
        shutil.copy2(REPO_ROOT / name, dst_file)
        print(f"{name}: 已刷新")

    write_default_plugins_txt(ASSETS / "plugins.txt", args.platform)
    print(f"plugins.txt ({args.platform}): 已生成")

    return 0


if __name__ == "__main__":
    sys.exit(main())

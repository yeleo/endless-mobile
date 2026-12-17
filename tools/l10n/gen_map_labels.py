#!/usr/bin/env python3
"""Generate Chinese transparent watermark PNGs for star map region labels.

Reads original PNGs from endless-mobile/images/label/ to match exact dimensions,
color, and watermark alpha, and renders Chinese labels using
endless-mobile/data/SourceHanSansCN-Regular.otf into
endless-mobile/localization/zh_images/label/.
Also generates a 23-in-1 dark-space preview sheet to ../state/map_labels_preview.png.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_LABEL_DIR = REPO_ROOT / "images" / "label"
OUT_LABEL_DIR = REPO_ROOT / "localization" / "zh_images" / "label"
FONT_PATH = REPO_ROOT / "data" / "SourceHanSansCN-Regular.otf"
DEFAULT_PREVIEW_PATH = REPO_ROOT.parent / "state" / "map_labels_preview.png"

LABELS: dict[str, str] = {
    "arachi+.png": "阿拉奇",
    "core+.png": "核心星区",
    "deep+.png": "深空星区",
    "dirt belt+.png": "尘埃带",
    "earth+.png": "地球",
    "gegno+.png": "格格诺",
    "graveyard+.png": "余烬墓场",
    "hai+.png": "海伊族",
    "incipias+.png": "因西皮亚斯",
    "kimek+.png": "基梅克",
    "korath+.png": "科拉斯",
    "north+.png": "北境星区",
    "outer limits+.png": "外域边疆",
    "paradise+.png": "天堂星域",
    "rim+.png": "南缘星区",
    "saryds+.png": "萨里德",
    "south+.png": "南境星区",
    "successors+.png": "继业者",
    "tangled shroud+.png": "纠缠帷幕",
    "twilight+.png": "暮光星域",
    "umbral+.png": "幽影试炼域",
    "wanderers+.png": "漫游者",
    "waste+.png": "余烬荒原",
}


def sample_style(src_path: Path) -> tuple[tuple[int, int], tuple[int, int, int], int]:
    """Return (size, dominant_rgb, max_alpha) from an original label PNG."""
    with Image.open(src_path) as im:
        rgba = im.convert("RGBA")
        size = rgba.size
        pixels = list(rgba.getdata())
    visible = [p for p in pixels if p[3] >= 24]
    if not visible:
        return size, (187, 191, 65), 48
    max_alpha = max(p[3] for p in visible)
    top = [p for p in visible if p[3] >= max(24, max_alpha - 10)]
    r = round(sum(p[0] for p in top) / len(top))
    g = round(sum(p[1] for p in top) / len(top))
    b = round(sum(p[2] for p in top) / len(top))
    return size, (r, g, b), max_alpha


def render_vertical(
    text: str,
    size: tuple[int, int],
    rgb: tuple[int, int, int],
    max_alpha: int,
    font_path: Path,
) -> Image.Image:
    w, h = size
    chars = list(text)
    n = len(chars)
    target_w = w * 0.76
    target_h = h * 0.86

    font_size = int(min(target_w, target_h / max(1, n * 1.15)))
    while font_size > 10:
        font = ImageFont.truetype(str(font_path), font_size)
        boxes = [font.getbbox(c) for c in chars]
        max_cw = max(b[2] - b[0] for b in boxes)
        sum_ch = sum(b[3] - b[1] for b in boxes)
        if max_cw <= target_w and sum_ch * 1.15 <= target_h:
            break
        font_size -= 1

    font = ImageFont.truetype(str(font_path), font_size)
    boxes = [font.getbbox(c) for c in chars]
    heights = [b[3] - b[1] for b in boxes]
    total_ch = sum(heights)
    gap = (target_h - total_ch) / max(1, n - 1) if n > 1 else 0.0
    gap = min(gap, font_size * 0.45)
    total_block_h = total_ch + gap * max(0, n - 1)

    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    y = (h - total_block_h) / 2.0
    for c, box, ch in zip(chars, boxes, heights):
        cw = box[2] - box[0]
        x = (w - cw) / 2.0 - box[0]
        draw.text((x, y - box[1]), c, fill=255, font=font)
        y += ch + gap

    return apply_watermark_style(mask, rgb, max_alpha)


def render_horizontal(
    text: str,
    size: tuple[int, int],
    rgb: tuple[int, int, int],
    max_alpha: int,
    font_path: Path,
) -> Image.Image:
    w, h = size
    chars = list(text)
    n = len(chars)
    target_w = w * 0.88
    target_h = h * 0.72

    font_size = int(min(target_h, target_w / max(1, n)))
    font_size = max(12, font_size)
    while font_size > 10:
        font = ImageFont.truetype(str(font_path), font_size)
        boxes = [font.getbbox(c) for c in chars]
        sum_cw = sum(b[2] - b[0] for b in boxes)
        max_ch = max(b[3] - b[1] for b in boxes)
        if sum_cw <= target_w and max_ch <= target_h:
            break
        font_size -= 1

    font = ImageFont.truetype(str(font_path), font_size)
    boxes = [font.getbbox(c) for c in chars]
    widths = [b[2] - b[0] for b in boxes]
    sum_cw = sum(widths)

    # Subtle tracking on wide banners (capped so characters still read as a single word)
    max_tracking = font_size * 0.35
    extra_space = max(0.0, target_w - sum_cw)
    tracking = min(max_tracking, extra_space / max(1, n - 1)) if n > 1 else 0.0
    total_w = sum_cw + tracking * max(0, n - 1)

    full_box = font.getbbox(text)
    text_h = full_box[3] - full_box[1]

    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    x = (w - total_w) / 2.0
    y = (h - text_h) / 2.0 - full_box[1]
    for c, box, cw in zip(chars, boxes, widths):
        draw.text((x - box[0], y), c, fill=255, font=font)
        x += cw + tracking

    return apply_watermark_style(mask, rgb, max_alpha)


def apply_watermark_style(
    mask: Image.Image,
    rgb: tuple[int, int, int],
    max_alpha: int,
) -> Image.Image:
    """Apply subtle glow and scale alpha to match original star map watermark."""
    glow = mask.filter(ImageFilter.GaussianBlur(radius=1.5))
    mask_px = mask.getdata()
    glow_px = glow.getdata()

    scaled_alpha = []
    for m, g in zip(mask_px, glow_px):
        combined = min(255.0, m * 0.88 + g * 0.28)
        a = int(round(combined * max_alpha / 255.0))
        scaled_alpha.append(a)

    out = Image.new("RGBA", mask.size, (*rgb, 0))
    alpha_img = Image.new("L", mask.size)
    alpha_img.putdata(scaled_alpha)
    out.putalpha(alpha_img)
    return out


def build_preview(items: list[tuple[str, str, tuple[int, int], Path]], preview_path: Path) -> None:
    cols = 4
    rows = (len(items) + cols - 1) // cols
    cell_w, cell_h = 360, 220
    pad = 16
    header_h = 56
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = header_h + rows * cell_h + (rows + 1) * pad

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (6, 9, 18, 255))
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.truetype(str(FONT_PATH), 22)
    meta_font = ImageFont.truetype(str(FONT_PATH), 14)

    draw.text(
        (pad, 16),
        "《沧茫星穹》星图区域中文透明标签 23 合 1 预览 (100% 匹配原图尺寸与水印透明度)",
        fill=(215, 225, 240, 255),
        font=title_font,
    )

    for idx, (fname, zh_text, orig_size, out_path) in enumerate(items):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (cell_w + pad)
        y0 = header_h + pad + r * (cell_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h], fill=(12, 17, 30, 255), outline=(45, 58, 82, 255), width=1)

        with Image.open(out_path) as lbl:
            lbl_rgba = lbl.convert("RGBA")
        # Scale down to fit preview box while preserving aspect ratio
        max_iw, max_ih = cell_w - 24, cell_h - 48
        scale = min(1.0, max_iw / lbl_rgba.width, max_ih / lbl_rgba.height)
        nw = max(1, int(round(lbl_rgba.width * scale)))
        nh = max(1, int(round(lbl_rgba.height * scale)))
        if (nw, nh) != lbl_rgba.size:
            lbl_disp = lbl_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
        else:
            lbl_disp = lbl_rgba

        ix = x0 + (cell_w - nw) // 2
        iy = y0 + 10 + (max_ih - nh) // 2
        draw.rectangle([ix - 1, iy - 1, ix + nw, iy + nh], outline=(35, 45, 65, 255), width=1)
        canvas.alpha_composite(lbl_disp, (ix, iy))

        caption = f"{fname}  ({orig_size[0]}x{orig_size[1]})  {zh_text}"
        draw.text((x0 + 10, y0 + cell_h - 26), caption, fill=(180, 195, 215, 255), font=meta_font)

    preview_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(preview_path, "PNG")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 23 张星图区域中文透明 PNG 及预览拼图")
    parser.add_argument("--preview", type=Path, default=DEFAULT_PREVIEW_PATH, help="预览拼图输出路径")
    parser.add_argument("--no-preview", action="store_true", help="跳过生成预览拼图")
    args = parser.parse_args()

    if not FONT_PATH.is_file():
        raise SystemExit(f"缺少字体文件: {FONT_PATH}")

    src_files = sorted(p.name for p in SRC_LABEL_DIR.glob("*.png"))
    missing_map = [f for f in src_files if f not in LABELS]
    if missing_map:
        raise SystemExit(f"LABELS 映射缺少文件: {missing_map}")

    OUT_LABEL_DIR.mkdir(parents=True, exist_ok=True)
    generated: list[tuple[str, str, tuple[int, int], Path]] = []

    for fname in src_files:
        src_path = SRC_LABEL_DIR / fname
        out_path = OUT_LABEL_DIR / fname
        size, rgb, max_alpha = sample_style(src_path)
        zh_text = LABELS[fname]

        if size[0] < size[1] * 0.5:
            img = render_vertical(zh_text, size, rgb, max_alpha, FONT_PATH)
        else:
            img = render_horizontal(zh_text, size, rgb, max_alpha, FONT_PATH)

        assert img.size == size, f"{fname}: size mismatch {img.size} != {size}"
        img.save(out_path, "PNG")
        generated.append((fname, zh_text, size, out_path))
        print(f"  {fname:22s} {size[0]:3d}x{size[1]:<3d} rgb={rgb} maxA={max_alpha} -> {zh_text}")

    if not args.no_preview:
        build_preview(generated, args.preview)
        print(f"预览拼图已生成: {args.preview}")

    print(f"共生成 {len(generated)} 张星图标签 PNG 至 {OUT_LABEL_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

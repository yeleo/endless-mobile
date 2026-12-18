#!/usr/bin/env python3
"""Extract the Chinese title '沧茫星穹' from state/logo_mockup.jpg into
transparent RGBA PNG(s) matching endless-mobile/images/_menu/title*.png,
and generate a dark-background comparison preview (state/logo_preview.png).
"""

from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_MENU_DIR = REPO_ROOT / "images" / "_menu"
DST_MENU_DIR = REPO_ROOT / "localization" / "zh_images" / "_menu"
DEFAULT_MOCKUP = REPO_ROOT.parent / "state" / "logo_mockup.jpg"
DEFAULT_PREVIEW = REPO_ROOT.parent / "state" / "logo_preview.png"

# Crop box in state/logo_mockup.jpg (2934x1344) isolating '沧茫星穹'
# without the sun above, the 'ENDLESS SKY' subtitle below, or side menus.
CROP_BOX = (1220, 188, 1865, 350)


def _connected_component_filter(mask: np.ndarray, min_area: int) -> np.ndarray:
    """Keep only 8-connected components in boolean `mask` with area >= min_area."""
    h, w = mask.shape
    visited = np.zeros((h, w), dtype=bool)
    keep = np.zeros((h, w), dtype=bool)

    ys, xs = np.where(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visited[sy, sx]:
            continue
        comp: list[tuple[int, int]] = []
        queue: deque[tuple[int, int]] = deque([(sy, sx)])
        visited[sy, sx] = True
        while queue:
            cy, cx = queue.popleft()
            comp.append((cy, cx))
            y0, y1 = max(0, cy - 1), min(h, cy + 2)
            x0, x1 = max(0, cx - 1), min(w, cx + 2)
            for ny in range(y0, y1):
                for nx in range(x0, x1):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
        if len(comp) >= min_area:
            for cy, cx in comp:
                keep[cy, cx] = True
    return keep


def extract_transparent_logo(mockup_path: Path) -> Image.Image:
    """Crop '沧茫星穹', remove dark space & stray stars, preserve glow & gradient."""
    with Image.open(mockup_path) as im:
        crop = im.convert("RGB").crop(CROP_BOX)

    arr = np.asarray(crop, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    # Estimate background floor from the dark border strip of the crop.
    border_pixels = np.concatenate([
        arr[:8, :, :].reshape(-1, 3),
        arr[-8:, :, :].reshape(-1, 3),
        arr[:, :12, :].reshape(-1, 3),
        arr[:, -12:, :].reshape(-1, 3),
    ], axis=0)
    bg_rgb = np.percentile(border_pixels, 60, axis=0)

    # Subtract background and compute perceptual luminance / max-channel signal.
    fg = np.clip(arr - bg_rgb[None, None, :], 0.0, 255.0)
    signal = np.maximum(
        0.299 * fg[:, :, 0] + 0.587 * fg[:, :, 1] + 0.114 * fg[:, :, 2],
        fg.max(axis=2) * 0.85,
    )

    # Identify core glyphs + meaningful glow vs. stray background stars.
    core_mask = signal > 22.0
    kept_core = _connected_component_filter(core_mask, min_area=18)

    # Dilate kept core slightly to retain soft outer glow and anti-aliased fringes.
    glow_region = Image.fromarray((kept_core.astype(np.uint8) * 255), mode="L").filter(
        ImageFilter.MaxFilter(size=13)
    )
    glow_region_mask = np.asarray(glow_region, dtype=np.float32) / 255.0
    glow_region_mask = np.asarray(
        Image.fromarray((glow_region_mask * 255).astype(np.uint8), mode="L").filter(
            ImageFilter.GaussianBlur(radius=3.5)
        ),
        dtype=np.float32,
    ) / 255.0

    # Smooth alpha ramp: suppress low noise (<8), full opacity above ~105.
    alpha = np.clip((signal - 8.0) / 96.0, 0.0, 1.0)
    # Apply soft gamma so metallic midtones stay solid while glow stays gentle.
    alpha = np.power(alpha, 0.78) * glow_region_mask

    # Un-premultiply color slightly where alpha is low so dark space doesn't muddy edges.
    safe_a = np.maximum(alpha, 0.08)
    rgb_out = np.clip(fg / safe_a[:, :, None], 0.0, 255.0)
    # Keep high-opacity core faithful to original metallic gradient.
    blend = np.clip((alpha - 0.35) / 0.55, 0.0, 1.0)[:, :, None]
    rgb_final = np.clip(blend * arr + (1.0 - blend) * rgb_out, 0.0, 255.0)

    rgba = np.dstack([rgb_final, np.clip(alpha * 255.0, 0.0, 255.0)]).astype(np.uint8)
    out = Image.fromarray(rgba, mode="RGBA")

    # Trim transparent margins cleanly.
    bbox = out.getbbox()
    if bbox is not None:
        out = out.crop(bbox)
    return out


def fit_to_target(logo: Image.Image, target_size: tuple[int, int], pad_ratio: float = 0.04) -> Image.Image:
    """Center-fit `logo` into `target_size` RGBA canvas with subtle padding."""
    tw, th = target_size
    avail_w = max(1, int(round(tw * (1.0 - pad_ratio * 2))))
    avail_h = max(1, int(round(th * (1.0 - pad_ratio * 2))))
    scale = min(avail_w / logo.width, avail_h / logo.height)
    new_w = max(1, int(round(logo.width * scale)))
    new_h = max(1, int(round(logo.height * scale)))

    resized = logo.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ox = (tw - new_w) // 2
    oy = (th - new_h) // 2
    canvas.alpha_composite(resized, (ox, oy))
    return canvas


def build_preview(orig_path: Path, new_im: Image.Image, preview_path: Path) -> None:
    """Save a deep-space black comparison preview: original English vs new Chinese."""
    with Image.open(orig_path) as im:
        orig_im = im.convert("RGBA")

    # Render at 2x for crisp inspection in preview
    scale = 2
    ow, oh = orig_im.width * scale, orig_im.height * scale
    nw, nh = new_im.width * scale, new_im.height * scale
    pad = 20
    label_h = 22
    w = max(ow, nw) + pad * 2
    h = pad * 3 + label_h * 2 + oh + nh

    canvas = Image.new("RGBA", (w, h), (7, 10, 18, 255))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, pad - 4), f"Original ({orig_path.name} {orig_im.width}x{orig_im.height})", fill=(170, 185, 210, 255))
    orig_2x = orig_im.resize((ow, oh), Image.Resampling.LANCZOS)
    draw.rectangle([pad - 2, pad + label_h - 2, pad + ow + 2, pad + label_h + oh + 2], outline=(40, 52, 75, 255))
    canvas.alpha_composite(orig_2x, (pad, pad + label_h))

    y2 = pad * 2 + label_h + oh
    draw.text((pad, y2 - 4), f"New Chinese ({new_im.width}x{new_im.height}, RGBA)", fill=(130, 215, 255, 255))
    new_2x = new_im.resize((nw, nh), Image.Resampling.LANCZOS)
    draw.rectangle([pad - 2, y2 + label_h - 2, pad + nw + 2, y2 + label_h + nh + 2], outline=(45, 90, 130, 255))
    canvas.alpha_composite(new_2x, (pad, y2 + label_h))

    preview_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(preview_path, format="PNG")


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract Chinese title logo from mockup into zh_images/_menu/")
    parser.add_argument("--mockup", type=Path, default=DEFAULT_MOCKUP, help="Input mockup image path")
    parser.add_argument("--preview", type=Path, default=DEFAULT_PREVIEW, help="Output comparison preview PNG")
    args = parser.parse_args()

    if not args.mockup.is_file():
        raise SystemExit(f"Missing mockup image: {args.mockup}")

    title_files = sorted(SRC_MENU_DIR.glob("title*.png"))
    if not title_files:
        raise SystemExit(f"No title*.png found in {SRC_MENU_DIR}")

    logo = extract_transparent_logo(args.mockup)
    print(f"Extracted raw logo from {args.mockup.name}: {logo.width}x{logo.height}")

    DST_MENU_DIR.mkdir(parents=True, exist_ok=True)
    first_out: Image.Image | None = None
    for src_file in title_files:
        with Image.open(src_file) as ref:
            target_size = ref.size
        out_im = fit_to_target(logo, target_size)
        out_path = DST_MENU_DIR / src_file.name
        out_im.save(out_path, format="PNG")
        if first_out is None:
            first_out = out_im
        print(f"Saved {out_path.relative_to(REPO_ROOT).as_posix()} ({out_im.width}x{out_im.height}, {out_im.mode})")

    assert first_out is not None
    build_preview(title_files[0], first_out, args.preview)
    print(f"Preview saved to: {args.preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Generate soft ice-cyan / pale blue-green harmless energy mist replacements
for P0#4 blood-0.png..blood-6.png particles, respecting the original frames'
centroids, expansion radii, and soft cloud-to-ring dissipation feel.

Also outputs:
- ../state/blood_effect_preview.png (top/bottom 7-frame comparison montage)
- ../state/blood_effect_anim.gif (side-by-side looping 7-frame animation)
"""

from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_EFFECT_DIR = REPO_ROOT / "images" / "effect"
DST_EFFECT_DIR = REPO_ROOT / "localization" / "zh_images" / "effect"
DEFAULT_PREVIEW = REPO_ROOT.parent / "state" / "blood_effect_preview.png"
DEFAULT_ANIM = REPO_ROOT.parent / "state" / "blood_effect_anim.gif"

# Per-frame spatial specs derived from original blood-0..6.png centroids & radii:
# (cx, cy, core_radius, outer_radius, max_alpha, ring_weight, aspect_y)
FRAME_SPECS: list[tuple[float, float, float, float, float, float, float]] = [
    (27.4, 18.1, 6.2, 11.5, 178.0, 0.00, 1.45),  # 0: elongated upper-center puff
    (28.9, 20.3, 5.4, 8.8,  172.0, 0.00, 1.00),  # 1: compact soft orb
    (29.7, 29.9, 7.0, 11.8, 190.0, 0.00, 0.95),  # 2: centered soft mist cluster
    (28.0, 31.0, 8.2, 13.8, 178.0, 0.10, 1.00),  # 3: expanding soft cloud
    (29.5, 28.1, 6.5, 19.5, 158.0, 0.48, 1.05),  # 4: core + diffuse outer wisps
    (29.2, 31.0, 0.0, 22.0, 68.0,  0.88, 1.00),  # 5: soft annular mist ring
    (29.3, 29.7, 0.0, 23.0, 42.0,  0.95, 1.00),  # 6: faint wide ring dissipation
]


def _make_mist_field(
    w: int,
    h: int,
    frame_idx: int,
    rng: random.Random,
) -> np.ndarray:
    """Build a normalized [0, 1] organic mist density field using multi-layer
    Gaussian-blurred puffs and fine micro-dust (no hard lines or sparks).
    """
    cx, cy, core_r, outer_r, _, ring_w, aspect_y = FRAME_SPECS[frame_idx]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)

    dx = xs - cx
    dy = (ys - cy) / max(0.5, aspect_y)
    dist = np.sqrt(dx * dx + dy * dy)

    field = np.zeros((h, w), dtype=np.float32)

    # 1. Soft central / core mist (strong in frames 0..4, fades out in 5..6)
    if core_r > 0.1:
        core_blob = np.exp(-0.5 * (dist / (core_r * 0.72)) ** 2)
        field += core_blob * (1.0 - 0.55 * ring_w)

    # 2. Organic overlapping mist puffs (drawn on supersampled layer & blurred)
    puff_img = Image.new("L", (w * 2, h * 2), 0)
    pdraw = ImageDraw.Draw(puff_img)
    num_puffs = 10 + frame_idx * 3
    for _ in range(num_puffs):
        angle = rng.uniform(0.0, 2.0 * math.pi)
        if ring_w > 0.4:
            # Concentrate puffs into a soft annulus
            r = rng.gauss(outer_r * 0.72, outer_r * 0.22)
        else:
            r = rng.uniform(0.0, outer_r * 0.75)
        px = (cx + math.cos(angle) * r) * 2.0
        py = (cy + math.sin(angle) * r * aspect_y) * 2.0
        pr = rng.uniform(3.5, 7.5 + frame_idx * 0.8) * 2.0
        val = int(rng.uniform(70, 175))
        pdraw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=val)

    blur_r = 4.5 + frame_idx * 0.9
    puff_blurred = puff_img.filter(ImageFilter.GaussianBlur(radius=blur_r)).resize(
        (w, h), Image.Resampling.BILINEAR
    )
    puff_arr = np.asarray(puff_blurred, dtype=np.float32) / 255.0
    field += puff_arr * (0.65 + 0.45 * ring_w)

    # 3. Annular ring envelope for late frames (4..6)
    if ring_w > 0.05:
        ring_center = outer_r * 0.72
        ring_sigma = max(3.5, outer_r * 0.28)
        ring_env = np.exp(-0.5 * ((dist - ring_center) / ring_sigma) ** 2)
        field = field * (1.0 - ring_w * 0.55) + ring_env * ring_w * 0.85

    # 4. Subtle fine micro-dust texture (softly blurred, never sharp dots)
    dust_img = Image.new("L", (w * 2, h * 2), 0)
    ddraw = ImageDraw.Draw(dust_img)
    num_dust = 22 + frame_idx * 6
    for _ in range(num_dust):
        angle = rng.uniform(0.0, 2.0 * math.pi)
        if ring_w > 0.5:
            r = rng.gauss(outer_r * 0.75, outer_r * 0.26)
        else:
            r = rng.uniform(0.1 * outer_r, outer_r * 1.05)
        px = (cx + math.cos(angle) * r) * 2.0
        py = (cy + math.sin(angle) * r * aspect_y) * 2.0
        pr = rng.uniform(1.2, 2.6) * 2.0
        ddraw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=int(rng.uniform(80, 180)))

    dust_blurred = dust_img.filter(ImageFilter.GaussianBlur(radius=2.0)).resize(
        (w, h), Image.Resampling.BILINEAR
    )
    dust_arr = np.asarray(dust_blurred, dtype=np.float32) / 255.0
    field += dust_arr * (0.18 + 0.20 * ring_w)

    # Smooth radial edge falloff so nothing clips at the 60x60 border
    edge_falloff = np.exp(-0.5 * (dist / max(8.0, outer_r * 1.15)) ** 4)
    field *= edge_falloff

    # Smooth low-frequency organic modulation (gentle wispy variation)
    noise = rng.random()
    _ = noise
    np_rng = np.random.default_rng(7100 + frame_idx * 53)
    wisp = Image.fromarray(
        (np_rng.uniform(0.55, 1.0, size=(h, w)) * 255).astype(np.uint8), mode="L"
    ).filter(ImageFilter.GaussianBlur(radius=2.8))
    wisp_arr = np.asarray(wisp, dtype=np.float32) / 255.0
    field *= (0.72 + 0.38 * wisp_arr)

    peak = float(field.max())
    if peak > 1e-5:
        field /= peak
    return np.clip(field, 0.0, 1.0)


def recolor_blood_to_teal(orig: Image.Image) -> Image.Image:
    """Recolor original blood-0..6.png pixel-by-pixel to bioluminescent Teal/Cyan.

    Preserves 100% of the original Alpha channel, pixel grain, droplet
    silhouette, and 7-frame splash shape while completely removing the red hue.
    """
    arr = np.asarray(orig.convert("RGBA"), dtype=np.float32)
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]
    a = arr[:, :, 3]

    # Perceived luminance + max-channel intensity so dark crimson droplets keep
    # crisp contrast and bright highlights stay luminous in space.
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    val = np.maximum(np.maximum(r, g), b) / 255.0
    intensity = np.clip(0.35 * lum + 0.65 * val, 0.0, 1.0)

    # Bioluminescent Teal / Cyan ramp (zero red blood hue)
    new_r = 255.0 * np.clip(0.14 * intensity + 0.28 * (intensity ** 2.2), 0.0, 1.0)
    new_g = 255.0 * np.clip(0.88 * intensity + 0.10 * (intensity ** 1.4), 0.0, 1.0)
    new_b = 255.0 * np.clip(0.95 * intensity + 0.08 * (intensity ** 1.2), 0.0, 1.0)

    rgba = np.dstack([
        np.clip(new_r, 0, 255),
        np.clip(new_g, 0, 255),
        np.clip(new_b, 0, 255),
        np.clip(a, 0, 255),
    ]).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def build_preview_montage(frames_orig: list[Image.Image], frames_new: list[Image.Image], out_path: Path) -> None:
    """Create a dark-background top/bottom comparison montage."""
    cell_w, cell_h = 76, 82
    pad = 12
    cols = len(frames_orig)
    width = pad * 2 + cols * cell_w
    height = pad * 3 + cell_h * 2 + 24

    canvas = Image.new("RGBA", (width, height), (11, 14, 23, 255))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 6), "Top: Original blood-0..6 | Bottom: New Soft Ice-Cyan Energy Mist", fill=(200, 225, 240, 255))

    for idx, (orig, new) in enumerate(zip(frames_orig, frames_new)):
        x = pad + idx * cell_w
        y_orig = 26
        y_new = 26 + cell_h + pad

        draw.rectangle([x, y_orig, x + cell_w - 4, y_orig + cell_h - 4], outline=(40, 48, 70, 255))
        draw.rectangle([x, y_new, x + cell_w - 4, y_new + cell_h - 4], outline=(40, 85, 110, 255))

        ox = x + (cell_w - 4 - orig.width) // 2
        oy = y_orig + (cell_h - 4 - orig.height) // 2 - 4
        canvas.alpha_composite(orig.convert("RGBA"), (ox, oy))
        draw.text((x + 4, y_orig + cell_h - 18), f"orig-{idx}", fill=(180, 130, 130, 255))

        nx = x + (cell_w - 4 - new.width) // 2
        ny = y_new + (cell_h - 4 - new.height) // 2 - 4
        canvas.alpha_composite(new.convert("RGBA"), (nx, ny))
        draw.text((x + 4, y_new + cell_h - 18), f"new-{idx}", fill=(120, 225, 240, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="PNG")


def build_animation_gif(frames_orig: list[Image.Image], frames_new: list[Image.Image], out_path: Path) -> None:
    """Create a looping 7-frame side-by-side GIF (left: original, right: new cyan mist)."""
    scale = 3
    box_w = frames_orig[0].width * scale
    box_h = frames_orig[0].height * scale
    pad = 16
    header_h = 26
    footer_h = 22
    w = pad * 3 + box_w * 2
    h = header_h + box_h + footer_h + pad

    gif_frames: list[Image.Image] = []
    for idx, (orig, new) in enumerate(zip(frames_orig, frames_new)):
        canvas = Image.new("RGBA", (w, h), (10, 13, 22, 255))
        draw = ImageDraw.Draw(canvas)

        draw.text((pad, 6), "Original", fill=(210, 140, 140, 255))
        draw.text((pad * 2 + box_w, 6), "New (Ice-Cyan Mist)", fill=(120, 230, 245, 255))

        draw.rectangle([pad - 1, header_h - 1, pad + box_w, header_h + box_h], outline=(45, 52, 72, 255))
        draw.rectangle([pad * 2 + box_w - 1, header_h - 1, pad * 2 + box_w * 2, header_h + box_h], outline=(40, 90, 115, 255))

        orig_s = orig.convert("RGBA").resize((box_w, box_h), Image.Resampling.LANCZOS)
        new_s = new.convert("RGBA").resize((box_w, box_h), Image.Resampling.LANCZOS)
        canvas.alpha_composite(orig_s, (pad, header_h))
        canvas.alpha_composite(new_s, (pad * 2 + box_w, header_h))

        draw.text((pad, header_h + box_h + 6), f"Frame {idx}/6", fill=(180, 195, 215, 255))
        gif_frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=256))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    gif_frames[0].save(
        out_path,
        save_all=True,
        append_images=gif_frames[1:],
        duration=160,
        loop=0,
        optimize=False,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate soft ice-cyan mist replacements for blood-0..6.png")
    parser.add_argument("--preview", type=Path, default=DEFAULT_PREVIEW, help="Output path for comparison PNG")
    parser.add_argument("--anim", type=Path, default=DEFAULT_ANIM, help="Output path for looping comparison GIF")
    args = parser.parse_args()

    DST_EFFECT_DIR.mkdir(parents=True, exist_ok=True)

    frames_orig: list[Image.Image] = []
    frames_new: list[Image.Image] = []
    total = 7

    for i in range(total):
        src_path = SRC_EFFECT_DIR / f"blood-{i}.png"
        if not src_path.is_file():
            raise SystemExit(f"Missing source frame: {src_path}")
        with Image.open(src_path) as im:
            orig = im.convert("RGBA")
            size = orig.size
            mode = im.mode
        frames_orig.append(orig)

        new_im = recolor_blood_to_teal(orig)
        out_path = DST_EFFECT_DIR / f"blood-{i}.png"
        new_im.save(out_path, format="PNG")
        frames_new.append(new_im)
        print(f"Generated {out_path.relative_to(REPO_ROOT).as_posix()} ({size[0]}x{size[1]}, src_mode={mode})")

    build_preview_montage(frames_orig, frames_new, args.preview)
    print(f"Preview montage saved to: {args.preview}")
    build_animation_gif(frames_orig, frames_new, args.anim)
    print(f"Animation GIF saved to: {args.anim}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

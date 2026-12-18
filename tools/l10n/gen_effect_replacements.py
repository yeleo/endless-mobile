#!/usr/bin/env python3
"""Generate sci-fi blue-white energy arc / micro-dust dissipation replacements
for P0#4 blood-0.png..blood-6.png particles, plus a dark-background preview.
"""

from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_EFFECT_DIR = REPO_ROOT / "images" / "effect"
DST_EFFECT_DIR = REPO_ROOT / "localization" / "zh_images" / "effect"
DEFAULT_PREVIEW = REPO_ROOT.parent / "state" / "blood_effect_preview.png"


def generate_energy_dissipation_frame(size: tuple[int, int], frame_idx: int, total_frames: int) -> Image.Image:
    """Create one RGBA frame of blue-white energy arc & micro-dust dissipation."""
    w, h = size
    cx, cy = w / 2.0, h / 2.0
    t = frame_idx / max(1, total_frames - 1)  # 0.0 -> 1.0
    rng = random.Random(4200 + frame_idx * 137)

    # Work at 2x supersampling for smooth arcs and particles, then downsample.
    scale = 2
    sw, sh = w * scale, h * scale
    scx, scy = cx * scale, cy * scale
    base = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    glow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))

    draw = ImageDraw.Draw(base)
    gdraw = ImageDraw.Draw(glow_layer)

    # Overall fade envelope: bright burst early, soft dissipation late.
    fade = max(0.08, (1.0 - t) ** 1.15)
    max_r = min(sw, sh) * 0.44

    # 1. Central energy flash / expanding shock ring
    if t < 0.7:
        ring_r = (0.14 + t * 0.55) * max_r
        ring_alpha = int(170 * (1.0 - t / 0.7) * fade)
        bbox = [scx - ring_r, scy - ring_r, scx + ring_r, scy + ring_r]
        gdraw.ellipse(bbox, outline=(120, 210, 255, ring_alpha), width=max(2, int(4 * (1.0 - t))))

    if t < 0.45:
        core_r = (0.18 * (1.0 - t / 0.45) + 0.05) * max_r
        core_alpha = int(220 * (1.0 - t / 0.45))
        gdraw.ellipse(
            [scx - core_r, scy - core_r, scx + core_r, scy + core_r],
            fill=(220, 245, 255, core_alpha),
        )

    # 2. Electric arc filaments radiating outward
    num_arcs = max(2, int(7 - t * 4))
    for i in range(num_arcs):
        angle = (2.0 * math.pi * i / num_arcs) + rng.uniform(-0.35, 0.35) + t * 0.25
        start_r = max_r * (0.08 + t * 0.30)
        end_r = max_r * (0.42 + t * 0.52) * rng.uniform(0.75, 1.05)
        steps = 4
        pts: list[tuple[float, float]] = []
        for s in range(steps + 1):
            frac = s / steps
            r = start_r + (end_r - start_r) * frac
            jitter = rng.uniform(-0.22, 0.22) * (1.0 - abs(frac - 0.5))
            a = angle + jitter
            pts.append((scx + math.cos(a) * r, scy + math.sin(a) * r))

        arc_alpha = int(235 * fade * rng.uniform(0.75, 1.0))
        gdraw.line(pts, fill=(90, 195, 255, arc_alpha), width=4)
        draw.line(pts, fill=(235, 250, 255, arc_alpha), width=2)

    # 3. Micro-dust / ionized particles dispersing outward
    num_particles = int(26 + t * 14)
    for _ in range(num_particles):
        angle = rng.uniform(0.0, 2.0 * math.pi)
        dist = max_r * (0.12 + 0.82 * (t ** 0.75)) * rng.uniform(0.25, 1.05)
        px = scx + math.cos(angle) * dist
        py = scy + math.sin(angle) * dist
        pr = rng.uniform(1.0, 2.8) * (1.0 - 0.35 * t)
        p_alpha = int(240 * fade * rng.uniform(0.45, 1.0))
        # Mix of ice-blue and pure white-cyan sparks
        if rng.random() < 0.45:
            color = (235, 248, 255, p_alpha)
        else:
            color = (110, 205, 255, p_alpha)
        draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=color)
        gdraw.ellipse([px - pr * 1.8, py - pr * 1.8, px + pr * 1.8, py + pr * 1.8], fill=(80, 180, 255, p_alpha // 2))

    # Soften glow layer and composite
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=2.2))
    combined = Image.alpha_composite(glow_layer, base)
    return combined.resize(size, Image.Resampling.LANCZOS)


def build_preview_montage(frames_orig: list[Image.Image], frames_new: list[Image.Image], out_path: Path) -> None:
    """Create a dark-background side-by-side / top-bottom comparison montage."""
    cell_w, cell_h = 76, 82
    pad = 12
    cols = len(frames_orig)
    width = pad * 2 + cols * cell_w
    height = pad * 3 + cell_h * 2 + 24

    canvas = Image.new("RGBA", (width, height), (11, 14, 23, 255))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 6), "Top: Original blood-0..6 | Bottom: New Blue-White Energy Arcs", fill=(200, 220, 240, 255))

    for idx, (orig, new) in enumerate(zip(frames_orig, frames_new)):
        x = pad + idx * cell_w
        y_orig = 26
        y_new = 26 + cell_h + pad

        # Subtle cell borders
        draw.rectangle([x, y_orig, x + cell_w - 4, y_orig + cell_h - 4], outline=(40, 48, 70, 255))
        draw.rectangle([x, y_new, x + cell_w - 4, y_new + cell_h - 4], outline=(40, 75, 110, 255))

        ox = x + (cell_w - 4 - orig.width) // 2
        oy = y_orig + (cell_h - 4 - orig.height) // 2 - 4
        canvas.alpha_composite(orig.convert("RGBA"), (ox, oy))
        draw.text((x + 4, y_orig + cell_h - 18), f"orig-{idx}", fill=(180, 130, 130, 255))

        nx = x + (cell_w - 4 - new.width) // 2
        ny = y_new + (cell_h - 4 - new.height) // 2 - 4
        canvas.alpha_composite(new.convert("RGBA"), (nx, ny))
        draw.text((x + 4, y_new + cell_h - 18), f"new-{idx}", fill=(130, 210, 255, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="PNG")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate sci-fi energy arc replacements for blood-0..6.png")
    parser.add_argument("--preview", type=Path, default=DEFAULT_PREVIEW, help="Output path for dark-bg comparison PNG")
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

        new_im = generate_energy_dissipation_frame(size, i, total)
        out_path = DST_EFFECT_DIR / f"blood-{i}.png"
        new_im.save(out_path, format="PNG")
        frames_new.append(new_im)
        print(f"Generated {out_path.relative_to(REPO_ROOT).as_posix()} ({size[0]}x{size[1]}, src_mode={mode})")

    build_preview_montage(frames_orig, frames_new, args.preview)
    print(f"Preview montage saved to: {args.preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

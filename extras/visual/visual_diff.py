#!/usr/bin/env python3
"""Generate a single-image contact sheet and/or pixel diff heatmap for visual QA.

Dependencies: Pillow (PIL), numpy (no OpenCV required).

Examples:
  # 1) Before/After + Diff Heatmap (+ optional zoomed change crop)
  python D:/Orca/orca-tools/visual_diff.py diff --before before.png --after after.png --out review.png --crop

  # 2) Multi-view Contact Sheet (labels optional; defaults to filename stem)
  python D:/Orca/orca-tools/visual_diff.py sheet --images Desktop=desk.png Mobile=mob.png Dark=dark.png --out sheet.png

  # 3) Rendered color vs. brand hex (add --box X0 Y0 X1 Y1 to measure one area)
  python D:/Orca/orca-tools/visual_diff.py color --image render.png --target D97757
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BG_COLOR = (24, 24, 28)
HEADER_BG = (36, 38, 46)
BORDER_COLOR = (68, 72, 84)
TEXT_COLOR = (238, 240, 244)
ACCENT_COLOR = (255, 196, 86)


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _resize_max_width(img: Image.Image, max_width: int) -> Image.Image:
    if max_width <= 0 or img.width <= max_width:
        return img
    scale = max_width / img.width
    return img.resize((max_width, max(1, round(img.height * scale))), Image.Resampling.LANCZOS)


def _pad_to_size(img: Image.Image, width: int, height: int) -> Image.Image:
    if img.width == width and img.height == height:
        return img
    canvas = Image.new("RGB", (width, height), BG_COLOR)
    canvas.paste(img, (0, 0))
    return canvas


def _make_panel(img: Image.Image, label: str, max_width: int, header_h: int = 34) -> Image.Image:
    resized = _resize_max_width(img.convert("RGB"), max_width)
    panel = Image.new("RGB", (resized.width, resized.height + header_h), HEADER_BG)
    panel.paste(resized, (0, header_h))
    draw = ImageDraw.Draw(panel)
    font = _load_font(16)
    draw.text((10, 7), label, fill=TEXT_COLOR, font=font)
    draw.rectangle([(0, 0), (panel.width - 1, panel.height - 1)], outline=BORDER_COLOR, width=1)
    return panel


def _compose_grid(
    panels: list[Image.Image],
    cols: int,
    banner: str | None = None,
    pad: int = 12,
) -> Image.Image:
    cols = max(1, min(cols, len(panels)))
    rows = math.ceil(len(panels) / cols)
    col_w = [0] * cols
    row_h = [0] * rows
    for idx, p in enumerate(panels):
        r, c = divmod(idx, cols)
        col_w[c] = max(col_w[c], p.width)
        row_h[r] = max(row_h[r], p.height)

    banner_h = 38 if banner else 0
    total_w = sum(col_w) + pad * (cols + 1)
    total_h = banner_h + sum(row_h) + pad * (rows + 1)
    sheet = Image.new("RGB", (total_w, total_h), BG_COLOR)
    draw = ImageDraw.Draw(sheet)

    if banner:
        draw.rectangle([(0, 0), (total_w, banner_h)], fill=(28, 30, 38))
        draw.text((pad, 9), banner, fill=ACCENT_COLOR, font=_load_font(16))

    y = banner_h + pad
    for r in range(rows):
        x = pad
        for c in range(cols):
            idx = r * cols + c
            if idx < len(panels):
                sheet.paste(panels[idx], (x, y))
            x += col_w[c] + pad
        y += row_h[r] + pad
    return sheet


def _build_heatmap(before: Image.Image, after: Image.Image, threshold: int) -> tuple[Image.Image, dict]:
    w = max(before.width, after.width)
    h = max(before.height, after.height)
    size_mismatch = before.size != after.size
    a_img = _pad_to_size(before.convert("RGB"), w, h)
    b_img = _pad_to_size(after.convert("RGB"), w, h)

    a = np.asarray(a_img, dtype=np.int16)
    b = np.asarray(b_img, dtype=np.int16)
    diff_max = np.abs(a - b).max(axis=2)  # 0..255
    mask = diff_max >= threshold

    # Dim grayscale context of "after" image so changed regions stand out clearly.
    gray = (0.299 * b[:, :, 0] + 0.587 * b[:, :, 1] + 0.114 * b[:, :, 2]) * 0.28
    heat = np.stack([gray, gray, gray], axis=2).astype(np.float32)

    if mask.any():
        norm = np.clip((diff_max[mask].astype(np.float32) - threshold) / max(1, 255 - threshold), 0.0, 1.0)
        # Yellow (low diff) -> Orange -> Bright Red (high diff)
        r_ch = np.full_like(norm, 255.0)
        g_ch = 235.0 * (1.0 - norm * 0.85)
        b_ch = 45.0 * (1.0 - norm)
        heat[mask, 0] = r_ch
        heat[mask, 1] = g_ch
        heat[mask, 2] = b_ch

    heat_img = Image.fromarray(np.clip(heat, 0, 255).astype(np.uint8), mode="RGB")

    changed_px = int(mask.sum())
    total_px = int(w * h)
    changed_pct = round(100.0 * changed_px / max(1, total_px), 3)

    bbox: list[int] | None = None
    if changed_px > 0:
        ys, xs = np.nonzero(mask)
        bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
        draw = ImageDraw.Draw(heat_img)
        draw.rectangle([(bbox[0], bbox[1]), (bbox[2] - 1, bbox[3] - 1)], outline=(80, 220, 255), width=2)

    metrics = {
        "before_size": list(before.size),
        "after_size": list(after.size),
        "size_mismatch": size_mismatch,
        "threshold": threshold,
        "changed_pixels": changed_px,
        "total_pixels": total_px,
        "changed_pct": changed_pct,
        "mean_abs_diff": round(float(diff_max.mean()), 3),
        "max_diff": int(diff_max.max()),
        "changed_bbox": bbox,
    }
    return heat_img, metrics


def cmd_diff(args: argparse.Namespace) -> int:
    before = Image.open(args.before)
    after = Image.open(args.after)
    heat_img, metrics = _build_heatmap(before, after, args.threshold)

    panels = [
        _make_panel(before, f"Before ({before.width}x{before.height})", args.max_width),
        _make_panel(after, f"After ({after.width}x{after.height})", args.max_width),
        _make_panel(heat_img, f"Diff Heatmap ({metrics['changed_pct']}% changed)", args.max_width),
    ]

    if args.crop and metrics["changed_bbox"]:
        x1, y1, x2, y2 = metrics["changed_bbox"]
        margin = args.crop_margin
        w = max(before.width, after.width)
        h = max(before.height, after.height)
        box = (max(0, x1 - margin), max(0, y1 - margin), min(w, x2 + margin), min(h, y2 + margin))
        a_pad = _pad_to_size(before.convert("RGB"), w, h)
        b_pad = _pad_to_size(after.convert("RGB"), w, h)

        def _zoom(crop_img: Image.Image) -> Image.Image:
            target_w = min(args.max_width, max(crop_img.width, min(w, 420)))
            scale = min(2.0, target_w / max(1, crop_img.width))
            if scale <= 1.0:
                return crop_img
            return crop_img.resize(
                (round(crop_img.width * scale), round(crop_img.height * scale)),
                Image.Resampling.LANCZOS,
            )

        panels.extend(
            [
                _make_panel(_zoom(a_pad.crop(box)), "Crop Before", args.max_width),
                _make_panel(_zoom(b_pad.crop(box)), "Crop After", args.max_width),
                _make_panel(_zoom(heat_img.crop(box)), "Crop Diff", args.max_width),
            ]
        )

    mismatch_tag = " | SIZE MISMATCH" if metrics["size_mismatch"] else ""
    banner = (
        f"Changed: {metrics['changed_pct']}% ({metrics['changed_pixels']:,} px) | "
        f"Mean diff: {metrics['mean_abs_diff']} | Max diff: {metrics['max_diff']} | "
        f"Threshold: {metrics['threshold']}{mismatch_tag}"
    )
    sheet = _compose_grid(panels, cols=3, banner=banner)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)

    metrics["output"] = str(out_path.resolve())
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


def cmd_sheet(args: argparse.Namespace) -> int:
    panels: list[Image.Image] = []
    for item in args.images:
        if "=" in item and not Path(item).exists():
            label, path_str = item.split("=", 1)
        else:
            path_str = item
            label = Path(path_str).stem
        img = Image.open(path_str)
        panels.append(_make_panel(img, f"{label} ({img.width}x{img.height})", args.max_width))

    n = len(panels)
    cols = args.cols if args.cols else (n if n <= 3 else (2 if n == 4 else 3))
    sheet = _compose_grid(panels, cols=cols, banner=args.title)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)

    print(json.dumps({"panels": n, "cols": cols, "output": str(out_path.resolve())}, ensure_ascii=False, indent=2))
    return 0


def _parse_hex(value: str) -> tuple[int, int, int]:
    digits = value.lstrip("#")
    if len(digits) != 6 or any(c not in "0123456789abcdefABCDEF" for c in digits):
        raise argparse.ArgumentTypeError(f"expected a 6-digit hex color such as D97757, got '{value}'")
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def _hue_sat_val(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return hue (degrees), saturation and value (0..1) for an (N, 3) array in 0..255."""
    scaled = rgb.astype(np.float32) / 255.0
    r, g, b = scaled[:, 0], scaled[:, 1], scaled[:, 2]
    high, low = scaled.max(axis=1), scaled.min(axis=1)
    delta = np.maximum(high - low, 1e-6)
    hue = np.where(
        high == r,
        (60 * (g - b) / delta) % 360,
        np.where(high == g, 60 * (b - r) / delta + 120, 60 * (r - g) / delta + 240),
    )
    return hue, (high - low) / np.maximum(high, 1e-6), high


def cmd_color(args: argparse.Namespace) -> int:
    img = Image.open(args.image).convert("RGB")
    if args.box:
        x0, y0, x1, y1 = args.box
        if not (0 <= x0 < x1 <= img.width and 0 <= y0 < y1 <= img.height):
            print(f"error: --box must lie inside the {img.width}x{img.height} image", file=sys.stderr)
            return 2
        img = img.crop((x0, y0, x1, y1))

    pixels = np.asarray(img).reshape(-1, 3)
    target = np.array(args.target, dtype=np.float32)
    target_hue, target_sat, _ = (float(ch[0]) for ch in _hue_sat_val(target[None, :]))

    if target_sat < 0.1:
        # Hue is meaningless for grays, so the caller has to point at the area.
        if not args.box:
            print("error: gray/white/black targets need --box around the area to measure", file=sys.stderr)
            return 2
        matched = pixels
    else:
        hue, sat, val = _hue_sat_val(pixels)
        hue_gap = np.abs((hue - target_hue + 180) % 360 - 180)
        matched = pixels[(hue_gap < args.hue_tolerance) & (sat > target_sat * 0.45) & (val > 0.25)]
        if len(matched) < 50:
            print("error: too few pixels near the target hue; the color is far off or needs --box", file=sys.stderr)
            return 2
        # Drop the shaded part so shadows do not pull the measured color down.
        brightness = matched.max(axis=1)
        matched = matched[brightness >= np.percentile(brightness, 40)]

    measured = np.median(matched, axis=0)
    channel_diff = measured - target
    max_diff = float(np.abs(channel_diff).max())
    result = {
        "target": "#%02X%02X%02X" % args.target,
        "measured": "#%02X%02X%02X" % tuple(int(round(float(c))) for c in measured),
        "channel_diff_rgb": [round(float(c), 1) for c in channel_diff],
        "max_channel_diff": round(max_diff, 1),
        "tolerance": args.tolerance,
        "within_tolerance": max_diff <= args.tolerance,
        "measured_pixels": int(len(matched)),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create contact sheets and pixel diff heatmaps for visual QA.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_diff = sub.add_parser("diff", help="Compare before/after images and generate a diff heatmap sheet.")
    p_diff.add_argument("--before", required=True, help="Path to before/reference image.")
    p_diff.add_argument("--after", required=True, help="Path to after/candidate image.")
    p_diff.add_argument("--out", required=True, help="Output PNG path.")
    p_diff.add_argument("--threshold", type=int, default=12, help="Per-channel diff threshold 0..255 (default: 12).")
    p_diff.add_argument("--max-width", type=int, default=800, help="Max width per panel (default: 800).")
    p_diff.add_argument("--crop", action="store_true", help="Append zoomed before/after/diff crop of changed bbox.")
    p_diff.add_argument("--crop-margin", type=int, default=24, help="Pixel margin around changed bbox (default: 24).")
    p_diff.set_defaults(func=cmd_diff)

    p_sheet = sub.add_parser("sheet", help="Combine multiple images into one labeled contact sheet.")
    p_sheet.add_argument("--images", nargs="+", required=True, help="Image paths or Label=path pairs.")
    p_sheet.add_argument("--out", required=True, help="Output PNG path.")
    p_sheet.add_argument("--cols", type=int, default=0, help="Grid columns (default: auto).")
    p_sheet.add_argument("--max-width", type=int, default=800, help="Max width per panel (default: 800).")
    p_sheet.add_argument("--title", default=None, help="Optional top banner title.")
    p_sheet.set_defaults(func=cmd_sheet)

    p_color = sub.add_parser("color", help="Measure a rendered color against a target brand hex.")
    p_color.add_argument("--image", required=True, help="Path to the rendered image or screenshot.")
    p_color.add_argument("--target", required=True, type=_parse_hex, help="Target hex color, e.g. D97757.")
    p_color.add_argument("--box", nargs=4, type=int, metavar=("X0", "Y0", "X1", "Y1"), help="Measure only this area.")
    p_color.add_argument("--tolerance", type=float, default=12, help="Max per-channel diff 0..255 (default: 12).")
    p_color.add_argument("--hue-tolerance", type=float, default=14, help="Hue match range in degrees (default: 14).")
    p_color.set_defaults(func=cmd_color)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Rasterize the yellow snippet icon into PNG and macOS icns sizes."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
YELLOW = (245, 197, 66, 255)
WHITE = (255, 255, 255, 255)
CREAM = (255, 246, 214, 255)
CLEAR = (0, 0, 0, 0)


def write_png(path: Path, width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> None:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixels[y * width + x])

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def blend(dst: tuple[int, int, int, int], src: tuple[int, int, int, int], alpha: float) -> tuple[int, int, int, int]:
    a = max(0.0, min(1.0, alpha))
    out = [round(d + (s - d) * a) for d, s in zip(dst, src)]
    out[3] = max(dst[3], round(src[3] * a))
    return tuple(out)  # type: ignore[return-value]


def draw_icon(size: int) -> list[tuple[int, int, int, int]]:
    pixels = [CLEAR] * (size * size)
    cx = cy = size / 2
    radius = size * 0.42

    def set_px(x: int, y: int, color: tuple[int, int, int, int], alpha: float = 1.0) -> None:
        if 0 <= x < size and 0 <= y < size:
            pixels[y * size + x] = blend(pixels[y * size + x], color, alpha)

    for y in range(size):
        for x in range(size):
            dx = x + 0.5 - cx
            dy = y + 0.5 - cy
            dist = (dx * dx + dy * dy) ** 0.5
            edge = radius - dist
            if edge >= 1:
                set_px(x, y, YELLOW)
            elif edge > -1:
                set_px(x, y, YELLOW, (edge + 1) / 2)

    def fill_round_rect(x0: float, y0: float, x1: float, y1: float, radius_r: float) -> None:
        for y in range(int(y0) - 1, int(y1) + 2):
            for x in range(int(x0) - 1, int(x1) + 2):
                px = min(max(x + 0.5, x0 + radius_r), x1 - radius_r)
                py = min(max(y + 0.5, y0 + radius_r), y1 - radius_r)
                dx = x + 0.5 - px
                dy = y + 0.5 - py
                dist = (dx * dx + dy * dy) ** 0.5
                edge = radius_r - dist
                if x0 + radius_r <= x + 0.5 <= x1 - radius_r and y0 <= y + 0.5 <= y1:
                    set_px(x, y, WHITE)
                elif y0 + radius_r <= y + 0.5 <= y1 - radius_r and x0 <= x + 0.5 <= x1:
                    set_px(x, y, WHITE)
                elif edge >= 1:
                    set_px(x, y, WHITE)
                elif edge > -1:
                    set_px(x, y, WHITE, (edge + 1) / 2)

    s = size / 1024
    fill_round_rect(168 * s, 468 * s, 336 * s, 504 * s, 18 * s)
    fill_round_rect(214 * s, 528 * s, 362 * s, 564 * s, 18 * s)
    fill_round_rect(176 * s, 588 * s, 308 * s, 624 * s, 18 * s)

    def fill_poly(points: list[tuple[float, float]], color: tuple[int, int, int, int]) -> None:
        ys = [p[1] for p in points]
        min_y = max(0, int(min(ys)))
        max_y = min(size - 1, int(max(ys)) + 1)
        for y in range(min_y, max_y + 1):
            xs: list[float] = []
            for i, (x1, y1) in enumerate(points):
                x2, y2 = points[(i + 1) % len(points)]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1 or 1))
            xs.sort()
            for i in range(0, len(xs), 2):
                if i + 1 >= len(xs):
                    break
                for x in range(max(0, int(xs[i])), min(size, int(xs[i + 1]) + 1)):
                    set_px(x, y, color)

    fill_poly([(392 * s, 392 * s), (640 * s, 392 * s), (732 * s, 484 * s), (732 * s, 732 * s), (484 * s, 732 * s), (392 * s, 640 * s)], WHITE)
    fill_poly([(640 * s, 392 * s), (732 * s, 484 * s), (640 * s, 484 * s)], CREAM)
    fill_poly([(484 * s, 484 * s), (640 * s, 484 * s), (640 * s, 640 * s), (484 * s, 640 * s)], YELLOW)
    return pixels


def main() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    master = draw_icon(1024)
    write_png(STATIC / "icon.png", 1024, 1024, master)
    iconset = STATIC / "AppIcon.iconset"
    iconset.mkdir(exist_ok=True)
    sizes = {
        "icon_16x16.png": 16,
        "icon_16x16@2x.png": 32,
        "icon_32x32.png": 32,
        "icon_32x32@2x.png": 64,
        "icon_128x128.png": 128,
        "icon_128x128@2x.png": 256,
        "icon_256x256.png": 256,
        "icon_256x256@2x.png": 512,
        "icon_512x512.png": 512,
        "icon_512x512@2x.png": 1024,
    }
    for name, size in sizes.items():
        write_png(iconset / name, size, size, draw_icon(size))
    print(STATIC / "icon.png")


if __name__ == "__main__":
    main()

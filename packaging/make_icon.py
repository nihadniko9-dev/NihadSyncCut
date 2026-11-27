"""Draw the Nihad SyncCut icon (same design as syncut/ui/icon.svg) and write a Windows .ico.

Three timeline tracks, offset as before sync, crossed by a dashed playhead.
Pure numpy + zlib, so the build needs no image library.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import numpy as np

ORANGE = (0xFF, 0x9F, 0x43)
INK = (0x1C, 0x11, 0x08)
SIZES = (256, 64, 48, 32, 24, 16)
SUPER = 4


def coverage(size: int, shape) -> np.ndarray:
    """Antialiased coverage of a shape given as a predicate on 64-unit coordinates."""
    n = size * SUPER
    axis = (np.arange(n) + 0.5) / n * 64
    x, y = np.meshgrid(axis, axis)
    inside = shape(x, y).astype(np.float32)
    return inside.reshape(size, SUPER, size, SUPER).mean(axis=(1, 3))


def rounded_rect(x0, y0, x1, y1, r):
    def shape(x, y):
        cx = np.clip(x, x0 + r, x1 - r)
        cy = np.clip(y, y0 + r, y1 - r)
        return (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1) & ((x - cx) ** 2 + (y - cy) ** 2 <= r * r)
    return shape


def capsule(x0, x1, y, half):
    """A horizontal line with round caps."""
    def shape(xs, ys):
        cx = np.clip(xs, x0, x1)
        return (xs - cx) ** 2 + (ys - y) ** 2 <= half * half
    return shape


def dashed(x, y0, y1, half, dash, gap):
    def shape(xs, ys):
        phase = (ys - y0) % (dash + gap)
        return (np.abs(xs - x) <= half) & (ys >= y0) & (ys <= y1) & (phase <= dash)
    return shape


def render(size: int) -> np.ndarray:
    """RGBA image of the icon at one size."""
    tile = coverage(size, rounded_rect(0, 0, 64, 64, 15))
    bold = 2.5 if size >= 32 else 3.2           # thicker strokes keep small sizes readable
    marks = np.zeros((size, size), np.float32)
    for shape in (capsule(14, 36, 22, bold), capsule(24, 50, 32, bold), capsule(14, 36, 42, bold)):
        marks = np.maximum(marks, coverage(size, shape))
    if size >= 24:
        marks = np.maximum(marks, coverage(size, dashed(42, 15, 49, 1.5, 3, 4)))
    rgb = np.empty((size, size, 3), np.float32)
    for i in range(3):
        rgb[..., i] = ORANGE[i] * (1 - marks) + INK[i] * marks
    alpha = tile * 255
    return np.dstack([rgb, alpha]).round().clip(0, 255).astype(np.uint8)


def png(image: np.ndarray) -> bytes:
    height, width, _ = image.shape
    raw = b''.join(b'\x00' + image[row].tobytes() for row in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


def ico(images: list[np.ndarray]) -> bytes:
    """ICO container with PNG-compressed entries (supported since Windows Vista)."""
    blobs = [png(image) for image in images]
    out = struct.pack('<HHH', 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    for image, blob in zip(images, blobs):
        size = image.shape[0]
        out += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    return out + b''.join(blobs)


def main(target: str = 'packaging/icon.ico') -> None:
    images = [render(size) for size in SIZES]
    Path(target).write_bytes(ico(images))
    Path(target).with_suffix('.png').write_bytes(png(images[0]))  # preview / README
    print(f'wrote {target} ({", ".join(map(str, SIZES))} px)')


if __name__ == '__main__':
    main(*sys.argv[1:])

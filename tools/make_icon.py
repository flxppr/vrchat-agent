"""Draw the app icon (vrchat_agent/web/icon.ico) with numpy: a rounded square
with a speech bubble. 16, 32, 48 and 256 px, 32-bit BMP entries."""

import struct
import sys
from pathlib import Path

import numpy as np

BG = (46, 92, 96)       # deep teal
FG = (246, 244, 238)    # warm white


def draw(size: int) -> np.ndarray:
    """RGBA, supersampled 4x for smooth edges."""
    s = size * 4
    y, x = np.mgrid[0:s, 0:s] + 0.5
    u, v = x / s, y / s

    def rounded(u, v, x0, y0, x1, y1, r):
        cx = np.clip(u, x0 + r, x1 - r)
        cy = np.clip(v, y0 + r, y1 - r)
        return (u - cx) ** 2 + (v - cy) ** 2 <= r * r

    square = rounded(u, v, 0.04, 0.04, 0.96, 0.96, 0.2)
    bubble = rounded(u, v, 0.2, 0.24, 0.8, 0.66, 0.14)
    # tail: a triangle under the bubble's left half
    tail = (v >= 0.6) & (v <= 0.8) & (u >= 0.3) & (u <= 0.3 + (0.8 - v) * 0.9) & (u <= 0.48)
    dots = np.zeros_like(square)
    for cx in (0.36, 0.5, 0.64):
        dots |= (u - cx) ** 2 + (v - 0.45) ** 2 <= 0.045 ** 2
    shape = bubble | tail

    img = np.zeros((s, s, 4), np.float32)
    img[square] = (*BG, 255)
    img[square & shape] = (*FG, 255)
    img[square & shape & dots] = (*BG, 255)
    img = img.reshape(size, 4, size, 4, 4).mean(axis=(1, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def bmp_entry(rgba: np.ndarray) -> bytes:
    h, w = rgba.shape[:2]
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    bgra = rgba[::-1, :, [2, 1, 0, 3]].tobytes()          # bottom-up, BGRA
    mask_row = ((w + 31) // 32) * 4
    mask = bytes(mask_row * h)                              # alpha does the work
    return header + bgra + mask


def write_ico(path: Path, sizes=(16, 32, 48, 256)) -> None:
    entries = [bmp_entry(draw(n)) for n in sizes]
    out = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    for n, data in zip(sizes, entries):
        out += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(out + b"".join(entries))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parents[1] / "vrchat_agent" / "web" / "icon.ico"
    write_ico(target)
    print(target, target.stat().st_size, "bytes")

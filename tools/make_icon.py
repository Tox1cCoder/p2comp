"""Draw the app icon (a four-facet gold gem on a dark tile) and write src/poe2c/ui/app.ico.

Pure Python, no image library: each size is rendered with 4x4 supersampling. Sizes below 256 are
stored as 32-bit BMP (what WinForms' Icon class and the taskbar read reliably), 256 as PNG.
Run again only to change the design.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "poe2c" / "ui" / "app.ico"
SIZES = (16, 24, 32, 48, 64, 256)
SS = 4  # supersamples per axis

TILE = (0x15, 0x17, 0x1A)
EDGE = (0x2E, 0x32, 0x37)
FACETS = {  # (top?, left?) -> colour; light comes from the top left
    (True, True): (0xEC, 0xCF, 0x8A),
    (True, False): (0xC9, 0xA5, 0x5A),
    (False, True): (0xA8, 0x8A, 0x48),
    (False, False): (0x7E, 0x69, 0x3A),
}


def _in_round_rect(x: float, y: float, inset: float, radius: float) -> bool:
    lo, hi = inset + radius, 1 - inset - radius
    dx = max(lo - x, 0, x - hi)
    dy = max(lo - y, 0, y - hi)
    return inset <= x <= 1 - inset and inset <= y <= 1 - inset and dx * dx + dy * dy <= radius * radius


def _sample(x: float, y: float, size: int) -> tuple[int, int, int, int]:
    gem = 0.36 if size > 24 else 0.42  # bigger gem where pixels are scarce
    if abs(x - 0.5) + abs(y - 0.5) <= gem:
        return (*FACETS[(y < 0.5, x < 0.5)], 255)
    if size <= 16:  # at 16 px the tile edge is noise; keep only the tile
        return (*TILE, 255) if _in_round_rect(x, y, 0.0, 0.18) else (0, 0, 0, 0)
    if _in_round_rect(x, y, 0.04, 0.2):
        return (*TILE, 255)
    if _in_round_rect(x, y, 0.02, 0.22):
        return (*EDGE, 255)
    return (0, 0, 0, 0)


def render(size: int) -> list[bytes]:
    """RGBA rows, top to bottom."""
    out = []
    n = SS * SS
    for py in range(size):
        rows = bytearray()
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                for sx in range(SS):
                    r, g, b, a = _sample((px + (sx + 0.5) / SS) / size, (py + (sy + 0.5) / SS) / size, size)
                    acc[0] += r * a; acc[1] += g * a; acc[2] += b * a; acc[3] += a
            alpha = acc[3]
            if alpha:
                rows += bytes((acc[0] // alpha, acc[1] // alpha, acc[2] // alpha, alpha // n))
            else:
                rows += b"\0\0\0\0"
        out.append(bytes(rows))
    return out


def _bmp(size: int, rows: list[bytes]) -> bytes:
    """Icon-style DIB: header with double height, BGRA pixels bottom-up, then an all-opaque AND mask."""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = b"".join(bytes(b for i in range(0, len(r), 4) for b in (r[i + 2], r[i + 1], r[i], r[i + 3])) for r in reversed(rows))
    mask = b"\0" * (((size + 31) // 32) * 4 * size)
    return header + pixels + mask


def _png(size: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\0" + r for r in rows)  # PNG filter "none" before each row
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def main() -> None:
    images = [(s, _png(s, render(s)) if s >= 256 else _bmp(s, render(s))) for s in SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, blobs = b"", b""
    for size, png in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
        blobs += png
        offset += len(png)
    OUT.write_bytes(header + entries + blobs)
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()

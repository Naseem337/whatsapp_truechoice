"""Draws the dashboard's app icons (a white "T" on teal) with the standard library only.

Run once:  .venv\\Scripts\\python.exe scripts\\make_dashboard_icons.py
Writes app/dashboard/static/icon-192.png, icon-512.png and icon-maskable-512.png.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "dashboard" / "static"
TEAL, WHITE = (15, 118, 110), (255, 255, 255)


def png(size: int, rounded: bool, letter_scale: float) -> bytes:
    radius = size * 0.22 if rounded else 0
    bar_w, bar_h = size * 0.5 * letter_scale, size * 0.12 * letter_scale
    stem_w, stem_h = size * 0.13 * letter_scale, size * 0.38 * letter_scale
    left, top = (size - bar_w) / 2, size * 0.5 - (bar_h + stem_h) / 2
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            inside = True
            if rounded:  # transparent rounded corners
                cx = min(max(x, radius), size - radius)
                cy = min(max(y, radius), size - radius)
                inside = (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2
            if not inside:
                row += bytes((0, 0, 0, 0))
                continue
            in_bar = left <= x <= left + bar_w and top <= y <= top + bar_h
            in_stem = abs(x - size / 2) <= stem_w / 2 and top <= y <= top + bar_h + stem_h
            row += bytes((*(WHITE if in_bar or in_stem else TEAL), 255))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icon-192.png").write_bytes(png(192, True, 1.0))
    (OUT / "icon-512.png").write_bytes(png(512, True, 1.0))
    (OUT / "icon-maskable-512.png").write_bytes(png(512, False, 0.7))  # full-bleed, letter inside the safe zone
    print("icons written to", OUT)

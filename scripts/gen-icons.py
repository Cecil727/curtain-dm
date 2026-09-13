"""生成 `src-tauri/icons/` 下的占位应用图标（纯标准库，无第三方依赖）。

用途：Tauri 打包与 Windows exe 资源需要图标文件；正式美术资源到位前先落一版占位图，
保证 `cargo check` / `tauri build` 不因缺图标失败。

替换方式（正式图标到位后）：`cd frontend && pnpm tauri icon <源图 1024x1024 png>`，
或用同尺寸 PNG 覆盖后重跑本脚本。

用法：``python scripts/gen-icons.py``
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ICON_DIR = Path(__file__).resolve().parent.parent / "src-tauri" / "icons"
PNG_SIZES = (32, 128, 256)
PNG_FILES = {32: "32x32.png", 128: "128x128.png", 256: "128x128@2x.png"}
SOURCE_SIZE = 512
ICO_SIZES = (16, 32, 48, 64, 128, 256)


def pixel_at(x: int, y: int, size: int) -> tuple[int, int, int, int]:
    """画出「帷幕」占位图：深紫渐变底 + 垂直褶皱幕布 + 中缝亮光。"""
    unit = size - 1
    fx = x / unit
    fy = y / unit

    # 背景：上方深紫 → 下方近黑
    top = (46, 26, 71)
    bottom = (12, 10, 22)
    mix = fy**0.75
    red = round(top[0] + (bottom[0] - top[0]) * mix)
    green = round(top[1] + (bottom[1] - top[1]) * mix)
    blue = round(top[2] + (bottom[2] - top[2]) * mix)

    # 帷幕褶皱：左右各 4 道正弦明暗，越靠外越暗
    folds = math.sin(fx * math.pi * 8.0)
    shading = 0.55 + 0.45 * (folds * 0.5 + 0.5)
    edge = min(1.0, min(fx, 1.0 - fx) * 3.2)
    shading *= 0.35 + 0.65 * edge

    # 中缝：一条亮光从幕布中间透出
    gap = max(0.0, 1.0 - abs(fx - 0.5) * 14.0)
    glow = gap * (0.25 + 0.75 * (1.0 - fy))

    red = round(min(255, red * shading + 150 * glow))
    green = round(min(255, green * shading + 140 * glow))
    blue = round(min(255, blue * shading + 190 * glow))

    return red, green, blue, 255


def render_rgba(size: int) -> bytes:
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # PNG filter type 0
        for x in range(size):
            rows.extend(pixel_at(x, y, size))
    return bytes(rows)


def encode_png(size: int) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(render_rgba(size), 9))
        + chunk(b"IEND", b"")
    )


def encode_ico_dib(size: int) -> bytes:
    """ICO 内嵌 DIB（BITMAPINFOHEADER + 32bpp BGRA 自下而上 + AND 掩码）。"""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    body = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            red, green, blue, alpha = pixel_at(x, y, size)
            body.extend((blue, green, red, alpha))

    mask_row_bytes = ((size + 31) // 32) * 4
    mask = bytearray(mask_row_bytes * size)
    return header + bytes(body) + bytes(mask)


def encode_ico() -> bytes:
    images = [(size, encode_ico_dib(size)) for size in ICO_SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()
    for size, data in images:
        dimension = 0 if size >= 256 else size
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dimension,
                dimension,
                0,
                0,
                1,
                32,
                len(data),
                offset,
            )
        )
        payload.extend(data)
        offset += len(data)
    return header + bytes(entries) + bytes(payload)


def main() -> None:
    ICON_DIR.mkdir(parents=True, exist_ok=True)

    for size, file_name in PNG_FILES.items():
        target = ICON_DIR / file_name
        target.write_bytes(encode_png(size))
        print(f"已生成 {target} ({size}x{size})")

    source = ICON_DIR / "icon.png"
    source.write_bytes(encode_png(SOURCE_SIZE))
    print(f"已生成 {source} ({SOURCE_SIZE}x{SOURCE_SIZE})")

    ico = ICON_DIR / "icon.ico"
    ico.write_bytes(encode_ico())
    print(f"已生成 {ico} (多尺寸 {', '.join(str(s) for s in ICO_SIZES)})")


if __name__ == "__main__":
    main()

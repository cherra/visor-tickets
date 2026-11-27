"""Raster ESC/POS a PNG. El bit 1 es tinta; el bit de más peso es el de la izquierda o el de arriba, según el comando."""

from __future__ import annotations

import struct
import zlib


def bit_at(row: bytes, x: int) -> int:
    if x < 0 or x // 8 >= len(row):
        return 0
    return (row[x // 8] >> (7 - (x % 8))) & 1


def expand_raster(
    rows: list[bytes], width: int, height: int, sx: int, sy: int
) -> tuple[list[bytes], int, int]:
    """Repite puntos cuando el comando pide doble ancho o doble alto."""
    sx = 2 if sx == 2 else 1
    sy = 2 if sy == 2 else 1
    if sx == 1 and sy == 1:
        return rows, width, height
    out_w = width * sx
    stride = (out_w + 7) // 8
    out: list[bytes] = []
    for y in range(height):
        src = rows[y] if y < len(rows) else b""
        expanded = bytearray(stride)
        for x in range(width):
            if not bit_at(src, x):
                continue
            for dx in range(sx):
                xx = x * sx + dx
                expanded[xx // 8] |= 0x80 >> (xx % 8)
        packed = bytes(expanded)
        out.extend([packed] * sy)
    return out, out_w, height * sy


def raster_png(rows: list[bytes], width: int, height: int) -> bytes:
    """PNG en escala de grises. En ESC/POS el bit 1 es un punto negro."""
    raw = bytearray()
    for y in range(height):
        src = rows[y] if y < len(rows) else b""
        raw.append(0)
        for x in range(width):
            raw.append(0 if bit_at(src, x) else 255)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def rows_from_packed(payload: bytes, stride: int, height: int) -> list[bytes]:
    """`GS v 0` y el raster de `GS ( L` función 112: cada renglón son `stride` bytes."""
    return [payload[r * stride : (r + 1) * stride] for r in range(height)]


def rows_from_columns(data: bytes, columns: int, dots_high: int) -> list[bytes]:
    """`ESC *`: cada columna trae 1 byte (8 puntos) o 3 (24). El bit alto es el de arriba."""
    bytes_per_col = dots_high // 8
    stride = (columns + 7) // 8
    rows = [bytearray(stride) for _ in range(dots_high)]
    for x in range(columns):
        for byte_i in range(bytes_per_col):
            offset = x * bytes_per_col + byte_i
            if offset >= len(data):
                break
            value = data[offset]
            for bit in range(8):
                if value & (0x80 >> bit):
                    y = byte_i * 8 + bit
                    if y < dots_high:
                        rows[y][x // 8] |= 0x80 >> (x % 8)
    return [bytes(row) for row in rows]


def rows_from_vertical_bands(data: bytes, width: int, height: int) -> list[bytes]:
    """`GS *` y `GS ( L` función 113.

    Cada byte son 8 puntos verticales (el bit alto es el de arriba). Las columnas
    van de izquierda a derecha y después sigue la banda de 8 puntos.
    """
    stride = (width + 7) // 8
    rows = [bytearray(stride) for _ in range(height)]
    bands = (height + 7) // 8
    for band in range(bands):
        for x in range(width):
            offset = band * width + x
            if offset >= len(data):
                return [bytes(row) for row in rows]
            value = data[offset]
            for bit in range(8):
                y = band * 8 + bit
                if y >= height:
                    break
                if value & (0x80 >> bit):
                    rows[y][x // 8] |= 0x80 >> (x % 8)
    return [bytes(row) for row in rows]

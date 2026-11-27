"""GS v 0, ESC *, GS * / GS / y el buffer gráfico GS ( L."""

import base64
import struct
import zlib

from visor_tickets.parser import PrinterMemory, parse
from visor_tickets.raster import raster_png


def png_pixel(png: bytes, x: int, y: int) -> int:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width = struct.unpack(">I", png[16:20])[0]
    pos = 8
    idat = b""
    while pos < len(png):
        length = struct.unpack(">I", png[pos : pos + 4])[0]
        tag = png[pos + 4 : pos + 8]
        chunk = png[pos + 8 : pos + 8 + length]
        if tag == b"IDAT":
            idat += chunk
        pos += 12 + length
        if tag == b"IEND":
            break
    raw = zlib.decompress(idat)
    return raw[y * (width + 1) + 1 + x]


def raster_of(raw: bytes) -> dict:
    return next(row for row in parse(raw).rows if row["type"] == "raster")


def png_of(row: dict) -> bytes:
    return base64.b64decode(row["png"])


def gs_group(body: bytes, wide: bool = False) -> bytes:
    length = len(body)
    if wide:
        return bytes(
            [0x1D, 0x38, 0x4C, length & 255, (length >> 8) & 255, (length >> 16) & 255, (length >> 24) & 255]
        ) + body
    return bytes([0x1D, 0x28, 0x4C, length & 255, length >> 8]) + body


def image_body(fn: int, width: int, height: int, payload: bytes, sx: int = 1, sy: int = 1) -> bytes:
    return bytes([0x30, fn, 0x30, sx, sy, 0x31, width & 255, width >> 8, height & 255, height >> 8]) + payload


def test_un_raster_con_bytes_de_estado_no_se_parte():
    """10 04 dentro de GS v 0 son puntos. Si se quitan, el ticket se desfasa y salen «v0» y «02»."""
    stride, height = 72, 24
    payload = bytearray(stride * height)
    payload[30:33] = bytes([0x10, 0x04, 0x00])
    payload[80:83] = bytes([0x76, 0x30, 0x32])
    raw = bytes([0x1D, 0x76, 0x30, 0x00, stride & 255, 0, height & 255, 0]) + bytes(payload)
    raw += b"FIN\n"
    from visor_tickets.parser import STATUS_OK, drain

    commit, replies, tail = drain(raw, STATUS_OK, STATUS_OK)
    assert replies == [] and tail == b""
    ticket = parse(commit)
    rasters = [row for row in ticket.rows if row["type"] == "raster"]
    assert [row["w"] for row in rasters] == [576]
    texts = ["".join(part["text"] for part in row["parts"]) for row in ticket.rows if row["type"] == "text" and row["parts"]]
    assert texts == ["FIN"]


def test_png_bit_alto_es_negro():
    rows = [bytes([0x80])] + [bytes([0x00])] * 7
    png = raster_png(rows, 8, 8)
    assert png_pixel(png, 0, 0) == 0
    assert png_pixel(png, 1, 0) == 255


def test_gs_v0_y_doble_ancho():
    payload = bytes([0x80]) + bytes(7)
    normal = raster_of(bytes([0x1D, 0x76, 0x30, 0, 1, 0, 8, 0]) + payload)
    assert normal["w"] == 8
    assert png_pixel(png_of(normal), 0, 0) == 0
    double = raster_of(bytes([0x1D, 0x76, 0x30, 1, 1, 0, 8, 0]) + payload)
    assert double["w"] == 16
    assert png_pixel(png_of(double), 0, 0) == 0
    assert png_pixel(png_of(double), 1, 0) == 0


def test_esc_asterisco_densidad_simple_es_el_doble_de_ancho():
    simple = raster_of(bytes([0x1B, 0x2A, 0, 1, 0, 0x80]))
    double = raster_of(bytes([0x1B, 0x2A, 1, 1, 0, 0x80]))
    assert simple["w"] == 2 and double["w"] == 1
    assert png_pixel(png_of(double), 0, 0) == 0
    tall = raster_of(bytes([0x1B, 0x2A, 33, 1, 0, 0x80, 0x00, 0x00]))
    assert tall["w"] == 1
    assert struct.unpack(">I", png_of(tall)[20:24])[0] == 24


def test_gs_star_y_gs_slash():
    defined = bytes([0x1D, 0x2A, 1, 1, 0x80]) + bytes(7) + bytes([0x1D, 0x2F, 0])
    image = raster_of(defined)
    assert image["w"] == 8
    assert png_pixel(png_of(image), 0, 0) == 0
    wide = raster_of(bytes([0x1D, 0x2A, 1, 1, 0x80]) + bytes(7) + bytes([0x1D, 0x2F, 1]))
    assert wide["w"] == 16
    # Banda de abajo: el byte 8 es la columna 0 de la segunda tanda de 8 puntos.
    lower = bytes(8) + bytes([0x80]) + bytes(7)
    band = raster_of(bytes([0x1D, 0x2A, 1, 2]) + lower + bytes([0x1D, 0x2F, 0]))
    assert png_pixel(png_of(band), 0, 0) == 255
    assert png_pixel(png_of(band), 0, 8) == 0


def test_gs_star_sigue_en_el_ticket_siguiente_hasta_esc_arroba():
    memory = PrinterMemory()
    parse(bytes([0x1D, 0x2A, 1, 1, 0x80]) + bytes(7), memory)
    image = next(row for row in parse(bytes([0x1D, 0x2F, 0]), memory).rows if row["type"] == "raster")
    assert image["w"] == 8
    gone = parse(bytes([0x1B, 0x40, 0x1D, 0x2F, 0]), memory)
    assert not any(row["type"] == "raster" for row in gone.rows)


def test_esc_arroba_borra_el_bit_image_descargado():
    raw = bytes([0x1D, 0x2A, 1, 1, 0xFF]) + bytes(7) + bytes([0x1B, 0x40, 0x1D, 0x2F, 0])
    assert not any(row["type"] == "raster" for row in parse(raw).rows)


def test_gs_l_guarda_e_imprime_raster_y_columnas():
    payload = bytes([0x80]) + bytes(7)
    raster = gs_group(image_body(0x70, 8, 8, payload)) + gs_group(bytes([0x30, 0x32]))
    image = raster_of(raster)
    assert image["w"] == 8 and png_pixel(png_of(image), 0, 0) == 0
    columns = gs_group(image_body(0x71, 8, 8, payload), wide=True) + gs_group(bytes([0x30, 0x32]))
    other = raster_of(columns)
    assert other["w"] == 8 and png_pixel(png_of(other), 0, 0) == 0
    scaled = gs_group(image_body(0x70, 8, 8, payload, sx=2)) + gs_group(bytes([0x30, 0x32]))
    assert raster_of(scaled)["w"] == 16


def test_nv_se_imprime_en_otro_ticket_de_la_misma_sesion():
    payload = bytes([0x80]) + bytes(7)
    define = bytes([0x30, 0x43, 0x30, 65, 66, 1, 8, 0, 8, 0, 49]) + payload
    memory = PrinterMemory()
    parse(gs_group(define), memory)
    printed = parse(gs_group(bytes([0x30, 0x34, 65, 66, 1, 1])), memory)
    image = next(row for row in printed.rows if row["type"] == "raster")
    assert png_pixel(png_of(image), 0, 0) == 0

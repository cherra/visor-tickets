"""Interpreta un trabajo ESC/POS de térmica de recibo y lo deja en filas dibujables.

Un comando conocido consume los bytes que le tocan aunque no se dibuje, para que
el resto del ticket no se convierta en texto. `DLE EOT` es en tiempo real: la
impresora lo reconoce aunque llegue en medio de otros bytes.
"""

from __future__ import annotations

import base64
import threading
from typing import NamedTuple

from visor_tickets.raster import (
    expand_raster,
    raster_png,
    rows_from_columns,
    rows_from_packed,
    rows_from_vertical_bands,
)

ESC, GS, FS, DLE = 0x1B, 0x1D, 0x1C, 0x10
LF, CR, HT, FF, CAN = 0x0A, 0x0D, 0x09, 0x0C, 0x18

# DLE EOT: bits fijos 0x12. n=4 bits 5 y 6 sin papel. n=2 bit 2 tapa abierta.
STATUS_OK = 0x12
STATUS_PAPER_OUT = 0x12 | 0x60
STATUS_COVER_OPEN = 0x12 | 0x04

CODEPAGES = {
    0: "cp437",
    2: "cp850",
    3: "cp860",
    4: "cp863",
    5: "cp865",
    13: "cp857",
    16: "cp1252",
    17: "cp866",
    18: "cp852",
    19: "cp858",
}

# Un cabezal de 80 mm son 72 bytes por renglón. Por encima de esto no es un ticket.
MAX_STRIDE = 128
MAX_ROWS = 12000
MAX_PAYLOAD = 2_000_000

_INTL_CODES = (0x23, 0x24, 0x40, 0x5B, 0x5C, 0x5D, 0x5E, 0x60, 0x7B, 0x7C, 0x7D, 0x7E)


def _intl(*chars: str) -> dict[int, str]:
    return dict(zip(_INTL_CODES, chars, strict=True))


# `ESC R n` cambia doce ASCII. El resto del byte sigue en la página activa.
INTL: dict[int, dict[int, str]] = {
    0: _intl("#", "$", "@", "[", "\\", "]", "^", "`", "{", "|", "}", "~"),
    1: _intl("#", "$", "à", "°", "ç", "§", "^", "`", "é", "ù", "è", "¨"),
    2: _intl("#", "$", "§", "Ä", "Ö", "Ü", "^", "`", "ä", "ö", "ü", "ß"),
    3: _intl("£", "$", "@", "[", "\\", "]", "^", "`", "{", "|", "}", "~"),
    4: _intl("#", "$", "@", "Æ", "Ø", "Å", "^", "`", "æ", "ø", "å", "~"),
    5: _intl("#", "¤", "É", "Ä", "Ö", "Å", "Ü", "é", "ä", "ö", "å", "ü"),
    6: _intl("#", "$", "@", "°", "\\", "é", "^", "ù", "à", "ò", "è", "ì"),
    7: _intl("Pt", "$", "@", "¡", "Ñ", "¿", "^", "`", "¨", "ñ", "}", "~"),
    8: _intl("#", "$", "@", "[", "¥", "]", "^", "`", "{", "|", "}", "~"),
    9: _intl("#", "¤", "É", "Æ", "Ø", "Å", "Ü", "é", "æ", "ø", "å", "ü"),
    10: _intl("#", "$", "É", "Æ", "Ø", "Å", "Ü", "é", "æ", "ø", "å", "ü"),
    11: _intl("#", "$", "á", "¡", "Ñ", "¿", "é", "`", "í", "ñ", "ó", "ú"),
    12: _intl("#", "$", "á", "¡", "Ñ", "¿", "é", "ü", "í", "ñ", "ó", "ú"),
}

# `GS k m`. 0–6 llevan NUL al final; 65–73 llevan la longitud en el byte siguiente.
BARCODE_FORMAT = {
    0: "upca",
    65: "upca",
    1: "upce",
    66: "upce",
    2: "ean13",
    67: "ean13",
    3: "ean8",
    68: "ean8",
    4: "code39",
    69: "code39",
    5: "interleaved2of5",
    70: "interleaved2of5",
    6: "rationalizedCodabar",
    71: "rationalizedCodabar",
    72: "code93",
    73: "code128",
}

# `GS ( k` cn. El QR (49) se dibuja aparte para usar el tamaño de módulo.
SYMBOL_FORMAT = {
    48: "pdf417",
    50: "maxicode",
    54: "datamatrix",
    61: "datamatrix",
}

_ESC_ONE = {
    0x61, 0x45, 0x47, 0x2D, 0x74, 0x52, 0x64, 0x4A, 0x33, 0x4D, 0x21, 0x20, 0x7B, 0x3D, 0x75, 0x76, 0x54,
}
_ESC_ZERO = {0x40, 0x32, 0x69, 0x6D, 0x4C, 0x53}
_GS_THREE = {0x21, 0x42, 0x48, 0x66, 0x68, 0x77, 0x61, 0x2F}

_EC_LEVEL = {48: "L", 49: "M", 50: "Q", 51: "H"}


class Span(NamedTuple):
    kind: str
    end: int
    which: str = ""
    n: int = 0


class PrinterMemory:
    """Memoria de la impresora que sobrevive de un ticket al siguiente.

    El gráfico NV (`GS ( L` función 67) queda hasta que se apaga el visor.
    El bit image descargado (`GS *`) lo borra `ESC @`, como en la térmica.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.nv: dict[bytes, tuple[list[bytes], int, int]] = {}
        self.downloaded: tuple[list[bytes], int, int] | None = None


class Ticket:
    """Un trabajo ya interpretado (puede traer más de un corte)."""

    def __init__(self, raw: bytes, rows: list[dict]):
        self.size = len(raw)
        self.rows = rows

    def dots(self) -> int:
        """Ancho en puntos del raster más ancho (0 si el ticket es solo texto)."""
        return max((row["w"] for row in self.rows if row["type"] == "raster"), default=0)

    def columns(self) -> int:
        """32 (58 mm) o 48 (80 mm), según el renglón o el raster más ancho."""
        widest = 0
        for row in self.rows:
            if row["type"] == "text":
                widest = max(widest, sum(len(part["text"]) * part["w"] for part in row["parts"]))
        return 48 if widest > 32 or self.dots() > 384 else 32

    def as_dict(self, number: int, received: str, origin: str) -> dict:
        return {
            "number": number,
            "received": received,
            "origin": origin,
            "size": self.size,
            "columns": self.columns(),
            "dots": self.dots(),
            "rows": self.rows,
        }


def parse(data: bytes, memory: PrinterMemory | None = None) -> Ticket:
    """Interpreta `data`. `memory` guarda el NV y el bit image entre llamadas."""
    decoder = _Decoder(data, memory or PrinterMemory())
    decoder.run()
    return Ticket(data, decoder.rows)


def reply_byte(which: str, n: int, paper: int, offline: int) -> int:
    """Byte de estado. n=4 es el papel; n=2 es la tapa. `GS r` y `ESC v` usan el del papel."""
    if which == "dle":
        if n == 4:
            return paper
        if n == 2:
            return offline
        return STATUS_OK
    if which in ("gsr", "escv"):
        return paper
    return STATUS_OK


def drain(data: bytes, paper: int, offline: int) -> tuple[bytes, list[int], bytes]:
    """Separa el ticket de los comandos de estado ya completos.

    `DLE EOT` solo cuenta entre comandos. Dentro de un raster esos bytes son
    puntos: si se quitan, el largo de la imagen deja de coincidir y el resto
    del ticket se lee como texto (`v0`, `02`) y como franjas corridas.

    Devuelve los bytes que sí se imprimen, las respuestas a enviar ya, y la cola
    que todavía no se puede decidir (comando partido entre dos lecturas).
    """
    out = bytearray()
    replies: list[int] = []
    i = 0
    n = len(data)
    while i < n:
        span = command_span(data, i)
        if span.kind == "incomplete":
            return bytes(out), replies, data[i:]
        if span.end <= i:
            i += 1
            continue
        if span.kind == "status":
            replies.append(reply_byte(span.which, span.n, paper, offline))
            i = span.end
            continue
        out.extend(data[i : span.end])
        i = span.end
    return bytes(out), replies, b""


def command_span(data: bytes, i: int) -> Span:
    """Dónde termina el comando que empieza en `i`, o `incomplete` si faltan bytes."""
    n = len(data)
    b = data[i]
    if b in (LF, CR, HT, FF, CAN, 0x7F) or (b < 0x20 and b not in (ESC, GS, FS, DLE)):
        return Span("cmd", i + 1)
    if b == DLE:
        return _span_dle(data, i)
    if b == FS:
        return _span_fs(data, i)
    if b == ESC:
        return _span_esc(data, i)
    if b == GS:
        return _span_gs(data, i)
    return Span("text", i + 1)


def _incomplete(i: int) -> Span:
    return Span("incomplete", i)


def _span_dle(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 1 >= n:
        return _incomplete(i)
    second = data[i + 1]
    if second == 0x04:
        if i + 3 > n:
            return _incomplete(i)
        return Span("status", i + 3, "dle", data[i + 2])
    if second == 0x05:
        if i + 3 > n:
            return _incomplete(i)
        return Span("cmd", i + 3)
    if second == 0x14:
        if i + 3 > n:
            return _incomplete(i)
        need = 5 if data[i + 2] in (1, 2) else 4
        if i + need > n:
            return _incomplete(i)
        return Span("cmd", i + need)
    return Span("cmd", i + 1)


def _span_fs(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 1 >= n:
        return _incomplete(i)
    cmd = data[i + 1]
    if cmd in (0x26, 0x2E):
        return Span("cmd", i + 2)
    if cmd in (0x21, 0x2D, 0x43, 0x57):
        if i + 3 > n:
            return _incomplete(i)
        return Span("cmd", i + 3)
    if cmd in (0x53, 0x70):
        if i + 4 > n:
            return _incomplete(i)
        return Span("cmd", i + 4)
    return Span("cmd", i + 2)


def _span_esc(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 1 >= n:
        return _incomplete(i)
    cmd = data[i + 1]
    if cmd in _ESC_ZERO:
        return Span("cmd", i + 2)
    if cmd in _ESC_ONE:
        if i + 3 > n:
            return _incomplete(i)
        if cmd == 0x75:
            return Span("status", i + 3, "escu", data[i + 2])
        if cmd == 0x76:
            return Span("status", i + 3, "escv", data[i + 2])
        return Span("cmd", i + 3)
    if cmd in (0x24, 0x5C, 0x63):
        if i + 4 > n:
            return _incomplete(i)
        return Span("cmd", i + 4)
    if cmd == 0x70:
        if i + 5 > n:
            return _incomplete(i)
        return Span("cmd", i + 5)
    if cmd == 0x57:
        if i + 10 > n:
            return _incomplete(i)
        return Span("cmd", i + 10)
    if cmd == 0x2A:
        return _span_esc_star(data, i)
    if cmd == 0x44:
        return _span_until_nul(data, i + 2)
    if cmd == 0x26:
        return _span_user_chars(data, i)
    return Span("cmd", i + 2)


def _span_esc_star(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 5 > n:
        return _incomplete(i)
    mode = data[i + 2]
    cols = data[i + 3] | (data[i + 4] << 8)
    if mode in (0, 1):
        per_col = 1
    elif mode in (32, 33):
        per_col = 3
    else:
        return Span("cmd", i + 2)
    payload = cols * per_col
    if cols > MAX_STRIDE * 8 or payload > MAX_PAYLOAD:
        return Span("cmd", i + 2)
    if i + 5 + payload > n:
        return _incomplete(i)
    return Span("cmd", i + 5 + payload)


def _span_until_nul(data: bytes, start: int) -> Span:
    nul = data.find(0x00, start)
    if nul < 0:
        return _incomplete(start)
    return Span("cmd", nul + 1)


def _span_user_chars(data: bytes, i: int) -> Span:
    """`ESC & y c1 c2`: si el largo no es creíble, solo se consumen los dos bytes de cabecera."""
    n = len(data)
    if i + 5 > n:
        return _incomplete(i)
    y, c1, c2 = data[i + 2], data[i + 3], data[i + 4]
    if y < 1 or y > 3 or c2 < c1 or (c2 - c1) > 96:
        return Span("cmd", i + 2)
    pos = i + 5
    for _ in range(c2 - c1 + 1):
        if pos >= n:
            return _incomplete(i)
        width = data[pos]
        pos += 1 + y * width
        if pos > n:
            return _incomplete(i)
    return Span("cmd", pos)


def _span_gs(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 1 >= n:
        return _incomplete(i)
    cmd = data[i + 1]
    if cmd in _GS_THREE:
        if i + 3 > n:
            return _incomplete(i)
        return Span("cmd", i + 3)
    if cmd == 0x72:
        if i + 3 > n:
            return _incomplete(i)
        return Span("status", i + 3, "gsr", data[i + 2])
    if cmd == 0x56:
        if i + 3 > n:
            return _incomplete(i)
        if data[i + 2] in (65, 66):
            if i + 4 > n:
                return _incomplete(i)
            return Span("cmd", i + 4)
        return Span("cmd", i + 3)
    if cmd in (0x4C, 0x57, 0x24, 0x5C):
        if i + 4 > n:
            return _incomplete(i)
        return Span("cmd", i + 4)
    if cmd == 0x2A:
        return _span_gs_star(data, i)
    if cmd == 0x76:
        return _span_gs_v(data, i)
    if cmd in (0x28, 0x38):
        return _span_gs_group(data, i)
    if cmd == 0x6B:
        return _span_gs_k(data, i)
    return Span("cmd", i + 2)


def _span_gs_star(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 4 > n:
        return _incomplete(i)
    x, y = data[i + 2], data[i + 3]
    if x == 0 or y == 0:
        return Span("cmd", i + 4)
    payload = x * y * 8
    if payload > MAX_PAYLOAD or y * 8 > MAX_ROWS or x * 8 > MAX_STRIDE * 8:
        return Span("cmd", i + 4)
    if i + 4 + payload > n:
        return _incomplete(i)
    return Span("cmd", i + 4 + payload)


def _span_gs_v(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 3 > n:
        return _incomplete(i)
    if data[i + 2] != 0x30:
        return Span("cmd", i + 2)
    if i + 8 > n:
        return _incomplete(i)
    stride = data[i + 4] | (data[i + 5] << 8)
    height = data[i + 6] | (data[i + 7] << 8)
    payload = stride * height
    if stride <= 0 or height <= 0 or stride > MAX_STRIDE or height > MAX_ROWS or payload > MAX_PAYLOAD:
        return Span("cmd", i + 2)
    if i + 8 + payload > n:
        return _incomplete(i)
    return Span("cmd", i + 8 + payload)


def _span_gs_group(data: bytes, i: int) -> Span:
    n = len(data)
    if data[i + 1] == 0x28:
        if i + 5 > n:
            return _incomplete(i)
        length = data[i + 3] | (data[i + 4] << 8)
        header = 5
    else:
        if i + 7 > n:
            return _incomplete(i)
        length = data[i + 3] | (data[i + 4] << 8) | (data[i + 5] << 16) | (data[i + 6] << 24)
        header = 7
    if length < 2 or length > MAX_PAYLOAD:
        return Span("cmd", i + 2)
    if i + header + length > n:
        return _incomplete(i)
    return Span("cmd", i + header + length)


def _span_gs_k(data: bytes, i: int) -> Span:
    n = len(data)
    if i + 3 > n:
        return _incomplete(i)
    mode = data[i + 2]
    if mode <= 6:
        return _span_until_nul(data, i + 3)
    if 65 <= mode <= 73:
        if i + 4 > n:
            return _incomplete(i)
        length = data[i + 3]
        if i + 4 + length > n:
            return _incomplete(i)
        return Span("cmd", i + 4 + length)
    return Span("cmd", i + 2)


def _scale(mode: int) -> tuple[int, int]:
    mode = mode - 48 if mode >= 48 else mode
    return (2 if mode in (1, 3) else 1, 2 if mode in (2, 3) else 1)


def _align(n: int) -> int:
    n = n - 48 if n >= 48 else n
    return n if n in (0, 1, 2) else 0


def _fits(width: int, height: int) -> bool:
    if width <= 0 or height <= 0 or height > MAX_ROWS:
        return False
    stride = (width + 7) // 8
    return stride <= MAX_STRIDE and stride * height <= MAX_PAYLOAD


def decode_text(data: bytes, codepage: str, intl: dict[int, str]) -> str:
    if not intl:
        return data.decode(codepage, errors="replace")
    out: list[str] = []
    buf = bytearray()

    def flush() -> None:
        if buf:
            out.append(bytes(buf).decode(codepage, errors="replace"))
            buf.clear()

    for byte in data:
        mapped = intl.get(byte)
        if mapped is None:
            buf.append(byte)
        else:
            flush()
            out.append(mapped)
    flush()
    return "".join(out)


class _Decoder:
    def __init__(self, data: bytes, memory: PrinterMemory):
        self.data = data
        self.memory = memory
        self.rows: list[dict] = []
        self.line: list[dict] = []
        self.pending: list[tuple[list[bytes], int, int, int, int]] = []
        self.symbols: dict[int, dict] = {}
        self.page_mode_announced = False
        self._reset_style()

    def _reset_style(self, clear_download: bool = False) -> None:
        self.align = 0
        self.emphasized = False
        self.double_strike = False
        self.underline = False
        self.reverse = False
        self.font = "a"
        self.wmul = 1
        self.hmul = 1
        self.codepage = "cp437"
        self.intl = 0
        self.line_spacing = 30
        self.tabs = list(range(8, 256, 8))
        self.hri = False
        self.barcode_height = 162
        self.barcode_module = 3
        self.pending.clear()
        self.symbols.clear()
        # ESC @ borra el bit image de RAM. Entre tickets, sin ESC @, sigue disponible.
        if clear_download:
            self.memory.downloaded = None

    def run(self) -> None:
        data = self.data
        n = len(data)
        i = 0
        while i < n:
            if data[i] == CR:
                span = command_span(data, i)
                if span.kind == "incomplete":
                    break
                self.flush(True)
                i = span.end
                # CR+LF es un solo salto: el LF que sigue no abre otro renglón.
                if i < n and data[i] == LF:
                    i += 1
                continue
            span = command_span(data, i)
            if span.kind == "incomplete":
                break
            if span.end <= i:
                i += 1
                continue
            if span.kind == "text":
                j = span.end
                while j < n:
                    nxt = command_span(data, j)
                    if nxt.kind != "text":
                        break
                    j = nxt.end
                self.put_text(data[i:j])
                i = j
                continue
            if span.kind == "status":
                i = span.end
                continue
            self.apply(i, span.end)
            i = span.end
        self.emit_pending()
        self.flush(False)

    def style(self) -> dict:
        return {
            "bold": self.emphasized or self.double_strike,
            "w": self.wmul,
            "h": self.hmul,
            "underline": self.underline,
            "reverse": self.reverse,
            "font": self.font,
        }

    def put_text(self, chunk: bytes) -> None:
        text = decode_text(chunk, self.codepage, INTL.get(self.intl, {}))
        if not text:
            return
        style = self.style()
        last = self.line[-1] if self.line else None
        if last is not None and all(last[key] == style[key] for key in style):
            last["text"] += text
        else:
            self.line.append({"text": text, **style})

    def flush(self, force: bool = True) -> None:
        if self.line or force:
            row: dict = {"type": "text", "align": self.align, "parts": self.line}
            extra = self.line_spacing - 30
            if extra > 0:
                row["gap"] = extra
            self.rows.append(row)
        self.line = []

    def column(self) -> int:
        return sum(len(part["text"]) * part["w"] for part in self.line)

    def add_raster(self, rows: list[bytes], width: int, height: int, sx: int, sy: int) -> None:
        rows, width, height = expand_raster(rows, width, height, sx, sy)
        if width <= 0 or height <= 0:
            return
        self.flush(False)
        png = raster_png(rows, width, height)
        self.rows.append(
            {
                "type": "raster",
                "align": self.align,
                "w": width,
                "png": base64.b64encode(png).decode("ascii"),
            }
        )

    def emit_pending(self) -> None:
        stored = self.pending
        self.pending = []
        for rows, width, height, sx, sy in stored:
            self.add_raster(rows, width, height, sx, sy)

    def cut(self, feed_dots: int = 0) -> None:
        self.emit_pending()
        self.flush(False)
        if feed_dots:
            self.rows.append({"type": "feed", "dots": feed_dots})
        self.rows.append({"type": "cut"})

    def apply(self, start: int, end: int) -> None:
        block = self.data[start:end]
        head = block[0]
        if head == LF:
            self.flush(True)
        elif head == HT:
            self._tab()
        elif head == FF:
            self.flush(True)
        elif head == CAN:
            self.line = []
        elif head == ESC:
            self._esc(block)
        elif head == GS:
            self._gs(block)

    def _tab(self) -> None:
        col = self.column()
        nxt = next((stop for stop in self.tabs if stop > col), None)
        if nxt is None:
            return
        width = max(self.wmul, 1)
        count = (nxt - col + width - 1) // width
        self.put_text(b" " * count)

    def _esc(self, block: bytes) -> None:
        if len(block) < 2:
            return
        cmd = block[1]
        arg = block[2] if len(block) > 2 else 0
        if cmd == 0x40:
            self._reset_style(clear_download=True)
        elif cmd == 0x61:
            self.align = _align(arg)
        elif cmd == 0x45:
            self.emphasized = bool(arg & 1)
        elif cmd == 0x47:
            self.double_strike = bool(arg & 1)
        elif cmd == 0x2D:
            self.underline = arg not in (0, 48)
        elif cmd == 0x21:
            self.font = "b" if arg & 0x01 else "a"
            self.emphasized = bool(arg & 0x08)
            self.hmul = 2 if arg & 0x10 else 1
            self.wmul = 2 if arg & 0x20 else 1
            self.underline = bool(arg & 0x80)
        elif cmd == 0x4D:
            self.font = "b" if arg in (1, 2, 49, 50) else "a"
        elif cmd == 0x74:
            if arg in CODEPAGES:
                self.codepage = CODEPAGES[arg]
        elif cmd == 0x52:
            if arg in INTL:
                self.intl = arg
        elif cmd == 0x64:
            self.flush(True)
            for _ in range(max(arg - 1, 0)):
                self.flush(True)
        elif cmd == 0x4A:
            self.flush(False)
            if arg:
                self.rows.append({"type": "feed", "dots": arg})
        elif cmd == 0x33:
            self.line_spacing = arg
        elif cmd == 0x32:
            self.line_spacing = 30
        elif cmd == 0x70:
            self.flush(False)
            self.rows.append({"type": "event", "text": "Abre el cajón de dinero"})
        elif cmd in (0x69, 0x6D):
            self.cut()
        elif cmd == 0x4C and not self.page_mode_announced:
            # El modo página no se compone. Se avisa y el resto se lee como modo estándar.
            self.flush(False)
            self.rows.append({"type": "event", "text": "Este ticket usa modo página"})
            self.page_mode_announced = True
        elif cmd == 0x44:
            self._set_tabs(block[2:])
        elif cmd == 0x2A:
            self._esc_star(block)

    def _set_tabs(self, payload: bytes) -> None:
        stops: list[int] = []
        for byte in payload:
            if byte == 0:
                break
            if byte not in stops and (not stops or byte > stops[-1]):
                stops.append(byte)
        self.tabs = stops

    def _esc_star(self, block: bytes) -> None:
        if len(block) < 5:
            return
        mode = block[2]
        cols = block[3] | (block[4] << 8)
        if mode in (0, 1):
            high = 8
        elif mode in (32, 33):
            high = 24
        else:
            return
        # Densidad simple: el punto es el doble de ancho que en densidad doble.
        sx = 2 if mode in (0, 32) else 1
        self.add_raster(rows_from_columns(block[5:], cols, high), cols, high, sx, 1)

    def _gs(self, block: bytes) -> None:
        if len(block) < 2:
            return
        cmd = block[1]
        arg = block[2] if len(block) > 2 else 0
        if cmd == 0x21:
            self.wmul = ((arg >> 4) & 7) + 1
            self.hmul = (arg & 7) + 1
        elif cmd == 0x42:
            self.reverse = bool(arg & 1)
        elif cmd == 0x48:
            self.hri = arg not in (0, 48)
        elif cmd == 0x68 and arg:
            self.barcode_height = arg
        elif cmd == 0x77 and 1 <= arg <= 6:
            self.barcode_module = arg
        elif cmd == 0x56:
            feed = block[3] if len(block) == 4 else 0
            self.cut(feed)
        elif cmd == 0x76 and len(block) >= 8 and block[2] == 0x30:
            self._gs_v(block)
        elif cmd == 0x2A:
            self._gs_star(block)
        elif cmd == 0x2F:
            self._gs_slash(arg)
        elif cmd == 0x6B:
            self._gs_k(block)
        elif cmd in (0x28, 0x38):
            self._gs_group(block)

    def _gs_v(self, block: bytes) -> None:
        stride = block[4] | (block[5] << 8)
        height = block[6] | (block[7] << 8)
        width = stride * 8
        if not _fits(width, height):
            return
        sx, sy = _scale(block[3])
        self.add_raster(rows_from_packed(block[8:], stride, height), width, height, sx, sy)

    def _gs_star(self, block: bytes) -> None:
        if len(block) < 4:
            return
        x, y = block[2], block[3]
        width, height = x * 8, y * 8
        if not _fits(width, height):
            return
        self.memory.downloaded = (rows_from_vertical_bands(block[4:], width, height), width, height)

    def _gs_slash(self, mode: int) -> None:
        downloaded = self.memory.downloaded
        if downloaded is None:
            return
        rows, width, height = downloaded
        sx, sy = _scale(mode)
        self.add_raster(rows, width, height, sx, sy)

    def _gs_k(self, block: bytes) -> None:
        if len(block) < 3:
            return
        mode = block[2]
        fmt = BARCODE_FORMAT.get(mode)
        if fmt is None:
            return
        if mode <= 6:
            raw = block[3:]
            if raw.endswith(b"\x00"):
                raw = raw[:-1]
        else:
            length = block[3] if len(block) > 3 else 0
            raw = block[4 : 4 + length]
        if not raw:
            return
        self.flush(False)
        self.rows.append(
            {
                "type": "barcode",
                "align": self.align,
                "format": fmt,
                "data": raw.decode("latin-1", errors="replace"),
                "hri": self.hri,
                "height": self.barcode_height,
                "module": self.barcode_module,
            }
        )

    def _gs_group(self, block: bytes) -> None:
        if len(block) < 3:
            return
        family = block[2]
        body = block[7:] if block[1] == 0x38 else block[5:]
        if family == 0x6B:
            self._symbol(body)
        elif family == 0x4C:
            self._graphics(body)

    def _symbol(self, body: bytes) -> None:
        if len(body) < 2:
            return
        cn, fn = body[0], body[1]
        slot = self.symbols.setdefault(cn, {"data": "", "module": 3, "ec": "M", "model": 2})
        if fn in (0x41, 65) and len(body) >= 3:
            slot["model"] = {49: 1, 50: 2, 51: 3}.get(body[2], 2)
        elif fn in (0x43, 67) and len(body) >= 3:
            slot["module"] = body[2] or 3
        elif fn in (0x45, 69) and len(body) >= 3:
            slot["ec"] = _EC_LEVEL.get(body[2], "M")
        elif fn in (0x50, 80) and len(body) >= 3:
            raw = body[3:] if body[2] in (48, 49) else body[2:]
            slot["data"] = raw.decode("utf-8", errors="replace")
        elif fn in (0x51, 81):
            self._emit_symbol(cn, slot)

    def _emit_symbol(self, cn: int, slot: dict) -> None:
        if not slot["data"]:
            return
        self.flush(False)
        if cn == 49:
            self.rows.append(
                {
                    "type": "qr",
                    "align": self.align,
                    "data": slot["data"],
                    "module": slot["module"],
                    "ec": slot["ec"],
                    "model": slot["model"],
                }
            )
            return
        self.rows.append(
            {
                "type": "barcode",
                "align": self.align,
                "format": SYMBOL_FORMAT.get(cn, "unknown"),
                "data": slot["data"],
                "hri": False,
                "height": 0,
                "module": slot["module"],
            }
        )

    def _graphics(self, body: bytes) -> None:
        if len(body) < 2:
            return
        fn = body[1]
        if fn in (0x70, 112):
            self._store_raster(body, columns=False)
        elif fn in (0x71, 113):
            self._store_raster(body, columns=True)
        elif fn in (0x32, 50):
            self.emit_pending()
        elif fn in (0x43, 67):
            self._store_nv(body)
        elif fn in (0x34, 52) or fn in (0x45, 69):
            self._print_nv(body)

    def _store_raster(self, body: bytes, columns: bool) -> None:
        # m fn a bx by c xL xH yL yH y después los puntos. bx/by 2 o 50 = doble.
        if len(body) < 10:
            return
        width = body[6] | (body[7] << 8)
        height = body[8] | (body[9] << 8)
        if not _fits(width, height):
            return
        sx = 2 if body[3] in (2, 50) else 1
        sy = 2 if body[4] in (2, 50) else 1
        payload = body[10:]
        if columns:
            need = ((height + 7) // 8) * width
            if len(payload) < need:
                return
            rows = rows_from_vertical_bands(payload, width, height)
        else:
            stride = (width + 7) // 8
            if len(payload) < stride * height:
                return
            rows = rows_from_packed(payload, stride, height)
        self.pending.append((rows, width, height, sx, sy))

    def _store_nv(self, body: bytes) -> None:
        # m fn a kc1 kc2 b xL xH yL yH c y el raster del primer color.
        if len(body) < 12:
            return
        key = bytes(body[3:5])
        width = body[6] | (body[7] << 8)
        height = body[8] | (body[9] << 8)
        if not _fits(width, height):
            return
        stride = (width + 7) // 8
        payload = body[11:]
        if len(payload) < stride * height:
            return
        self.memory.nv[key] = (rows_from_packed(payload, stride, height), width, height)

    def _print_nv(self, body: bytes) -> None:
        if len(body) < 4:
            return
        key = bytes(body[2:4])
        stored = self.memory.nv.get(key)
        if stored is None:
            return
        sx = 2 if len(body) > 4 and body[4] in (2, 50) else 1
        sy = 2 if len(body) > 5 and body[5] in (2, 50) else 1
        rows, width, height = stored
        self.add_raster(rows, width, height, sx, sy)

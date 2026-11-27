"""Texto, QR, corte, cajón y el ticket que mandan Zync y afas."""

from visor_tickets.parser import parse


def texts(ticket):
    return ["".join(part["text"] for part in row["parts"]) for row in ticket.rows if row["type"] == "text" and row["parts"]]


def gs_v0(stride: int, height: int, payload: bytes, mode: int = 0) -> bytes:
    return bytes([0x1D, 0x76, 0x30, mode, stride & 255, stride >> 8, height & 255, height >> 8]) + payload


def qr(data: str, module: int = 4, ec: int = 0x31) -> bytes:
    payload = data.encode()
    store = bytes([0x31, 0x50, 0x30]) + payload
    length = len(store)
    return b"".join(
        [
            bytes([0x1D, 0x28, 0x6B, 0x04, 0x00, 0x31, 0x41, 0x32, 0x00]),
            bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x43, module]),
            bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x45, ec]),
            bytes([0x1D, 0x28, 0x6B, length & 0xFF, length >> 8]) + store,
            bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x51, 0x30]),
        ]
    )


def test_ticket_de_zync():
    logo = bytes([0x1B, 0x61, 0x01]) + gs_v0(2, 2, bytes(4)) + bytes([0x0A, 0x1B, 0x61, 0x00])
    raw = bytes([0x1B, 0x40, 0x1B, 0x74, 0x10]) + logo
    raw += "Ñoño".encode("cp1252") + b"\nTotal\n"
    raw += b"\n\n\n"
    raw += bytes([0x1B, 0x70, 0x00, 0x19, 0xFA, 0x1D, 0x56, 0x41, 0x10])
    ticket = parse(raw)
    assert "Ñoño" in texts(ticket)
    raster = next(row for row in ticket.rows if row["type"] == "raster")
    assert raster["align"] == 1 and raster["w"] == 16
    line = next(row for row in ticket.rows if row["type"] == "text" and row["parts"] and row["parts"][0]["text"].startswith("Ñ"))
    assert line["align"] == 0
    assert any(row["type"] == "event" and "cajón" in row["text"] for row in ticket.rows)
    assert ticket.rows[-1]["type"] == "cut"


def test_ticket_de_afas_con_qr():
    raw = bytes([0x1B, 0x40, 0x1B, 0x74, 0x02, 0x1B, 0x45, 0x01, 0x1D, 0x21, 0x11])
    raw += "Hola".encode("cp850") + b"\n"
    raw += qr("https://afa.test/q", module=5, ec=0x31)
    raw += b"\n\n\n\n" + bytes([0x1D, 0x56, 0x00])
    ticket = parse(raw)
    part = ticket.rows[0]["parts"][0]
    assert part["text"] == "Hola" and part["bold"] and part["w"] == 2 and part["h"] == 2
    symbol = next(row for row in ticket.rows if row["type"] == "qr")
    assert symbol["data"] == "https://afa.test/q"
    assert symbol["module"] == 5 and symbol["ec"] == "M" and symbol["model"] == 2
    assert any(row["type"] == "cut" for row in ticket.rows)


def test_dos_cortes_siguen_en_el_mismo_trabajo():
    raw = b"A\n" + bytes([0x1D, 0x56, 0x00]) + b"B\n" + bytes([0x1D, 0x56, 0x00])
    kinds = [row["type"] for row in parse(raw).rows if row["type"] != "text" or row["parts"]]
    assert kinds == ["text", "cut", "text", "cut"]


def test_dle_eot_no_sale_como_texto():
    raw = b"AB" + bytes([0x10, 0x04, 0x04]) + b"CD\n"
    assert texts(parse(raw)) == ["ABCD"]


def test_estilos_esc_admiracion_g_b_y_subrayado():
    # Bit 0 fuente B, 3 negrita, 4 doble alto, 5 doble ancho, 7 subrayado.
    part = parse(bytes([0x1B, 0x21, 0xB9]) + b"A\n").rows[0]["parts"][0]
    assert part["font"] == "b" and part["bold"] and part["underline"]
    assert part["w"] == 2 and part["h"] == 2
    assert parse(bytes([0x1B, 0x47, 1]) + b"A\n").rows[0]["parts"][0]["bold"]
    # ESC E 0 apaga la negrita de ESC E; el doble golpe de ESC G sigue.
    both = parse(bytes([0x1B, 0x47, 1, 0x1B, 0x45, 0]) + b"A\n").rows[0]["parts"][0]
    assert both["bold"]
    assert parse(bytes([0x1D, 0x42, 1]) + b"A\n").rows[0]["parts"][0]["reverse"]
    assert parse(bytes([0x1B, 0x2D, 1]) + b"A\n").rows[0]["parts"][0]["underline"]


def test_cr_lf_es_un_solo_salto_y_el_tabulador_cae_en_la_parada():
    assert texts(parse(b"A\r\nB\n")) == ["A", "B"]
    assert texts(parse(b"A\rB\n")) == ["A", "B"]
    assert texts(parse(b"A\tB\n")) == ["A       B"]
    assert texts(parse(bytes([0x1B, 0x44, 4, 0]) + b"A\tB\n")) == ["A   B"]


def test_paginas_y_juego_internacional():
    assert texts(parse(bytes([0x1B, 0x74, 16]) + "Ñoño".encode("cp1252") + b"\n")) == ["Ñoño"]
    assert texts(parse(bytes([0x1B, 0x74, 2]) + "cañón".encode("cp850") + b"\n")) == ["cañón"]
    assert texts(parse(bytes([0x1B, 0x74, 19]) + "€".encode("cp858") + b"\n")) == ["€"]
    kept = bytes([0x1B, 0x74, 2, 0x1B, 0x74, 99]) + "ñ".encode("cp850") + b"\n"
    assert texts(parse(kept)) == ["ñ"]
    assert texts(parse(bytes([0x1B, 0x52, 3, 0x23, 0x0A]))) == ["£"]
    assert texts(parse(bytes([0x1B, 0x52, 11, 0x7C, 0x0A]))) == ["ñ"]


def test_esc_arroba_reinicia_el_estilo():
    parts = parse(bytes([0x1B, 0x45, 1]) + b"A" + bytes([0x1B, 0x40]) + b"B\n").rows[0]["parts"]
    assert parts[0]["text"] == "A" and parts[0]["bold"]
    assert parts[1]["text"] == "B" and not parts[1]["bold"]


def test_comandos_de_largo_fijo_no_se_comen_el_texto():
    assert texts(parse(bytes([0x1B, 0x20, 5]) + b"Hola\n")) == ["Hola"]
    assert texts(parse(bytes([0x1B, 0x24, 0, 0]) + b"Hola\n")) == ["Hola"]
    assert texts(parse(bytes([0x1C, 0x21, 0]) + b"Hola\n")) == ["Hola"]
    assert texts(parse(b"AB" + bytes([0x18]) + b"C\n")) == ["C"]


def test_modo_pagina_avisa_y_sigue():
    ticket = parse(bytes([0x1B, 0x4C]) + b"Hola\n")
    assert any(row["type"] == "event" and "modo página" in row["text"] for row in ticket.rows)
    assert texts(ticket) == ["Hola"]


def test_avance_y_alineacion():
    ticket = parse(bytes([0x1B, 0x4A, 10]) + b"A\n")
    assert any(row["type"] == "feed" and row["dots"] == 10 for row in ticket.rows)
    spaced = parse(bytes([0x1B, 0x33, 60]) + b"A\n")
    assert spaced.rows[0]["gap"] == 30
    assert parse(bytes([0x1B, 0x61, 49]) + b"A\n").rows[0]["align"] == 1


def test_ancho_de_papel():
    assert parse(b"A" * 32 + b"\n").columns() == 32
    assert parse(b"A" * 33 + b"\n").columns() == 48
    assert parse(bytes([0x1D, 0x21, 0x10]) + b"A" * 20 + b"\n").columns() == 48
    assert parse(gs_v0(48, 1, bytes(48))).columns() == 32
    assert parse(gs_v0(72, 1, bytes(72))).dots() == 576
    assert parse(gs_v0(72, 1, bytes(72))).columns() == 48


def test_codigo_de_barras_no_se_traga_el_texto():
    payload = b"7501234567890"
    raw = bytes([0x1D, 0x68, 80, 0x1D, 0x77, 4, 0x1D, 0x48, 2, 0x1D, 0x6B, 67, len(payload)])
    raw += payload + b"FIN\n"
    ticket = parse(raw)
    bar = next(row for row in ticket.rows if row["type"] == "barcode")
    assert bar["format"] == "ean13" and bar["data"] == payload.decode()
    assert bar["hri"] and bar["height"] == 80 and bar["module"] == 4
    assert "FIN" in texts(ticket)
    code39 = parse(bytes([0x1D, 0x6B, 4]) + b"ABC\x00Z\n")
    assert next(row["data"] for row in code39.rows if row["type"] == "barcode") == "ABC"
    assert "Z" in texts(code39)


def test_pdf417():
    data = b"ABC"
    body = bytes([0x30, 0x50, 0x30]) + data
    raw = bytes([0x1D, 0x28, 0x6B, len(body) & 255, len(body) >> 8]) + body
    raw += bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x30, 0x51, 0x30])
    bar = next(row for row in parse(raw).rows if row["type"] == "barcode")
    assert bar["format"] == "pdf417" and bar["data"] == "ABC"

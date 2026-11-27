"""DLE EOT en cualquier punto del flujo, y la página del visor."""

import socket
import threading
import time

from visor_tickets.page import PAGE
from visor_tickets.parser import STATUS_COVER_OPEN, STATUS_OK, STATUS_PAPER_OUT, drain, parse
from visor_tickets.server import Store, serve_printer


def texts(raw: bytes) -> list[str]:
    ticket = parse(raw)
    return ["".join(part["text"] for part in row["parts"]) for row in ticket.rows if row["type"] == "text" and row["parts"]]


def test_dle_en_medio_y_partido_entre_lecturas():
    commit, replies, tail = drain(b"A" + bytes([0x10, 0x04, 4]) + b"B\n", STATUS_PAPER_OUT, STATUS_OK)
    assert replies == [STATUS_PAPER_OUT]
    assert tail == b""
    assert texts(commit) == ["AB"]

    first, quiet, hold = drain(b"AB\x10", STATUS_OK, STATUS_COVER_OPEN)
    assert quiet == [] and first == b"AB" and hold == b"\x10"
    second, cover, rest = drain(hold + bytes([0x04, 2]) + b"CD", STATUS_OK, STATUS_COVER_OPEN)
    assert cover == [STATUS_COVER_OPEN] and second == b"CD" and rest == b""


def test_n1_sigue_en_ok_aunque_no_haya_papel():
    _, replies, _ = drain(bytes([0x10, 0x04, 1]), STATUS_PAPER_OUT, STATUS_OK)
    assert replies == [STATUS_OK]


def test_gs_r_y_esc_v_contestan_el_papel():
    commit, replies, _ = drain(b"A" + bytes([0x1D, 0x72, 1]) + b"B\n", STATUS_PAPER_OUT, STATUS_OK)
    assert replies == [STATUS_PAPER_OUT]
    assert texts(commit) == ["AB"]
    commit, replies, _ = drain(bytes([0x1B, 0x76, 0]) + b"A\n", STATUS_PAPER_OUT, STATUS_OK)
    assert replies == [STATUS_PAPER_OUT]
    assert texts(commit) == ["A"]


def test_un_esc_partido_se_completa_en_la_lectura_siguiente():
    commit, _, hold = drain(bytes([0x1B]), STATUS_OK, STATUS_OK)
    assert commit == b"" and hold == bytes([0x1B])
    commit, _, hold = drain(hold + bytes([0x40, 0x41, 0x0A]), STATUS_OK, STATUS_OK)
    assert commit == bytes([0x1B, 0x40, 0x41, 0x0A]) and hold == b""


def test_la_pagina_dibuja_con_bwip_y_nombra_el_puerto():
    assert "bwip-js" in PAGE
    assert "qrcodejs" not in PAGE
    # El QR se dibuja nítido y en pantalla ocupa el 55% del ticket.
    assert "is-qr" in PAGE and "width:55%" in PAGE
    # El papel sigue a las columnas. El cabezal de 80 mm son 576 puntos.
    assert "width:max" not in PAGE
    assert "576" in PAGE
    page = PAGE.replace("__PORT__", "9100")
    assert "9100" in page and "__PORT__" not in page


def test_el_servidor_contesta_el_estado_antes_de_cerrar():
    store = Store(None)
    ready = threading.Event()
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    threading.Thread(
        target=serve_printer,
        args=(store, "127.0.0.1", port, STATUS_PAPER_OUT, STATUS_OK),
        kwargs={"ready": ready},
        daemon=True,
    ).start()
    assert ready.wait(2)
    sock = socket.create_connection(("127.0.0.1", port), timeout=2)
    try:
        sock.sendall(b"Hola" + bytes([0x10, 0x04, 4]))
        assert sock.recv(1) == bytes([STATUS_PAPER_OUT])
        sock.sendall(b"\n")
    finally:
        sock.close()
    for _ in range(40):
        if store.count:
            break
        time.sleep(0.05)
    assert store.count == 1
    assert "Hola" in store.snapshot()["tickets"][0]["rows"][0]["parts"][0]["text"]

"""Impresora de red (puerto 9100) y página que lista los tickets."""

from __future__ import annotations

import json
import socket
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from visor_tickets.page import PAGE
from visor_tickets.parser import PrinterMemory, drain, parse

MAX_TICKETS = 60


class Store:
    """Últimos tickets recibidos, en memoria (y en disco si se pide)."""

    def __init__(self, folder: Path | None):
        self.lock = threading.Lock()
        self.memory = PrinterMemory()
        self.tickets: list[tuple[str, str, object]] = []
        self.count = 0
        self.folder = folder

    def add(self, raw: bytes, origin: str) -> None:
        with self.memory.lock:
            ticket = parse(raw, self.memory)
        received = datetime.now().strftime("%H:%M:%S")
        with self.lock:
            self.count += 1
            number = self.count
            self.tickets.append((received, origin, ticket))
            del self.tickets[:-MAX_TICKETS]
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f"ticket-{number:04d}.bin").write_bytes(raw)
        print(
            f"[{received}] ticket #{number} de {origin}: {ticket.size} bytes, {ticket.columns()} columnas",
            flush=True,
        )

    def snapshot(self) -> dict:
        with self.lock:
            first = self.count - len(self.tickets) + 1
            items = [
                ticket.as_dict(first + index, received, origin)
                for index, (received, origin, ticket) in enumerate(self.tickets)
            ]
        return {"count": self.count, "tickets": list(reversed(items))}

    def clear(self) -> None:
        with self.lock:
            self.tickets.clear()


def serve_printer(
    store: Store,
    host: str,
    port: int,
    paper_status: int,
    offline_status: int,
    ready: threading.Event | None = None,
) -> None:
    """Acepta conexiones como una impresora de red y contesta el estado al momento."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(8)
    if ready is not None:
        ready.set()

    def handle(conn: socket.socket, addr) -> None:
        # La app que pregunta DLE EOT espera la respuesta enseguida (afas, unos 250 ms).
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(5)
        pending = bytearray()
        buf = bytearray()
        try:
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                pending.extend(chunk)
                commit, replies, tail = drain(bytes(pending), paper_status, offline_status)
                pending = bytearray(tail)
                for reply in replies:
                    conn.sendall(bytes([reply]))
                buf.extend(commit)
        except (socket.timeout, OSError):
            pass
        finally:
            conn.close()
        buf.extend(pending)
        if buf:
            store.add(bytes(buf), addr[0])

    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle, args=(conn, addr), daemon=True).start()


def make_handler(store: Store, printer_port: int):
    page = PAGE.replace("__PORT__", str(printer_port)).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == "/tickets.json":
                body = json.dumps(store.snapshot(), ensure_ascii=False).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            elif self.path in ("/", "/index.html"):
                self._send(200, page, "text/html; charset=utf-8")
            else:
                self._send(404, b"No existe", "text/plain; charset=utf-8")

        def do_POST(self):  # noqa: N802
            if self.path == "/limpiar":
                store.clear()
                self._send(204, b"", "text/plain")
            else:
                self._send(404, b"", "text/plain")

        def log_message(self, *args) -> None:
            return

    return Handler


def lan_ips() -> list[str]:
    """IP de salida de esta PC, para copiarla en la impresora de la app."""
    ips: set[str] = set()
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))
        ips.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    return sorted(ips)

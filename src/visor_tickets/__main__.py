"""Arranque: `python3 -m visor_tickets`."""

from __future__ import annotations

import argparse
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from visor_tickets.parser import STATUS_COVER_OPEN, STATUS_OK, STATUS_PAPER_OUT
from visor_tickets.server import Store, lan_ips, make_handler, serve_printer


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Impresora de tickets virtual (ESC/POS). Muestra cada ticket en el navegador.",
    )
    parser.add_argument("--puerto", type=int, default=9100, help="puerto de impresora (9100)")
    parser.add_argument("--web", type=int, default=9101, help="puerto de la página (9101)")
    parser.add_argument(
        "--web-host",
        default="127.0.0.1",
        help="interfaz de la página (127.0.0.1; 0.0.0.0 para verla desde otra máquina)",
    )
    parser.add_argument("--carpeta", type=Path, help="guarda además cada ticket crudo (.bin) en esta carpeta")
    parser.add_argument(
        "--sin-papel",
        action="store_true",
        help="responde sin papel a DLE EOT n=4. La app que pregunta el estado no imprime y avisa",
    )
    parser.add_argument(
        "--tapa-abierta",
        action="store_true",
        help="responde tapa abierta a DLE EOT n=2. La app que pregunta el estado no imprime y avisa",
    )
    args = parser.parse_args()

    paper = STATUS_PAPER_OUT if args.sin_papel else STATUS_OK
    offline = STATUS_COVER_OPEN if args.tapa_abierta else STATUS_OK

    store = Store(args.carpeta)
    threading.Thread(
        target=serve_printer,
        args=(store, "0.0.0.0", args.puerto, paper, offline),
        daemon=True,
    ).start()

    web = ThreadingHTTPServer((args.web_host, args.web), make_handler(store, args.puerto))
    found = lan_ips()
    ips = ", ".join(found) or "la IP de esta PC"
    print(f"Impresora virtual en el puerto {args.puerto}. En la app, la impresora es {ips}:{args.puerto}.")
    if args.web_host in ("127.0.0.1", "localhost"):
        urls = [f"http://127.0.0.1:{args.web}"]
    elif args.web_host in ("0.0.0.0", ""):
        urls = [f"http://{ip}:{args.web}" for ip in found] or [f"http://<IP de esta PC>:{args.web}"]
    else:
        urls = [f"http://{args.web_host}:{args.web}"]
    print(f"Tickets en {', '.join(urls)}  (Ctrl+C para salir)", flush=True)
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()

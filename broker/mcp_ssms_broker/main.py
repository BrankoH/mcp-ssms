"""Zagon: python -m mcp_ssms_broker [--no-tray] [--config pot]."""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

from .auth import TokenStore
from .broker import Broker
from .config import BASE_DIR, ConfigStore
from .server import run_server


def setup_logging(log_dir: Path, console: bool) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] [%(levelname).3s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(log_dir / "broker.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mcp_ssms_broker")
    ap.add_argument("--config", help="pot do config.json")
    ap.add_argument("--version", action="store_true", help="izpiše različico in konča")
    ap.add_argument("--info", action="store_true", help="izpiše IP, port in URL za odjemalce in konča")
    ap.add_argument("--show-token", action="store_true", help="skupaj z --info izpiše tudi žeton")
    ap.add_argument("--rotate-token", action="store_true", help="ustvari nov žeton (stari preneha veljati; tekoči broker ga prebere sam)")
    ap.add_argument("--no-tray", action="store_true", help="brez ikone v opravilni vrstici (konzola)")
    args = ap.parse_args(argv)
    if sys.stdout is None:  # pythonw: brez konzole
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if args.version:
        from . import EXPECTED_VSIX, __version__
        print(f"MCP SSMS broker {__version__} (pričakovana razširitev {EXPECTED_VSIX})")
        return 0
    store = ConfigStore(args.config)
    if args.rotate_token:
        t = TokenStore().rotate()
        print("Žeton zamenjan. Nov žeton: " + t)
        return 0
    if args.info:
        from . import connect_info
        c = store.get()
        tok = TokenStore().get()
        d = connect_info.info(c.host, c.port)
        print(f"Računalnik: {d['host']}\nPort: {d['port']}")
        for ip, url in zip(d["ips"], d["urls"]):
            print(f"IP: {ip}\nURL: {url}")
        print("Žeton: " + (tok if args.show_token else "(skrit; --show-token ga izpiše, ali tray: Kopiraj podatke za povezavo)"))
        return 0
    setup_logging(store.get().log_dir, console=args.no_tray or sys.stderr is not None and sys.stderr.isatty())
    broker = Broker(store)
    broker.tokens.get()  # ustvari .env, če ga ni
    token = None
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()  # ustvarjen v zanki spodaj

    def runner() -> None:
        asyncio.set_event_loop(loop)
        nonlocal stop
        stop = asyncio.Event()
        ready.set()
        try:
            loop.run_until_complete(run_server(broker, token, stop))
        except BaseException:  # noqa: BLE001  (pythonw nima konzole: napako zapišemo v dnevnik)
            logging.getLogger("mcp_ssms").exception("Strežnik se je ustavil z napako")

    ready = threading.Event()
    t = threading.Thread(target=runner, name="broker-loop", daemon=True)
    t.start()
    ready.wait()

    def request_stop() -> None:
        loop.call_soon_threadsafe(stop.set)

    if args.no_tray:
        try:
            t.join()
        except KeyboardInterrupt:
            request_stop()
            t.join(5)
        return 0
    from .tray import Tray  # uvoz šele tu, da --no-tray ne zahteva pystray/Pillow

    Tray(broker, loop, request_stop).run()
    t.join(5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

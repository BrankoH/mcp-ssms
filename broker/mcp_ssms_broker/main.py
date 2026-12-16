"""Start: python -m mcp_ssms_broker [--no-tray] [--config path]."""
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
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--version", action="store_true", help="print the version and exit")
    ap.add_argument("--info", action="store_true", help="print the IP, port and URL for clients and exit")
    ap.add_argument("--show-token", action="store_true", help="together with --info, also print the token")
    ap.add_argument("--rotate-token", action="store_true", help="create a new token (the old one stops working; the running broker picks it up by itself)")
    ap.add_argument("--no-tray", action="store_true", help="no tray icon (console)")
    args = ap.parse_args(argv)
    if sys.stdout is None:  # pythonw: no console
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if args.version:
        from . import EXPECTED_VSIX, __version__
        print(f"MCP SSMS broker {__version__} (expected extension {EXPECTED_VSIX})")
        return 0
    store = ConfigStore(args.config)
    if args.rotate_token:
        t = TokenStore().rotate()
        print("Token rotated. New token: " + t)
        return 0
    if args.info:
        from . import connect_info
        c = store.get()
        tok = TokenStore().get()
        d = connect_info.info(c.host, c.port)
        print(f"Computer: {d['host']}\nPort: {d['port']}")
        for ip, url in zip(d["ips"], d["urls"]):
            print(f"IP: {ip}\nURL: {url}")
        print("Token: " + (tok if args.show_token else "(hidden; --show-token prints it, or tray: Copy connection details)"))
        return 0
    setup_logging(store.get().log_dir, console=args.no_tray or sys.stderr is not None and sys.stderr.isatty())
    broker = Broker(store)
    broker.tokens.get()  # creates .env if it does not exist
    token = None
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()  # created in the loop below

    def runner() -> None:
        asyncio.set_event_loop(loop)
        nonlocal stop
        stop = asyncio.Event()
        ready.set()
        try:
            loop.run_until_complete(run_server(broker, token, stop))
        except BaseException:  # noqa: BLE001  (pythonw has no console: we write the error to the log)
            logging.getLogger("mcp_ssms").exception("Server stopped with an error")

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
    from .tray import Tray  # imported only here so --no-tray does not require pystray/Pillow

    Tray(broker, loop, request_stop).run()
    t.join(5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

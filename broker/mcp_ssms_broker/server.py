"""HTTP part: Bearer authentication + uvicorn + MCP application."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging

import uvicorn

from .auth import TokenStore
from .broker import Broker
from .tools import build_server

log = logging.getLogger("mcp_ssms.server")


class BearerAuth:
    """Plain ASGI middleware: requires `Authorization: Bearer <token>` for every HTTP call."""

    def __init__(self, app, broker: Broker):
        self.app, self.broker = app, broker

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            hdr = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if not hmac.compare_digest(hdr.encode(), f"Bearer {self.broker.tokens.get()}".encode()):
                ip = (scope.get("client") or ["?"])[0]
                self.broker.audit.write({"tool": "(auth)", "client": ip, "ok": False, "error": "unauthorized", "path": scope.get("path")})
                log.warning("Rejected call without a valid token from %s (%s)", ip, scope.get("path"))
                body = json.dumps({"error": "unauthorized"}).encode()
                await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


async def run_server(broker: Broker, token: str | None, stop: asyncio.Event) -> None:
    """Starts the pipe server and the HTTP MCP server; finishes when `stop` is set."""
    if token:  # explicitly given token (tests, legacy call)
        broker.tokens = TokenStore(fixed=token)
    await broker.start_pipe()
    cfg = broker.cfg
    app = BearerAuth(build_server(broker).streamable_http_app(), broker)
    server = uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="warning", lifespan="on", log_config=None))
    task = asyncio.create_task(server.serve())
    broker.http_status = f"listening {cfg.host}:{cfg.port}"
    log.info("MCP server: http://%s:%s/mcp", cfg.host, cfg.port)

    async def watch_stop():
        await stop.wait()
        server.should_exit = True

    w = asyncio.create_task(watch_stop())
    try:
        await task
    except SystemExit:
        broker.http_status = f"ERROR: port {cfg.port} in use?"
        log.error("HTTP server failed to start (port %s in use?)", cfg.port)
    finally:
        w.cancel()
        broker.http_status = "ustavljen"
        await broker.stop()

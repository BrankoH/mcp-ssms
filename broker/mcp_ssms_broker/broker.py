"""Broker core: configuration, pipe server, calls to SSMS, auditing."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from .audit import Audit
from .auth import TokenStore, load_or_create_pipe_key
from .config import Config, ConfigStore
from .registry import BrokerError, Instance, PipeProtocol, Registry

log = logging.getLogger("mcp_ssms.broker")


MODAL_GUARDED = {"execute", "new_tab", "set_code", "append_code", "set_database", "rename_tab", "cancel_execute", "close_tab", "save_tab", "estimated_plan", "set_options", "connect_object_explorer", "open_file"}


class Broker:
    def __init__(self, store: ConfigStore):
        self.store = store
        self.tokens = TokenStore()  # HTTP token (live-read from .env; main/tests may replace it)
        self.registry = Registry()
        c = store.get()
        if c.pipe_auth:
            self.registry.pipe_key = load_or_create_pipe_key()
        self.audit = Audit(c.log_dir, c.audit_max_code_chars)
        self.http_status = "starting"
        self._pipe_servers: list = []
        self._poller: asyncio.Task | None = None

    @property
    def cfg(self) -> Config:
        return self.store.get()

    # --- pipe
    async def start_pipe(self) -> None:
        loop = asyncio.get_running_loop()
        path = self.cfg.pipe_path
        self._pipe_servers = await loop.start_serving_pipe(lambda: PipeProtocol(self.registry), path)  # type: ignore[attr-defined]
        log.info("Named pipe listening: %s", path)
        self._poller = loop.create_task(self._poll_info())

    async def stop(self) -> None:
        if self._poller:
            self._poller.cancel()
        for s in self._pipe_servers:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass
        for i in list(self.registry.instances.values()):
            i.conn.close()
        self.audit.close()

    async def _poll_info(self) -> None:
        while True:
            await asyncio.sleep(5)
            for inst in list(self.registry.instances.values()):
                try:
                    info = await inst.conn.call("info", {}, 3)
                    inst.info = info or {}
                    inst.title = str(inst.info.get("title", inst.title))
                    inst.label = str(inst.info.get("label", inst.label) or "")
                    inst.info_at = time.time()
                except Exception as e:  # noqa: BLE001
                    log.debug("info %s: %s", inst.id, e)
            self.registry._changed()

    # --- calls
    async def call(self, inst: Instance, method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        if method == "execute" and self.cfg.never_execute:  # last line of defence: F5 never goes through
            raise BrokerError("Execution (F5) is hard-disabled (safety.neverExecute=true in config.json).")
        if method in MODAL_GUARDED and self.cfg.refuse_when_modal:
            await self._check_modal(inst)
        t = timeout if timeout is not None else self.cfg.request_timeout
        log.debug("-> SSMS %s %s %s", inst.id, method, params)
        r = await inst.conn.call(method, params or {}, t)
        log.debug("<- SSMS %s %s ok", inst.id, method)
        return r

    async def _check_modal(self, inst: Instance) -> None:
        """If a modal window (not ours) is open in SSMS, we do not send the action: the user should close it first."""
        try:
            m = await inst.conn.call("get_modal", {}, 5)
        except Exception as e:  # noqa: BLE001  (old extension without get_modal etc.)
            log.debug("get_modal %s: %s", inst.id, e)
            return
        wins = [w for w in (m or {}).get("windows", []) if not w.get("ours")]
        if (m or {}).get("modal") and wins:
            desc = "; ".join(f"'{w.get('title')}'" + (f": {str(w.get('text'))[:200]}" if w.get("text") else "") for w in wins)
            raise BrokerError(f"A modal window is open in SSMS, so the command was not sent (safety.refuseWhenModal): {desc}. Close it in SSMS or inspect it with get_modal_state.")

    @asynccontextmanager
    async def command(self, ctx: Any, tool: str, **params: Any) -> AsyncIterator[dict]:
        """Audit of a single MCP command: records the tool, client, parameters, policy decision and outcome."""
        t0 = time.time()
        note: dict[str, Any] = {}
        client = None
        try:
            req = ctx.request_context.request
            client = req.client.host if req is not None and req.client else None
        except Exception:  # noqa: BLE001
            pass
        entry = {"tool": tool, "client": client, "params": self.audit.shorten(params)}
        try:
            yield note
        except BrokerError as e:
            self.audit.write({**entry, **note, "ok": False, "error": str(e), "ms": int((time.time() - t0) * 1000)})
            log.warning("COMMAND %s failed: %s", tool, e)
            raise
        except Exception as e:  # noqa: BLE001
            self.audit.write({**entry, **note, "ok": False, "error": f"{type(e).__name__}: {e}", "ms": int((time.time() - t0) * 1000)})
            log.exception("COMMAND %s error", tool)
            raise
        else:
            self.audit.write({**entry, **note, "ok": True, "ms": int((time.time() - t0) * 1000)})
            log.info("COMMAND %s ok (%s) %s", tool, client, {k: v for k, v in note.items() if k in ("instance", "tab", "mode", "decision", "rows")})

    # --- state for tray and tools
    def snapshot(self) -> dict[str, Any]:
        c = self.cfg
        last = self.audit.recent[-1] if self.audit.recent else None
        return {
            "instances": [i.summary() for i in self.registry.instances.values()],
            "execute": c.execute,
            "rules": [{"server": r.server, "database": r.database, "execute": r.execute} for r in c.rules],
            "listen": f"{c.host}:{c.port}",
            "pipe": c.pipe_name,
            "http": self.http_status,
            "last": last,
            "configError": self.store.last_error,
        }

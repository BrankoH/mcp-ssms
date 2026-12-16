"""Jedro brokerja: konfiguracija, pipe strežnik, klici proti SSMS, revizija."""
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


MODAL_GUARDED = {"execute", "new_tab", "set_code", "append_code", "set_database", "rename_tab", "cancel_execute", "close_tab", "save_tab", "estimated_plan", "set_options"}


class Broker:
    def __init__(self, store: ConfigStore):
        self.store = store
        self.tokens = TokenStore()  # žeton za HTTP (živo branje iz .env; main/tests ga lahko zamenjata)
        self.registry = Registry()
        c = store.get()
        if c.pipe_auth:
            self.registry.pipe_key = load_or_create_pipe_key()
        self.audit = Audit(c.log_dir, c.audit_max_code_chars)
        self.http_status = "zagon"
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
        log.info("Named pipe posluša: %s", path)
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

    # --- klici
    async def call(self, inst: Instance, method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        if method == "execute" and self.cfg.never_execute:  # zadnja črta obrambe: F5 nikoli ne gre skozi
            raise BrokerError("Izvajanje (F5) je trdo onemogočeno (safety.neverExecute=true v config.json).")
        if method in MODAL_GUARDED and self.cfg.refuse_when_modal:
            await self._check_modal(inst)
        t = timeout if timeout is not None else self.cfg.request_timeout
        log.debug("-> SSMS %s %s %s", inst.id, method, params)
        r = await inst.conn.call(method, params or {}, t)
        log.debug("<- SSMS %s %s ok", inst.id, method)
        return r

    async def _check_modal(self, inst: Instance) -> None:
        """Če je v SSMS odprto modalno okno (ne naše), akcije ne pošiljamo: uporabnik naj ga najprej zapre."""
        try:
            m = await inst.conn.call("get_modal", {}, 5)
        except Exception as e:  # noqa: BLE001  (stara razširitev brez get_modal ipd.)
            log.debug("get_modal %s: %s", inst.id, e)
            return
        wins = [w for w in (m or {}).get("windows", []) if not w.get("ours")]
        if (m or {}).get("modal") and wins:
            desc = "; ".join(f"'{w.get('title')}'" + (f": {str(w.get('text'))[:200]}" if w.get("text") else "") for w in wins)
            raise BrokerError(f"V SSMS je odprto modalno okno, zato ukaz ni bil poslan (safety.refuseWhenModal): {desc}. Zaprite ga v SSMS ali ga preglejte z get_modal_state.")

    @asynccontextmanager
    async def command(self, ctx: Any, tool: str, **params: Any) -> AsyncIterator[dict]:
        """Revizija enega MCP ukaza: zapiše orodje, odjemalca, parametre, odločitev politike in izid."""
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
            log.warning("UKAZ %s ni uspel: %s", tool, e)
            raise
        except Exception as e:  # noqa: BLE001
            self.audit.write({**entry, **note, "ok": False, "error": f"{type(e).__name__}: {e}", "ms": int((time.time() - t0) * 1000)})
            log.exception("UKAZ %s napaka", tool)
            raise
        else:
            self.audit.write({**entry, **note, "ok": True, "ms": int((time.time() - t0) * 1000)})
            log.info("UKAZ %s ok (%s) %s", tool, client, {k: v for k, v in note.items() if k in ("instance", "tab", "mode", "decision", "rows")})

    # --- stanje za tray in orodja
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

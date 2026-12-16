"""Connected SSMS (VSIX) clients over a named pipe + method calls to them."""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from typing import Any

from .auth import keys_equal

log = logging.getLogger("mcp_ssms.registry")
PROTOCOL = 1


class BrokerError(Exception):
    """Error returned to the MCP client as the tool error text."""


class Instance:
    def __init__(self, conn: "PipeConnection", hello: dict):
        self.conn = conn
        self.pid = int(hello.get("pid", 0))
        self.id = str(self.pid)
        self.ssms_version = str(hello.get("ssmsVersion", "?"))
        self.ext_version = str(hello.get("extVersion", "?"))
        self.title = str(hello.get("title", ""))
        self.label = str(hello.get("label", "") or "")
        self.connected_at = time.time()
        self.info: dict[str, Any] = {}
        self.info_at = 0.0

    def summary(self) -> dict[str, Any]:
        a = self.info.get("activeTab") or {}
        return {
            "id": self.id, "pid": self.pid, "label": self.label, "title": self.title,
            "ssmsVersion": self.ssms_version, "extVersion": self.ext_version,
            "tabCount": self.info.get("tabCount"), "activeTab": a.get("name"),
            "activeServer": a.get("server"), "activeDatabase": a.get("database"),
            "connectedSeconds": int(time.time() - self.connected_at),
        }


class PipeConnection:
    """Ena povezava z VSIX: NDJSON frames, requests/responses matched by `id`."""

    def __init__(self, registry: "Registry", transport: Any):
        self.registry = registry
        self.transport = transport
        self.instance: Instance | None = None
        self._buf = b""
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self.closed = False

    # --- receiving
    def feed(self, data: bytes) -> None:
        self._buf += data
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            line = line.strip()
            if line:
                try:
                    self._on_message(json.loads(line.decode("utf-8")))
                except Exception as e:  # noqa: BLE001
                    log.warning("invalid frame from VSIX: %s (%r)", e, line[:200])

    def _on_message(self, m: dict) -> None:
        t = m.get("type")
        if t == "hello":
            if int(m.get("protocol", 0)) != PROTOCOL:
                self.send({"type": "error", "message": f"Unsupported protocol version {m.get('protocol')}, expected {PROTOCOL}"})
                self.close()
                return
            key = self.registry.pipe_key
            if key is not None and not keys_equal(str(m.get("key", "")), key):
                log.warning("Pipe: rejected hello without a valid key (pid=%s). Is the extension up to date and is pipe.key readable?", m.get("pid"))
                self.send({"type": "error", "message": "Invalid pipe key (auth)."})
                self.close()
                return
            self.instance = Instance(self, m)
            self.registry._add(self.instance)
            self.send({"type": "welcome", "instanceId": self.instance.id, "protocol": PROTOCOL})
        elif t == "response":
            fut = self._pending.pop(int(m.get("id", -1)), None)
            if fut and not fut.done():
                if "error" in m and m["error"]:
                    e = m["error"]
                    fut.set_exception(BrokerError(f"SSMS: {e.get('message', e)}"))
                else:
                    fut.set_result(m.get("result"))
        elif t == "event":
            if self.instance and m.get("name") == "title":
                self.instance.title = str(m.get("data", ""))
        else:
            log.debug("unknown frame: %s", m)

    # --- sending
    def send(self, obj: dict) -> None:
        if not self.closed:
            self.transport.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    async def call(self, method: str, params: dict | None, timeout: float) -> Any:
        if self.closed:
            raise BrokerError("Connection to SSMS was lost.")
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self.send({"type": "request", "id": rid, "method": method, "params": params or {}})
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._pending.pop(rid, None)
            raise BrokerError(f"SSMS did not respond to '{method}' within {timeout:g} s.") from None

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.transport.close()
            except Exception:  # noqa: BLE001
                pass
        self._fail_pending()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(BrokerError("Connection to SSMS was lost."))
        self._pending.clear()

    def lost(self) -> None:
        self.closed = True
        self._fail_pending()
        if self.instance:
            self.registry._remove(self.instance)


class PipeProtocol(asyncio.Protocol):
    def __init__(self, registry: "Registry"):
        self.registry = registry
        self.conn: PipeConnection | None = None

    def connection_made(self, transport):  # noqa: ANN001
        self.conn = PipeConnection(self.registry, transport)

    def data_received(self, data: bytes) -> None:
        assert self.conn
        self.conn.feed(data)

    def connection_lost(self, exc) -> None:  # noqa: ANN001
        if self.conn:
            self.conn.lost()


class Registry:
    def __init__(self):
        self.instances: dict[str, Instance] = {}
        self.listeners: list = []  # change callbacks (tray)
        self.pipe_key: str | None = None  # None = no verification (pipeKey=false)

    def _add(self, inst: Instance) -> None:
        old = self.instances.get(inst.id)
        if old:
            old.conn.close()
        self.instances[inst.id] = inst
        log.info("SSMS connected: pid=%s version=%s title=%r", inst.id, inst.ssms_version, inst.title)
        self._changed()

    def _remove(self, inst: Instance) -> None:
        if self.instances.get(inst.id) is inst:
            del self.instances[inst.id]
            log.info("SSMS disconnected: pid=%s", inst.id)
            self._changed()

    def _changed(self) -> None:
        for cb in list(self.listeners):
            try:
                cb()
            except Exception:  # noqa: BLE001
                log.exception("listener")

    def resolve(self, instance: str | None) -> Instance:
        items = list(self.instances.values())
        if not items:
            raise BrokerError("No SSMS is connected to the broker (is the extension installed and SSMS running?).")
        if instance is None or str(instance).strip() == "":
            if len(items) == 1:
                return items[0]
            raise BrokerError("Multiple SSMS instances are connected, specify the 'instance' parameter. Options: " + "; ".join(f"{i.id} [{i.label or i.title}]" for i in items))
        key = str(instance).strip().lower()
        exact = [i for i in items if i.id == key or (i.label and i.label.lower() == key)]
        if len(exact) == 1:
            return exact[0]
        part = [i for i in items if key in i.title.lower() or (i.label and key in i.label.lower())]
        if len(part) == 1:
            return part[0]
        raise BrokerError(f"Instance '{instance}' was not found or is not unique. Connected: " + "; ".join(f"{i.id} [{i.label or i.title}]" for i in items))

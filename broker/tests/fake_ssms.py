"""Simulated SSMS/VSIX client for broker development (same protocol as the real VSIX).
Run manually:  python -m tests.fake_ssms --pid 1111 --label "Main"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys


def _default_key() -> str:
    p = os.environ.get("MCP_SSMS_PIPE_KEY_FILE")
    return Path(p).read_text(encoding="utf-8").strip() if p and Path(p).exists() else ""


class FakeSsms(asyncio.Protocol):
    def __init__(self, pid: int, title: str = "Microsoft SQL Server Management Studio", label: str = "", key: str | None = None):
        self.key = key if key is not None else _default_key()
        self.pid, self.base_title, self.label = pid, title, label
        self.transport = None
        self.buf = b""
        self.tabs = {
            "t1": {"id": "t1", "name": "SQLQuery1.sql", "code": "SELECT 1 AS a", "server": "srv-a", "database": "db1", "login": "tester", "spid": 55, "executing": False, "active": True, "results": None},
            "t2": {"id": "t2", "name": "SQLQuery2.sql", "code": "", "server": "srv-a", "database": "db1", "login": "tester", "spid": 56, "executing": False, "active": False, "results": None},
        }
        self.n = 2
        self.approve = True
        self.asked: list[str] = []
        self.log: list[tuple[str, dict]] = []
        self.welcome = asyncio.get_event_loop().create_future()
        self.closed = asyncio.get_event_loop().create_future()

    @property
    def title(self) -> str:
        return (f"{self.label} - " if self.label else "") + self.base_title

    # --- protocol
    def connection_made(self, transport):  # noqa: ANN001
        self.transport = transport
        self._send({"type": "hello", "protocol": 1, "pid": self.pid, "ssmsVersion": "22.3-fake", "extVersion": "0.0-fake", "title": self.title, "label": self.label, "key": self.key})

    def connection_lost(self, exc):  # noqa: ANN001
        if not self.closed.done():
            self.closed.set_result(None)

    def _send(self, o: dict) -> None:
        self.transport.write((json.dumps(o) + "\n").encode())

    def data_received(self, data: bytes) -> None:
        self.buf += data
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if line.strip():
                m = json.loads(line)
                if m["type"] == "error" and not self.welcome.done():
                    self.welcome.set_exception(RuntimeError(m.get("message")))
                if m["type"] == "welcome":
                    if not self.welcome.done():
                        self.welcome.set_result(m)
                elif m["type"] == "request":
                    asyncio.get_event_loop().create_task(self._handle(m))

    async def _handle(self, m: dict) -> None:
        try:
            self.log.append((m["method"], m["params"]))
            fn = getattr(self, "m_" + m["method"], None)
            if fn is None:
                raise RuntimeError(f"Unknown method: {m['method']}")
            res = fn(**m["params"])
            if asyncio.iscoroutine(res):
                res = await res
            self._send({"type": "response", "id": m["id"], "result": res})
        except Exception as e:  # noqa: BLE001
            self._send({"type": "response", "id": m["id"], "error": {"code": -1, "message": str(e)}})

    # --- methods
    def _tab(self, tab):  # noqa: ANN001
        if tab is None:
            return next(t for t in self.tabs.values() if t["active"])
        for t in self.tabs.values():
            if tab in (t["id"], t["name"]):
                return t
        raise KeyError(f"tab '{tab}' does not exist")

    def _pub(self, t: dict) -> dict:
        return {k: v for k, v in t.items() if k not in ("results", "code")} | {"length": len(t["code"])}

    def m_info(self):
        a = self._tab(None)
        return {"title": self.title, "label": self.label, "tabCount": len(self.tabs), "activeTab": {"name": a["name"], "server": a["server"], "database": a["database"]}}

    def m_list_tabs(self):
        return {"tabs": [self._pub(t) for t in self.tabs.values()]}

    def m_get_connection(self, tab=None):
        t = self._tab(tab)
        return {"tab": t["id"], "server": t["server"], "database": t["database"], "login": t["login"], "spid": t["spid"], "connected": True, "executing": t["executing"], "serverVersion": "17.0"}

    def m_get_code(self, tab=None):
        return {"tab": self._tab(tab)["id"], "code": self._tab(tab)["code"]}

    def m_set_code(self, tab, code):
        self._tab(tab)["code"] = code
        return {"ok": True, "length": len(code)}

    def m_append_code(self, tab, code):
        t = self._tab(tab)
        t["code"] += code
        return {"ok": True, "length": len(t["code"])}

    def m_rename_tab(self, tab, name):
        self._tab(tab)["name"] = name
        return {"ok": True}

    REG = [{"name": "Prod", "path": "Production\\Prod", "group": "Production", "server": "srv-prod", "authentication": "windows"},
           {"name": "Test", "path": "Test", "group": "", "server": "srv-test", "authentication": "sql", "user": "u"}]

    def m_get_options(self, tab=None):
        t = self._tab(tab)
        return {"actualPlan": t.get("plan", False), "clientStatistics": t.get("stats", False)}

    def m_set_options(self, tab=None, actualPlan=None, clientStatistics=None):
        t = self._tab(tab)
        if actualPlan is not None:
            t["plan"] = actualPlan
        if clientStatistics is not None:
            t["stats"] = clientStatistics
        return self.m_get_options(tab)

    def m_get_plan(self, tab=None):
        t = self._tab(tab)
        return {"tab": t["id"], "plans": ["<ShowPlanXML/>"] if t.get("plan_done") else []}

    def m_get_client_statistics(self, tab=None):
        t = self._tab(tab)
        return {"tab": t["id"], "pages": 1, "grids": [{"headers": ["Name", "Trial 1"], "rows": [["Rows", "3"]], "rowCount": 1}] if t.get("stats_done") else []}

    def m_estimated_plan(self, tab=None, expectedCode=None, timeoutMs=0):
        return {"tab": self._tab(tab)["id"], "plans": ["<ShowPlanXML estimated='1'/>"]}

    def m_close_tab(self, tab=None, discard=False):
        t = self._tab(tab)
        if t.get("dirty") and not discard:
            raise RuntimeError("Tab has unsaved changes.")
        del self.tabs[t["id"]]
        return {"closed": True}

    def m_save_tab(self, tab=None, path=None):
        self._tab(tab)
        self.saved = path
        return {"saved": True, "path": path}

    def m_get_modal(self):
        w = getattr(self, "modal_windows", [])
        return {"modal": bool(w), "windows": w}

    def m_list_registered_servers(self):
        return {"servers": [dict(x) for x in self.REG]}

    def m_open_file(self, path):
        self.n += 1
        src = self._tab(None)
        with open(path, encoding="utf-8") as f:
            code = f.read()
        t = {"id": f"t{self.n}", "name": os.path.basename(path), "code": code, "server": src["server"], "database": src["database"], "login": "tester", "spid": 60 + self.n, "executing": False, "active": True, "results": None, "file": path}
        self.tabs[t["id"]] = t
        return {"tab": self._pub(t), "file": path, "bound": True, "alreadyOpen": False}

    def m_connect_object_explorer(self, registeredServer=None, trustServerCertificate=None):
        hit = [x for x in self.REG if registeredServer.lower() in (x["path"].lower(), x["name"].lower(), x["server"].lower())]
        if not hit:
            raise RuntimeError("does not exist")
        return {"connected": True, "server": hit[0]["server"], "registeredServer": hit[0]["path"], "method": "fake"}

    def m_new_tab(self, name=None, database=None, code=None, registeredServer=None, trustServerCertificate=None):
        self.n += 1
        src = self._tab(None)
        srv = src["server"]
        if registeredServer:
            hit = [x for x in self.REG if registeredServer.lower() in (x["path"].lower(), x["name"].lower(), x["server"].lower())]
            if not hit:
                raise RuntimeError("does not exist")
            srv = hit[0]["server"]
        t = {"id": f"t{self.n}", "name": name or f"SQLQuery{self.n}.sql", "code": code or "", "server": srv, "database": database or src["database"], "login": "tester", "spid": 60 + self.n, "executing": False, "active": False, "results": None}
        self.tabs[t["id"]] = t
        return {"tab": self._pub(t)}

    def m_set_database(self, tab, database):
        self._tab(tab)["database"] = database
        return {"ok": True, "database": database}

    def m_execute(self, tab, expectedCode, timeoutMs):
        t = self._tab(tab)
        if t["code"] != expectedCode:
            raise RuntimeError("The code in the tab changed since it was checked.")
        rows = [[1, "x"], [2, "y"], [3, "z"]] if "SELECT" in t["code"].upper() else []
        t["plan_done"] = t.get("plan", False)
        t["stats_done"] = t.get("stats", False)
        t["results"] = {"resultSets": [{"columns": [{"name": "a"}, {"name": "b"}], "rows": rows, "rowCount": len(rows), "truncated": False}] if rows else [], "messages": f"({len(rows)} rows affected)"}
        return {"finished": True, "elapsedMs": 12}

    def m_get_results(self, tab, maxRows=1000):
        t = self._tab(tab)
        if not t["results"]:
            return {"resultSets": [], "messages": ""}
        return json.loads(json.dumps(t["results"]))

    def m_cancel_execute(self, tab=None):
        return {"ok": True}

    def m_confirm(self, title, message, timeoutSeconds=60):
        self.asked.append(message)
        return {"approved": self.approve, "timedOut": getattr(self, "timeout", False)}

    def m_set_window_title(self, title):
        self.label = title
        return {"title": self.title, "label": title}

    def m_prompt_window_title(self):
        self.label = "Prompted"
        return {"title": "Prompted", "label": "Prompted"}


async def connect(pipe_path: str, pid: int, **kw) -> FakeSsms:
    loop = asyncio.get_running_loop()
    _, proto = await loop.create_pipe_connection(lambda: FakeSsms(pid, **kw), pipe_path)
    await asyncio.wait_for(proto.welcome, 5)
    return proto


async def _main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, default=1111)
    ap.add_argument("--label", default=os.environ.get("MCP_SSMS_LABEL", ""))
    ap.add_argument("--pipe", default=None)
    a = ap.parse_args()
    import getpass
    pipe = a.pipe or "\\\\.\\pipe\\mcp-ssms-" + getpass.getuser()
    proto = await connect(pipe, a.pid, label=a.label)
    print(f"fake SSMS pid={a.pid} connected to {pipe}; exits when the broker closes the pipe (or Ctrl+C)")
    await proto.closed


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)

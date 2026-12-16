"""About: versions, settings (no secrets), connected SSMS instances."""
from __future__ import annotations

import ctypes
import platform
import sys
import time
from typing import Any

from . import EXPECTED_VSIX, __version__
from .registry import PROTOCOL

STARTED = time.time()


def about(broker) -> dict[str, Any]:
    c = broker.cfg
    insts = []
    for i in broker.registry.instances.values():
        s = i.summary()
        insts.append({"id": s["id"], "ssmsVersion": s["ssmsVersion"], "extVersion": s["extVersion"], "extUpToDate": s["extVersion"].startswith(EXPECTED_VSIX)})
    return {
        "name": "MCP SSMS",
        "description": "MCP server for Microsoft SSMS 22: tabs, code, execution, results, plans (broker + SSMS extension)",
        "brokerVersion": __version__,
        "expectedExtensionVersion": EXPECTED_VSIX,
        "protocol": PROTOCOL,
        "author": "MCP SSMS contributors",
        "python": sys.version.split()[0],
        "os": platform.platform(),
        "computer": platform.node(),
        "listen": f"{c.host}:{c.port}",
        "pipe": c.pipe_name,
        "config": str(broker.store.path),
        "logDir": str(c.log_dir),
        "uptimeSeconds": int(time.time() - STARTED),
        "instances": insts,
    }


def text(d: dict[str, Any]) -> str:
    lines = [
        f"{d['name']} broker {d['brokerVersion']}",
        d["description"],
        "",
        f"SSMS extension (expected): {d['expectedExtensionVersion']} · protocol {d['protocol']}",
        f"Computer: {d['computer']} · Python {d['python']}",
        f"Listening: {d['listen']} · pipe: {d['pipe']}",
        f"Config: {d['config']}",
        f"Logs: {d['logDir']}",
        f"Connected SSMS: {len(d['instances'])}",
    ]
    for i in d["instances"]:
        lines.append(f"   pid {i['id']} · SSMS {i['ssmsVersion']} · extension {i['extVersion']}" + ("" if i["extUpToDate"] else "  (unexpected version!)"))
    lines += ["", d["author"]]
    return "\n".join(lines)


def show_dialog(msg: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, msg, "About: MCP SSMS broker", 0x40 | 0x10000 | 0x40000)  # info, foreground, topmost

"""About: različice, nastavitve (brez skrivnosti), povezani SSMS."""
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
        "description": "MCP strežnik za Microsoft SSMS 22: tabi, koda, izvajanje, rezultati, načrti (broker + razširitev v SSMS)",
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
        f"Razširitev v SSMS (pričakovana): {d['expectedExtensionVersion']} · protokol {d['protocol']}",
        f"Računalnik: {d['computer']} · Python {d['python']}",
        f"Posluša: {d['listen']} · pipe: {d['pipe']}",
        f"Config: {d['config']}",
        f"Dnevniki: {d['logDir']}",
        f"Povezani SSMS: {len(d['instances'])}",
    ]
    for i in d["instances"]:
        lines.append(f"   pid {i['id']} · SSMS {i['ssmsVersion']} · razširitev {i['extVersion']}" + ("" if i["extUpToDate"] else "  (ni pričakovana različica!)"))
    lines += ["", d["author"]]
    return "\n".join(lines)


def show_dialog(msg: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, msg, "O programu: MCP SSMS broker", 0x40 | 0x10000 | 0x40000)  # info, foreground, topmost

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


def _norm(v: str | None) -> tuple[int, ...]:
    """'0.3.15.0' -> (0, 3, 15); non-numeric parts end the version."""
    out: list[int] = []
    for p in str(v or "").split("."):
        if not p.isdigit():
            break
        out.append(int(p))
    while out and out[-1] == 0 and len(out) > 3:
        out.pop()
    return tuple(out)


def same_version(a: str | None, b: str | None) -> bool:
    return bool(_norm(a)) and _norm(a) == _norm(b)


EXT_ID = "McpSsms.Spike.3f6c0a52-7d1b-4c0e-9a77-5b9b1f6d2c11"


def installed_extensions() -> list[dict[str, str]]:
    """Extension versions installed for the current user (per SSMS settings hive), read from extension.vsixmanifest."""
    import os
    import re
    from pathlib import Path
    res: list[dict[str, str]] = []
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "SSMS"
    if not root.is_dir():
        return res
    for man in root.glob("*/Extensions/*/extension.vsixmanifest"):
        try:
            t = man.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        m = re.search(r'<Identity\s[^>]*Id="([^"]+)"[^>]*Version="([^"]+)"', t)
        if m and m.group(1) == EXT_ID:
            res.append({"hive": man.parent.parent.parent.name, "version": m.group(2)})
    return sorted(res, key=lambda x: x["hive"])


def versions(broker) -> dict[str, Any]:
    """Broker version, expected extension version, the extension installed on disk and in each connected SSMS."""
    insts = []
    for i in broker.registry.instances.values():
        s = i.summary()
        insts.append({"id": s["id"], "label": s.get("label"), "ssmsVersion": s["ssmsVersion"], "extVersion": s["extVersion"],
                      "extUpToDate": same_version(s["extVersion"], EXPECTED_VSIX)})
    inst_disk = installed_extensions()
    from .config import BASE_DIR
    pkg = BASE_DIR / "dist" / "SsmsMcp.vsix"
    return {
        "extensionPackage": str(pkg) if pkg.is_file() else None,
        "howToUpdateExtension": "The user closes SSMS and uses the tray menu 'Install SSMS extension ...' (shown when the installed extension differs from the expected one), or runs install\\Install-Vsix.ps1 / install\\Update-McpSsms.ps1.",
        "brokerVersion": __version__,
        "expectedExtensionVersion": EXPECTED_VSIX,
        "protocol": PROTOCOL,
        "installedExtension": inst_disk,
        "instances": insts,
        "allUpToDate": all(x["extUpToDate"] for x in insts) and all(same_version(x["version"], EXPECTED_VSIX) for x in inst_disk if x["hive"].startswith("22.")),
    }


def about(broker) -> dict[str, Any]:
    c = broker.cfg
    insts = []
    for i in broker.registry.instances.values():
        s = i.summary()
        insts.append({"id": s["id"], "ssmsVersion": s["ssmsVersion"], "extVersion": s["extVersion"], "extUpToDate": same_version(s["extVersion"], EXPECTED_VSIX)})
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
        "installedExtension": installed_extensions(),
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
        "Installed extension: " + (", ".join(f"{x['version']} (SSMS {x['hive']})" for x in d.get("installedExtension", [])) or "none found"),
        f"Connected SSMS: {len(d['instances'])}",
    ]
    for i in d["instances"]:
        lines.append(f"   pid {i['id']} · SSMS {i['ssmsVersion']} · extension {i['extVersion']}" + ("" if i["extUpToDate"] else "  (unexpected version!)"))
    lines += ["", d["author"]]
    return "\n".join(lines)


def show_dialog(msg: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, msg, "About: MCP SSMS broker", 0x40 | 0x10000 | 0x40000)  # info, foreground, topmost

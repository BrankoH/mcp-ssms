"""Checking for updates in GitHub Releases (read-only) and, only on the user's explicit request from the tray menu,
starting install\\Update-McpSsms.ps1 (never callable from MCP)."""
from __future__ import annotations

import json
import ctypes
import logging
import re
import subprocess
import urllib.error
import urllib.request
from typing import Any

from . import __version__

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v.split("-")[0])[:4])


def check(repo: str, timeout: float = 10) -> dict[str, Any]:
    """Compares the installed version with the latest release on GitHub (`owner/repo`)."""
    if not repo or not REPO_RE.match(repo):
        return {"current": __version__, "configured": False, "error": "update.repo is not set in config.json (format owner/repo)."}
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers={"Accept": "application/vnd.github+json", "User-Agent": "mcp-ssms-update-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  (fiksni https URL)
            d = json.load(r)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return {"current": __version__, "configured": True, "error": f"GitHub is unreachable: {e}"}
    tag = str(d.get("tag_name", ""))
    latest = tag.lstrip("vV")
    return {
        "current": __version__, "configured": True, "latest": latest, "tag": tag,
        "updateAvailable": bool(latest) and _ver(latest) > _ver(__version__),
        "url": d.get("html_url"), "published": d.get("published_at"), "notes": (d.get("body") or "")[:1500],
        "assets": [a.get("name") for a in d.get("assets", [])],
        "howTo": "On the computer running SSMS: install\\Update-McpSsms.ps1, or tray menu 'Install update ...' (needs update.allowInstall). SSMS must be closed to update the extension.",
    }


log = logging.getLogger("mcp_ssms.update")


def ask(msg: str) -> bool:
    """Yes/No dialog (topmost). True = Yes."""
    return ctypes.windll.user32.MessageBoxW(None, msg, "MCP SSMS broker - update", 0x04 | 0x20 | 0x10000 | 0x40000) == 6  # YESNO | QUESTION


def ssms_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Ssms.exe", "/NH"], capture_output=True, text=True, timeout=15, creationflags=0x08000000).stdout
        return "Ssms.exe" in out
    except Exception:  # noqa: BLE001
        return False


def install(repo: str, base_dir, close_ssms: bool) -> str:
    """Starts install\\Update-McpSsms.ps1 in a separate one-time scheduled task (it survives the broker restart).
    Returns an empty string on success, otherwise an error text."""
    if not repo or not REPO_RE.match(repo):
        return "update.repo is not set in config.json."
    script = base_dir / "install" / "Update-McpSsms.ps1"
    if not script.is_file():
        return f"{script} not found (it is copied by Install-Broker.ps1 from release 0.4.2 on; run Install-McpSsms.ps1 once)."
    q = lambda v: str(v).replace("'", "''")  # noqa: E731
    args = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{q(script)}" -Repo {repo} -Target "{q(base_dir)}" -Unattended -Force' + (" -CloseSsms" if close_ssms else "")
    ps = ("$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '" + args.replace("'", "''") + "'; "
          "$p = New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" -LogonType Interactive -RunLevel Limited; "
          "Register-ScheduledTask -TaskName McpSsmsUpdate -Action $a -Principal $p -Force | Out-Null; Start-ScheduledTask McpSsmsUpdate")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60, creationflags=0x08000000)
    if r.returncode != 0:
        return (r.stderr or r.stdout or "could not start the update task").strip()[:500]
    log.info("Update started (repo %s, close_ssms=%s); log: %s", repo, close_ssms, base_dir / "logs" / "update.log")
    return ""

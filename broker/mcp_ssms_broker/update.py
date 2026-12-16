"""Checking for updates in GitHub Releases (read-only; installing is manual with install\\Update-McpSsms.ps1)."""
from __future__ import annotations

import json
import re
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
        "howTo": "On the computer running SSMS: install\\Update-McpSsms.ps1 (SSMS must be closed to update the extension).",
    }

"""Preverjanje posodobitev v GitHub Releases (samo branje; nameščanje je ročno z install\\Update-McpSsms.ps1)."""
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
    """Primerja nameščeno različico z zadnjo izdajo na GitHubu (`owner/repo`)."""
    if not repo or not REPO_RE.match(repo):
        return {"current": __version__, "configured": False, "error": "update.repo v config.json ni nastavljen (oblika owner/repo)."}
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers={"Accept": "application/vnd.github+json", "User-Agent": "mcp-ssms-update-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  (fiksni https URL)
            d = json.load(r)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return {"current": __version__, "configured": True, "error": f"GitHub ni dosegljiv: {e}"}
    tag = str(d.get("tag_name", ""))
    latest = tag.lstrip("vV")
    return {
        "current": __version__, "configured": True, "latest": latest, "tag": tag,
        "updateAvailable": bool(latest) and _ver(latest) > _ver(__version__),
        "url": d.get("html_url"), "published": d.get("published_at"), "notes": (d.get("body") or "")[:1500],
        "assets": [a.get("name") for a in d.get("assets", [])],
        "howTo": "Na računalniku s SSMS: install\\Update-McpSsms.ps1 (SSMS naj bo zaprt za posodobitev razširitve).",
    }

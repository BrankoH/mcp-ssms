"""Communication locking: HTTP token (Bearer, live-read from .env, rotation) and pipe key for the VSIX."""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import subprocess
from pathlib import Path
from typing import Callable

from .config import BASE_DIR

log = logging.getLogger("mcp_ssms.auth")
ENV_KEY = "MCP_SSMS_TOKEN"


def _restrict(path: Path) -> None:
    """Make the file readable only by the current user (Windows ACL); silently skipped if not possible."""
    try:
        user = os.environ.get("USERNAME")
        if user:
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"], capture_output=True, check=False, creationflags=0x08000000)
    except Exception:  # noqa: BLE001
        pass


class TokenStore:
    """HTTP token. An environment variable takes precedence (static); otherwise .env, which is re-read when it changes (rotation without restart)."""

    def __init__(self, env_path: Path | None = None, fixed: str | None = None):
        self.env_path = env_path or (BASE_DIR / ".env")
        self._fixed = (fixed or os.environ.get(ENV_KEY, "")).strip() or None
        self._tok: str | None = None
        self._mtime = -1.0

    def get(self) -> str:
        if self._fixed:
            return self._fixed
        try:
            m = self.env_path.stat().st_mtime
        except OSError:
            m = -2.0
        if self._tok is None or m != self._mtime:
            self._tok = self._read() or self._create()
            self._mtime = self.env_path.stat().st_mtime
        return self._tok

    def _read(self) -> str | None:
        if self.env_path.exists():
            for line in self.env_path.read_text(encoding="utf-8-sig").splitlines():
                if line.strip().startswith(ENV_KEY + "="):
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if v:
                        return v
        return None

    def _create(self) -> str:
        t = secrets.token_urlsafe(32)
        self.env_path.write_text(f"{ENV_KEY}={t}\n", encoding="utf-8")
        _restrict(self.env_path)
        log.warning("Created a new token in %s (do not commit to git).", self.env_path)
        return t

    def rotate(self) -> str:
        """New token; the old one stops working immediately (including for already open MCP sessions)."""
        if self._fixed:
            raise RuntimeError(f"The token is set via the {ENV_KEY} environment variable; rotation is not possible.")
        t = secrets.token_urlsafe(32)
        self.env_path.write_text(f"{ENV_KEY}={t}\n", encoding="utf-8")
        _restrict(self.env_path)
        self._tok, self._mtime = t, self.env_path.stat().st_mtime
        log.warning("Token rotated (the old one is no longer valid).")
        return t


def pipe_key_path() -> Path:
    p = os.environ.get("MCP_SSMS_PIPE_KEY_FILE")
    if p:
        return Path(p)
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "McpSsms" / "pipe.key"


def load_or_create_pipe_key() -> str:
    """Pipe secret (the VSIX sends it in hello): a file in %LOCALAPPDATA%\\McpSsms, readable only by the user."""
    p = pipe_key_path()
    if p.exists():
        k = p.read_text(encoding="utf-8-sig").strip()
        if k:
            return k
    p.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(32)
    p.write_text(k, encoding="utf-8")
    _restrict(p)
    log.info("Created pipe key: %s", p)
    return k


def keys_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())

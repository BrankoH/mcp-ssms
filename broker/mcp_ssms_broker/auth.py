"""Zaklepanje komunikacije: žeton za HTTP (Bearer, živo branje iz .env, zamenjava) in ključ za pipe proti VSIX."""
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
    """Datoteko lahko bere samo trenutni uporabnik (Windows ACL); tiho preskoči, če ni mogoče."""
    try:
        user = os.environ.get("USERNAME")
        if user:
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"], capture_output=True, check=False, creationflags=0x08000000)
    except Exception:  # noqa: BLE001
        pass


class TokenStore:
    """Žeton za HTTP. Okoljska spremenljivka ima prednost (statičen); sicer .env, ki se ob spremembi znova prebere (zamenjava brez ponovnega zagona)."""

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
        log.warning("Ustvarjen nov žeton v %s (ne dodajaj v git).", self.env_path)
        return t

    def rotate(self) -> str:
        """Nov žeton; stari takoj preneha veljati (tudi za že odprte MCP seje)."""
        if self._fixed:
            raise RuntimeError(f"Žeton je podan z okoljsko spremenljivko {ENV_KEY}; zamenjava ni mogoča.")
        t = secrets.token_urlsafe(32)
        self.env_path.write_text(f"{ENV_KEY}={t}\n", encoding="utf-8")
        _restrict(self.env_path)
        self._tok, self._mtime = t, self.env_path.stat().st_mtime
        log.warning("Žeton zamenjan (stari ne velja več).")
        return t


def pipe_key_path() -> Path:
    p = os.environ.get("MCP_SSMS_PIPE_KEY_FILE")
    if p:
        return Path(p)
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "McpSsms" / "pipe.key"


def load_or_create_pipe_key() -> str:
    """Skrivnost za pipe (VSIX jo pošlje v hello): datoteka v %LOCALAPPDATA%\\McpSsms, berljiva samo za uporabnika."""
    p = pipe_key_path()
    if p.exists():
        k = p.read_text(encoding="utf-8-sig").strip()
        if k:
            return k
    p.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(32)
    p.write_text(k, encoding="utf-8")
    _restrict(p)
    log.info("Ustvarjen ključ za pipe: %s", p)
    return k


def keys_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())

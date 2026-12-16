"""Dostop do datotek na računalniku z SSMS (open_file, save_tab): samo v mapah iz config.json `files.allowedDirs`."""
from __future__ import annotations

import os
from pathlib import Path

from .registry import BrokerError


def check_path(cfg, path: str, *, must_exist: bool) -> Path:
    if not cfg.files_dirs:
        raise BrokerError("Delo z datotekami je onemogočeno: v config.json nastavi files.allowedDirs (seznam map).")
    if not path or "\x00" in path:
        raise BrokerError("Neveljavna pot.")
    p = Path(os.path.normpath(os.path.abspath(path)))
    if p.suffix.lower() not in [e.lower() for e in cfg.files_ext]:
        raise BrokerError(f"Končnica '{p.suffix}' ni dovoljena (files.allowedExtensions: {', '.join(cfg.files_ext)}).")
    real = Path(os.path.realpath(p))  # sledi simboličnim povezavam
    for d in cfg.files_dirs:
        base = Path(os.path.realpath(d))
        try:
            real.relative_to(base)
            break
        except ValueError:
            continue
    else:
        raise BrokerError(f"Pot ni v dovoljeni mapi (files.allowedDirs): {p}")
    if must_exist and not real.is_file():
        raise BrokerError(f"Datoteka ne obstaja: {p}")
    return p


def read_text(p: Path, max_bytes: int) -> str:
    if p.stat().st_size > max_bytes:
        raise BrokerError(f"Datoteka je prevelika ({p.stat().st_size} B, files.maxBytes={max_bytes}).")
    b = p.read_bytes()
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp1250", errors="replace")

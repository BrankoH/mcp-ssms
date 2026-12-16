"""File access on the computer running SSMS (open_file, save_tab): only in folders from config.json `files.allowedDirs`."""
from __future__ import annotations

import os
from pathlib import Path

from .registry import BrokerError


def check_path(cfg, path: str, *, must_exist: bool) -> Path:
    if not cfg.files_dirs:
        raise BrokerError("File access is disabled: set files.allowedDirs (a list of folders) in config.json.")
    if not path or "\x00" in path:
        raise BrokerError("Invalid path.")
    p = Path(os.path.normpath(os.path.abspath(path)))
    if p.suffix.lower() not in [e.lower() for e in cfg.files_ext]:
        raise BrokerError(f"Extension '{p.suffix}' is not allowed (files.allowedExtensions: {', '.join(cfg.files_ext)}).")
    real = Path(os.path.realpath(p))  # follows symbolic links
    for d in cfg.files_dirs:
        base = Path(os.path.realpath(d))
        try:
            real.relative_to(base)
            break
        except ValueError:
            continue
    else:
        raise BrokerError(f"Path is not in an allowed folder (files.allowedDirs): {p}")
    if must_exist and not real.is_file():
        raise BrokerError(f"File does not exist: {p}")
    return p


def read_text(p: Path, max_bytes: int) -> str:
    if p.stat().st_size > max_bytes:
        raise BrokerError(f"File is too large ({p.stat().st_size} B, files.maxBytes={max_bytes}).")
    b = p.read_bytes()
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp1250", errors="replace")

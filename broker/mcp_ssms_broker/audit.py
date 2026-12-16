"""Revizijski dnevnik ukazov: vsak MCP klic (orodje, odjemalec, parametri, izid) v logs/commands.jsonl."""
from __future__ import annotations

import hashlib
import json
import logging
import logging.handlers
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any


class Audit:
    def __init__(self, log_dir: Path, max_code_chars: int = 2000):
        self.dir = Path(log_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_code_chars = max_code_chars
        self.path = self.dir / "commands.jsonl"
        self._h = logging.handlers.RotatingFileHandler(self.path, maxBytes=5_000_000, backupCount=10, encoding="utf-8")
        self._h.setFormatter(logging.Formatter("%(message)s"))
        self._lock = threading.Lock()
        self.recent: deque[dict] = deque(maxlen=50)

    def shorten(self, params: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in params.items():
            if isinstance(v, str) and k in ("code", "sql") and len(v) > self.max_code_chars:
                out[k] = v[: self.max_code_chars] + "…"
                out[k + "_len"] = len(v)
                out[k + "_sha256"] = hashlib.sha256(v.encode("utf-8")).hexdigest()[:16]
            elif v is not None:
                out[k] = v
        return out

    def write(self, entry: dict[str, Any]) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **entry}
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock:
            rec = logging.LogRecord("audit", logging.INFO, "", 0, line, None, None)
            self._h.emit(rec)
            self.recent.append(entry)

    def close(self) -> None:
        self._h.close()

"""Reading and automatic reloading of config.json."""
from __future__ import annotations

import fnmatch
import getpass
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("mcp_ssms.config")

MODES = ("off", "readonly", "full")
# In the frozen .exe, config/.env/logs sit next to the executable
BASE_DIR = (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False)
            else Path(__file__).resolve().parent.parent)

DEFAULT_CONFIG: dict[str, Any] = {
    "listen": {"host": "0.0.0.0", "port": 8765},
    "pipeName": "mcp-ssms-{user}",
    "execute": "readonly",
    "rules": [],
    "readonlyAllowProcedures": ["sp_help", "sp_helptext", "sp_helpindex", "sp_columns", "sp_tables", "sp_who", "sp_who2", "sp_spaceused"],
    "allowSetDatabase": True,
    "maxRows": 1000,
    "maxCellChars": 4000,
    "maxResultChars": 200000,
    "executeTimeoutSeconds": 120,
    "requestTimeoutSeconds": 30,
    "ssms": {"path": "auto", "allowStart": True, "allowStop": True, "maxInstances": 8, "startTimeoutSeconds": 90},
    "auth": {"pipeKey": True},
    "update": {"repo": "BrankoH/mcp-ssms", "allowInstall": False},
    "files": {"allowedDirs": [], "allowedExtensions": [".sql"], "maxBytes": 2000000},
    "registeredServers": {"allow": True, "patterns": ["*"], "allowTrustCertificate": False},
    "safety": {"neverExecute": False, "blockDestructive": True, "destructiveInEditor": "block", "askTimeoutSeconds": 120, "refuseWhenModal": True, "allowCloseTabs": True, "allowDismissModal": False},
    "auditMaxCodeChars": 2000,
    "logDir": "logs",
}


@dataclass(frozen=True)
class Rule:
    server: str = "*"
    database: str = "*"
    execute: str = "readonly"

    def matches(self, server: str, database: str) -> bool:
        return fnmatch.fnmatchcase((server or "").lower(), self.server.lower()) and fnmatch.fnmatchcase(
            (database or "").lower(), self.database.lower()
        )


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    pipe_name: str
    execute: str
    rules: tuple[Rule, ...]
    readonly_allow_procedures: tuple[str, ...]
    allow_set_database: bool
    max_rows: int
    max_cell_chars: int
    max_result_chars: int
    execute_timeout: float
    request_timeout: float
    audit_max_code_chars: int
    never_execute: bool
    block_destructive: bool
    destructive_in_editor: str
    ask_timeout: float
    refuse_when_modal: bool
    ssms_path: str
    allow_start_ssms: bool
    allow_stop_ssms: bool
    max_ssms_instances: int
    start_timeout: float
    pipe_auth: bool
    update_repo: str
    update_allow_install: bool
    files_dirs: tuple
    files_ext: tuple
    files_max_bytes: int
    allow_close_tabs: bool
    allow_dismiss_modal: bool
    allow_registered: bool
    registered_patterns: tuple
    allow_trust_cert: bool
    log_dir: Path
    raw: dict = field(default_factory=dict, compare=False)

    def effective_mode(self, server: str | None, database: str | None) -> tuple[str, str]:
        """Return (mode, reason) for the given server/database: the first matching rule, otherwise the default `execute`."""
        for i, r in enumerate(self.rules):
            if r.matches(server or "", database or ""):
                return r.execute, f"rule #{i + 1} ({r.server} / {r.database})"
        return self.execute, "default"

    @property
    def pipe_path(self) -> str:
        return "\\\\.\\pipe\\" + self.pipe_name


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def parse_config(data: dict) -> Config:
    d = _merge(DEFAULT_CONFIG, data)
    mode = str(d["execute"]).lower()
    if mode not in MODES:
        raise ValueError(f"execute must be one of {MODES}, not '{d['execute']}'")
    rules = []
    for i, r in enumerate(d.get("rules") or []):
        m = str(r.get("execute", "")).lower()
        if m not in MODES:
            raise ValueError(f"rules[{i}].execute must be one of {MODES}")
        rules.append(Rule(str(r.get("server", "*")), str(r.get("database", "*")), m))
    editor_mode = str(d["safety"]["destructiveInEditor"]).lower()
    if editor_mode not in ("block", "ask", "allow"):
        raise ValueError("safety.destructiveInEditor must be block, ask or allow")
    never = bool(d["safety"]["neverExecute"])
    if never:  # hard safeguard: no rule can enable execution
        mode = "off"
        rules = [Rule(r.server, r.database, "off") for r in rules]
    pipe = str(d["pipeName"]).replace("{user}", getpass.getuser())
    return Config(
        host=str(d["listen"]["host"]),
        port=int(d["listen"]["port"]),
        pipe_name=pipe,
        execute=mode,
        rules=tuple(rules),
        readonly_allow_procedures=tuple(str(x).lower() for x in d["readonlyAllowProcedures"]),
        allow_set_database=bool(d["allowSetDatabase"]),
        max_rows=int(d["maxRows"]),
        max_cell_chars=int(d["maxCellChars"]),
        max_result_chars=int(d["maxResultChars"]),
        execute_timeout=float(d["executeTimeoutSeconds"]),
        request_timeout=float(d["requestTimeoutSeconds"]),
        audit_max_code_chars=int(d["auditMaxCodeChars"]),
        never_execute=never,
        block_destructive=bool(d["safety"]["blockDestructive"]),
        destructive_in_editor=editor_mode,
        ask_timeout=float(d["safety"]["askTimeoutSeconds"]),
        refuse_when_modal=bool(d["safety"]["refuseWhenModal"]),
        ssms_path=str(d["ssms"]["path"]),
        allow_start_ssms=bool(d["ssms"]["allowStart"]),
        allow_stop_ssms=bool(d["ssms"]["allowStop"]),
        max_ssms_instances=int(d["ssms"]["maxInstances"]),
        start_timeout=float(d["ssms"]["startTimeoutSeconds"]),
        pipe_auth=bool(d["auth"]["pipeKey"]),
        update_repo=str(d["update"]["repo"]),
        update_allow_install=bool(d["update"]["allowInstall"]),
        files_dirs=tuple(str(x) for x in d["files"]["allowedDirs"]),
        files_ext=tuple(str(x) for x in d["files"]["allowedExtensions"]),
        files_max_bytes=int(d["files"]["maxBytes"]),
        allow_close_tabs=bool(d["safety"]["allowCloseTabs"]),
        allow_dismiss_modal=bool(d["safety"]["allowDismissModal"]),
        allow_registered=bool(d["registeredServers"]["allow"]),
        registered_patterns=tuple(str(x) for x in d["registeredServers"]["patterns"]),
        allow_trust_cert=bool(d["registeredServers"]["allowTrustCertificate"]),
        log_dir=(Path(d["logDir"]) if Path(d["logDir"]).is_absolute() else BASE_DIR / d["logDir"]),
        raw=d,
    )


class ConfigStore:
    """Holds the currently valid configuration; re-reads it when the file changes. An invalid change is rejected (the old one is kept)."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or os.environ.get("MCP_SSMS_CONFIG") or BASE_DIR / "config.json")
        self._mtime = -1.0
        self._cfg: Config | None = None
        self.last_error: str | None = None
        if not self.path.exists():
            self.path.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            log.warning("config.json did not exist, created default: %s", self.path)
        self._load(first=True)

    def _load(self, first: bool = False) -> None:
        try:
            mt = self.path.stat().st_mtime
            if mt == self._mtime and self._cfg is not None:
                return
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            self._cfg = parse_config(data)
            self._mtime = mt
            self.last_error = None
            if not first:
                log.info("config.json reloaded (execute=%s)", self._cfg.execute)
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"
            self._mtime = self.path.stat().st_mtime if self.path.exists() else -1.0
            log.error("config.json invalid, keeping the previous one: %s", self.last_error)
            if first and self._cfg is None:
                raise

    def get(self) -> Config:
        self._load()
        assert self._cfg is not None
        return self._cfg

"""Zagon novih oken SSMS (v seji uporabnika, kjer teče broker).

Varnost: argumenti gredo kot seznam (brez lupine); samo Windows avtentikacija (-E), nikoli gesla v ukazni vrstici;
`file` mora biti obstoječa .sql datoteka.
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
from pathlib import Path

from .config import Config
from .registry import BrokerError

CANDIDATES = [
    r"C:\Program Files\Microsoft SQL Server Management Studio 22\Release\Common7\IDE\SSMS.exe",
    r"C:\Program Files\Microsoft SQL Server Management Studio 22\*\Common7\IDE\SSMS.exe",
    r"C:\Program Files (x86)\Microsoft SQL Server Management Studio 22\*\Common7\IDE\SSMS.exe",
]
_SAFE = re.compile(r"^[\w\\.\-,:\[\]\$@# ]{1,256}$")
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def find_ssms(cfg: Config) -> str:
    if cfg.ssms_path and cfg.ssms_path.lower() != "auto":
        if not Path(cfg.ssms_path).exists():
            raise BrokerError(f"ssms.path ne obstaja: {cfg.ssms_path}")
        return cfg.ssms_path
    for pat in CANDIDATES:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    raise BrokerError("SSMS 22 ni najden; nastavi ssms.path v config.json.")


def build_args(exe: str, server: str | None, database: str | None, windows_auth: bool, file: str | None) -> list[str]:
    args = [exe]
    for flag, val in (("-S", server), ("-d", database)):
        if val:
            if not _SAFE.match(val) or val.startswith("-"):
                raise BrokerError(f"Neveljavna vrednost za {flag}: {val!r}")
            args += [flag, val]
    if server and windows_auth:
        args.append("-E")
    if file:
        pf = Path(file)
        if pf.suffix.lower() != ".sql" or not pf.is_file():
            raise BrokerError("'file' mora biti obstoječa .sql datoteka.")
        args.append(str(pf))
    return args


def launch(cfg: Config, server: str | None = None, database: str | None = None, label: str | None = None,
           windows_auth: bool = True, file: str | None = None) -> tuple[subprocess.Popen, list[str]]:
    if not cfg.allow_start_ssms:
        raise BrokerError("Zagon SSMS je v config.json onemogočen (ssms.allowStart=false).")
    exe = find_ssms(cfg)
    args = build_args(exe, server, database, windows_auth, file)
    env = dict(os.environ)
    if label:
        env["MCP_SSMS_LABEL"] = label  # VSIX ga prebere ob zagonu in nastavi ime okna
    else:
        env.pop("MCP_SSMS_LABEL", None)
    # .cmd/.bat (za teste) potrebuje lupino; pravi SSMS.exe ne
    shell = exe.lower().endswith((".cmd", ".bat"))
    p = subprocess.Popen(args if not shell else subprocess.list2cmdline(args), env=env, creationflags=DETACHED, close_fds=True, shell=shell,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(Path(exe).parent))
    return p, args


def pid_alive(pid: int) -> bool:
    r = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=0x08000000)
    return f'"{int(pid)}"' in r.stdout


def close_pid(pid: int, force: bool) -> None:
    """Lepo zapre glavno okno (WM_CLOSE) ali, z force, konča proces. Samo za pid, ki ga pozna broker (registrirana instanca SSMS)."""
    args = ["taskkill", "/PID", str(int(pid))] + (["/F"] if force else [])
    subprocess.run(args, capture_output=True, text=True, creationflags=0x08000000)


def close_owned_windows(pid: int, titles: list[str]) -> list[str]:
    """Pošlje WM_CLOSE (= Prekliči/zapri) odprtim oknom procesa z danimi naslovi (modalna okna SSMS). Vrne naslove zaprtih oken."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    done: list[str] = []
    want = {t for t in titles}

    def cb(h, _l):  # noqa: ANN001
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(h) and u.GetWindow(h, 4):  # GW_OWNER
            n = u.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            if buf.value in want:
                u.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
                done.append(buf.value)
        return True

    u.EnumWindows(proc(cb), 0)
    return done

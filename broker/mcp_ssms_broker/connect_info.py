"""Podatki za povezavo odjemalca (IP, port, URL, žeton) in kopiranje v odložišče."""
from __future__ import annotations

import ctypes
import socket
from typing import Any


def lan_ips() -> list[str]:
    """IPv4 naslovi tega računalnika (brez loopback in link-local), najprej tisti z privzeto potjo."""
    out: list[str] = []
    try:  # naslov vmesnika s privzeto potjo (UDP connect ne pošlje paketov)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        out.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = ai[4][0]
            if ip not in out:
                out.append(ip)
    except OSError:
        pass
    return [ip for ip in out if not ip.startswith(("127.", "169.254.", "0."))]


def info(host: str, port: int, token: str | None = None) -> dict[str, Any]:
    ips = lan_ips() if host in ("0.0.0.0", "::", "") else [host]
    return {
        "host": socket.gethostname(),
        "port": port,
        "ips": ips,
        "urls": [f"http://{ip}:{port}/mcp" for ip in ips],
        "token": token,
    }


def agent_text(host: str, port: int, token: str, ip: str | None = None) -> str:
    """Besedilo, ki ga prilepimo AI agentu: vse za povezavo na MCP strežnik."""
    d = info(host, port)
    ip = ip or (d["ips"][0] if d["ips"] else "<IP>")
    url = f"http://{ip}:{port}/mcp"
    return (
        "MCP strežnik za Microsoft SSMS (transport: streamable HTTP, samo LAN)\n"
        f"URL: {url}\n"
        f"Glava: Authorization: Bearer {token}\n"
        "\n"
        "Claude Code:\n"
        f'claude mcp add --transport http ssms {url} --header "Authorization: Bearer {token}"\n'
        "\n"
        "Ostali odjemalci (JSON):\n"
        f'{{"mcpServers": {{"ssms": {{"type": "http", "url": "{url}", "headers": {{"Authorization": "Bearer {token}"}}}}}}}}\n'
        "\n"
        "Začni z orodjema get_settings in list_instances. Žetona ne shranjuj v repozitorij.\n"
    )


def set_clipboard(text: str) -> bool:
    """Besedilo v odložišče (Windows, Unicode)."""
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(10):
        if u32.OpenClipboard(None):
            break
        import time
        time.sleep(0.05)
    else:
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(CF_UNICODETEXT, h)
        return True
    finally:
        u32.CloseClipboard()

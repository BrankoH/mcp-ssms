"""Ikona v opravilni vrstici (zraven ure): povezani SSMS, nastavitev execute, zadnji ukaz, hitri ukazi."""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Callable

import pystray
from PIL import Image, ImageDraw, ImageFont

from .broker import Broker
from . import about as about_mod, connect_info, update as update_mod

log = logging.getLogger("mcp_ssms.tray")
MODE_COLOR = {"off": (110, 110, 110), "readonly": (30, 110, 200), "full": (225, 120, 20)}


def make_icon(count: int, mode: str, http_ok: bool) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 12, fill=MODE_COLOR.get(mode, (110, 110, 110)) + (255,))
    try:
        font = ImageFont.truetype("arialbd.ttf", 38)
    except Exception:  # noqa: BLE001
        font = ImageFont.load_default()
    t = str(count) if count < 10 else "9+"
    box = d.textbbox((0, 0), t, font=font)
    d.text(((64 - (box[2] - box[0])) / 2 - box[0], (64 - (box[3] - box[1])) / 2 - box[1] - 2), t, fill="white", font=font)
    d.ellipse((44, 44, 61, 61), fill=(60, 200, 90, 255) if http_ok and count else ((230, 190, 40, 255) if http_ok else (220, 50, 50, 255)), outline="white", width=2)
    return img


class Tray:
    def __init__(self, broker: Broker, loop: asyncio.AbstractEventLoop, on_exit: Callable[[], None]):
        self.broker, self.loop, self.on_exit = broker, loop, on_exit
        self.icon = pystray.Icon("mcp-ssms", make_icon(0, broker.cfg.execute, False), "MCP SSMS broker", pystray.Menu(self._items))
        self._sig = None
        self._stop = threading.Event()

    # --- vsebina
    def _tooltip(self, s: dict) -> str:
        t = f"MCP SSMS · SSMS: {len(s['instances'])} · execute: {s['execute']}"
        if s["rules"]:
            t += f" (+{len(s['rules'])} pravil)"
        return t[:127]

    def _items(self):
        s = self.broker.snapshot()
        M, I = pystray.MenuItem, pystray.Menu
        yield M(f"MCP SSMS broker · {s['listen']}", None, enabled=False)
        yield M(f"HTTP: {s['http']}", None, enabled=False)
        yield I.SEPARATOR
        yield M(f"Povezani SSMS: {len(s['instances'])}", None, enabled=False)
        for i in s["instances"]:
            name = i["label"] or i["title"] or f"pid {i['pid']}"
            where = f"{i['activeDatabase']}@{i['activeServer']}" if i.get("activeDatabase") else "brez povezave"
            iid = i["id"]
            yield M(f"{name[:40]} · pid {i['pid']} · {where}"[:90], I(M("Ime okna …", self._title_action(iid))))
        yield I.SEPARATOR
        yield M(f"Execute: {s['execute']}", None, enabled=False)
        for r in s["rules"]:
            yield M(f"   {r['server']} / {r['database']} → {r['execute']}", None, enabled=False)
        if s["configError"]:
            yield M(f"config.json napaka: {s['configError']}"[:90], None, enabled=False)
        if s["last"]:
            l = s["last"]
            yield M(f"Zadnji ukaz: {l.get('tool')} {'✓' if l.get('ok') else '✗'} ({l.get('client') or '-'}) {str(l.get('ts', ''))[11:19]}"[:90], None, enabled=False)
        yield I.SEPARATOR
        yield M("Kopiraj podatke za povezavo", self._copy_menu())
        yield M("Zamenjaj žeton (stari preneha veljati)", lambda *_: self._rotate_token())
        yield M("Zaženi nov SSMS", lambda *_: self._start_ssms())
        yield M("Odpri config.json", lambda *_: os.startfile(self.broker.store.path))  # noqa: S606
        yield M("Odpri dnevnik ukazov", lambda *_: os.startfile(self.broker.audit.path))  # noqa: S606
        yield M("Odpri mapo z dnevniki", lambda *_: os.startfile(self.broker.audit.dir))  # noqa: S606
        yield M("Ponovno preberi config.json", lambda *_: (self.broker.store.get(), self._refresh(force=True)))
        yield I.SEPARATOR
        yield M("Preveri posodobitve", lambda *_: threading.Thread(target=self._check_update, daemon=True).start())
        yield M("O programu …", lambda *_: threading.Thread(target=lambda: about_mod.show_dialog(about_mod.text(about_mod.about(self.broker))), daemon=True).start())
        yield M("Izhod", lambda *_: self._exit())

    # --- dejanja
    def _copy_menu(self) -> "pystray.Menu":
        M, I = pystray.MenuItem, pystray.Menu
        c = self.broker.cfg
        ips = connect_info.info(c.host, c.port)["ips"] or ["<IP>"]
        items = []
        for ip in ips:
            items.append(M(f"URL: http://{ip}:{c.port}/mcp", self._copy_action(f"http://{ip}:{c.port}/mcp", "URL")))
        for ip in ips:
            items.append(M(f"IP in port: {ip}:{c.port}", self._copy_action(f"{ip}:{c.port}", "IP in port")))
        items.append(I.SEPARATOR)
        items.append(M("Žeton (Bearer token)", self._copy_action(lambda: self.broker.tokens.get(), "Žeton")))
        items.append(M("Vse za AI agenta (URL + žeton + ukaz)", self._copy_action(lambda: connect_info.agent_text(c.host, c.port, self.broker.tokens.get()), "Podatki za AI agenta")))
        return I(*items)

    def _check_update(self) -> None:
        r = update_mod.check(self.broker.cfg.update_repo)
        if r.get("error"):
            msg = r["error"]
        elif r.get("updateAvailable"):
            msg = f"Na voljo je {r['latest']} (nameščeno {r['current']}). Posodobitev: install\\Update-McpSsms.ps1"
        else:
            msg = f"Nameščena je zadnja različica ({r['current']})."
        try:
            self.icon.notify(msg, "MCP SSMS broker")
        except Exception:  # noqa: BLE001
            log.warning("check_update: %s", msg)

    def _rotate_token(self) -> None:
        try:
            self.broker.tokens.rotate()
            self.icon.notify("Žeton zamenjan. Stari odjemalci so zavrnjeni; novega kopirajte v meniju 'Kopiraj podatke za povezavo'.", "MCP SSMS broker")
        except Exception as e:  # noqa: BLE001
            log.warning("zamenjava žetona: %s", e)
            self.icon.notify(f"Zamenjava žetona ni uspela: {e}", "MCP SSMS broker")

    def _copy_action(self, value, what: str):
        def go(icon, item):
            text = value() if callable(value) else value
            ok = bool(text) and connect_info.set_clipboard(text)
            try:
                self.icon.notify(f"{what} kopirano v odložišče." if ok else f"{what}: kopiranje ni uspelo.", "MCP SSMS broker")
            except Exception:  # noqa: BLE001
                pass
        return go

    def _title_action(self, iid: str):
        return lambda icon, item: self._prompt_title(iid)

    def _prompt_title(self, iid: str) -> None:
        inst = self.broker.registry.instances.get(iid)
        if not inst:
            return

        async def go():
            try:
                r = await self.broker.call(inst, "prompt_window_title", {}, timeout=300)
                inst.label = str((r or {}).get("title", ""))
                self.broker.registry._changed()
            except Exception as e:  # noqa: BLE001
                log.warning("prompt_window_title: %s", e)

        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def _start_ssms(self) -> None:
        from . import launcher
        try:
            launcher.launch(self.broker.cfg)
        except Exception as e:  # noqa: BLE001
            log.warning("zagon SSMS: %s", e)

    def _exit(self) -> None:
        self._stop.set()
        self.on_exit()
        self.icon.stop()

    def _refresh(self, force: bool = False) -> None:
        s = self.broker.snapshot()
        sig = (len(s["instances"]), s["execute"], s["http"].startswith("posluša"), tuple((i["label"], i["activeDatabase"]) for i in s["instances"]), str(s["last"] and s["last"].get("ts")), s["configError"], len(s["rules"]))
        if force or sig != self._sig:
            self._sig = sig
            self.icon.icon = make_icon(len(s["instances"]), s["execute"], s["http"].startswith("posluša"))
            self.icon.title = self._tooltip(s)
            self.icon.update_menu()

    def _loop(self) -> None:
        while not self._stop.wait(1.5):
            try:
                self.broker.store.get()
                self._refresh()
            except Exception:  # noqa: BLE001
                log.exception("osvežitev tray")

    def run(self) -> None:
        """Blokira (glavna nit) do izhoda."""
        threading.Thread(target=self._loop, daemon=True).start()
        self.icon.run()

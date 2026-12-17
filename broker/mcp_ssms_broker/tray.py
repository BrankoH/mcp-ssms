"""Tray icon (next to the clock): connected SSMS, execute setting, last command, quick actions."""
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
from .config import BASE_DIR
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
        self._ext_sig, self._ext_at = None, 0.0
        self._stop = threading.Event()

    # --- content
    def _tooltip(self, s: dict) -> str:
        t = f"MCP SSMS · SSMS: {len(s['instances'])} · execute: {s['execute']}"
        if s["rules"]:
            t += f" (+{len(s['rules'])} rules)"
        return t[:127]

    def _items(self):
        s = self.broker.snapshot()
        M, I = pystray.MenuItem, pystray.Menu
        yield M(f"MCP SSMS broker · {s['listen']}", None, enabled=False)
        yield M(f"HTTP: {s['http']}", None, enabled=False)
        yield I.SEPARATOR
        yield M(f"Connected SSMS: {len(s['instances'])}", None, enabled=False)
        for i in s["instances"]:
            name = i["label"] or i["title"] or f"pid {i['pid']}"
            where = f"{i['activeDatabase']}@{i['activeServer']}" if i.get("activeDatabase") else "not connected"
            iid = i["id"]
            yield M(f"{name[:40]} · pid {i['pid']} · {where}"[:90], I(M("Window name ...", self._title_action(iid))))
        yield I.SEPARATOR
        yield M(f"Execute: {s['execute']}", None, enabled=False)
        for r in s["rules"]:
            yield M(f"   {r['server']} / {r['database']} → {r['execute']}", None, enabled=False)
        if s["configError"]:
            yield M(f"config.json error: {s['configError']}"[:90], None, enabled=False)
        if s["last"]:
            l = s["last"]
            yield M(f"Last command: {l.get('tool')} {'✓' if l.get('ok') else '✗'} ({l.get('client') or '-'}) {str(l.get('ts', ''))[11:19]}"[:90], None, enabled=False)
        yield I.SEPARATOR
        yield M("Copy connection details", self._copy_menu())
        yield M("Rotate token", lambda *_: self._rotate_token())
        yield M("Start new SSMS", lambda *_: self._start_ssms())
        yield M("Open config.json", lambda *_: os.startfile(self.broker.store.path))  # noqa: S606
        yield M("Open command log", lambda *_: os.startfile(self.broker.audit.path))  # noqa: S606
        yield M("Open logs folder", lambda *_: os.startfile(self.broker.audit.dir))  # noqa: S606
        yield M("Reload config.json", lambda *_: (self.broker.store.get(), self._refresh(force=True)))
        yield I.SEPARATOR
        yield M("Check for updates", lambda *_: threading.Thread(target=self._check_update, daemon=True).start())
        if self.broker.cfg.update_allow_install:
            yield M("Install update ...", lambda *_: threading.Thread(target=self._install_update, daemon=True).start())
        try:
            es = update_mod.extension_status(BASE_DIR)
        except Exception:  # noqa: BLE001
            es = {"needsInstall": False}
        if es.get("needsInstall") and es.get("package"):
            yield M(f"Install SSMS extension {es['expected']} (installed: {es.get('installed') or 'none'}) ...",
                    lambda *_: threading.Thread(target=self._install_extension, daemon=True).start())
        yield M("About ...", lambda *_: threading.Thread(target=lambda: about_mod.show_dialog(about_mod.text(about_mod.about(self.broker))), daemon=True).start())
        yield M("Exit", lambda *_: self._exit())

    # --- actions
    def _copy_menu(self) -> "pystray.Menu":
        M, I = pystray.MenuItem, pystray.Menu
        c = self.broker.cfg
        ips = connect_info.info(c.host, c.port)["ips"] or ["<IP>"]
        items = []
        for ip in ips:
            items.append(M(f"URL: http://{ip}:{c.port}/mcp", self._copy_action(f"http://{ip}:{c.port}/mcp", "URL")))
        for ip in ips:
            items.append(M(f"IP and port: {ip}:{c.port}", self._copy_action(f"{ip}:{c.port}", "IP and port")))
        items.append(I.SEPARATOR)
        items.append(M("Token (Bearer token)", self._copy_action(lambda: self.broker.tokens.get(), "Token")))
        items.append(M("Everything for the AI agent (URL + token + command)", self._copy_action(lambda: connect_info.agent_text(c.host, c.port, self.broker.tokens.get()), "AI agent details")))
        return I(*items)

    def _check_update(self) -> None:
        r = update_mod.check(self.broker.cfg.update_repo)
        if r.get("error"):
            msg = r["error"]
        elif r.get("updateAvailable"):
            msg = f"{r['latest']} is available (installed {r['current']}). Update: install\\Update-McpSsms.ps1"
        else:
            msg = f"You have the latest version ({r['current']})."
        try:
            self.icon.notify(msg, "MCP SSMS broker")
        except Exception:  # noqa: BLE001
            log.warning("check_update: %s", msg)

    def _install_update(self) -> None:
        cfg = self.broker.cfg
        if not cfg.update_allow_install:
            return
        r = update_mod.check(cfg.update_repo)
        if r.get("error") or not r.get("updateAvailable"):
            msg = r.get("error") or f"You have the latest version ({r['current']})."
            try:
                self.icon.notify(msg, "MCP SSMS broker")
            except Exception:  # noqa: BLE001
                log.warning("install_update: %s", msg)
            return
        running = update_mod.ssms_running()
        text = (f"Version {r['latest']} is available (installed {r['current']}).\n\nThe broker will be replaced and restarted"
                " and the SSMS extension updated.")
        if running:
            text += "\n\nSSMS is running and will be closed now (you will be asked to save unsaved tabs)."
        err = update_mod.ask(text + "\n\nInstall?") and update_mod.install(cfg.update_repo, BASE_DIR, running)
        if err:
            try:
                self.icon.notify(f"Update failed: {err}", "MCP SSMS broker")
            except Exception:  # noqa: BLE001
                log.warning("install_update: %s", err)

    def _install_extension(self) -> None:
        es = update_mod.extension_status(BASE_DIR)
        if not es.get("needsInstall") or not es.get("package"):
            return
        running = update_mod.ssms_running()
        text = (f"Install the SSMS extension {es['expected']} (installed: {es.get('installed') or 'none'})?\n\n"
                "The broker is not restarted; SSMS connects again when it starts.")
        if running:
            text += "\n\nSSMS is running and will be closed now (you will be asked to save unsaved tabs). Start it again afterwards."
        if not update_mod.ask(text):
            return
        ok, err = update_mod.install_extension(BASE_DIR, running)
        msg = (f"SSMS extension {es['expected']} installed. Start SSMS." if ok
               else f"Extension installation failed: {err} (logs\\extension-install.log)")
        try:
            self.icon.notify(msg, "MCP SSMS broker")
        except Exception:  # noqa: BLE001
            log.warning("install_extension: %s", msg)
        self._refresh(force=True)

    def _rotate_token(self) -> None:
        try:
            self.broker.tokens.rotate()
            self.icon.notify("Token rotated. Old clients are rejected; copy the new one from the 'Copy connection details' menu.", "MCP SSMS broker")
        except Exception as e:  # noqa: BLE001
            log.warning("token rotation: %s", e)
            self.icon.notify(f"Token rotation failed: {e}", "MCP SSMS broker")

    def _copy_action(self, value, what: str):
        def go(icon, item):
            text = value() if callable(value) else value
            ok = bool(text) and connect_info.set_clipboard(text)
            try:
                self.icon.notify(f"{what} copied to the clipboard." if ok else f"{what}: copy failed.", "MCP SSMS broker")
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
            log.warning("starting SSMS: %s", e)

    def _exit(self) -> None:
        self._stop.set()
        self.on_exit()
        self.icon.stop()

    def _refresh(self, force: bool = False) -> None:
        s = self.broker.snapshot()
        sig = (len(s["instances"]), s["execute"], s["http"].startswith("listening"), tuple((i["label"], i["activeDatabase"]) for i in s["instances"]), str(s["last"] and s["last"].get("ts")), s["configError"], len(s["rules"]))
        if force or time.monotonic() - self._ext_at > 15:  # extension status (disk), at most every 15 s
            self._ext_at = time.monotonic()
            try:
                es = update_mod.extension_status(BASE_DIR)
                self._ext_sig = (es.get("installed"), bool(es.get("package")))
            except Exception:  # noqa: BLE001
                self._ext_sig = None
        sig = sig + (self._ext_sig,)
        if force or sig != self._sig:
            self._sig = sig
            self.icon.icon = make_icon(len(s["instances"]), s["execute"], s["http"].startswith("listening"))
            self.icon.title = self._tooltip(s)
            self.icon.update_menu()

    def _loop(self) -> None:
        while not self._stop.wait(1.5):
            try:
                self.broker.store.get()
                self._refresh()
            except Exception:  # noqa: BLE001
                log.exception("tray refresh")

    def run(self) -> None:
        """Blocks (main thread) until exit."""
        threading.Thread(target=self._loop, daemon=True).start()
        self.icon.run()

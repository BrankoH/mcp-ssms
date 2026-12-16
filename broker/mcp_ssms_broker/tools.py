"""MCP orodja (FastMCP). Politika `execute` in revizija se izvedeta v brokerju, VSIX izvaja samo ukaze."""
from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

import asyncio
import fnmatch
import time

from . import about as about_mod, update as update_mod
from .broker import Broker
from . import launcher
from .files import check_path, read_text
from .registry import BrokerError
from .sqlguard import check_destructive, check_readonly

INSTRUCTIONS = (
    "Orodja za upravljanje odprtih oken SQL Server Management Studio 22 (tabi, koda, izvajanje, rezultati). "
    "Če je povezanih več SSMS, podaj 'instance' (pid ali oznaka iz list_instances). "
    "'tab' je id ali ime taba iz list_tabs; če ga izpustiš, je mišljen aktivni tab. "
    "Izvajanje (execute) je lahko izklopljeno ali omejeno na branje; glej get_settings. "
    "Pazi: set_code prepiše vsebino taba, ki ga uporabnik morda ureja; za nove poizvedbe raje uporabi new_tab."
)


def _trim(res: dict, max_rows: int, max_cell: int, max_total: int = 0) -> dict:
    """Omeji vrstice, dolžino celic in skupno velikost rezultatov (max_total znakov; 0 = brez omejitve)."""
    used = 0
    for rs in (res or {}).get("resultSets", []) or []:
        rows = rs.get("rows", [])
        if len(rows) > max_rows:
            rs["rows"] = rows[:max_rows]
            rs["truncated"] = True
        keep = []
        for r in rs.get("rows", []):
            for i, v in enumerate(r):
                if isinstance(v, str) and len(v) > max_cell:
                    r[i] = v[:max_cell] + f"…[{len(v)} znakov]"
            size = sum(len(str(v)) + 3 for v in r)
            if max_total and used + size > max_total:
                rs["truncated"] = True
                rs["truncatedByChars"] = True
                break
            used += size
            keep.append(r)
        rs["rows"] = keep
    return res


def _clean_grids(grids: list) -> list:
    """Odstrani stolpce, ki jih SSMS vrne kot 'Cell is not a string.' (skrite/grafične celice)."""
    bad = "Cell is not a string."
    for g in grids:
        rows = g.get("rows") or []
        if not rows:
            continue
        n = max(len(r) for r in rows)
        drop = {i for i in range(n) if any(i < len(r) and r[i] == bad for r in rows) and all(i >= len(r) or r[i] in (None, "", bad) for r in rows)}
        if drop:
            g["rows"] = [[v for i, v in enumerate(r) if i not in drop] for r in rows]
    return grids


def _cap_plans(plans: list, limit: int) -> list:
    out = []
    for x in plans:
        x = str(x)
        out.append(x if not limit or len(x) <= limit else x[:limit] + f"…[skrajšano, {len(x)} znakov]")
    return out


def build_server(broker: Broker) -> FastMCP:
    c = broker.cfg
    mcp = FastMCP(
        "mcp-ssms",
        instructions=INSTRUCTIONS,
        host=c.host,
        port=c.port,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    reg = broker.registry

    @mcp.tool()
    async def list_instances(ctx: Context) -> dict:
        """Seznam povezanih oken SSMS (pid, oznaka okna, verzija, aktivna povezava)."""
        async with broker.command(ctx, "list_instances") as note:
            note["count"] = len(reg.instances)
            return {"instances": [i.summary() for i in reg.instances.values()]}

    def _reg_allowed(cf: Any, s: dict) -> bool:
        pats = [p.lower() for p in cf.registered_patterns]
        return any(fnmatch.fnmatchcase(str(s.get(k, "")).lower(), p) for p in pats for k in ("path", "name"))

    async def editor_guard(inst: Any, code: str | None, note: dict, tab: str | None, action: str) -> None:
        """Pisanje destruktivne kode v tab: block = zavrni, ask = SSMS vpraša uporabnika, allow = brez preverjanja."""
        cf = broker.cfg
        if code is None or cf.destructive_in_editor == "allow":
            return
        g = check_destructive(code)
        if g.ok:
            return
        note["reason"] = g.reason
        if cf.destructive_in_editor == "block":
            note["decision"] = "blocked-editor"
            raise BrokerError(f"Zavrnjeno: koda vsebuje destruktivne ukaze in njeno pisanje v tab je prepovedano (safety.destructiveInEditor=block). {g.reason}")
        excerpt = code.strip()[:700] + ("…" if len(code.strip()) > 700 else "")
        msg = (f"AI želi {action} (tab: {tab or 'aktivni'}) kodo z destruktivnimi ukazi.\n\nRazlog: {g.reason}\n\nKoda:\n{excerpt}\n\n"
               "Koda se samo zapiše v tab, ne izvede se. Dovolim?")
        try:
            r = await broker.call(inst, "confirm", {"title": "MCP SSMS: destruktivna koda", "message": msg, "timeoutSeconds": int(cf.ask_timeout)}, timeout=cf.ask_timeout + 15)
        except BrokerError as e:
            note["decision"] = "blocked-editor-noask"
            raise BrokerError(f"Zavrnjeno: potrditve v SSMS ni bilo mogoče pridobiti ({e}). Koda ni bila zapisana.") from e
        if (r or {}).get("timedOut"):
            note["decision"] = "timeout"
            raise BrokerError(f"Uporabnik v SSMS se ni odzval v {int(cf.ask_timeout)} s (timeout). Koda ni bila zapisana.")
        if not (r or {}).get("approved"):
            note["decision"] = "denied-by-user"
            raise BrokerError("Uporabnik v SSMS ni dovolil vpisa destruktivne kode. Koda ni bila zapisana.")
        note["editorApproval"] = "approved-by-user"

    @mcp.tool()
    async def about(ctx: Context) -> dict:
        """O programu: različica brokerja, pričakovana različica razširitve, protokol, računalnik, povezani SSMS z različicami razširitve (brez skrivnosti)."""
        async with broker.command(ctx, "about"):
            return about_mod.about(broker)

    @mcp.tool()
    async def check_update(ctx: Context) -> dict:
        """Preveri, ali je na GitHubu (update.repo v config.json) novejša izdaja. Samo obvesti; nameščanje izvede uporabnik z install\\Update-McpSsms.ps1."""
        async with broker.command(ctx, "check_update") as note:
            r = await asyncio.to_thread(update_mod.check, broker.cfg.update_repo)
            note["updateAvailable"] = r.get("updateAvailable")
            return r

    @mcp.tool()
    async def get_settings(ctx: Context) -> dict:
        """Trenutne nastavitve brokerja: način izvajanja (off/readonly/full), pravila po strežniku/bazi in omejitve. Nastavitev lahko spremeni samo uporabnik v config.json."""
        async with broker.command(ctx, "get_settings"):
            cf = broker.cfg
            return {
                "execute": cf.execute,
                "rules": [{"server": r.server, "database": r.database, "execute": r.execute} for r in cf.rules],
                "safety": {"neverExecute": cf.never_execute, "blockDestructive": cf.block_destructive, "destructiveInEditor": cf.destructive_in_editor, "refuseWhenModal": cf.refuse_when_modal},
                "registeredServers": {"allow": cf.allow_registered, "patterns": list(cf.registered_patterns), "allowTrustCertificate": cf.allow_trust_cert},
                "allowSetDatabase": cf.allow_set_database,
                "readonlyAllowProcedures": list(cf.readonly_allow_procedures),
                "maxRows": cf.max_rows, "executeTimeoutSeconds": cf.execute_timeout,
            }

    @mcp.tool()
    async def list_tabs(ctx: Context, instance: str | None = None) -> dict:
        """Seznam odprtih tabov v SSMS: id, ime, strežnik, baza, login, spid, ali se izvaja, ali je aktiven."""
        async with broker.command(ctx, "list_tabs", instance=instance) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "list_tabs")

    @mcp.tool()
    async def new_tab(ctx: Context, instance: str | None = None, name: str | None = None, database: str | None = None, code: str | None = None, registered_server: str | None = None, trust_server_certificate: bool | None = None) -> dict:
        """Odpre nov query tab (podeduje povezavo aktivnega taba). Neobvezno: ime taba, baza, začetna koda (ne izvede je).
        Z 'registered_server' (ime ali pot skupina\\ime iz list_registered_servers) se tab poveže na registriran strežnik iz SSMS (Registered Servers); 'database' je takrat začetna baza. 'trust_server_certificate' prepiše nastavitev registracije (dovoljeno samo z registeredServers.allowTrustCertificate=true v config.json)."""
        async with broker.command(ctx, "new_tab", instance=instance, name=name, database=database, code=code, registered_server=registered_server, trust_server_certificate=trust_server_certificate) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if registered_server:
                cf = broker.cfg
                if not cf.allow_registered:
                    raise BrokerError("Povezovanje na registrirane strežnike je v config.json onemogočeno (registeredServers.allow=false).")
                key = registered_server.lower()
                lst = (await broker.call(inst, "list_registered_servers", {})).get("servers", [])
                hit = [x for x in lst if key in (str(x.get("path", "")).lower(), str(x.get("name", "")).lower(), str(x.get("server", "")).lower())]
                if not hit:
                    raise BrokerError(f"Registriran strežnik '{registered_server}' ne obstaja (list_registered_servers).")
                if not all(_reg_allowed(cf, x) for x in hit):
                    raise BrokerError(f"Registriran strežnik '{registered_server}' ni na seznamu dovoljenih (registeredServers.patterns).")
                if database and not cf.allow_set_database:
                    raise BrokerError("Menjava baze je v config.json onemogočena (allowSetDatabase=false).")
                if trust_server_certificate is not None and not cf.allow_trust_cert:
                    raise BrokerError("Prepis 'trust server certificate' ni dovoljen (registeredServers.allowTrustCertificate=false v config.json). Uporabnik ga lahko trajno nastavi v lastnostih registriranega strežnika v SSMS.")
                await editor_guard(inst, code, note, name, "odpreti nov tab z")
                return await broker.call(inst, "new_tab", {"name": name, "database": database, "code": code, "registeredServer": registered_server, "trustServerCertificate": trust_server_certificate}, timeout=90)
            if database and not broker.cfg.allow_set_database:
                raise BrokerError("Menjava baze je v config.json onemogočena (allowSetDatabase=false).")
            await editor_guard(inst, code, note, name, "odpreti nov tab z")
            return await broker.call(inst, "new_tab", {"name": name, "database": database, "code": code})

    @mcp.tool()
    async def list_registered_servers(ctx: Context, instance: str | None = None) -> dict:
        """Seznam registriranih strežnikov iz SSMS (Registered Servers): ime, pot skupine, strežnik, način prijave, uporabnik. Gesla se ne vrnejo. Filtriran po registeredServers.patterns."""
        async with broker.command(ctx, "list_registered_servers", instance=instance) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "list_registered_servers", {})
            cf = broker.cfg
            r["servers"] = [s for s in r.get("servers", []) if _reg_allowed(cf, s)]
            r["connectAllowed"] = cf.allow_registered
            note["count"] = len(r["servers"])
            return r

    @mcp.tool()
    async def get_modal_state(ctx: Context, instance: str | None = None) -> dict:
        """Preveri, ali je v SSMS odprto modalno okno (napaka povezave, pogovor za shranjevanje ipd.): vrne naslov, besedilo in gumbe. Ob odprtem oknu broker ne pošilja akcij (execute, new_tab, set_code …)."""
        async with broker.command(ctx, "get_modal_state", instance=instance) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_modal")
            note["modal"] = bool(r.get("modal"))
            return r

    @mcp.tool()
    async def get_execution_options(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Stanje možnosti taba: actualPlan (Include Actual Execution Plan) in clientStatistics (Include Client Statistics)."""
        async with broker.command(ctx, "get_execution_options", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_options", {"tab": tab})

    @mcp.tool()
    async def set_execution_options(ctx: Context, tab: str, actual_plan: bool | None = None, client_statistics: bool | None = None, instance: str | None = None) -> dict:
        """Vklopi/izklopi Include Actual Execution Plan in/ali Include Client Statistics za tab (velja za naslednje izvedbe; ne izvede ničesar)."""
        async with broker.command(ctx, "set_execution_options", instance=instance, tab=tab, actual_plan=actual_plan, client_statistics=client_statistics) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "set_options", {"tab": tab, "actualPlan": actual_plan, "clientStatistics": client_statistics})

    @mcp.tool()
    async def get_plan(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Prebere izvedbeni načrt (XML, kot .sqlplan) iz zavihka Execution plan zadnje izvedbe/ocene; deluje, če je bil načrt ustvarjen."""
        async with broker.command(ctx, "get_plan", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_plan", {"tab": tab})
            r["plans"] = _cap_plans(r.get("plans", []), broker.cfg.max_result_chars)
            return r

    @mcp.tool()
    async def get_client_statistics(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Prebere zavihek Client Statistics (mreže s številkami zadnjih izvedb), če je bila možnost vključena pri izvedbi."""
        async with broker.command(ctx, "get_client_statistics", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_client_statistics", {"tab": tab})
            r["grids"] = _clean_grids(r.get("grids", []))
            return r

    @mcp.tool()
    async def estimated_plan(ctx: Context, tab: str, code: str | None = None, instance: str | None = None) -> dict:
        """Ocenjen izvedbeni načrt (Display Estimated Execution Plan): poizvedba se NE izvede. Če je podan 'code', se najprej zapiše v tab. Vrne XML načrta."""
        async with broker.command(ctx, "estimated_plan", instance=instance, tab=tab, code=code) as note:
            cf = broker.cfg
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            cur = (await broker.call(inst, "get_code", {"tab": tab})).get("code", "")
            use = cur if code is None else code
            if cf.block_destructive:
                dg = check_destructive(use)
                if not dg.ok:
                    note["decision"] = "blocked-destructive"
                    raise BrokerError(f"Zavrnjeno (destruktivni ukaz): {dg.reason}")
            if code is not None and code != cur:
                await editor_guard(inst, code, note, tab, "zapisati")
                await broker.call(inst, "set_code", {"tab": tab, "code": code})
            r = await broker.call(inst, "estimated_plan", {"tab": tab, "expectedCode": use, "timeoutMs": 60000}, timeout=75)
            r["plans"] = _cap_plans((r or {}).get("plans", []), cf.max_result_chars)
            return r

    @mcp.tool()
    async def close_tab(ctx: Context, tab: str, discard_changes: bool = False, instance: str | None = None) -> dict:
        """Zapre tab. Tab z neshranjenimi spremembami se zapre samo z discard_changes=true (vsebina se izgubi!). Tab, ki se izvaja, se ne zapre."""
        async with broker.command(ctx, "close_tab", instance=instance, tab=tab, discard_changes=discard_changes) as note:
            if not broker.cfg.allow_close_tabs:
                raise BrokerError("Zapiranje tabov je v config.json onemogočeno (safety.allowCloseTabs=false).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "close_tab", {"tab": tab, "discard": discard_changes}, timeout=30)

    @mcp.tool()
    async def save_tab(ctx: Context, tab: str, path: str | None = None, overwrite: bool = False, instance: str | None = None) -> dict:
        """Shrani tab v .sql datoteko na računalniku s SSMS. Pot mora biti v mapi iz config.json (files.allowedDirs). Brez 'path' shrani v že povezano datoteko taba."""
        async with broker.command(ctx, "save_tab", instance=instance, tab=tab, path=path, overwrite=overwrite) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if path:
                p = check_path(broker.cfg, path, must_exist=False)
                if p.exists() and not overwrite:
                    raise BrokerError(f"Datoteka že obstaja: {p}. Za prepis podaj overwrite=true.")
                path = str(p)
            return await broker.call(inst, "save_tab", {"tab": tab, "path": path})

    @mcp.tool()
    async def open_file(ctx: Context, path: str, name: str | None = None, instance: str | None = None) -> dict:
        """Naloži vsebino .sql datoteke (v mapi iz files.allowedDirs) v nov tab s povezavo aktivnega taba. Tab ni vezan na datoteko; za shranjevanje uporabi save_tab."""
        async with broker.command(ctx, "open_file", instance=instance, path=path, name=name) as note:
            cf = broker.cfg
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            p = check_path(cf, path, must_exist=True)
            code = read_text(p, cf.files_max_bytes)
            note["chars"] = len(code)
            await editor_guard(inst, code, note, name or p.name, "odpreti datoteko z")
            return await broker.call(inst, "new_tab", {"name": name or p.name, "code": code})

    @mcp.tool()
    async def dismiss_modal(ctx: Context, instance: str | None = None) -> dict:
        """Zapre (prekliče) odprta modalna okna SSMS z ukazom Close (npr. zataknjen pogovor za povezavo). Naše potrditveno okno (ask) se ne zapre. Zahteva safety.allowDismissModal=true v config.json."""
        async with broker.command(ctx, "dismiss_modal", instance=instance) as note:
            if not broker.cfg.allow_dismiss_modal:
                note["decision"] = "blocked"
                raise BrokerError("Zapiranje modalnih oken je onemogočeno (safety.allowDismissModal=false v config.json).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            m = await broker.call(inst, "get_modal")
            titles = [w["title"] for w in (m or {}).get("windows", []) if not w.get("ours") and w.get("title")]
            note["windows"] = titles
            if not (m or {}).get("modal") or not titles:
                return {"dismissed": [], "note": "ni modalnega okna"}
            closed = await asyncio.to_thread(launcher.close_owned_windows, inst.pid, titles)
            await asyncio.sleep(1)
            m2 = await broker.call(inst, "get_modal")
            return {"dismissed": closed, "stillModal": bool((m2 or {}).get("modal"))}

    @mcp.tool()
    async def rename_tab(ctx: Context, name: str, tab: str | None = None, instance: str | None = None) -> dict:
        """Preimenuje tab (prikazano ime v naslovu taba)."""
        async with broker.command(ctx, "rename_tab", instance=instance, tab=tab, name=name) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "rename_tab", {"tab": tab, "name": name})

    @mcp.tool()
    async def get_code(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Prebere kodo iz taba (aktivnega, če 'tab' ni podan)."""
        async with broker.command(ctx, "get_code", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_code", {"tab": tab})

    @mcp.tool()
    async def set_code(ctx: Context, tab: str, code: str, instance: str | None = None) -> dict:
        """Zamenja vso kodo v tabu. Tab je obvezen, da ne prepišeš uporabnikovega dela po pomoti."""
        async with broker.command(ctx, "set_code", instance=instance, tab=tab, code=code) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            await editor_guard(inst, code, note, tab, "zamenjati vsebino taba z")
            return await broker.call(inst, "set_code", {"tab": tab, "code": code})

    @mcp.tool()
    async def append_code(ctx: Context, tab: str, code: str, instance: str | None = None) -> dict:
        """Doda kodo na konec taba."""
        async with broker.command(ctx, "append_code", instance=instance, tab=tab, code=code) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            await editor_guard(inst, code, note, tab, "dodati v tab")
            return await broker.call(inst, "append_code", {"tab": tab, "code": code})

    @mcp.tool()
    async def get_connection(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Povezava taba: strežnik, trenutna baza, login, spid, verzija strežnika, ali se izvaja poizvedba."""
        async with broker.command(ctx, "get_connection", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_connection", {"tab": tab})

    @mcp.tool()
    async def set_database(ctx: Context, database: str, tab: str | None = None, instance: str | None = None) -> dict:
        """Zamenja trenutno bazo taba (kot USE)."""
        async with broker.command(ctx, "set_database", instance=instance, tab=tab, database=database) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if not broker.cfg.allow_set_database:
                note["decision"] = "blocked"
                raise BrokerError("Menjava baze je v config.json onemogočena (allowSetDatabase=false).")
            return await broker.call(inst, "set_database", {"tab": tab, "database": database})

    @mcp.tool()
    async def execute(
        ctx: Context,
        code: str | None = None,
        tab: str | None = None,
        instance: str | None = None,
        wait_seconds: float | None = None,
        max_rows: int | None = None,
        include_plan: bool = False,
        include_client_statistics: bool = False,
    ) -> dict:
        """Izvede poizvedbo v tabu in vrne rezultate. Če je podan 'code', ga najprej zapiše v tab (prepiše vsebino!), sicer izvede trenutno vsebino taba.
        Deluje glede na način v config.json: off = zavrnjeno, readonly = samo branje, full = vse.
        include_plan = vključi dejanski izvedbeni načrt (XML, .sqlplan), include_client_statistics = vključi Client Statistics; nastavitvi se po izvedbi vrneta."""
        async with broker.command(ctx, "execute", instance=instance, tab=tab, code=code, wait_seconds=wait_seconds, max_rows=max_rows, include_plan=include_plan, include_client_statistics=include_client_statistics) as note:
            cf = broker.cfg
            if cf.never_execute:
                note["decision"] = "blocked-never"
                raise BrokerError("Izvajanje (F5) je trdo onemogočeno (safety.neverExecute=true); uporabnik ga lahko spremeni samo v config.json.")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            conn = await broker.call(inst, "get_connection", {"tab": tab})
            tab_id = conn.get("tab") or tab
            mode, why = cf.effective_mode(conn.get("server"), conn.get("database"))
            note.update(mode=mode, modeSource=why, tab=tab_id, server=conn.get("server"), database=conn.get("database"))
            if cf.never_execute:
                note["decision"] = "blocked-never"
                raise BrokerError("Izvajanje (F5) je trdo onemogočeno (safety.neverExecute=true); uporabnik ga lahko spremeni samo v config.json.")
            if mode == "off":
                note["decision"] = "blocked-off"
                raise BrokerError(f"Izvajanje je izklopljeno ({why}). Uporabnik ga lahko vklopi v config.json.")
            provided = code is not None
            if not provided:
                code = (await broker.call(inst, "get_code", {"tab": tab_id})).get("code", "")
            if mode == "readonly":
                g = check_readonly(code, cf.readonly_allow_procedures)
                if not g.ok:
                    note["decision"] = "blocked-readonly"
                    note["reason"] = g.reason
                    raise BrokerError(f"Zavrnjeno (način readonly, {why}): {g.reason}")
            if cf.block_destructive:
                dg = check_destructive(code)
                if not dg.ok:
                    note["decision"] = "blocked-destructive"
                    note["reason"] = dg.reason
                    raise BrokerError(f"Zavrnjeno (destruktivni ukaz): {dg.reason}")
            note["decision"] = "allowed"
            wrote = False
            if provided:
                cur = (await broker.call(inst, "get_code", {"tab": tab_id})).get("code", "")
                if cur != code:
                    await editor_guard(inst, code, note, tab_id, "zapisati in izvesti")
                    await broker.call(inst, "set_code", {"tab": tab_id, "code": code})
                    wrote = True
            note["wroteCode"] = wrote
            wait = min(wait_seconds if wait_seconds else cf.execute_timeout, cf.execute_timeout)
            prev_opts = None
            if include_plan or include_client_statistics:
                prev_opts = await broker.call(inst, "get_options", {"tab": tab_id})
                await broker.call(inst, "set_options", {"tab": tab_id, "actualPlan": True if include_plan else None, "clientStatistics": True if include_client_statistics else None})
            try:
                ex = await broker.call(inst, "execute", {"tab": tab_id, "expectedCode": code, "timeoutMs": int(wait * 1000)}, timeout=wait + 15)
                out: dict[str, Any] = {"instance": inst.id, "tab": tab_id, "mode": mode, **(ex or {})}
                if ex and ex.get("finished"):
                    mr = min(max_rows or cf.max_rows, cf.max_rows)
                    res = await broker.call(inst, "get_results", {"tab": tab_id, "maxRows": mr})
                    out.update(_trim(res or {}, mr, cf.max_cell_chars, cf.max_result_chars))
                    note["rows"] = [len(rs.get("rows", [])) for rs in out.get("resultSets", [])]
                    if include_plan:
                        out["plans"] = _cap_plans((await broker.call(inst, "get_plan", {"tab": tab_id})).get("plans", []), cf.max_result_chars)
                    if include_client_statistics:
                        out["clientStatistics"] = _clean_grids((await broker.call(inst, "get_client_statistics", {"tab": tab_id})).get("grids", []))
                return out
            finally:
                if prev_opts is not None:
                    try:
                        await broker.call(inst, "set_options", {"tab": tab_id, "actualPlan": bool(prev_opts.get("actualPlan")), "clientStatistics": bool(prev_opts.get("clientStatistics"))})
                    except Exception:  # noqa: BLE001
                        pass

    @mcp.tool()
    async def get_results(ctx: Context, tab: str | None = None, instance: str | None = None, max_rows: int | None = None) -> dict:
        """Prebere rezultate zadnje izvedene poizvedbe iz grida taba (vsi result seti) in sporočila (Messages)."""
        async with broker.command(ctx, "get_results", instance=instance, tab=tab, max_rows=max_rows) as note:
            cf = broker.cfg
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            mr = min(max_rows or cf.max_rows, cf.max_rows)
            res = await broker.call(inst, "get_results", {"tab": tab, "maxRows": mr})
            note["rows"] = [len(rs.get("rows", [])) for rs in (res or {}).get("resultSets", [])]
            return _trim(res or {}, mr, cf.max_cell_chars, cf.max_result_chars)

    @mcp.tool()
    async def cancel_execute(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Prekliče poizvedbo, ki se izvaja v tabu."""
        async with broker.command(ctx, "cancel_execute", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "cancel_execute", {"tab": tab})

    @mcp.tool()
    async def set_window_title(ctx: Context, title: str, instance: str | None = None) -> dict:
        """Nastavi ime glavnega okna SSMS (za razlikovanje oken v opravilni vrstici). Prazen niz odstrani ime."""
        async with broker.command(ctx, "set_window_title", instance=instance, title=title) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "set_window_title", {"title": title})
            inst.label = title
            reg._changed()
            return r

    @mcp.tool()
    async def stop_ssms(ctx: Context, instance: str, discard_changes: bool = False, force: bool = False, wait_seconds: float = 30) -> dict:
        """Zapre okno SSMS (samo instanco, povezano z brokerjem). Lepo zapiranje: neshranjeni tabi zahtevajo discard_changes=true; njihova koda se pred tem
        shrani v varnostno kopijo (mapa logs\\tab-backups), tabi se zaprejo brez shranjevanja. force=true na koncu prisilno konča proces, če se okno ne zapre."""
        async with broker.command(ctx, "stop_ssms", instance=instance, discard_changes=discard_changes, force=force) as note:
            cf = broker.cfg
            if not cf.allow_stop_ssms:
                note["decision"] = "blocked"
                raise BrokerError("Zapiranje SSMS je v config.json onemogočeno (ssms.allowStop=false).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            pid = inst.pid
            tabs = (await broker.call(inst, "list_tabs", {})).get("tabs", [])
            dirty = [t for t in tabs if t.get("dirty")]
            backed = []
            if dirty:
                if not discard_changes:
                    note["decision"] = "blocked-dirty"
                    raise BrokerError("Neshranjeni tabi: " + ", ".join(t["name"] for t in dirty) + ". Shrani jih (save_tab) ali podaj discard_changes=true (koda se shrani v varnostno kopijo).")
                bdir = cf.log_dir / "tab-backups" / f"{time.strftime('%Y%m%d-%H%M%S')}-pid{pid}"
                bdir.mkdir(parents=True, exist_ok=True)
                for i, t in enumerate(dirty):
                    code = (await broker.call(inst, "get_code", {"tab": t["id"]})).get("code", "")
                    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(t["name"]))
                    f = bdir / f"{i + 1:02d}-{safe}.sql"
                    f.write_text(code, encoding="utf-8")
                    backed.append(str(f))
                note["backups"] = backed
                for t in dirty:
                    try:
                        await broker.call(inst, "close_tab", {"tab": t["id"], "discard": True}, timeout=30)
                    except BrokerError as e:
                        if "Neznana metoda" in str(e) or force:  # stara razširitev brez close_tab ali neuspešno zapiranje: odloči force
                            note["closeTabUnsupported"] = True
                            break
                        raise BrokerError(f"Tab '{t['name']}' se ni zaprl ({e}); SSMS ni bil zaprt, varnostne kopije: {backed}") from e
            note["decision"] = "stopping"
            await asyncio.to_thread(launcher.close_pid, pid, False)
            deadline = time.time() + wait_seconds
            while time.time() < deadline and await asyncio.to_thread(launcher.pid_alive, pid):
                await asyncio.sleep(0.5)
            forced = False
            if await asyncio.to_thread(launcher.pid_alive, pid):
                if not force:
                    raise BrokerError("SSMS se ni zaprl v danem času (morda čaka na pogovorno okno; glej get_modal_state). Z force=true ga prisilno končam.")
                await asyncio.to_thread(launcher.close_pid, pid, True)
                forced = True
                await asyncio.sleep(1)
            return {"stopped": not await asyncio.to_thread(launcher.pid_alive, pid), "pid": pid, "forced": forced, "backups": backed}

    @mcp.tool()
    async def start_ssms(
        ctx: Context,
        server: str | None = None,
        database: str | None = None,
        label: str | None = None,
        windows_auth: bool = True,
        file: str | None = None,
        wait_seconds: float | None = None,
    ) -> dict:
        """Zažene novo okno SSMS (v seji uporabnika) in počaka, da se poveže z brokerjem. Neobvezno: strežnik/baza (Windows avtentikacija), .sql datoteka, ime okna (label).
        Brez parametrov odpre prazen SSMS. Vrne podatke o novi instanci; njen 'id' uporabi kot 'instance' v drugih orodjih."""
        async with broker.command(ctx, "start_ssms", server=server, database=database, label=label, windows_auth=windows_auth, file=file, wait_seconds=wait_seconds) as note:
            cf = broker.cfg
            if len(reg.instances) >= cf.max_ssms_instances:
                note["decision"] = "blocked-max"
                raise BrokerError(f"Doseženo največje število povezanih SSMS ({cf.max_ssms_instances}); zapri kakšnega ali povečaj ssms.maxInstances.")
            before = set(reg.instances)
            try:
                proc, args = launcher.launch(cf, server, database, label, windows_auth, file)
            except BrokerError:
                note["decision"] = "blocked"
                raise
            note.update(decision="started", launchedPid=proc.pid, args=args[1:])
            deadline = time.time() + min(wait_seconds or cf.start_timeout, cf.start_timeout)
            new = None
            while time.time() < deadline:
                cand = [i for k, i in reg.instances.items() if k not in before]
                if str(proc.pid) in reg.instances:
                    new = reg.instances[str(proc.pid)]
                    break
                if cand:
                    new = cand[0]
                    break
                if proc.poll() not in (None, 0):
                    raise BrokerError(f"SSMS se je predčasno končal (koda {proc.returncode}).")
                await asyncio.sleep(0.5)
            if new is None:
                raise BrokerError(f"SSMS (pid {proc.pid}) se ni povezal z brokerjem v {int(deadline - time.time()) + int(wait_seconds or cf.start_timeout)} s; je VSIX nameščen? Okno je morda vseeno odprto.")
            note["instance"] = new.id
            if label and not new.label:
                try:
                    await broker.call(new, "set_window_title", {"title": label})
                    new.label = label
                except BrokerError:
                    pass
            reg._changed()
            return {"started": True, **new.summary()}

    return mcp

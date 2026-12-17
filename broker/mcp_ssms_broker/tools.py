"""MCP tools (FastMCP). The `execute` policy and auditing run in the broker; the VSIX only carries out commands."""
from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

import asyncio
import fnmatch
import time

from . import about as about_mod, guide as guide_mod, update as update_mod
from .broker import Broker
from . import launcher
from .files import check_path, read_text
from .registry import BrokerError
from .sqlguard import check_destructive, check_readonly

INSTRUCTIONS = (
    "Tools for controlling open SQL Server Management Studio 22 windows (tabs, code, execution, results). "
    "If several SSMS instances are connected, pass 'instance' (pid or label from list_instances). "
    "'tab' is a tab id or name from list_tabs; if omitted, the active tab is used. "
    "Execution (execute) may be disabled or restricted to read-only; see get_settings. "
    "Caution: set_code overwrites the tab content, which the user may be editing; for new queries prefer new_tab. "
    "Call help() for a short usage guide (topics: workflow, execution, results, plans, registered_servers, files, safety, errors)."
)


def _trim(res: dict, max_rows: int, max_cell: int, max_total: int = 0) -> dict:
    """Limit rows, cell length and total result size (max_total characters; 0 = unlimited)."""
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
                    r[i] = v[:max_cell] + f"…[{len(v)} chars]"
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
    """Remove columns that SSMS returns as 'Cell is not a string.' (hidden/graphical cells)."""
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
        out.append(x if not limit or len(x) <= limit else x[:limit] + f"…[truncated, {len(x)} chars]")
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
        """List connected SSMS windows (pid, window label, version, active connection)."""
        async with broker.command(ctx, "list_instances") as note:
            note["count"] = len(reg.instances)
            return {"instances": [i.summary() for i in reg.instances.values()]}

    def _reg_allowed(cf: Any, s: dict) -> bool:
        pats = [p.lower() for p in cf.registered_patterns]
        return any(fnmatch.fnmatchcase(str(s.get(k, "")).lower(), p) for p in pats for k in ("path", "name"))

    async def editor_guard(inst: Any, code: str | None, note: dict, tab: str | None, action: str) -> None:
        """Writing destructive code into a tab: block = reject, ask = SSMS asks the user, allow = no check."""
        cf = broker.cfg
        if code is None or cf.destructive_in_editor == "allow":
            return
        g = check_destructive(code)
        if g.ok:
            return
        note["reason"] = g.reason
        if cf.destructive_in_editor == "block":
            note["decision"] = "blocked-editor"
            raise BrokerError(f"Rejected: the code contains destructive commands and writing it to a tab is prohibited (safety.destructiveInEditor=block). {g.reason}")
        excerpt = code.strip()[:700] + ("…" if len(code.strip()) > 700 else "")
        msg = (f"The AI wants to {action} (tab: {tab or 'active'}) code with destructive commands.\n\nReason: {g.reason}\n\nCode:\n{excerpt}\n\n"
               "The code is only written to the tab, not executed. Allow?")
        try:
            r = await broker.call(inst, "confirm", {"title": "MCP SSMS: destructive code", "message": msg, "timeoutSeconds": int(cf.ask_timeout)}, timeout=cf.ask_timeout + 15)
        except BrokerError as e:
            note["decision"] = "blocked-editor-noask"
            raise BrokerError(f"Rejected: could not obtain confirmation in SSMS ({e}). The code was not written.") from e
        if (r or {}).get("timedOut"):
            note["decision"] = "timeout"
            raise BrokerError(f"The user in SSMS did not respond within {int(cf.ask_timeout)} s (timeout). The code was not written.")
        if not (r or {}).get("approved"):
            note["decision"] = "denied-by-user"
            raise BrokerError("The user in SSMS did not allow writing the destructive code. The code was not written.")
        note["editorApproval"] = "approved-by-user"

    @mcp.tool()
    async def help(ctx: Context, topic: str | None = None) -> dict:
        """Usage guide for AI clients. Without 'topic': overview and the topic list (workflow, execution, results, plans, registered_servers, files, safety, errors, instances, all)."""
        async with broker.command(ctx, "help") as note:
            note["topic"] = topic
            return guide_mod.text(topic)

    @mcp.tool()
    async def about(ctx: Context) -> dict:
        """About: broker version, expected extension version, protocol, machine, and connected SSMS instances with their extension versions (no secrets)."""
        async with broker.command(ctx, "about"):
            return about_mod.about(broker)

    @mcp.tool()
    async def get_version(ctx: Context, check_latest: bool = False) -> dict:
        """Versions: broker, expected SSMS extension, the extension installed for this user (per SSMS settings hive) and the one running in each connected SSMS (with SSMS version).
        check_latest=true also asks GitHub for the latest release (as check_update)."""
        async with broker.command(ctx, "get_version", check_latest=check_latest) as note:
            r = about_mod.versions(broker)
            if check_latest:
                r["latest"] = await asyncio.to_thread(update_mod.check, broker.cfg.update_repo)
            note["allUpToDate"] = r["allUpToDate"]
            return r

    @mcp.tool()
    async def check_update(ctx: Context) -> dict:
        """Check whether a newer release exists on GitHub (update.repo in config.json). Notification only; the user installs it with install\\Update-McpSsms.ps1."""
        async with broker.command(ctx, "check_update") as note:
            r = await asyncio.to_thread(update_mod.check, broker.cfg.update_repo)
            note["updateAvailable"] = r.get("updateAvailable")
            return r

    @mcp.tool()
    async def get_settings(ctx: Context) -> dict:
        """Current broker settings: execution mode (off/readonly/full), per-server/database rules and limits. Only the user can change settings, in config.json."""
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
        """List open tabs in SSMS: id, name, server, database, login, spid, whether executing, whether active."""
        async with broker.command(ctx, "list_tabs", instance=instance) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "list_tabs")

    @mcp.tool()
    async def new_tab(ctx: Context, instance: str | None = None, name: str | None = None, database: str | None = None, code: str | None = None, registered_server: str | None = None, trust_server_certificate: bool | None = None) -> dict:
        """Open a new query tab (inherits the connection of the active tab). Optional: tab name, database, initial code (not executed).
        With 'registered_server' (name or group\\name path from list_registered_servers) the tab connects to a registered server from SSMS (Registered Servers); 'database' is then the initial database. 'trust_server_certificate' overrides the registration setting (allowed only with registeredServers.allowTrustCertificate=true in config.json)."""
        async with broker.command(ctx, "new_tab", instance=instance, name=name, database=database, code=code, registered_server=registered_server, trust_server_certificate=trust_server_certificate) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if registered_server:
                cf = broker.cfg
                if not cf.allow_registered:
                    raise BrokerError("Connecting to registered servers is disabled in config.json (registeredServers.allow=false).")
                key = registered_server.lower()
                lst = (await broker.call(inst, "list_registered_servers", {})).get("servers", [])
                hit = [x for x in lst if key in (str(x.get("path", "")).lower(), str(x.get("name", "")).lower(), str(x.get("server", "")).lower())]
                if not hit:
                    raise BrokerError(f"Registered server '{registered_server}' does not exist (list_registered_servers).")
                if not all(_reg_allowed(cf, x) for x in hit):
                    raise BrokerError(f"Registered server '{registered_server}' is not on the allowed list (registeredServers.patterns).")
                if database and not cf.allow_set_database:
                    raise BrokerError("Changing the database is disabled in config.json (allowSetDatabase=false).")
                if trust_server_certificate is not None and not cf.allow_trust_cert:
                    raise BrokerError("Overriding 'trust server certificate' is not allowed (registeredServers.allowTrustCertificate=false in config.json). The user can set it permanently in the registered server's properties in SSMS.")
                await editor_guard(inst, code, note, name, "open a new tab with")
                return await broker.call(inst, "new_tab", {"name": name, "database": database, "code": code, "registeredServer": registered_server, "trustServerCertificate": trust_server_certificate}, timeout=90)
            if database and not broker.cfg.allow_set_database:
                raise BrokerError("Changing the database is disabled in config.json (allowSetDatabase=false).")
            await editor_guard(inst, code, note, name, "open a new tab with")
            return await broker.call(inst, "new_tab", {"name": name, "database": database, "code": code})

    @mcp.tool()
    async def list_registered_servers(ctx: Context, instance: str | None = None) -> dict:
        """List registered servers from SSMS (Registered Servers): name, group path, server, authentication mode, user. Passwords are not returned. Filtered by registeredServers.patterns."""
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
    async def connect_object_explorer(ctx: Context, registered_server: str, instance: str | None = None, trust_server_certificate: bool | None = None) -> dict:
        """Connect Object Explorer in SSMS to a registered server (name or group\\name path from list_registered_servers), like Connect > Database Engine in Object Explorer.
        Same rules as new_tab with 'registered_server' (registeredServers.allow, patterns, allowTrustCertificate)."""
        async with broker.command(ctx, "connect_object_explorer", instance=instance, registered_server=registered_server, trust_server_certificate=trust_server_certificate) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            cf = broker.cfg
            if not cf.allow_registered:
                raise BrokerError("Connecting to registered servers is disabled in config.json (registeredServers.allow=false).")
            key = registered_server.lower()
            lst = (await broker.call(inst, "list_registered_servers", {})).get("servers", [])
            hit = [x for x in lst if key in (str(x.get("path", "")).lower(), str(x.get("name", "")).lower(), str(x.get("server", "")).lower())]
            if not hit:
                raise BrokerError(f"Registered server '{registered_server}' does not exist (list_registered_servers).")
            if not all(_reg_allowed(cf, x) for x in hit):
                raise BrokerError(f"Registered server '{registered_server}' is not on the allowed list (registeredServers.patterns).")
            if trust_server_certificate is not None and not cf.allow_trust_cert:
                raise BrokerError("Overriding 'trust server certificate' is not allowed (registeredServers.allowTrustCertificate=false in config.json).")
            return await broker.call(inst, "connect_object_explorer", {"registeredServer": registered_server, "trustServerCertificate": trust_server_certificate}, timeout=60)

    @mcp.tool()
    async def get_modal_state(ctx: Context, instance: str | None = None) -> dict:
        """Check whether SSMS has a modal window open (connection error, save prompt, etc.): returns the title, text and buttons. While a window is open, the broker does not send actions (execute, new_tab, set_code ...)."""
        async with broker.command(ctx, "get_modal_state", instance=instance) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_modal")
            note["modal"] = bool(r.get("modal"))
            return r

    @mcp.tool()
    async def get_execution_options(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """State of the tab options: actualPlan (Include Actual Execution Plan) and clientStatistics (Include Client Statistics)."""
        async with broker.command(ctx, "get_execution_options", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_options", {"tab": tab})

    @mcp.tool()
    async def set_execution_options(ctx: Context, tab: str, actual_plan: bool | None = None, client_statistics: bool | None = None, instance: str | None = None) -> dict:
        """Turn Include Actual Execution Plan and/or Include Client Statistics on or off for a tab (applies to subsequent executions; executes nothing)."""
        async with broker.command(ctx, "set_execution_options", instance=instance, tab=tab, actual_plan=actual_plan, client_statistics=client_statistics) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "set_options", {"tab": tab, "actualPlan": actual_plan, "clientStatistics": client_statistics})

    @mcp.tool()
    async def get_plan(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Read the execution plan (XML, like .sqlplan) from the Execution plan tab of the last execution/estimate; works only if a plan was generated."""
        async with broker.command(ctx, "get_plan", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_plan", {"tab": tab})
            r["plans"] = _cap_plans(r.get("plans", []), broker.cfg.max_result_chars)
            return r

    @mcp.tool()
    async def get_client_statistics(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Read the Client Statistics tab (grids with numbers from recent executions), if the option was enabled during execution."""
        async with broker.command(ctx, "get_client_statistics", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "get_client_statistics", {"tab": tab})
            r["grids"] = _clean_grids(r.get("grids", []))
            return r

    @mcp.tool()
    async def estimated_plan(ctx: Context, tab: str, code: str | None = None, instance: str | None = None) -> dict:
        """Estimated execution plan (Display Estimated Execution Plan): the query is NOT executed. If 'code' is given, it is written to the tab first. Returns the plan XML."""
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
                    raise BrokerError(f"Rejected (destructive command): {dg.reason}")
            if code is not None and code != cur:
                await editor_guard(inst, code, note, tab, "write")
                await broker.call(inst, "set_code", {"tab": tab, "code": code})
            r = await broker.call(inst, "estimated_plan", {"tab": tab, "expectedCode": use, "timeoutMs": 60000}, timeout=75)
            r["plans"] = _cap_plans((r or {}).get("plans", []), cf.max_result_chars)
            return r

    @mcp.tool()
    async def close_tab(ctx: Context, tab: str, discard_changes: bool = False, instance: str | None = None) -> dict:
        """Close a tab. A tab with unsaved changes is closed only with discard_changes=true (the content is lost!). A tab that is executing is not closed."""
        async with broker.command(ctx, "close_tab", instance=instance, tab=tab, discard_changes=discard_changes) as note:
            if not broker.cfg.allow_close_tabs:
                raise BrokerError("Closing tabs is disabled in config.json (safety.allowCloseTabs=false).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "close_tab", {"tab": tab, "discard": discard_changes}, timeout=30)

    @mcp.tool()
    async def save_tab(ctx: Context, tab: str, path: str | None = None, overwrite: bool = False, instance: str | None = None) -> dict:
        """Save a tab to a .sql file on the SSMS machine. The path must be inside a directory from config.json (files.allowedDirs). Without 'path', saves to the tab's already associated file."""
        async with broker.command(ctx, "save_tab", instance=instance, tab=tab, path=path, overwrite=overwrite) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if path:
                p = check_path(broker.cfg, path, must_exist=False)
                if p.exists() and not overwrite:
                    raise BrokerError(f"File already exists: {p}. Pass overwrite=true to overwrite it.")
                path = str(p)
            return await broker.call(inst, "save_tab", {"tab": tab, "path": path})

    @mcp.tool()
    async def open_file(ctx: Context, path: str, name: str | None = None, instance: str | None = None, bind: bool = False) -> dict:
        """Open a .sql file (inside a directory from files.allowedDirs) in a new tab.
        bind=false (default): the broker reads the file and puts its contents into a new tab with the connection of the active tab; the tab is NOT bound to the file (save with save_tab and a path).
        bind=true: SSMS opens the file itself (File > Open): the tab is bound to the file (Ctrl+S / save_tab without a path overwrite it), 'name' is not used; if the file is already open, that tab is returned.
        SSMS may then ask for a connection: the result contains 'modal' (see get_modal_state)."""
        async with broker.command(ctx, "open_file", instance=instance, path=path, name=name, bind=bind) as note:
            cf = broker.cfg
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            p = check_path(cf, path, must_exist=True)
            code = read_text(p, cf.files_max_bytes)
            note["chars"] = len(code)
            if bind:
                if name:
                    raise BrokerError("'name' cannot be used with bind=true (the tab shows the file name).")
                await editor_guard(inst, code, note, p.name, "open the file with")
                return await broker.call(inst, "open_file", {"path": str(p)}, timeout=45)
            await editor_guard(inst, code, note, name or p.name, "open the file with")
            return await broker.call(inst, "new_tab", {"name": name or p.name, "code": code})

    @mcp.tool()
    async def dismiss_modal(ctx: Context, instance: str | None = None) -> dict:
        """Close (cancel) open SSMS modal windows with the Close command (e.g. a stuck connection dialog). Our own confirmation window (ask) is not closed. Requires safety.allowDismissModal=true in config.json."""
        async with broker.command(ctx, "dismiss_modal", instance=instance) as note:
            if not broker.cfg.allow_dismiss_modal:
                note["decision"] = "blocked"
                raise BrokerError("Closing modal windows is disabled (safety.allowDismissModal=false in config.json).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            m = await broker.call(inst, "get_modal")
            titles = [w["title"] for w in (m or {}).get("windows", []) if not w.get("ours") and w.get("title")]
            note["windows"] = titles
            if not (m or {}).get("modal") or not titles:
                return {"dismissed": [], "note": "no modal window"}
            closed = await asyncio.to_thread(launcher.close_owned_windows, inst.pid, titles)
            await asyncio.sleep(1)
            m2 = await broker.call(inst, "get_modal")
            return {"dismissed": closed, "stillModal": bool((m2 or {}).get("modal"))}

    @mcp.tool()
    async def rename_tab(ctx: Context, name: str, tab: str | None = None, instance: str | None = None) -> dict:
        """Rename a tab (the display name in the tab title)."""
        async with broker.command(ctx, "rename_tab", instance=instance, tab=tab, name=name) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "rename_tab", {"tab": tab, "name": name})

    @mcp.tool()
    async def get_code(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Read the code from a tab (the active one if 'tab' is not given)."""
        async with broker.command(ctx, "get_code", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_code", {"tab": tab})

    @mcp.tool()
    async def set_code(ctx: Context, tab: str, code: str, instance: str | None = None) -> dict:
        """Replace all code in a tab. The tab is required so that you do not overwrite the user's work by mistake."""
        async with broker.command(ctx, "set_code", instance=instance, tab=tab, code=code) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            await editor_guard(inst, code, note, tab, "replace the tab content with")
            return await broker.call(inst, "set_code", {"tab": tab, "code": code})

    @mcp.tool()
    async def append_code(ctx: Context, tab: str, code: str, instance: str | None = None) -> dict:
        """Append code to the end of a tab."""
        async with broker.command(ctx, "append_code", instance=instance, tab=tab, code=code) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            await editor_guard(inst, code, note, tab, "append to the tab")
            return await broker.call(inst, "append_code", {"tab": tab, "code": code})

    @mcp.tool()
    async def get_connection(ctx: Context, tab: str | None = None, instance: str | None = None) -> dict:
        """Tab connection: server, current database, login, spid, server version, whether a query is executing."""
        async with broker.command(ctx, "get_connection", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "get_connection", {"tab": tab})

    @mcp.tool()
    async def set_database(ctx: Context, database: str, tab: str | None = None, instance: str | None = None) -> dict:
        """Change the tab's current database (like USE)."""
        async with broker.command(ctx, "set_database", instance=instance, tab=tab, database=database) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            if not broker.cfg.allow_set_database:
                note["decision"] = "blocked"
                raise BrokerError("Changing the database is disabled in config.json (allowSetDatabase=false).")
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
        """Execute a query in a tab and return the results. If 'code' is given, it is written to the tab first (overwriting its content!); otherwise the tab's current content is executed.
        Behavior depends on the mode in config.json: off = rejected, readonly = read-only, full = everything.
        include_plan = include the actual execution plan (XML, .sqlplan), include_client_statistics = include Client Statistics; both options are restored after execution."""
        async with broker.command(ctx, "execute", instance=instance, tab=tab, code=code, wait_seconds=wait_seconds, max_rows=max_rows, include_plan=include_plan, include_client_statistics=include_client_statistics) as note:
            cf = broker.cfg
            if cf.never_execute:
                note["decision"] = "blocked-never"
                raise BrokerError("Execution (F5) is hard-disabled (safety.neverExecute=true); the user can change it only in config.json.")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            conn = await broker.call(inst, "get_connection", {"tab": tab})
            tab_id = conn.get("tab") or tab
            mode, why = cf.effective_mode(conn.get("server"), conn.get("database"))
            note.update(mode=mode, modeSource=why, tab=tab_id, server=conn.get("server"), database=conn.get("database"))
            if cf.never_execute:
                note["decision"] = "blocked-never"
                raise BrokerError("Execution (F5) is hard-disabled (safety.neverExecute=true); the user can change it only in config.json.")
            if mode == "off":
                note["decision"] = "blocked-off"
                raise BrokerError(f"Execution is turned off ({why}). The user can turn it on in config.json.")
            provided = code is not None
            if not provided:
                code = (await broker.call(inst, "get_code", {"tab": tab_id})).get("code", "")
            if mode == "readonly":
                g = check_readonly(code, cf.readonly_allow_procedures)
                if not g.ok:
                    note["decision"] = "blocked-readonly"
                    note["reason"] = g.reason
                    raise BrokerError(f"Rejected (readonly mode, {why}): {g.reason}")
            if cf.block_destructive:
                dg = check_destructive(code)
                if not dg.ok:
                    note["decision"] = "blocked-destructive"
                    note["reason"] = dg.reason
                    raise BrokerError(f"Rejected (destructive command): {dg.reason}")
            note["decision"] = "allowed"
            wrote = False
            if provided:
                cur = (await broker.call(inst, "get_code", {"tab": tab_id})).get("code", "")
                if cur != code:
                    await editor_guard(inst, code, note, tab_id, "write and execute")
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
        """Read the results of the last executed query from the tab's grid (all result sets) and the messages (Messages)."""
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
        """Cancel the query that is executing in a tab."""
        async with broker.command(ctx, "cancel_execute", instance=instance, tab=tab) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            return await broker.call(inst, "cancel_execute", {"tab": tab})

    @mcp.tool()
    async def set_window_title(ctx: Context, title: str, instance: str | None = None) -> dict:
        """Set the name of the main SSMS window (to tell windows apart in the taskbar). An empty string removes the name."""
        async with broker.command(ctx, "set_window_title", instance=instance, title=title) as note:
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            r = await broker.call(inst, "set_window_title", {"title": title})
            inst.label = title
            reg._changed()
            return r

    @mcp.tool()
    async def stop_ssms(ctx: Context, instance: str, discard_changes: bool = False, force: bool = False, wait_seconds: float = 30) -> dict:
        """Close an SSMS window (only an instance connected to the broker). Graceful close: unsaved tabs require discard_changes=true; their code is first
        saved to a backup (folder logs\\tab-backups), then the tabs are closed without saving. force=true finally kills the process if the window does not close."""
        async with broker.command(ctx, "stop_ssms", instance=instance, discard_changes=discard_changes, force=force) as note:
            cf = broker.cfg
            if not cf.allow_stop_ssms:
                note["decision"] = "blocked"
                raise BrokerError("Stopping SSMS is disabled in config.json (ssms.allowStop=false).")
            inst = reg.resolve(instance)
            note["instance"] = inst.id
            pid = inst.pid
            tabs = (await broker.call(inst, "list_tabs", {})).get("tabs", [])
            dirty = [t for t in tabs if t.get("dirty")]
            backed = []
            if dirty:
                if not discard_changes:
                    note["decision"] = "blocked-dirty"
                    raise BrokerError("Unsaved tabs: " + ", ".join(t["name"] for t in dirty) + ". Save them (save_tab) or pass discard_changes=true (the code is saved to a backup).")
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
                        if "Unknown method" in str(e) or force:  # old extension without close_tab, or closing failed: force decides
                            note["closeTabUnsupported"] = True
                            break
                        raise BrokerError(f"Tab '{t['name']}' did not close ({e}); SSMS was not closed, backups: {backed}") from e
            note["decision"] = "stopping"
            await asyncio.to_thread(launcher.close_pid, pid, False)
            deadline = time.time() + wait_seconds
            while time.time() < deadline and await asyncio.to_thread(launcher.pid_alive, pid):
                await asyncio.sleep(0.5)
            forced = False
            if await asyncio.to_thread(launcher.pid_alive, pid):
                if not force:
                    raise BrokerError("SSMS did not close in the given time (it may be waiting on a dialog; see get_modal_state). With force=true it will be killed.")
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
        """Start a new SSMS window (in the user's session) and wait for it to connect to the broker. Optional: server/database (Windows authentication), .sql file, window name (label).
        With no parameters it opens an empty SSMS. Returns details of the new instance; use its 'id' as 'instance' in other tools."""
        async with broker.command(ctx, "start_ssms", server=server, database=database, label=label, windows_auth=windows_auth, file=file, wait_seconds=wait_seconds) as note:
            cf = broker.cfg
            if len(reg.instances) >= cf.max_ssms_instances:
                note["decision"] = "blocked-max"
                raise BrokerError(f"Maximum number of connected SSMS instances reached ({cf.max_ssms_instances}); close one or increase ssms.maxInstances.")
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
                    raise BrokerError(f"SSMS exited prematurely (code {proc.returncode}).")
                await asyncio.sleep(0.5)
            if new is None:
                raise BrokerError(f"SSMS (pid {proc.pid}) did not connect to the broker within {int(deadline - time.time()) + int(wait_seconds or cf.start_timeout)} s; is the VSIX installed? The window may still be open.")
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

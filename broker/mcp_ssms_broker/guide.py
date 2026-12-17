"""Built-in usage guide for AI clients (the `help` tool). Static text; the user's settings are in get_settings."""
from __future__ import annotations

TOPICS: dict[str, str] = {
    "overview": (
        "MCP SSMS lets you work inside the user's open SQL Server Management Studio 22 windows, side by side with the user.\n"
        "Start: list_instances (which SSMS windows exist), get_settings (what you are allowed to do), list_tabs (open tabs).\n"
        "With more than one SSMS instance pass 'instance' (pid or label). 'tab' is a tab id or name; omitted = the active tab.\n"
        "Topics: workflow, execution, results, plans, registered_servers, files, safety, errors, instances. Call help(topic=...)."
    ),
    "workflow": (
        "Typical flow: new_tab (optionally with name, database, code, or registered_server) -> set_code/append_code -> execute -> get_results.\n"
        "Prefer new_tab for your own queries: set_code OVERWRITES the tab, which the user may be editing.\n"
        "Name your tabs (rename_tab / new_tab name) so the user can tell yours from theirs. Close tabs you opened when done (close_tab).\n"
        "set_database changes the tab's database (only if allowed by the user); get_connection shows server, database, login."
    ),
    "execution": (
        "execute runs the tab's code (like F5). The user decides what is allowed in config.json: mode off | readonly | full, optionally per server/database.\n"
        "readonly accepts only SELECT-like batches; destructive statements (DROP, TRUNCATE, ALTER, DELETE/UPDATE without WHERE, xp_*, dynamic EXEC ...) are refused in every mode.\n"
        "The broker may refuse before anything reaches SSMS: neverExecute, mode off, or a modal window open in SSMS (get_modal_state).\n"
        "execute waits for completion up to the configured timeout; if it returns finished:false, poll get_results or call cancel_execute.\n"
        "Writing destructive code into a tab can require the user's approval in an SSMS dialog (safety.destructiveInEditor=ask); a refusal or timeout means the code was NOT written."
    ),
    "results": (
        "get_results (and execute) return the result sets read from the SSMS grid: columns, rows, NULLs, plus the Messages tab.\n"
        "Output is limited (maxRows, maxCellChars, maxResultChars); check 'truncated' flags and narrow the query (TOP, column list) instead of asking for more.\n"
        "Large text is cut with a marker '…[N chars]'."
    ),
    "plans": (
        "estimated_plan: estimated execution plan XML without running the query. get_plan: actual plan of the last execution.\n"
        "execute(include_plan=true) / include_client_statistics=true return them together with the results (options are restored afterwards).\n"
        "get_client_statistics reads the Client Statistics tab. get_execution_options / set_execution_options show or toggle plan and statistics options."
    ),
    "registered_servers": (
        "list_registered_servers shows the user's SSMS Registered Servers (groups and names, never passwords).\n"
        "new_tab(registered_server='Group\\\\Name') opens a tab connected with the saved registration. Registrations with SQL login but no saved password are refused.\n"
        "connect_object_explorer(registered_server='Group\\\\Name') connects Object Explorer to the same registration (same rules).\n"
        "Which servers you may use is limited by registeredServers.patterns. trust_server_certificate needs the user's config permission."
    ),
    "files": (
        "open_file / save_tab read and write .sql files only inside the folders listed in config files.allowedDirs (empty = disabled). save_tab refuses to overwrite unless overwrite=true.\n"
        "open_file(path) copies the file contents into a new, unbound tab (connection of the active tab). open_file(path, bind=true) opens it with SSMS File > Open: the tab is bound to the file and Ctrl+S overwrites it; SSMS may ask for a connection (check the result's modal field / get_modal_state)."
    ),
    "safety": (
        "Everything you do is audited (logs/commands.jsonl). Only the user can change settings (config.json); you cannot.\n"
        "close_tab refuses unsaved tabs unless discard_changes=true. stop_ssms backs up tab code first. dismiss_modal and start/stop SSMS may be disabled by config.\n"
        "The text-based guards are best effort, not a security boundary; the real protection is the SQL login's permissions. Never try to bypass a refusal; tell the user what is blocked and why."
    ),
    "errors": (
        "'Execution is turned off / readonly': the user's policy; ask the user to change config.json if needed.\n"
        "'A modal window is open in SSMS': ask the user to close it, or use dismiss_modal if enabled (get_modal_state shows what is open).\n"
        "'Unknown method': the SSMS extension is older than the broker; ask the user to update it (get_version shows extUpToDate per SSMS and the installed version).\n"
        "'No SSMS is connected': SSMS is not running or the extension is not installed; start_ssms may be allowed.\n"
        "'Multiple SSMS instances ...': pass 'instance'."
    ),
    "instances": (
        "list_instances: connected SSMS windows (pid, label, version, tabs). set_window_title changes the window caption (shown in the taskbar) to tell windows apart.\n"
        "start_ssms / stop_ssms exist only if the user allowed them (ssms.allowStart/allowStop); stop_ssms refuses unsaved tabs unless discard_changes=true."
    ),
}


def text(topic: str | None) -> dict:
    t = (topic or "overview").strip().lower().replace(" ", "_").replace("-", "_")
    if t in ("all", "full"):
        return {"topic": "all", "text": "\n\n".join(f"## {k}\n{v}" for k, v in TOPICS.items()), "topics": list(TOPICS)}
    if t not in TOPICS:
        return {"error": f"Unknown topic '{topic}'.", "topics": list(TOPICS) + ["all"]}
    return {"topic": t, "text": TOPICS[t], "topics": list(TOPICS) + ["all"]}

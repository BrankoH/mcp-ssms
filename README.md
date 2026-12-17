# MCP SSMS

An MCP server for **Microsoft SQL Server Management Studio 22**. An AI agent (Claude Code, Claude Desktop or any MCP client) can, over the local network, open and name tabs, read and write code, run queries, read results **straight from the grid**, capture execution plans and client statistics, and switch the database, while you keep working in the same SSMS. Several SSMS windows can be open at once.

> Status: working, tested on SSMS 22.3 (Windows 10/11). Older SSMS versions are not supported.

## Why not just a SQL connection?

The agent works in **your** open tabs: it sees the same tab, the same connection and the same results as you, without stealing focus. It stays under control: execution is off or read-only until you enable it, destructive statements are refused, and every command is written to an audit log.

## How it works

```
MCP client (LAN) ──HTTP /mcp, Bearer token──▶ BROKER (Python, tray icon)
                                                 │  named pipe + shared key
                                                 ▼
                                      extension (VSIX) inside every SSMS 22
```

- **Broker** (`broker/`, Python): the MCP server (HTTP, LAN only), execution policy, safeguards, audit log, tray icon. It runs in the interactive session of the user who works in SSMS.
- **Extension** (`vsix/`, C#): runs inside the SSMS process and reaches tabs, the editor, the grid and results. UI Automation cannot do this (the grid is not in the UIA tree and typing needs focus), so the extension is required.
- **Multiple instances**: each SSMS registers with the broker; tools accept an `instance` parameter.

## Features

| Area | Tools |
|---|---|
| Instances | `list_instances`, `start_ssms`, `stop_ssms`, `set_window_title`, `get_modal_state`, `dismiss_modal` |
| Tabs | `list_tabs`, `new_tab`, `rename_tab`, `close_tab`, `save_tab`, `open_file` |
| Code | `get_code`, `set_code`, `append_code` |
| Execution | `execute`, `get_results`, `cancel_execute`, `get_connection`, `set_database` |
| Plans and statistics | `estimated_plan`, `get_plan`, `get_client_statistics`, `get_execution_options`, `set_execution_options` (or `execute(include_plan, include_client_statistics)`) |
| Registered servers | `list_registered_servers`, `new_tab(registered_server=...)`, `connect_object_explorer` |
| Management | `help`, `get_settings`, `get_version`, `about`, `check_update` |

The `help` tool returns a short usage guide for the AI agent (topics: workflow, execution, results, plans, registered_servers, files, safety, errors, instances).

Results are read from the SSMS grid (all result sets, column types, NULLs, Messages); execution plans are returned as XML (`.sqlplan`).

## Installation

**Quickest (SSMS 22 already installed, no Python needed):** in PowerShell, as the user who works in SSMS, with SSMS closed:

```powershell
irm https://raw.githubusercontent.com/BrankoH/mcp-ssms/main/Install-McpSsms.ps1 -OutFile Install-McpSsms.ps1
.\Install-McpSsms.ps1 -AllowFrom 192.168.1.0/24
```

It downloads the latest release, verifies its SHA256, installs the standalone broker exe (scheduled task at logon, firewall rule when run elevated) and the SSMS extension. Options: `-UsePython` (Python broker instead of the exe), `-Tag v0.4.1`, `-SkipVsix`, `-NoTask`. Read the script before running it.

**Manual installation** from the release package:

Requirements: Windows, SSMS 22, Python 3.10+ (for the broker). The install package is on the [Releases](../../releases) page (`McpSsms-<version>.zip`, it also contains the `SsmsMcp.vsix` extension).

```powershell
# 1. broker (as the user who works in SSMS; the network allowed to reach it is set with -AllowFrom)
.\install\Install-Broker.ps1 -AllowFrom 192.168.1.0/24
# 2. extension (SSMS must be closed)
.\install\Install-Vsix.ps1
```

**No Python?** The release also contains a standalone `mcp-ssms-broker.exe` (PyInstaller); install it with `.\install\Install-Broker.ps1 -Exe -AllowFrom ...`. Config, token and logs live next to the exe. Windows SmartScreen/antivirus may warn about the unsigned exe; verify it against `SHA256SUMS.txt`.

Do not open the `.vsix` by double-click: Visual Studio Launcher handles it and shows a misleading incompatibility warning. `Install-Vsix.ps1` uses the installer from the SSMS folder. Details, offline installation and uninstall: [INSTALL.md](INSTALL.md).

## Connecting an AI agent

Tray icon → **Copy connection details** (URL, IP:port, token, or everything for the agent). Example for Claude Code:

```bash
claude mcp add --transport http ssms http://<ssms-machine-ip>:8765/mcp --header "Authorization: Bearer <token>"
```

Generic configuration (JSON):

```json
{"mcpServers": {"ssms": {"type": "http", "url": "http://<ip>:8765/mcp", "headers": {"Authorization": "Bearer <token>"}}}}
```

Without the tray icon: `python -m mcp_ssms_broker --info [--show-token]`. Rotate the token from the tray menu (**Rotate token**) or with `--rotate-token` (the old one stops working immediately).

## Security model

Settings are changed only by the user, by editing `config.json` (reloaded live); an MCP client cannot change them.

- **Execution (`execute`)**: `off`, `readonly` (default) or `full`, optionally with per-server/database `rules` (first match wins).
- **`safety.neverExecute`**: hard block on running anything; no rule can override it.
- **`safety.blockDestructive`** (on by default): refuses `DROP`, `TRUNCATE`, `ALTER`, `MERGE`, `DELETE`/`UPDATE` without `WHERE`, `xp_*`, dynamic `EXEC`, `BACKUP`/`RESTORE`, `DBCC`, `GRANT`/`REVOKE` and similar in every mode.
- **`safety.destructiveInEditor`**: `block` (default), `ask` (SSMS shows a Yes/No dialog; a timeout counts as a refusal) or `allow` for writing destructive code into a tab.
- **`safety.refuseWhenModal`**: no commands are sent while a modal window is open in SSMS.
- **Files** (`open_file`, `save_tab`): only inside `files.allowedDirs` (empty by default = disabled), `.sql` only. `open_file` copies the contents into a new unbound tab; with `bind=true` SSMS opens the file itself (File > Open), so the tab is bound to the file and Ctrl+S saves it.
- **Registered servers**: passwords stay inside SSMS and are never returned; `registeredServers.patterns` limits which servers can be used; overriding `TrustServerCertificate` is forbidden by default.
- **Network**: HTTP with a Bearer token (`.env`, accessible only to the user), a firewall rule for the chosen network only; the SSMS ↔ broker link is protected by a shared key (`%LOCALAPPDATA%\McpSsms\pipe.key`).
- **Audit**: `logs/commands.jsonl` records every command (time, client, tool, parameters, policy decision, outcome).

> **Important:** the `readonly` and destructive-statement checks analyse the SQL text and are **not a security boundary** (they do not inspect custom stored procedures). Real protection is a SQL login with limited permissions. Expose the broker only to a trusted network.

## Configuration

`config.json` in the broker folder (created on first run). The most important keys:

| Key | Meaning | Default |
|---|---|---|
| `execute` | execution mode `off` / `readonly` / `full` | `readonly` |
| `rules` | per server/database rules (`{"server":"*test*","database":"*","execute":"full"}`) | empty |
| `listen.host` / `listen.port` | HTTP address and port | `0.0.0.0` / `8765` |
| `maxRows`, `maxCellChars`, `maxResultChars` | result size limits | 1000 / 4000 / 200000 |
| `safety.*` | safeguards (see above), `askTimeoutSeconds`, `allowCloseTabs`, `allowDismissModal` | see `get_settings` |
| `files.allowedDirs` | folders for `open_file` / `save_tab` | `[]` |
| `registeredServers.*` | `allow`, `patterns`, `allowTrustCertificate` | `true`, `["*"]`, `false` |
| `ssms.allowStart` / `allowStop` | let the broker start/stop SSMS | `true` |
| `update.repo` | GitHub `owner/repo` for update checks | `BrankoH/mcp-ssms` |
| `update.allowInstall` | show **Install update ...** in the tray menu (see Updating) | `false` |

The `get_settings` tool returns the current values.

## Updating

Set `"update": {"repo": "owner/repo"}`. The `check_update` tool and the tray item **Check for updates** only notify you about a new release. You run the update yourself with `install\Update-McpSsms.ps1`: it downloads the package from Releases, verifies the SHA256 from `SHA256SUMS.txt`, upgrades the broker (config and token are kept) and, if SSMS is not running, the extension. The broker never installs updates by itself.

Optionally set `"update": {"allowInstall": true}` to get an **Install update ...** item in the tray menu. It asks for confirmation, then starts `Update-McpSsms.ps1` in a separate one-time scheduled task (so it survives the broker restart): it closes SSMS gracefully (never kills it; unsaved tabs make SSMS ask you), replaces the broker and updates the extension. Progress is logged to `logs\update.log`. This is deliberately not available as an MCP tool, so an AI agent can never trigger an install. Needs a broker installed with 0.4.2 or later (the install scripts are copied next to the broker).

If the installed SSMS extension differs from the version the broker expects (e.g. SSMS was running during an update), the tray menu shows **Install SSMS extension x.y.z ...**: it installs the extension package kept next to the broker (`dist\SsmsMcp.vsix`, copied by `Install-Broker.ps1` from 0.4.7 on), closing SSMS gracefully first if needed. Log: `logs\extension-install.log`. `install\Update-McpSsms.ps1` does the same when the broker is already up to date (also offline). The `get_version` tool shows the installed and expected versions.

## Development

```powershell
cd broker
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests     # simulated SSMS: tests/fake_ssms.py
.venv\Scripts\python -m mcp_ssms_broker --no-tray      # run in the console
```

The extension is built on a machine with SSMS 22 and VS Build Tools 2022 (no NuGet; references come from the SSMS folder): `vsix\build.ps1` → `vsix\out\SsmsMcp.vsix`. Broker ↔ extension protocol: [broker/docs/protocol.md](broker/docs/protocol.md).

Releases: `release\Build-Release.ps1` (package + exe + `SHA256SUMS.txt`; `-SkipExe` to omit the exe), then `release\Publish-Release.ps1` (needs `gh`). The VSIX cannot be built in CI because it needs SSMS, so the maintainer builds releases locally; CI only runs the broker tests.

```
broker/    Python broker (mcp_ssms_broker/, tests/, docs/)
vsix/      SSMS extension (C#, src/, build.ps1)
install/   Install-Broker, Install-Vsix, Update-McpSsms
release/   Build-Release, Publish-Release
```

## Known limitations

- SSMS 22 only (VS 2026 shell, 64-bit); SSMS internal APIs are not public and may change.
- Tab and window names are not preserved across SSMS restarts (saving/restoring sessions is planned).
- If SSMS shows a modal window (e.g. a login dialog), the user must close it, or use `dismiss_modal` (disabled by default).
- The extension is unsigned.

## License

Licensed under the [GNU General Public License v3.0](LICENSE).

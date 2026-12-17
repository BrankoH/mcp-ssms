# Installing MCP SSMS on a new machine

Requirements: Windows, SSMS 22, Python 3.10+ (on PATH or via `-Python`), and a user who works in SSMS. To build the VSIX (only if you change it) you also need VS Build Tools 2022; for installation alone, a prebuilt package is already in `dist\SsmsMcp.vsix`.

## One-step installation

```powershell
irm https://raw.githubusercontent.com/BrankoH/mcp-ssms/main/Install-McpSsms.ps1 -OutFile Install-McpSsms.ps1
.\Install-McpSsms.ps1 -AllowFrom 192.168.1.0/24
```

Downloads the latest release, verifies SHA256, installs the standalone exe broker and (if SSMS is closed) the extension. `-UsePython`, `-Tag`, `-SkipVsix`, `-NoTask` are optional.

## 1. Copy the repository
Copy the `mcp-ssms` folder (or at least `broker\`, `install\`, `dist\`) to the machine with SSMS. Do not copy `.env`, `logs\` or `config.json` from the old machine.

## 2. Broker
In PowerShell, as the user who works in SSMS (for the firewall rule run as administrator, or run that command separately):
```powershell
cd <folder>\mcp-ssms\install
.\Install-Broker.ps1 -AllowFrom 192.168.1.0/24     # network/addresses allowed to reach the broker
```
The script creates `%USERPROFILE%\McpSsmsBroker` (a copy of the broker, `.venv`, `config.json`, and `.env` with the token), registers the `McpSsmsBroker` task (at logon, interactive session, no administrator rights), adds a firewall rule (TCP 8765 only from `-AllowFrom`) and starts the broker. Without internet access: `-WheelsDir <folder with wheel files>` (`pip download -r requirements.txt -d wheels --only-binary=:all: --platform win_amd64 --python-version <ver>`). Different port: `-Port`.

By default execution is `readonly`, the `blockDestructive` safeguard is on, and `destructiveInEditor` is `block`. Settings live in `config.json` (tray icon > Open config.json). No restart is needed.

## 3. Extension in SSMS
Close SSMS (the script does not close it), then:
```powershell
.\Install-Vsix.ps1            # uses dist\SsmsMcp.vsix; -Vsix <path> for another package; -Uninstall to remove
```
The script uses `VSIXInstaller.exe` from the SSMS folder. **Do not open the VSIX by double-clicking**: `.vsix` is associated with `VSLauncher.exe` (Visual Studio), which offers the wrong target versions and shows an incompatibility warning. After installation, start SSMS; the extension connects to the broker by itself (retrying every 5 s). To upgrade with the same package, repeat this step.

## 4. Connecting an AI agent (another machine on the LAN)
Broker tray icon > **Copy connection details**: the URL (`http://IP:8765/mcp`), IP and port, the token, or everything together (URL, token, `claude mcp add …` command) to paste into the AI agent. Without the tray icon: `.\.venv\Scripts\python.exe -m mcp_ssms_broker --info [--show-token]`.

The token is the password to the broker: do not publish it and do not add it to git (`.env` is excluded; only the user can read the file). To replace it (the old token stops working immediately, no restart needed): tray icon > **Rotate token**, or `.\.venv\Scripts\python.exe -m mcp_ssms_broker --rotate-token`. Then copy the new one into the AI agent.

The local connection between the SSMS extension and the broker is also locked: the broker creates a shared secret `%LOCALAPPDATA%\McpSsms\pipe.key`, the extension sends it at login, and without it the broker rejects the connection (`auth.pipeKey`, on by default). The extension and the broker must run under the same Windows user.

## Verification
- The tray icon shows the number of connected SSMS instances (yellow dot = broker is running, no SSMS yet).
- From another machine: an MCP client > `list_instances` must return SSMS.
- Logs: `McpSsmsBroker\logs\broker.log`, command audit `commands.jsonl`; extension: `%LOCALAPPDATA%\McpSsms\vsix-<pid>.log`.

## Updating
Broker: run `Install-Broker.ps1` again (config and token are kept). Extension: `Install-Vsix.ps1` with the new package (SSMS closed). VSIX build: `vsix\build.ps1` (result `vsix\out\SsmsMcp.vsix`, copy it to `dist\`).

## Installation without Python (.exe)

The package contains `exe\mcp-ssms-broker.exe` (built with PyInstaller; the same exe is also a standalone release asset):

```powershell
.\install\Install-Broker.ps1 -Exe -AllowFrom 192.168.1.0/24
```

The exe is copied to `%USERPROFILE%\McpSsmsBroker`, which also holds `config.json`, `.env` and `logs\`. The logon task runs the exe. `Update-McpSsms.ps1` detects an installed exe on its own and upgrades it. The exe is not signed; SmartScreen or antivirus software may warn, so verify the SHA256 against `SHA256SUMS.txt`.

## Updating from the tray

With `"update": {"allowInstall": true}` in `config.json`, the tray menu has **Install update ...**: it checks GitHub, asks for confirmation, gracefully closes SSMS (unsaved tabs make SSMS ask you; it is never killed), replaces the broker and installs the new extension. Log: `logs\update.log`. It runs `install\Update-McpSsms.ps1` from the broker folder (copied there by `Install-Broker.ps1` from 0.4.2 on). It cannot be started by an MCP client.

If the installed SSMS extension differs from the version the broker expects (e.g. SSMS was running during an update), the tray menu shows **Install SSMS extension x.y.z ...**: it installs the extension package kept next to the broker (`dist\SsmsMcp.vsix`, copied by `Install-Broker.ps1` from 0.4.7 on), closing SSMS gracefully first if needed. Log: `logs\extension-install.log`. `install\Update-McpSsms.ps1` does the same when the broker is already up to date (also offline). The `get_version` tool shows the installed and expected versions.

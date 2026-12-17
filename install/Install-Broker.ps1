<#
.SYNOPSIS  Installs the MCP SSMS broker on this machine (venv, config, token, firewall, logon task).
.DESCRIPTION
  Run on the machine where SSMS runs, as the user who works in SSMS (the broker must run in that user's interactive session).
  The firewall rule requires administrator rights; without them the script prints the command to run manually.
.PARAMETER Target      Target folder (default %USERPROFILE%\McpSsmsBroker)
.PARAMETER AllowFrom   Addresses allowed to reach the broker (RemoteAddress in the firewall), e.g. 192.168.1.0/24 or 192.168.1.20. Required for the firewall rule.
.PARAMETER Port        Broker TCP port (default 8765)
.PARAMETER Python      Path to python.exe (default: py -3 / python from PATH)
.PARAMETER Exe       Install the standalone mcp-ssms-broker.exe (no Python); taken from the package (exe\) or from -ExePath
.PARAMETER ExePath   Path to mcp-ssms-broker.exe (default exe\ in the package)
.PARAMETER NoTask      Do not register the task and do not start the broker (for testing the installation)
.PARAMETER WheelsDir   Folder with wheel files for offline installation (pip --no-index)
.EXAMPLE   .\Install-Broker.ps1 -AllowFrom 192.168.1.0/24
.NOTES     *16.12.26
#>
[CmdletBinding()]
param(
  [string]$Target = (Join-Path $env:USERPROFILE 'McpSsmsBroker'),
  [string]$AllowFrom,
  [int]$Port = 8765,
  [string]$Python,
  [string]$WheelsDir,
  [switch]$Exe,
  [string]$ExePath,
  [switch]$NoTask
)
$ErrorActionPreference = 'Stop'
$here = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$repo = Split-Path -Parent $here
$src  = Join-Path $repo 'broker'

if ($Exe) {
  # --- standalone .exe (no Python)
  if (-not $ExePath) { $ExePath = @("$repo\exe\mcp-ssms-broker.exe", "$here\mcp-ssms-broker.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1 }
  if (-not $ExePath -or -not (Test-Path $ExePath)) { throw 'mcp-ssms-broker.exe not found (pass -ExePath).' }
  New-Item -ItemType Directory -Force $Target | Out-Null
  Get-CimInstance Win32_Process -Filter "Name='mcp-ssms-broker.exe'" | Where-Object { $_.ExecutablePath -eq (Join-Path $Target 'mcp-ssms-broker.exe') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep 1
  Copy-Item $ExePath "$Target\mcp-ssms-broker.exe" -Force
  $dflt = @("$src\config.json", "$src\config.default.json") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not (Test-Path "$Target\config.json")) {
    if ($dflt) { Copy-Item $dflt "$Target\config.json" }
    if (Test-Path "$Target\config.json") {
      $j = Get-Content "$Target\config.json" -Raw | ConvertFrom-Json; $j.listen.port = $Port
      [IO.File]::WriteAllText("$Target\config.json", ($j | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
    }
  } else { 'config.json exists, leaving it unchanged.' }
  $runCmd = "$Target\mcp-ssms-broker.exe"; $runArg = $null
} else {
if (-not (Test-Path "$src\mcp_ssms_broker")) { throw "Cannot find $src\mcp_ssms_broker (run the script from the repository or use -Exe)." }
# --- Python
if (-not $Python) {
  foreach ($c in @(@('py','-3'), @('python'))) { try { $v = & $c[0] $c[1..9] -c "import sys;print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $v) { $Python = $v.Trim(); break } } catch {} }
}
if (-not $Python -or -not (Test-Path $Python)) { throw 'Python 3.10+ not found. Install it or pass -Python.' }
$pv = & $Python -c "import sys;print('%d.%d' % sys.version_info[:2])"
if ([version]$pv -lt [version]'3.10') { throw "Python 3.10+ is required (found $pv)." }
"Python $pv : $Python"

# --- files
New-Item -ItemType Directory -Force $Target | Out-Null
Copy-Item "$src\mcp_ssms_broker" $Target -Recurse -Force
Copy-Item "$src\requirements.txt" $Target -Force
if (-not (Test-Path "$Target\config.json")) {
  $dflt = @("$src\config.json", "$src\config.default.json") | Where-Object { Test-Path $_ } | Select-Object -First 1
  Copy-Item $dflt "$Target\config.json"
  $j = Get-Content "$Target\config.json" -Raw | ConvertFrom-Json; $j.listen.port = $Port
  [IO.File]::WriteAllText("$Target\config.json", ($j | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
  'config.json created (execute: readonly).'
} else { 'config.json exists, leaving it unchanged.' }

# --- venv + packages
if (-not (Test-Path "$Target\.venv\Scripts\python.exe")) { & $Python -m venv "$Target\.venv"; if ($LASTEXITCODE) { throw 'venv creation failed' } }
$vp = "$Target\.venv\Scripts\python.exe"
if ($WheelsDir) { & $vp -m pip install --no-index --find-links $WheelsDir -r "$Target\requirements.txt" } else { & $vp -m pip install -r "$Target\requirements.txt" }
if ($LASTEXITCODE) { throw 'pip install failed' }

$runCmd = "$Target\.venv\Scripts\pythonw.exe"; $runArg = '-m mcp_ssms_broker'
}

# --- copy the install scripts (the tray item 'Install update' runs Update-McpSsms.ps1 from here)
New-Item -ItemType Directory -Force "$Target\install" | Out-Null
Copy-Item "$here\*.ps1" "$Target\install" -Force
# --- keep the extension package next to the broker (the tray item 'Install extension' and Update-McpSsms.ps1 use it)
$vsixSrc = Join-Path (Split-Path -Parent $here) 'dist\SsmsMcp.vsix'
if (Test-Path $vsixSrc) { New-Item -ItemType Directory -Force "$Target\dist" | Out-Null; Copy-Item $vsixSrc "$Target\dist\SsmsMcp.vsix" -Force }

# --- token (stored only in .env)
if (-not (Test-Path "$Target\.env")) {
  $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  $t = [Convert]::ToBase64String($b).TrimEnd('=').Replace('+','-').Replace('/','_')
  [IO.File]::WriteAllText("$Target\.env", "MCP_SSMS_TOKEN=$t`n", (New-Object Text.UTF8Encoding($false)))
  icacls "$Target\.env" /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
  'Token created in .env (do not add it to git).'
} else { '.env exists, token kept.' }

# --- logon task (user's interactive session, no administrator rights)
if (-not $NoTask) {
$act = if ($runArg) { New-ScheduledTaskAction -Execute $runCmd -Argument $runArg -WorkingDirectory $Target } else { New-ScheduledTaskAction -Execute $runCmd -WorkingDirectory $Target }
$trg = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$prn = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'McpSsmsBroker' -Action $act -Trigger $trg -Principal $prn -Settings $set -Force | Out-Null
'Task McpSsmsBroker registered (at logon).'
}

# --- firewall
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$cfg = Get-Content "$Target\config.json" -Raw | ConvertFrom-Json; $Port = [int]$cfg.listen.port
if (-not $AllowFrom) {
  Write-Warning '-AllowFrom was not given: the firewall rule was NOT created. Without it, other machines cannot connect.'
} else {
  $cmd = "New-NetFirewallRule -DisplayName 'MCP SSMS broker (LAN)' -Direction Inbound -Protocol TCP -LocalPort $Port -RemoteAddress '$AllowFrom' -Action Allow -Profile Any"
  if ($isAdmin) { Get-NetFirewallRule -DisplayName 'MCP SSMS broker (LAN)' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; Invoke-Expression $cmd | Out-Null; "Firewall: TCP $Port allowed from $AllowFrom." }
  else { Write-Warning "No administrator rights. Run as administrator:`n  $cmd" }
}

# --- start
if (-not $NoTask) { Stop-ScheduledTask McpSsmsBroker -ErrorAction SilentlyContinue; Start-Sleep 1; Start-ScheduledTask McpSsmsBroker; Start-Sleep 4 }
"`nConnection details:"
Push-Location $Target; if ($Exe) { & $runCmd --info | Out-String | Write-Host } else { & $vp -m mcp_ssms_broker --info }; Pop-Location
"`nToken: broker tray icon > 'Copy connection details' (or: --info --show-token)."
"Next step: .\Install-Vsix.ps1 (SSMS must be closed)."

<#
.SYNOPSIS  Namesti MCP SSMS broker na ta računalnik (venv, config, žeton, požarni zid, opravilo ob prijavi).
.DESCRIPTION
  Zaženi na računalniku, kjer teče SSMS, kot uporabnik, ki dela v SSMS (broker mora teči v njegovi interaktivni seji).
  Požarni zid zahteva skrbniške pravice; brez njih skript izpiše ukaz za ročni zagon.
.PARAMETER Target      Ciljna mapa (privzeto %USERPROFILE%\McpSsmsBroker)
.PARAMETER AllowFrom   Naslovi, ki smejo na broker (RemoteAddress v požarnem zidu), npr. 192.168.1.0/24 ali 192.168.1.20. Obvezno za pravilo v požarnem zidu.
.PARAMETER Port        TCP port brokerja (privzeto 8765)
.PARAMETER Python      Pot do python.exe (privzeto: py -3 / python iz PATH)
.PARAMETER Exe       Namesti samostojni mcp-ssms-broker.exe (brez Pythona); vzame ga iz paketa (exe\) ali iz -ExePath
.PARAMETER ExePath   Pot do mcp-ssms-broker.exe (privzeto exe\ v paketu)
.PARAMETER NoTask      Ne registriraj opravila in ne zaženi brokerja (za preizkus namestitve)
.PARAMETER WheelsDir   Mapa z wheel datotekami za brezspletno namestitev (pip --no-index)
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
  # --- samostojni .exe (brez Pythona)
  if (-not $ExePath) { $ExePath = @("$repo\exe\mcp-ssms-broker.exe", "$here\mcp-ssms-broker.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1 }
  if (-not $ExePath -or -not (Test-Path $ExePath)) { throw 'mcp-ssms-broker.exe ni najden (podaj -ExePath).' }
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
  } else { 'config.json obstaja, ne spreminjam.' }
  $runCmd = "$Target\mcp-ssms-broker.exe"; $runArg = $null
} else {
if (-not (Test-Path "$src\mcp_ssms_broker")) { throw "Ne najdem $src\mcp_ssms_broker (zaženi skript iz repozitorija ali uporabi -Exe)." }
# --- Python
if (-not $Python) {
  foreach ($c in @(@('py','-3'), @('python'))) { try { $v = & $c[0] $c[1..9] -c "import sys;print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $v) { $Python = $v.Trim(); break } } catch {} }
}
if (-not $Python -or -not (Test-Path $Python)) { throw 'Python 3.10+ ni najden. Namesti ga ali podaj -Python.' }
$pv = & $Python -c "import sys;print('%d.%d' % sys.version_info[:2])"
if ([version]$pv -lt [version]'3.10') { throw "Potreben je Python 3.10+ (najden $pv)." }
"Python $pv : $Python"

# --- datoteke
New-Item -ItemType Directory -Force $Target | Out-Null
Copy-Item "$src\mcp_ssms_broker" $Target -Recurse -Force
Copy-Item "$src\requirements.txt" $Target -Force
if (-not (Test-Path "$Target\config.json")) {
  $dflt = @("$src\config.json", "$src\config.default.json") | Where-Object { Test-Path $_ } | Select-Object -First 1
  Copy-Item $dflt "$Target\config.json"
  $j = Get-Content "$Target\config.json" -Raw | ConvertFrom-Json; $j.listen.port = $Port
  [IO.File]::WriteAllText("$Target\config.json", ($j | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
  'config.json ustvarjen (execute: readonly).'
} else { 'config.json obstaja, ne spreminjam.' }

# --- venv + paketi
if (-not (Test-Path "$Target\.venv\Scripts\python.exe")) { & $Python -m venv "$Target\.venv"; if ($LASTEXITCODE) { throw 'venv ni uspel' } }
$vp = "$Target\.venv\Scripts\python.exe"
if ($WheelsDir) { & $vp -m pip install --no-index --find-links $WheelsDir -r "$Target\requirements.txt" } else { & $vp -m pip install -r "$Target\requirements.txt" }
if ($LASTEXITCODE) { throw 'pip install ni uspel' }

$runCmd = "$Target\.venv\Scripts\pythonw.exe"; $runArg = '-m mcp_ssms_broker'
}

# --- žeton (ostane samo v .env)
if (-not (Test-Path "$Target\.env")) {
  $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  $t = [Convert]::ToBase64String($b).TrimEnd('=').Replace('+','-').Replace('/','_')
  [IO.File]::WriteAllText("$Target\.env", "MCP_SSMS_TOKEN=$t`n", (New-Object Text.UTF8Encoding($false)))
  icacls "$Target\.env" /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null
  'Žeton ustvarjen v .env (ne dodajaj v git).'
} else { '.env obstaja, žeton ostane.' }

# --- opravilo ob prijavi (interaktivna seja uporabnika, brez skrbniških pravic)
if (-not $NoTask) {
$act = if ($runArg) { New-ScheduledTaskAction -Execute $runCmd -Argument $runArg -WorkingDirectory $Target } else { New-ScheduledTaskAction -Execute $runCmd -WorkingDirectory $Target }
$trg = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$prn = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'McpSsmsBroker' -Action $act -Trigger $trg -Principal $prn -Settings $set -Force | Out-Null
'Opravilo McpSsmsBroker registrirano (ob prijavi).'
}

# --- požarni zid
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$cfg = Get-Content "$Target\config.json" -Raw | ConvertFrom-Json; $Port = [int]$cfg.listen.port
if (-not $AllowFrom) {
  Write-Warning 'Parameter -AllowFrom ni podan: pravilo v požarnem zidu NI ustvarjeno. Brez njega se z drugega računalnika ni mogoče povezati.'
} else {
  $cmd = "New-NetFirewallRule -DisplayName 'MCP SSMS broker (LAN)' -Direction Inbound -Protocol TCP -LocalPort $Port -RemoteAddress '$AllowFrom' -Action Allow -Profile Any"
  if ($isAdmin) { Get-NetFirewallRule -DisplayName 'MCP SSMS broker (LAN)' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; Invoke-Expression $cmd | Out-Null; "Požarni zid: TCP $Port dovoljen iz $AllowFrom." }
  else { Write-Warning "Ni skrbniških pravic. Kot skrbnik zaženi:`n  $cmd" }
}

# --- zagon
if (-not $NoTask) { Stop-ScheduledTask McpSsmsBroker -ErrorAction SilentlyContinue; Start-Sleep 1; Start-ScheduledTask McpSsmsBroker; Start-Sleep 4 }
"`nPodatki za povezavo:"
Push-Location $Target; if ($Exe) { & $runCmd --info | Out-String | Write-Host } else { & $vp -m mcp_ssms_broker --info }; Pop-Location
"`nŽeton: ikona brokerja v opravilni vrstici > 'Kopiraj podatke za povezavo' (ali: --info --show-token)."
"Naslednji korak: .\Install-Vsix.ps1 (SSMS mora biti zaprt)."

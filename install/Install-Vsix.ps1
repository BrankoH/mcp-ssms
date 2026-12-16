<#
.SYNOPSIS  Namesti razširitev SsmsMcp.vsix v SSMS 22 z namestitvenikom, ki je del SSMS (brez opozorila o združljivosti).
.DESCRIPTION
  VSIX ne odpiraj z dvoklikom: .vsix je povezan z VSLauncher.exe (Visual Studio), ki ponudi napačne ciljne različice in izpiše
  "extensions are not compatible with the selected version of Visual Studio". Ta skript pokliče VSIXInstaller.exe iz mape SSMS.
  SSMS mora biti zaprt (skript ga ne zapira).
.PARAMETER Vsix       Pot do SsmsMcp.vsix (privzeto ..\dist\SsmsMcp.vsix)
.PARAMETER Uninstall  Odstrani razširitev
.NOTES     *16.12.26
#>
[CmdletBinding()]
param(
  [string]$Vsix,
  [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$here = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $Vsix) { $Vsix = Join-Path (Split-Path -Parent $here) 'dist\SsmsMcp.vsix' }
$extId = 'McpSsms.Spike.3f6c0a52-7d1b-4c0e-9a77-5b9b1f6d2c11'

$run = Get-Process -Name Ssms -ErrorAction SilentlyContinue
if ($run) { throw "SSMS teče (pid $($run.Id -join ', ')). Zapri ga in zaženi skript znova." }

$inst = Get-ChildItem "$env:ProgramFiles\Microsoft SQL Server Management Studio 22\*\Common7\IDE\VSIXInstaller.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $inst) { throw 'VSIXInstaller.exe v mapi SSMS 22 ni najden (je SSMS 22 nameščen?).' }
$log = Join-Path $env:TEMP 'McpSsms-vsix-install.log'
if (Test-Path $log) { Remove-Item $log -Force }

if ($Uninstall) { $args = @('/quiet', "/logFile:$log", "/uninstall:$extId") }
else {
  if (-not (Test-Path $Vsix)) { throw "Ne najdem $Vsix. Zgradi ga z vsix\build.ps1 ali ga podaj z -Vsix." }
  $args = @('/quiet', "/logFile:$log", (Resolve-Path $Vsix).Path)
}
"VSIXInstaller: $($inst.FullName)"
$p = Start-Process -FilePath $inst.FullName -ArgumentList $args -Wait -PassThru -WindowStyle Hidden
"Izhodna koda: $($p.ExitCode)"
if (Test-Path $log) { Get-Content $log -Tail 15 }
if ($p.ExitCode -ne 0) { throw "Namestitev ni uspela (koda $($p.ExitCode)); glej $log" }
if (-not $Uninstall) { 'OK. Zaženi SSMS; razširitev se poveže z brokerjem v nekaj sekundah.' } else { 'Odstranjeno.' }

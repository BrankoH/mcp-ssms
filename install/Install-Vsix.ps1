<#
.SYNOPSIS  Installs the SsmsMcp.vsix extension into SSMS 22 using the installer that ships with SSMS (no compatibility warning).
.DESCRIPTION
  Do not open the VSIX by double-clicking: .vsix is associated with VSLauncher.exe (Visual Studio), which offers the wrong target versions and shows
  "extensions are not compatible with the selected version of Visual Studio". This script calls VSIXInstaller.exe from the SSMS folder.
  SSMS must be closed; with -CloseSsms the script closes it gracefully first.
.PARAMETER Vsix       Path to SsmsMcp.vsix (default ..\dist\SsmsMcp.vsix)
.PARAMETER CloseSsms  Gracefully close running SSMS first (CloseMainWindow, waits up to 90 s; never kills; unsaved tabs make SSMS ask the user)
.PARAMETER Uninstall  Remove the extension
.NOTES     *16.12.26
#>
[CmdletBinding()]
param(
  [string]$Vsix,
  [switch]$Uninstall,
  [switch]$CloseSsms
)
$ErrorActionPreference = 'Stop'
$here = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $Vsix) { $Vsix = Join-Path (Split-Path -Parent $here) 'dist\SsmsMcp.vsix' }
$extId = 'McpSsms.Spike.3f6c0a52-7d1b-4c0e-9a77-5b9b1f6d2c11'

if ($CloseSsms) {
  foreach ($p in @(Get-Process -Name Ssms -ErrorAction SilentlyContinue)) { [void]$p.CloseMainWindow() }
  $t0 = Get-Date
  while ((Get-Process -Name Ssms -ErrorAction SilentlyContinue) -and ((Get-Date) - $t0).TotalSeconds -lt 90) { Start-Sleep 2 }
}
$run = Get-Process -Name Ssms -ErrorAction SilentlyContinue
if ($run) { throw "SSMS is running (pid $($run.Id -join ', ')). Close it and run the script again." }

$inst = Get-ChildItem "$env:ProgramFiles\Microsoft SQL Server Management Studio 22\*\Common7\IDE\VSIXInstaller.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $inst) { throw 'VSIXInstaller.exe not found in the SSMS 22 folder (is SSMS 22 installed?).' }
$log = Join-Path $env:TEMP 'McpSsms-vsix-install.log'
if (Test-Path $log) { Remove-Item $log -Force }

if ($Uninstall) { $args = @('/quiet', "/logFile:$log", "/uninstall:$extId") }
else {
  if (-not (Test-Path $Vsix)) { throw "Cannot find $Vsix. Build it with vsix\build.ps1 or pass it with -Vsix." }
  $args = @('/quiet', "/logFile:$log", (Resolve-Path $Vsix).Path)
}
# The installer's own log is noisy (e.g. harmless compatibility-list download errors); it is kept in $log and shown only on failure.
$p = Start-Process -FilePath $inst.FullName -ArgumentList $args -Wait -PassThru -WindowStyle Hidden
if ($p.ExitCode -ne 0) {
  if (Test-Path $log) { Get-Content $log -Tail 30 }
  throw "Installation failed (code $($p.ExitCode)); full log: $log"
}
if (-not $Uninstall) { 'SSMS extension installed. Start SSMS; it connects to the broker within a few seconds.' } else { 'SSMS extension removed.' }
"(installer log: $log)"

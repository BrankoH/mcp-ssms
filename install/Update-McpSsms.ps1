<#
.SYNOPSIS  Updates MCP SSMS (broker + extension) from the latest GitHub release.
.DESCRIPTION
  Downloads McpSsms-<version>.zip from GitHub Releases, verifies its SHA256 (SHA256SUMS.txt from the same release) and runs Install-Broker.ps1 from the package
  (config.json and .env are kept). The extension (VSIX) is installed only if SSMS is not running; otherwise the script prints the command to run later.
  If the broker is up to date but the installed extension differs from the version the broker expects, only the extension is installed
  (from <Target>\dist\SsmsMcp.vsix, or from the release package).
  Nothing is installed unless you run this script; the broker never installs updates by itself.
.PARAMETER Repo    GitHub repository owner/repo (default: update.repo from the installed broker's config.json)
.PARAMETER CloseSsms  Gracefully close running SSMS first (CloseMainWindow, waits up to 90 s; never kills; unsaved tabs make SSMS ask the user)
.PARAMETER Unattended Started by the broker tray: log to <Target>\logs\update.log and remove the one-time task McpSsmsUpdate when done
.PARAMETER Target  Folder of the installed broker (default %USERPROFILE%\McpSsmsBroker)
.PARAMETER Tag     A specific release (e.g. v0.5.0); default: the latest
.PARAMETER Check   Only check whether an update is available
.PARAMETER Force   Install even if the version is the same or older
.NOTES     *16.12.26  ~17.12.26 extension-only update
#>
[CmdletBinding()]
param([string]$Repo, [string]$Target = (Join-Path $env:USERPROFILE 'McpSsmsBroker'), [string]$Tag, [switch]$Check, [switch]$Force, [switch]$CloseSsms, [switch]$Unattended)
$ErrorActionPreference = 'Stop'
if ($Unattended) { New-Item -ItemType Directory -Force "$Target\logs" | Out-Null; Start-Transcript "$Target\logs\update.log" -Append | Out-Null }
try {
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

if (-not $Repo -and (Test-Path "$Target\config.json")) { try { $Repo = (Get-Content "$Target\config.json" -Raw | ConvertFrom-Json).update.repo } catch {} }
if (-not $Repo -or $Repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { throw 'Pass -Repo owner/repo or set update.repo in config.json.' }

if ($CloseSsms) {
  $ss = @(Get-Process -Name Ssms -ErrorAction SilentlyContinue)
  foreach ($p in $ss) { [void]$p.CloseMainWindow() }
  $t0 = Get-Date
  while ((Get-Process -Name Ssms -ErrorAction SilentlyContinue) -and ((Get-Date) - $t0).TotalSeconds -lt 90) { Start-Sleep 2 }
  if (Get-Process -Name Ssms -ErrorAction SilentlyContinue) { Write-Warning 'SSMS did not close (unsaved tabs?). The extension will not be updated.' } else { 'SSMS closed.' }
}
$cur = '0.0.0'; $extExp = $null
$py = "$Target\.venv\Scripts\python.exe"; $isExe = Test-Path "$Target\mcp-ssms-broker.exe"
if ($isExe -or (Test-Path $py)) { Push-Location $Target; try { $o = if ($isExe) { & "$Target\mcp-ssms-broker.exe" --version 2>$null } else { & $py -m mcp_ssms_broker --version 2>$null }; if ($o -match '(\d+\.\d+\.\d+)') { $cur = $Matches[1] }; if ("$o" -match 'extension (\d+\.\d+\.\d+)') { $extExp = $Matches[1] } } finally { Pop-Location } }

# extension installed for this user in SSMS 22 (highest version over the settings hives)
$extId = 'McpSsms.Spike.3f6c0a52-7d1b-4c0e-9a77-5b9b1f6d2c11'; $extInst = $null
foreach ($m in Get-ChildItem "$env:LOCALAPPDATA\Microsoft\SSMS\22.*\Extensions\*\extension.vsixmanifest" -ErrorAction SilentlyContinue) {
  try { $i = ([xml](Get-Content $m.FullName -Raw)).PackageManifest.Metadata.Identity; if ($i.Id -eq $extId -and (-not $extInst -or [version]$i.Version -gt [version]$extInst)) { $extInst = $i.Version } } catch {}
}
$extOld = $extExp -and ($extInst -ne $extExp)
if ($extExp) { "Extension: installed $(if ($extInst) { $extInst } else { '(none)' }) · expected by the broker $extExp" }
function Install-Extension([string]$vsix, [string]$script) {
  if (Get-Process -Name Ssms -ErrorAction SilentlyContinue) { Write-Warning "SSMS is running: the extension was not updated. Close SSMS and run:`n  & '$Target\install\Install-Vsix.ps1'" }
  else { & $script -Vsix $vsix }
}
$localVsix = "$Target\dist\SsmsMcp.vsix"
$localIv = if (Test-Path "$Target\install\Install-Vsix.ps1") { "$Target\install\Install-Vsix.ps1" } else { Join-Path $PSScriptRoot 'Install-Vsix.ps1' }
# The local package belongs to the installed broker, so it is always the expected version: fix the extension first (works offline too).
if ($extOld -and -not $Check -and (Test-Path $localVsix)) {
  'Installing the expected extension from the local package ...'
  Install-Extension $localVsix $localIv
  $extOld = $false
}

$api = if ($Tag) { "https://api.github.com/repos/$Repo/releases/tags/$Tag" } else { "https://api.github.com/repos/$Repo/releases/latest" }
$rel = Invoke-RestMethod -Uri $api -Headers @{ 'User-Agent' = 'mcp-ssms-update'; Accept = 'application/vnd.github+json' }
$latest = ($rel.tag_name -replace '^[vV]', '')
"Installed: $cur · release: $latest ($($rel.html_url))"
$newer = [version]($latest -replace '-.*$', '') -gt [version]$cur
if (-not $newer -and -not $Force) {
  if (-not $extOld) { 'No update needed.'; return }
  'The broker is up to date, but the SSMS extension is not the expected version.'
  if ($Check) { 'Run the script without -Check to install the extension.'; return }
  'Downloading the release package for the extension ...'
}
if ($Check) { if ($newer) { 'A newer release is available. Run the script without -Check.' }; return }

$zipAsset = $rel.assets | Where-Object { $_.name -like 'McpSsms-*.zip' } | Select-Object -First 1
$sumAsset = $rel.assets | Where-Object { $_.name -eq 'SHA256SUMS.txt' } | Select-Object -First 1
if (-not $zipAsset -or -not $sumAsset) { throw 'The release has no McpSsms-*.zip and SHA256SUMS.txt.' }
$tmp = Join-Path $env:TEMP ("McpSsmsUpdate-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$zip = Join-Path $tmp $zipAsset.name
Invoke-WebRequest -Uri $zipAsset.browser_download_url -OutFile $zip -Headers @{ 'User-Agent' = 'mcp-ssms-update' }
Invoke-WebRequest -Uri $sumAsset.browser_download_url -OutFile "$tmp\SHA256SUMS.txt" -Headers @{ 'User-Agent' = 'mcp-ssms-update' }
$want = (Get-Content "$tmp\SHA256SUMS.txt" | Where-Object { $_ -match [regex]::Escape($zipAsset.name) } | ForEach-Object { ($_ -split '\s+')[0] } | Select-Object -First 1)
$have = (Get-FileHash $zip -Algorithm SHA256).Hash
if (-not $want -or $want.ToLower() -ne $have.ToLower()) { throw "SHA256 mismatch (expected $want, got $have). Installation aborted." }
'SHA256 OK.'
$dir = Join-Path $tmp 'pkg'
Expand-Archive $zip $dir
$root = if (Test-Path "$dir\install\Install-Broker.ps1") { $dir } else { (Get-ChildItem $dir -Directory | Select-Object -First 1).FullName }
if ($isExe) { & "$root\install\Install-Broker.ps1" -Target $Target -Exe } else { & "$root\install\Install-Broker.ps1" -Target $Target }
Install-Extension "$root\dist\SsmsMcp.vsix" "$root\install\Install-Vsix.ps1"
Set-Location $env:TEMP; Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
"Updated to $latest."

} finally {
  if ($Unattended) { Stop-Transcript | Out-Null; Unregister-ScheduledTask -TaskName McpSsmsUpdate -Confirm:$false -ErrorAction SilentlyContinue }
}

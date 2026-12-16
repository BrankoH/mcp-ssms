<#
.SYNOPSIS  One-step installer: downloads the latest MCP SSMS release from GitHub, verifies it and installs broker + SSMS extension.
.DESCRIPTION
  Run as the user who works in SSMS (the broker runs in that user's interactive session). SSMS 22 must be installed.
  Steps: download McpSsms-*.zip + SHA256SUMS.txt from the latest release, verify SHA256, run install\Install-Broker.ps1
  (standalone exe by default, no Python needed) and install\Install-Vsix.ps1 (only when SSMS is closed; it is never killed).
.PARAMETER AllowFrom  Addresses allowed to reach the broker (firewall rule; needs an elevated shell), e.g. 192.168.1.0/24
.PARAMETER UsePython  Install the Python broker (venv, needs Python 3.10+ and internet) instead of the standalone exe
.PARAMETER Target     Install folder (default %USERPROFILE%\McpSsmsBroker)
.PARAMETER Repo       GitHub owner/repo (default BrankoH/mcp-ssms)
.PARAMETER Tag        A specific release tag instead of the latest, e.g. v0.4.1
.PARAMETER SkipVsix   Do not install the SSMS extension
.PARAMETER NoTask     Do not register the scheduled task / do not start the broker
.EXAMPLE   .\Install-McpSsms.ps1 -AllowFrom 192.168.1.0/24
.NOTES     *16.12.26
#>
[CmdletBinding()]
param([string]$AllowFrom, [switch]$UsePython, [string]$Target = (Join-Path $env:USERPROFILE 'McpSsmsBroker'),
      [string]$Repo = 'BrankoH/mcp-ssms', [string]$Tag, [switch]$SkipVsix, [switch]$NoTask)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
if ($Repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { throw 'Invalid -Repo (expected owner/repo).' }
$ua = @{ 'User-Agent' = 'mcp-ssms-install' }

$api = if ($Tag) { "https://api.github.com/repos/$Repo/releases/tags/$Tag" } else { "https://api.github.com/repos/$Repo/releases/latest" }
$rel = Invoke-RestMethod -Uri $api -Headers ($ua + @{ Accept = 'application/vnd.github+json' })
"Release: $($rel.tag_name) ($($rel.html_url))"
$zipAsset = $rel.assets | Where-Object { $_.name -like 'McpSsms-*.zip' } | Select-Object -First 1
$sumAsset = $rel.assets | Where-Object { $_.name -eq 'SHA256SUMS.txt' } | Select-Object -First 1
if (-not $zipAsset -or -not $sumAsset) { throw 'The release has no McpSsms-*.zip and SHA256SUMS.txt.' }

$tmp = Join-Path $env:TEMP ('McpSsmsInstall-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$zip = Join-Path $tmp $zipAsset.name
Invoke-WebRequest -Uri $zipAsset.browser_download_url -OutFile $zip -Headers $ua
Invoke-WebRequest -Uri $sumAsset.browser_download_url -OutFile "$tmp\SHA256SUMS.txt" -Headers $ua
$want = Get-Content "$tmp\SHA256SUMS.txt" | Where-Object { $_ -match [regex]::Escape($zipAsset.name) } | ForEach-Object { ($_ -split '\s+')[0] } | Select-Object -First 1
$have = (Get-FileHash $zip -Algorithm SHA256).Hash
if (-not $want -or $want.ToLower() -ne $have.ToLower()) { throw "SHA256 mismatch (expected $want, got $have). Installation aborted." }
'SHA256 OK.'
Expand-Archive $zip "$tmp\pkg"
$root = if (Test-Path "$tmp\pkg\install\Install-Broker.ps1") { "$tmp\pkg" } else { (Get-ChildItem "$tmp\pkg" -Directory | Select-Object -First 1).FullName }

$a = @{ Target = $Target }
if (-not $UsePython) { $a.Exe = $true }
if ($AllowFrom) { $a.AllowFrom = $AllowFrom }
if ($NoTask) { $a.NoTask = $true }
& "$root\install\Install-Broker.ps1" @a

if (-not $SkipVsix) {
  if (Get-Process -Name Ssms -ErrorAction SilentlyContinue) {
    Write-Warning "SSMS is running, so the extension was not installed. Close SSMS and run:`n  & '$root\install\Install-Vsix.ps1'"
    "The downloaded package stays in $root"
    return
  }
  & "$root\install\Install-Vsix.ps1"
}
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
"`nDone. Start SSMS; then use the tray icon > 'Copy connection details'."

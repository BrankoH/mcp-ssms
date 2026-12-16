<#
.SYNOPSIS  Posodobi MCP SSMS (broker + razširitev) iz zadnje izdaje na GitHubu.
.DESCRIPTION
  Prenese McpSsms-<verzija>.zip iz GitHub Releases, preveri SHA256 (SHA256SUMS.txt iz iste izdaje) in zažene Install-Broker.ps1 iz paketa
  (config.json in .env ostaneta). Razširitev (VSIX) se namesti samo, če SSMS ne teče; sicer skript izpiše ukaz za pozneje.
  Nič se ne nameša brez tvojega zagona skripta; broker sam nikoli ne nameša posodobitev.
.PARAMETER Repo    GitHub repozitorij owner/repo (privzeto iz update.repo v config.json nameščenega brokerja)
.PARAMETER Target  Mapa nameščenega brokerja (privzeto %USERPROFILE%\McpSsmsBroker)
.PARAMETER Tag     Določena izdaja (npr. v0.5.0); privzeto zadnja
.PARAMETER Check   Samo preveri, ali je posodobitev na voljo
.PARAMETER Force   Namesti tudi, če je različica enaka ali starejša
.NOTES     *16.12.26
#>
[CmdletBinding()]
param([string]$Repo, [string]$Target = (Join-Path $env:USERPROFILE 'McpSsmsBroker'), [string]$Tag, [switch]$Check, [switch]$Force)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

if (-not $Repo -and (Test-Path "$Target\config.json")) { try { $Repo = (Get-Content "$Target\config.json" -Raw | ConvertFrom-Json).update.repo } catch {} }
if (-not $Repo -or $Repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') { throw 'Podaj -Repo owner/repo ali nastavi update.repo v config.json.' }

$cur = '0.0.0'
$py = "$Target\.venv\Scripts\python.exe"; $isExe = Test-Path "$Target\mcp-ssms-broker.exe"
if ($isExe -or (Test-Path $py)) { Push-Location $Target; try { $o = if ($isExe) { & "$Target\mcp-ssms-broker.exe" --version 2>$null } else { & $py -m mcp_ssms_broker --version 2>$null }; if ($o -match '(\d+\.\d+\.\d+)') { $cur = $Matches[1] } } finally { Pop-Location } }

$api = if ($Tag) { "https://api.github.com/repos/$Repo/releases/tags/$Tag" } else { "https://api.github.com/repos/$Repo/releases/latest" }
$rel = Invoke-RestMethod -Uri $api -Headers @{ 'User-Agent' = 'mcp-ssms-update'; Accept = 'application/vnd.github+json' }
$latest = ($rel.tag_name -replace '^[vV]', '')
"Nameščeno: $cur · izdaja: $latest ($($rel.html_url))"
$newer = [version]($latest -replace '-.*$', '') -gt [version]$cur
if (-not $newer -and -not $Force) { 'Posodobitev ni potrebna.'; return }
if ($Check) { if ($newer) { 'Na voljo je novejša izdaja. Zaženi skript brez -Check.' }; return }

$zipAsset = $rel.assets | Where-Object { $_.name -like 'McpSsms-*.zip' } | Select-Object -First 1
$sumAsset = $rel.assets | Where-Object { $_.name -eq 'SHA256SUMS.txt' } | Select-Object -First 1
if (-not $zipAsset -or -not $sumAsset) { throw 'Izdaja nima McpSsms-*.zip in SHA256SUMS.txt.' }
$tmp = Join-Path $env:TEMP ("McpSsmsUpdate-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$zip = Join-Path $tmp $zipAsset.name
Invoke-WebRequest -Uri $zipAsset.browser_download_url -OutFile $zip -Headers @{ 'User-Agent' = 'mcp-ssms-update' }
Invoke-WebRequest -Uri $sumAsset.browser_download_url -OutFile "$tmp\SHA256SUMS.txt" -Headers @{ 'User-Agent' = 'mcp-ssms-update' }
$want = (Get-Content "$tmp\SHA256SUMS.txt" | Where-Object { $_ -match [regex]::Escape($zipAsset.name) } | ForEach-Object { ($_ -split '\s+')[0] } | Select-Object -First 1)
$have = (Get-FileHash $zip -Algorithm SHA256).Hash
if (-not $want -or $want.ToLower() -ne $have.ToLower()) { throw "SHA256 se ne ujema (pričakovano $want, dobljeno $have). Namestitev prekinjena." }
'SHA256 v redu.'
$dir = Join-Path $tmp 'pkg'
Expand-Archive $zip $dir
$root = if (Test-Path "$dir\install\Install-Broker.ps1") { $dir } else { (Get-ChildItem $dir -Directory | Select-Object -First 1).FullName }
if ($isExe) { & "$root\install\Install-Broker.ps1" -Target $Target -Exe } else { & "$root\install\Install-Broker.ps1" -Target $Target }
if (Get-Process -Name Ssms -ErrorAction SilentlyContinue) {
  Write-Warning "SSMS teče: razširitev ni posodobljena. Zapri SSMS in zaženi:`n  & '$root\install\Install-Vsix.ps1'"
  "Paket ostane v $root"
} else {
  & "$root\install\Install-Vsix.ps1"
  Remove-Item $tmp -Recurse -Force
}
"Posodobljeno na $latest."

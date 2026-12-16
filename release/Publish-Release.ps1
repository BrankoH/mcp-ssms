<#
.SYNOPSIS  Objavi paket iz release\out kot GitHub Release (potrebuje gh in prijavo: gh auth login).
.DESCRIPTION  Ustvari oznako v<verzija> in izdajo z McpSsms-<verzija>.zip, SsmsMcp.vsix, SHA256SUMS.txt. Vprašaj za potrditev, razen z -Yes.
.NOTES     *16.12.26
#>
[CmdletBinding()]
param([string]$Notes = '', [switch]$Draft, [switch]$Yes)
$ErrorActionPreference = 'Stop'
$repoDir = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot 'out'
$zip = Get-ChildItem $out -Filter 'McpSsms-*.zip' | Select-Object -First 1
if (-not $zip) { throw 'Najprej zaženi Build-Release.ps1.' }
$ver = ($zip.BaseName -replace '^McpSsms-', '')
$tag = "v$ver"
if (-not $Yes) { $a = Read-Host "Objavim izdajo $tag na GitHub (repo iz 'git remote')? [d/N]"; if ($a -ne 'd') { return } }
$args = @('release', 'create', $tag, $zip.FullName, "$out\SsmsMcp.vsix", "$out\SHA256SUMS.txt", $(if (Test-Path "$out\mcp-ssms-broker.exe") { "$out\mcp-ssms-broker.exe" }), '--title', "MCP SSMS $ver", '--notes', $(if ($Notes) { $Notes } else { "MCP SSMS $ver. Namestitev: INSTALL.md v paketu." }))
if ($Draft) { $args += '--draft' }
Push-Location $repoDir; try { & gh @args } finally { Pop-Location }

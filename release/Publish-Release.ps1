<#
.SYNOPSIS  Publish the package from release\out as a GitHub Release (requires gh and a login: gh auth login).
.DESCRIPTION  Creates the tag v<version> and a release with McpSsms-<version>.zip, SsmsMcp.vsix, SHA256SUMS.txt. Asks for confirmation unless -Yes is given.
.NOTES     *16.12.26
#>
[CmdletBinding()]
param([string]$Notes = '', [switch]$Draft, [switch]$Yes)
$ErrorActionPreference = 'Stop'
$repoDir = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot 'out'
$zip = Get-ChildItem $out -Filter 'McpSsms-*.zip' | Select-Object -First 1
if (-not $zip) { throw 'Run Build-Release.ps1 first.' }
$ver = ($zip.BaseName -replace '^McpSsms-', '')
$tag = "v$ver"
if (-not $Yes) { $a = Read-Host "Publish release $tag to GitHub (repo from 'git remote')? [y/N]"; if ($a -ne 'y') { return } }
$args = @('release', 'create', $tag, $zip.FullName, "$out\SsmsMcp.vsix", "$out\SHA256SUMS.txt", $(if (Test-Path "$out\mcp-ssms-broker.exe") { "$out\mcp-ssms-broker.exe" }), '--title', "MCP SSMS $ver", '--notes', $(if ($Notes) { $Notes } else { "MCP SSMS $ver. Installation: see INSTALL.md in the package." }))
if ($Draft) { $args += '--draft' }
Push-Location $repoDir; try { & gh @args } finally { Pop-Location }

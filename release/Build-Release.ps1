<#
.SYNOPSIS  Builds the installation package release\out\McpSsms-<version>.zip + SHA256SUMS.txt.
.DESCRIPTION
  The broker version is in broker\mcp_ssms_broker\__init__.py (__version__). The VSIX is taken from vsix\out\SsmsMcp.vsix (after vsix\build.ps1), dist\SsmsMcp.vsix
  or -Vsix. Package: broker\ (without .venv, logs, .env, config.json), install\, dist\SsmsMcp.vsix, INSTALL.md, README.md.
.NOTES     *16.12.26
#>
[CmdletBinding()]
param([string]$Vsix, [switch]$SkipExe)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$ver = (Select-String -Path "$repo\broker\mcp_ssms_broker\__init__.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if (-not $Vsix) { $Vsix = @("$repo\vsix\out\SsmsMcp.vsix", "$repo\dist\SsmsMcp.vsix") | Where-Object { Test-Path $_ } | Select-Object -First 1 }
if (-not $Vsix -or -not (Test-Path $Vsix)) { throw 'SsmsMcp.vsix not found: build it with vsix\build.ps1 (on a machine with SSMS 22) or pass -Vsix.' }

# standalone .exe (PyInstaller; needs broker\.venv with the dependencies installed)
$exe = $null
if (-not $SkipExe) {
  $vp = "$repo\broker\.venv\Scripts\python.exe"
  if (-not (Test-Path $vp)) { throw 'broker\.venv does not exist (or use -SkipExe).' }
  & $vp -m pip install -q pyinstaller; if ($LASTEXITCODE) { throw 'pip install pyinstaller failed' }
  $bd = Join-Path ([IO.Path]::GetTempPath()) "mcpssms-pyi-$ver"; if (Test-Path $bd) { Remove-Item $bd -Recurse -Force }
  Push-Location "$repo\broker"
  try { & $vp -m PyInstaller --noconfirm --onefile --windowed --name mcp-ssms-broker --distpath "$bd\dist" --workpath "$bd\work" --specpath $bd --copy-metadata mcp --collect-submodules uvicorn --collect-submodules mcp.server --collect-submodules mcp.shared --collect-submodules mcp.types --hidden-import pystray._win32 --hidden-import mcp_ssms_broker.tools run_broker.py } finally { Pop-Location }
  $exe = "$bd\dist\mcp-ssms-broker.exe"
  if (-not (Test-Path $exe)) { throw 'PyInstaller did not produce the exe.' }
}

$out = Join-Path $PSScriptRoot 'out'; $stage = Join-Path $out "stage\McpSsms-$ver"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory "$stage\dist" | Out-Null
robocopy "$repo\broker" "$stage\broker" /E /XD .venv logs __pycache__ tab-backups /XF .env config.json *.pyc /NFL /NDL /NJH /NJS | Out-Null
Copy-Item "$repo\install" "$stage\install" -Recurse
Copy-Item $Vsix "$stage\dist\SsmsMcp.vsix"
if ($exe) { New-Item -ItemType Directory "$stage\exe" | Out-Null; Copy-Item $exe "$stage\exe\mcp-ssms-broker.exe" }
Copy-Item "$repo\LICENSE" $stage -ErrorAction SilentlyContinue
Copy-Item "$repo\INSTALL.md", "$repo\README.md" $stage
Copy-Item "$repo\broker\config.json" "$stage\broker\config.default.json" -ErrorAction SilentlyContinue
Set-Content "$stage\VERSION" $ver -Encoding ASCII
$zip = Join-Path $out "McpSsms-$ver.zip"
Compress-Archive -Path "$stage" -DestinationPath $zip
$h = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
$vh = (Get-FileHash $Vsix -Algorithm SHA256).Hash.ToLower()
$sums = @("$h  McpSsms-$ver.zip", "$vh  SsmsMcp.vsix")
if ($exe) { Copy-Item $exe "$out\mcp-ssms-broker.exe"; $sums += "$((Get-FileHash $exe -Algorithm SHA256).Hash.ToLower())  mcp-ssms-broker.exe" }
Set-Content "$out\SHA256SUMS.txt" $sums -Encoding ASCII
Copy-Item $Vsix "$out\SsmsMcp.vsix"
"Package: $zip"
Get-Content "$out\SHA256SUMS.txt"

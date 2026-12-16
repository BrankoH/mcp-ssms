<#
.SYNOPSIS  Builds SsmsMcp.vsix (persistent client) without NuGet; references taken directly from SSMS 22.
.NOTES     *16.12.26 | Run on a machine with SSMS 22 and VS Build Tools: .\build.ps1
#>
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$ide  = 'C:\Program Files\Microsoft SQL Server Management Studio 22\Release\Common7\IDE'
$csc  = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\Roslyn\csc.exe'
$fx   = 'C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.7.2'
$out  = Join-Path $here 'out'; if (Test-Path $out) { Remove-Item $out -Recurse -Force }; New-Item -ItemType Directory $out | Out-Null
$refs = @()
$names = 'Microsoft.VisualStudio.CoreUtility','Microsoft.VisualStudio.Text.Data','Microsoft.VisualStudio.Text.UI','Microsoft.VisualStudio.Text.UI.Wpf','Microsoft.VisualStudio.Text.Logic',
         'Microsoft.VisualStudio.Shell.15.0','Microsoft.VisualStudio.Shell.Framework','Microsoft.VisualStudio.Threading','Microsoft.VisualStudio.Validation',
         'Microsoft.VisualStudio.Shell.Interop','Microsoft.VisualStudio.Shell.Interop.8.0','Microsoft.VisualStudio.OLE.Interop','Microsoft.VisualStudio.Utilities'
foreach ($n in $names) {
  $f = Get-ChildItem $ide -Recurse -Filter "$n.dll" -ErrorAction SilentlyContinue | Sort-Object @{Expression={ try { [Reflection.AssemblyName]::GetAssemblyName($_.FullName).Version } catch { [version]'0.0.0.0' } };Descending=$true}, @{Expression={ $_.FullName -notmatch 'CommonExtensions\\Microsoft\\Editor' }} | Select-Object -First 1
  if (-not $f) { Write-Warning "Missing $n.dll (skipped)"; continue }; $refs += "/r:`"$($f.FullName)`""
}
$refs += "/r:`"$fx\Facades\netstandard.dll`""; $refs += "/r:`"$fx\Facades\System.Runtime.dll`""
foreach ($n in 'System','System.Core','System.Data','System.ComponentModel.Composition','System.Windows.Forms','System.Drawing','System.Web.Extensions','Microsoft.CSharp','Microsoft.VisualBasic','PresentationFramework','PresentationCore','WindowsBase','System.Xaml') { $refs += "/r:`"$fx\$n.dll`"" }
$src = Get-ChildItem (Join-Path $here 'src') -Filter *.cs | ForEach-Object { $_.FullName }
& $csc /nologo /target:library /langversion:latest /optimize+ /out:"$out\SsmsMcp.dll" $refs $src
if ($LASTEXITCODE -ne 0) { throw "csc error ($LASTEXITCODE)" }
$stage = Join-Path $out 'stage'; New-Item -ItemType Directory $stage | Out-Null
Copy-Item "$out\SsmsMcp.dll", (Join-Path $here 'extension.vsixmanifest'), (Join-Path $here 'SsmsMcp.pkgdef') $stage
$ct = '<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="vsixmanifest" ContentType="text/xml" /><Default Extension="pkgdef" ContentType="text/plain" /><Default Extension="dll" ContentType="application/octet-stream" /></Types>'
[IO.File]::WriteAllText("$stage\[Content_Types].xml", $ct, (New-Object Text.UTF8Encoding($false)))
$zip = "$out\SsmsMcp.zip"; Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($stage, $zip)
Move-Item $zip "$out\SsmsMcp.vsix"
"OK: $out\SsmsMcp.vsix ($((Get-Item "$out\SsmsMcp.vsix").Length) B)"

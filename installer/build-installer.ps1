param(
    [string]$InnoCompiler = ""
)

$ErrorActionPreference = "Stop"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not $InnoCompiler) {
    $candidates = @()
    if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe" }
    if (${env:ProgramFiles(x86)}) { $candidates += Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe" }
    if ($env:ProgramFiles) { $candidates += Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe" }
    $InnoCompiler = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

if (-not $InnoCompiler -or -not (Test-Path $InnoCompiler)) {
    throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php and rerun."
}

$script = Join-Path $here "sugarScraper.iss"
Write-Host "Compiling $script"
& $InnoCompiler $script
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

$setup = Join-Path $here "output\sugarScraper-Setup.exe"
if (-not (Test-Path $setup)) { throw "Installer was not created." }
$size = (Get-Item $setup).Length / 1MB
Write-Host ("Built {0} ({1:N1} MB)" -f $setup, $size)

# sugarScraper update diagnostics (Windows PowerShell 5.1+).
# Gathers versions, install layout, and every update log into one report on the Desktop.
# Run debug-update.bat (it downloads this script if needed) or:
#   powershell -NoProfile -ExecutionPolicy Bypass -File debug-update.ps1

$ErrorActionPreference = "Continue"
$lines = New-Object System.Collections.Generic.List[string]

function Add-Line([string]$text) {
    $lines.Add($text) | Out-Null
    Write-Host $text
}

function Add-Section([string]$title) {
    Add-Line ""
    Add-Line ("=" * 70)
    Add-Line $title
    Add-Line ("=" * 70)
}

function Dump-File([string]$path, [string]$label) {
    Add-Line ""
    Add-Line ("--- {0}: {1} ---" -f $label, $path)
    if (Test-Path $path) {
        try {
            $item = Get-Item $path
            Add-Line ("mtime: {0}  size: {1}" -f $item.LastWriteTime.ToString("o"), $item.Length)
            Get-Content -Path $path -Tail 500 | ForEach-Object { Add-Line $_ }
        } catch {
            Add-Line ("read error: " + $_.Exception.Message)
        }
    } else {
        Add-Line "MISSING"
    }
}

Add-Section "Sugar Scraper update diagnostics"
Add-Line ("generated: " + (Get-Date -Format o))
Add-Line ("computer: " + $env:COMPUTERNAME + "  user: " + $env:USERNAME)
try {
    $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
    Add-Line ("os: " + $os.Caption + " " + $os.Version)
} catch {
    Add-Line ("os: " + [Environment]::OSVersion.VersionString)
}
Add-Line ("powershell: " + $PSVersionTable.PSVersion.ToString())
Add-Line ("architecture: " + $env:PROCESSOR_ARCHITECTURE)
Add-Line ("temp: " + $env:TEMP)

Add-Section "Install layout"
$candidates = New-Object System.Collections.Generic.List[string]
$regKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{6B0F7E2A-4F1C-4D3B-9A6E-2C8D5B1E7F90}_is1"
try {
    $regInfo = Get-ItemProperty -Path $regKey -ErrorAction Stop
    if ($regInfo.InstallLocation) { $candidates.Add([string]$regInfo.InstallLocation) }
} catch {}
$candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\sugarScraper"))
$candidates.Add((Join-Path $env:USERPROFILE "sugarScraper"))
$candidates.Add("C:\Program Files\sugarScraper")
$candidates.Add("C:\Program Files (x86)\sugarScraper")
if ($PSCommandPath) {
    $here = Split-Path -Parent $PSCommandPath
    $candidates.Add((Split-Path -Parent $here))
}
try {
    Get-Process -Name "sugar-gui","python","pythonw" -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Path -and $_.Path -like "*sugarScraper*") {
            $candidates.Add((Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $_.Path))))
        }
    }
} catch {}

$appDir = ""
foreach ($candidate in $candidates) {
    if (-not $candidate) { continue }
    $venv = Join-Path $candidate "venv\Scripts\python.exe"
    $app = Join-Path $candidate "app\sugarscraper"
    if ((Test-Path $venv) -or (Test-Path $app)) {
        $appDir = $candidate
        break
    }
}
if (-not $appDir) {
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { $appDir = $candidate; break }
    }
}
if (-not $appDir) { $appDir = Join-Path $env:LOCALAPPDATA "Programs\sugarScraper" }

Add-Line ("install dir: " + $appDir)
Add-Line ("exists: " + (Test-Path $appDir))
Add-Line "candidates examined:"
foreach ($candidate in $candidates) {
    if (-not $candidate) { continue }
    $venv = Join-Path $candidate "venv\Scripts\python.exe"
    $app = Join-Path $candidate "app\sugarscraper"
    Add-Line ("  " + $candidate + "  exists=" + (Test-Path $candidate) + " venv=" + (Test-Path $venv) + " app=" + (Test-Path $app))
}

$venvPy = Join-Path $appDir "venv\Scripts\python.exe"
$guiExe = Join-Path $appDir "venv\Scripts\sugar-gui.exe"
Add-Line ("venv python: " + $venvPy + "  exists=" + (Test-Path $venvPy))
Add-Line ("sugar-gui: " + $guiExe + "  exists=" + (Test-Path $guiExe))

if (Test-Path $appDir) {
    try {
        Get-ChildItem -Path $appDir | Select-Object Name, Length, LastWriteTime | ForEach-Object {
            Add-Line ("  " + $_.Name + "  " + $_.Length + " bytes  " + $_.LastWriteTime.ToString("o"))
        }
    } catch {
        Add-Line ("  listing error: " + $_.Exception.Message)
    }
}

Add-Section "Versions"
if (Test-Path $venvPy) {
    try {
        & $venvPy -c "import sys, sugarscraper; print('runtime', sys.version.split()[0]); print('executable', sys.executable); print('module_file', sugarscraper.__file__); print('module_version', sugarscraper.__version__)" 2>&1 | ForEach-Object { Add-Line ("  " + $_) }
    } catch {
        Add-Line ("  module check error: " + $_.Exception.Message)
    }
    try {
        & $venvPy -m pip show sugarscraper 2>&1 | ForEach-Object { Add-Line ("  " + $_) }
        & $venvPy -m pip --version 2>&1 | ForEach-Object { Add-Line ("  " + $_) }
    } catch {
        Add-Line ("  pip error: " + $_.Exception.Message)
    }
}

$appInit = Join-Path $appDir "app\sugarscraper\__init__.py"
Add-Line ("app source __init__: " + $appInit + "  exists=" + (Test-Path $appInit))
if (Test-Path $appInit) {
    Select-String -Path $appInit -Pattern "__version__" | Select-Object -First 1 | ForEach-Object {
        Add-Line ("  " + $_.Line.Trim())
    }
}

foreach ($name in @("setup-ok.txt", "runtime-version.txt")) {
    $p = Join-Path $appDir $name
    if (Test-Path $p) {
        Add-Line ($name + ": " + ((Get-Content -Path $p -Raw).Trim()))
    } else {
        Add-Line ($name + ": MISSING")
    }
}

Add-Section "Latest GitHub release"
try {
    $headers = @{ "User-Agent" = "sugarScraper-diagnostics"; "Accept" = "application/vnd.github+json" }
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/lem0nbleach/sugar-scraper/releases/latest" -Headers $headers -TimeoutSec 20
    Add-Line ("tag: " + $rel.tag_name)
    $asset = $rel.assets | Where-Object { $_.name -eq "sugarScraper-Setup.exe" } | Select-Object -First 1
    if ($asset) {
        Add-Line ("asset: " + $asset.name + "  " + $asset.size + " bytes")
        Add-Line ("url: " + $asset.browser_download_url)
    } else {
        Add-Line "asset: MISSING"
    }
} catch {
    Add-Line ("release check failed: " + $_.Exception.Message)
}

Add-Section "Running Sugar Scraper processes"
try {
    Get-Process | Where-Object { $_.Path -and $_.Path.ToLower().StartsWith($appDir.ToLower()) } | ForEach-Object {
        Add-Line ("  pid " + $_.Id + "  " + $_.ProcessName + "  " + $_.Path)
    }
} catch {
    Add-Line ("  process check error: " + $_.Exception.Message)
}

Add-Section "Update logs"
Dump-File (Join-Path $env:TEMP "sugarScraper-update-launch.log") "python launch log"
Dump-File (Join-Path $env:TEMP "sugarScraper-update.log") "powershell helper log"
Dump-File (Join-Path $appDir "setup.log") "setup-env transcript"

$setupLogs = @()
try {
    $setupLogs = Get-ChildItem -Path $env:TEMP -Filter "Setup Log*.txt" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
} catch {}
if ($setupLogs.Count -gt 0) {
    Dump-File $setupLogs[0].FullName "newest Inno Setup log"
} else {
    Add-Line ""
    Add-Line "--- newest Inno Setup log ---"
    Add-Line "MISSING"
}

$helpers = @()
try {
    $helpers = Get-ChildItem -Path $env:TEMP -Filter "sugarScraper-update-*.ps1" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
} catch {}
Add-Section "Generated helper scripts"
Add-Line ("count: " + $helpers.Count)
foreach ($h in $helpers) {
    Add-Line ("  " + $h.FullName + "  mtime=" + $h.LastWriteTime.ToString("o"))
}
if ($helpers.Count -gt 0) {
    Dump-File $helpers[0].FullName "newest helper script"
}

Add-Section "Downloaded installers in TEMP"
$installers = @()
try {
    $installers = Get-ChildItem -Path $env:TEMP -Filter "sugarScraper-*-Setup.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
} catch {}
Add-Line ("count: " + $installers.Count)
foreach ($item in $installers) {
    Add-Line ("  " + $item.Name + "  " + $item.Length + " bytes  " + $item.LastWriteTime.ToString("o"))
}

Add-Section "Report"
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not (Test-Path $desktop)) { $desktop = $env:TEMP }
$reportPath = Join-Path $desktop "sugarScraper-update-report.txt"
try {
    [string]::Join("`r`n", $lines) | Set-Content -Path $reportPath -Encoding UTF8
    Write-Host ""
    Write-Host ("Report saved to: " + $reportPath)
    Start-Process -FilePath notepad.exe -ArgumentList ('"' + $reportPath + '"')
} catch {
    Write-Host ("Could not write report: " + $_.Exception.Message)
    Write-Host "Copy the text above when asking for help."
}

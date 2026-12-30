param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [string]$AppVersion = ""
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$logPath = Join-Path $AppDir "setup.log"
try { Start-Transcript -Path $logPath -Force | Out-Null } catch { }

try {
    $appSource = Join-Path $AppDir "app"
    $venv = Join-Path $AppDir "venv"
    $pythonDir = Join-Path $AppDir "python"
    $cacheDir = Join-Path $AppDir "cache"
    $marker = Join-Path $AppDir "setup-ok.txt"
    $runtimeMarker = Join-Path $AppDir "runtime-version.txt"

    $pythonVersion = "3.12.8"
    $python = Join-Path $pythonDir "python.exe"
    $venvPython = Join-Path $venv "Scripts\python.exe"

    if (Test-Path $marker) { Remove-Item -Force $marker }

    $installedRuntime = ""
    if (Test-Path $runtimeMarker) {
        $rawRuntime = Get-Content $runtimeMarker -Raw
        if ($null -ne $rawRuntime) {
            $installedRuntime = $rawRuntime.Trim()
        }
    }
    $runtimeReady = $false
    if ((Test-Path $python) -and (Test-Path $venvPython)) {
        if ($installedRuntime -eq $pythonVersion) {
            $runtimeReady = $true
        } else {
            try {
                $detectedRuntime = (& $python -c "import sys; print('{0}.{1}.{2}'.format(*sys.version_info[:3]))" | Out-String).Trim()
                if ($LASTEXITCODE -eq 0 -and $detectedRuntime -eq $pythonVersion) {
                    $runtimeReady = $true
                    $pythonVersion | Set-Content -Path $runtimeMarker -Encoding ASCII
                }
            } catch {
                $runtimeReady = $false
            }
        }
    }

    if ($runtimeReady) {
        Write-Host "Keeping the existing Python $pythonVersion runtime."
    } else {
        Write-Host "Preparing a fresh Python $pythonVersion runtime."
        foreach ($path in @($venv, $pythonDir, $cacheDir)) {
            if (Test-Path $path) { Remove-Item -Recurse -Force $path }
        }

        $pythonInstaller = Join-Path $cacheDir "python-$pythonVersion-amd64.exe"
        $pythonUrl = "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-amd64.exe"
        New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null

        Write-Host "Downloading Python $pythonVersion from $pythonUrl"
        Invoke-WebRequest -Uri $pythonUrl -OutFile $pythonInstaller -UseBasicParsing

        Write-Host "Installing Python $pythonVersion to $pythonDir"
        $installArgs = "/quiet InstallAllUsers=0 TargetDir=`"$pythonDir`" Include_pip=1 Include_tcltk=1 Include_launcher=0 InstallLauncherAllUsers=0 PrependPath=0 AppendPath=0 Shortcuts=0 AssociateFiles=0 Include_test=0 Include_doc=0"
        $process = Start-Process -FilePath $pythonInstaller -ArgumentList $installArgs -Wait -PassThru
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "Python installer failed with exit code $($process.ExitCode)"
        }

        if (-not (Test-Path $python)) { throw "Python was not installed at $pythonDir" }

        & $python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "venv creation failed with exit code $LASTEXITCODE" }

        & $venvPython -m pip install --upgrade pip
        if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed with exit code $LASTEXITCODE" }

        $pythonVersion | Set-Content -Path $runtimeMarker -Encoding ASCII
    }

    if (-not (Test-Path $venvPython)) {
        throw "Python virtual environment is missing at $venv"
    }

    & $venvPython -m pip install --upgrade $appSource
    if ($LASTEXITCODE -ne 0) {
        throw "pip install failed with exit code $LASTEXITCODE; reconnect to the internet and run the installer again."
    }

    & $venvPython -c "import tkinter"
    if ($LASTEXITCODE -ne 0) { throw "The Python runtime is missing tkinter." }

    $pythonw = Join-Path $venv "Scripts\pythonw.exe"
    if (-not (Test-Path $pythonw)) { throw "pythonw.exe was not created." }

    & $venvPython -m playwright install firefox
    if ($LASTEXITCODE -ne 0) { throw "playwright install failed with exit code $LASTEXITCODE" }

    $gui = Join-Path $venv "Scripts\sugar-gui.exe"
    if (-not (Test-Path $gui)) { throw "sugar-gui.exe was not created" }

    $stamp = Get-Date -Format o
    "ok $stamp $AppVersion" | Set-Content -Path $marker -Encoding UTF8
    if (Test-Path $cacheDir) {
        Remove-Item -Recurse -Force $cacheDir -ErrorAction SilentlyContinue
    }
} catch {
    Write-Error $_
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}

try { Stop-Transcript | Out-Null } catch { }
exit 0

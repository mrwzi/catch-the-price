$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$state = Join-Path $env:LOCALAPPDATA 'CatchThePrice'
$errorFile = Join-Path $state 'last-error.txt'
$log = Join-Path $state 'launcher.log'
$url = 'http://127.0.0.1:5077/'
New-Item -ItemType Directory -Path $state -Force | Out-Null

function Test-App {
    try {
        $response = Invoke-RestMethod -Uri ($url + 'api/state') -TimeoutSec 2
        return ($null -ne $response.products -and $null -ne $response.capabilities)
    } catch { return $false }
}

function Test-Python([string]$path) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    & $path -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
    return ($LASTEXITCODE -eq 0)
}

try {
    if (Test-App) {
        Start-Process $url
        Remove-Item -LiteralPath $errorFile -ErrorAction SilentlyContinue
        exit 0
    }

    $projectPython = Join-Path (Split-Path -Parent $root) '.venv\Scripts\python.exe'
    $localVenv = Join-Path $state 'venv'
    $localPython = Join-Path $localVenv 'Scripts\python.exe'
    if (Test-Python $projectPython) {
        $python = $projectPython
    } elseif (Test-Python $localPython) {
        $python = $localPython
    } else {
        $base = $null
        foreach ($name in @('py.exe', 'python.exe', 'python3.exe')) {
            $command = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $command) { continue }
            $args = if ($name -eq 'py.exe') { @('-3') } else { @() }
            & $command.Source @args -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
            if ($LASTEXITCODE -eq 0) { $base = @($command.Source) + $args; break }
        }
        if (-not $base) {
            $paths = @(
                "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
                "$env:LOCALAPPDATA\Python\pythoncore-3*\python.exe",
                "$env:ProgramFiles\Python3*\python.exe",
                "$env:USERPROFILE\anaconda3\python.exe",
                "$env:USERPROFILE\miniconda3\python.exe"
            )
            foreach ($pattern in $paths) {
                foreach ($candidate in Get-ChildItem -Path $pattern -File -ErrorAction SilentlyContinue) {
                    if (Test-Python $candidate.FullName) { $base = @($candidate.FullName); break }
                }
                if ($base) { break }
            }
        }
        if (-not $base) { throw 'Install Python 3.9 or newer, then open Windows run.vbs again.' }
        $baseExe = $base[0]
        $baseArgs = @($base | Select-Object -Skip 1)
        & $baseExe @baseArgs -m venv $localVenv 2>&1 | Out-File -LiteralPath $log -Append
        if ($LASTEXITCODE -ne 0 -or -not (Test-Python $localPython)) {
            throw "Python environment setup failed. See $log"
        }
        $python = $localPython
    }

    & $python -c 'import flask, requests, bs4, plyer' 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $python -m pip install --disable-pip-version-check -r (Join-Path $root 'requirements.txt') 2>&1 | Out-File -LiteralPath $log -Append
        if ($LASTEXITCODE -ne 0) { throw "Package setup failed. See $log" }
    }

    $process = Start-Process -FilePath $python -ArgumentList @('-u', 'run.py') -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $state 'server.out.log') -RedirectStandardError (Join-Path $state 'server.err.log') -PassThru
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        if (Test-App) {
            Remove-Item -LiteralPath $errorFile -ErrorAction SilentlyContinue
            exit 0
        }
        if ($process.HasExited) { break }
        Start-Sleep -Milliseconds 250
    }
    throw "The local server did not start. See $(Join-Path $state 'server.err.log')"
} catch {
    $message = $_.Exception.Message
    $message | Set-Content -LiteralPath $errorFile
    $message | Out-File -LiteralPath $log -Append
    exit 1
}

# One-time setup for Windows (PowerShell 5.1+): backend venv, dependencies, .env secrets, frontend deps.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Find-Python {
    foreach ($candidate in @(@("py", "-3.13"), @("py", "-3.12"), @("python3"), @("python"))) {
        $exe = $candidate[0]; $extra = @($candidate | Select-Object -Skip 1)
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        & $exe @extra -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return ,@($exe) + $extra }
    }
    throw "Python 3.12 or newer was not found. Install it from https://www.python.org/downloads/ and re-run."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js 20+ was not found. Install it from https://nodejs.org/." }

$py = Find-Python
$pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)
Write-Host "Using $(& $pyExe @pyArgs --version) and node $(node --version)"

if (-not (Test-Path "backend\.venv")) { & $pyExe @pyArgs -m venv backend\.venv }
$venvPy = "backend\.venv\Scripts\python.exe"
& $venvPy -m pip install --quiet --upgrade pip
& $venvPy -m pip install --quiet -r backend\requirements-dev.txt
& $venvPy scripts\gen_env.py

Push-Location frontend
npm install --no-audit --no-fund
Pop-Location

Write-Host ""
Write-Host "Setup complete. Start everything with:  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1"

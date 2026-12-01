# Start the backend (http://127.0.0.1:8000) and the frontend (http://127.0.0.1:5173). Ctrl+C stops both.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (-not (Test-Path ".env")) { throw ".env missing - run scripts\setup.ps1 first" }

$backend = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$root\backend" `
    -FilePath "$root\backend\.venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "app.main:app_factory", "--factory", "--reload", "--host", "127.0.0.1", "--port", "8000"
$frontend = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$root\frontend" `
    -FilePath "npm.cmd" -ArgumentList "run", "dev"
Write-Host "Open http://127.0.0.1:5173   (Ctrl+C to stop)"
try { Wait-Process -Id $backend.Id, $frontend.Id } finally {
    foreach ($p in @($backend, $frontend)) {
        if ($p -and -not $p.HasExited) { & taskkill /PID $p.Id /T /F | Out-Null }
    }
}

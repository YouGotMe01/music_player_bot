# Start both the FastAPI backend (127.0.0.1:8000) and Vite frontend (localhost:5173)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$backend = Start-Process -FilePath "$root\backend\.venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", "8000" `
    -PassThru -NoNewWindow

try {
    for ($i = 0; $i -lt 30; $i++) {
        try {
            $res = Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/health" -UseBasicParsing -TimeoutSec 1
            if ($res.StatusCode -eq 200) { break }
        } catch {
            Start-Sleep -Milliseconds 300
        }
    }
    Push-Location "$root\frontend"
    npm run dev
} finally {
    Pop-Location -ErrorAction SilentlyContinue
    if ($backend -and !$backend.HasExited) {
        Stop-Process -Id $backend.Id -Force
    }
}

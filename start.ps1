#!/usr/bin/env pwsh
<#
    Aegis-CP one-click launcher.
    Sets up the backend virtualenv, writes a safe backend/.env if missing,
    optionally starts a local Ollama daemon, builds the Mission Control UI,
    and starts the FastAPI server on http://localhost:8000.
#>
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'

Write-Host '=== Aegis-CP ===' -ForegroundColor Cyan

# --------------------------------------------------------------- 1) python venv
$py = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Host 'Creating backend virtualenv...'
    $created = $false
    if (Get-Command python3.12 -ErrorAction SilentlyContinue) {
        python3.12 -m venv (Join-Path $backend '.venv') 2>$null
        $created = $true
    }
    if (-not (Test-Path $py) -and (Get-Command python -ErrorAction SilentlyContinue)) {
        python -m venv (Join-Path $backend '.venv')
    }
    & $py -m pip install --upgrade pip | Out-Null
    Write-Host 'Installing backend dependencies...'
    & $py -m pip install -r (Join-Path $backend 'requirements.txt')
}

# ------------------------------------------------------- 2) backend/.env safe
$envFile = Join-Path $backend '.env'
if (-not (Test-Path $envFile)) {
    $secret = ([guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N'))
    $admin = 'sk-aegis-' + [guid]::NewGuid().ToString('N')
    $envContent = @"
ENVIRONMENT=development
SECRET_KEY=$secret
ADMIN_BOOTSTRAP_KEY=$admin
DATABASE_URL=sqlite+aiosqlite:///./aegis.db
CORS_ORIGINS=http://localhost:8000,http://localhost:5173,http://127.0.0.1:8000
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_DEFAULT_MODEL=gemma3:1b
CLOUD_API_KEY=
REGISTRY_SYNC_ON_STARTUP=true
LOG_LEVEL=INFO
"@
    Set-Content -Path $envFile -Value $envContent -Encoding UTF8
    Write-Host "Created backend\.env (gitignored, not committed)."
    Write-Host ("  >>> ADMIN KEY (save it!): $admin") -ForegroundColor Yellow
    Write-Host  "  SECRET_KEY generated; cloud disabled; local Ollama."
}

# ------------------------------------------------------------- 3) local Ollama
$ollamaReady = $false
try {
    $null = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
    $ollamaReady = $true
} catch { $ollamaReady = $false }

if (-not $ollamaReady) {
    $ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($ollamaCmd) {
        Write-Host 'Starting bundled `ollama serve`...'
        Start-Process -FilePath $ollamaCmd.Source -ArgumentList 'serve' -WindowStyle Hidden
        Start-Sleep -Seconds 4
        try { $null = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3; $ollamaReady = $true } catch { $ollamaReady = $false }
    }
}
if ($ollamaReady) {
    Write-Host 'Ollama detected on http://127.0.0.1:11434.'
    Write-Host '  (if no model is pulled: `ollama pull llama3.1` in another terminal)'
} else {
    Write-Host 'Ollama not running. App still starts; local inference needs `ollama serve` + `ollama pull llama3.1`. Cloud can be enabled in backend\.env.'
}

# --------------------------------------------------------- 4) build frontend
$distIndex = Join-Path $frontend 'dist\index.html'
if (-not (Test-Path $distIndex)) {
    if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
        Write-Host 'Installing frontend dependencies...'
        npm --prefix $frontend install --no-audit --no-fund
    }
    Write-Host 'Building Mission Control...'
    npm --prefix $frontend run build
}

# --------------------------------------------------------------- 5) run server
Write-Host 'Starting Aegis-CP -> http://localhost:8000' -ForegroundColor Green
Write-Host '  sign in with ADMIN_BOOTSTRAP_KEY from backend\.env' -ForegroundColor DarkGray
& $py -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir $backend


# Arranca el orquestador de la demo Work IQ A2A con comprobaciones previas.
#
#   .\start.ps1                 arranca y abre Edge en http://localhost:8000 cuando el servidor responde
#   .\start.ps1 -SinNavegador   arranca sin abrir Edge
#   .\start.ps1 -Reglas         plan B: enrutador por palabras clave, sin Foundry (no necesita az login)
#   .\start.ps1 -Forzar         si el puerto 8000 está ocupado por otro servidor de la demo, lo detiene
#
# Ctrl+C para parar el servidor.
param(
    [switch]$SinNavegador,
    [switch]$Reglas,
    [switch]$Forzar
)

$ErrorActionPreference = "Stop"
# La SPA está registrada en Entra con http://localhost:8000/ como redirección: otro puerto rompe el login.
$Puerto = 8000
$Url = "http://localhost:$Puerto"
Set-Location $PSScriptRoot

function Write-Paso([string]$texto) { Write-Host "▶ $texto" -ForegroundColor Cyan }
function Write-Ok([string]$texto) { Write-Host "  ✔ $texto" -ForegroundColor Green }
function Write-Fallo([string]$texto) { Write-Host "  ✖ $texto" -ForegroundColor Red }

function Get-EnvValue([string]$clave) {
    $linea = Get-Content ".env" -ErrorAction SilentlyContinue | Where-Object { $_ -match "^$clave=" } | Select-Object -First 1
    if ($linea) { return $linea.Substring($clave.Length + 1).Trim() }
    return ""
}

# ── 1. Entorno de Python ─────────────────────────────────────────────────
Write-Paso "Entorno de Python"
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "  No existe .venv: lo creo e instalo dependencias (1-2 min)…" -ForegroundColor Yellow
    python -m venv .venv
    & $python -m pip install -q --upgrade pip
    & $python -m pip install -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Write-Fallo "Falló la instalación de dependencias"; exit 1 }
}
Write-Ok ".venv listo"

# ── 2. Configuración (.env) ─────────────────────────────────────────────
Write-Paso "Configuración"
if (-not (Test-Path ".env")) {
    Write-Fallo "No hay .env. Ejecuta antes setup\01-registrar-app-cliente.ps1 y setup\02-registrar-app-orquestador.ps1"
    exit 1
}
$faltan = @("TENANT_ID", "ORCH_APP_ID", "ORCH_CLIENT_SECRET", "AGENT_OPERATIVA_ID", "AGENT_SOPORTE_ID") |
    Where-Object { -not (Get-EnvValue $_) }
if ($faltan) {
    Write-Fallo "Faltan en .env: $($faltan -join ', '). Ejecuta setup\02-registrar-app-orquestador.ps1"
    exit 1
}
Write-Ok "Orquestador registrado ($(Get-EnvValue 'ORCH_APP_ID'))"

# ── 3. Enrutador y az login ──────────────────────────────────────────────
Write-Paso "Enrutador"
if ($Reglas) {
    $env:ROUTER_MODE = "rules"   # load_dotenv no sobrescribe variables ya definidas
    Write-Ok "Modo reglas (plan B, sin Foundry)"
} elseif ((Get-EnvValue "ROUTER_MODE") -eq "rules") {
    Write-Ok "Modo reglas (definido en .env)"
} elseif (Get-EnvValue "AZURE_OPENAI_API_KEY") {
    Write-Ok "Modo LLM con clave de API"
} else {
    $tenant = Get-EnvValue "TENANT_ID"
    $actual = (& az account show --query tenantId -o tsv 2>$null)
    if ($LASTEXITCODE -ne 0 -or $actual -ne $tenant) {
        Write-Host "  az no tiene sesión en el tenant de .env: abro el inicio de sesión…" -ForegroundColor Yellow
        az login --tenant $tenant --only-show-errors | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Fallo "az login falló. Reintenta o arranca con -Reglas"
            exit 1
        }
    }
    Write-Ok "Modo LLM (Foundry) con az login de $(& az account show --query user.name -o tsv)"
}

# ── 4. Puerto ────────────────────────────────────────────────────────────
Write-Paso "Puerto $Puerto"
$ocupado = Get-NetTCPConnection -LocalPort $Puerto -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($ocupado) {
    $proceso = Get-Process -Id $ocupado.OwningProcess -ErrorAction SilentlyContinue
    $nombre = if ($proceso) { $proceso.ProcessName } else { "?" }
    if ($Forzar -and $nombre -match "python|uvicorn") {
        Stop-Process -Id $ocupado.OwningProcess -Force
        Start-Sleep -Seconds 1
        Write-Ok "Detenido el servidor anterior (PID $($ocupado.OwningProcess))"
    } else {
        Write-Fallo "El puerto $Puerto está en uso por $nombre (PID $($ocupado.OwningProcess))."
        Write-Host "    Si es un orquestador anterior, vuelve a ejecutar con -Forzar." -ForegroundColor Yellow
        exit 1
    }
} else {
    Write-Ok "Libre"
}

# ── 5. Navegador cuando el servidor responda ─────────────────────────────
if (-not $SinNavegador) {
    # El arranque tarda ~20 s (MSAL y token de Foundry): esperamos a /api/config antes de abrir Edge.
    Start-Job -Name "abrir-edge-demo" -ArgumentList $Url -ScriptBlock {
        param($url)
        for ($i = 0; $i -lt 90; $i++) {
            try {
                Invoke-WebRequest "$url/api/config" -UseBasicParsing -TimeoutSec 2 | Out-Null
                Start-Process "msedge" $url
                return
            } catch { Start-Sleep -Seconds 1 }
        }
    } | Out-Null
}

# ── 6. Servidor ──────────────────────────────────────────────────────────
Write-Paso "Arrancando el orquestador en $Url  (Ctrl+C para parar)"
Write-Host "  Espera a ver 'Token de Foundry precargado' y 'Application startup complete'." -ForegroundColor DarkGray
try {
    & $python -m uvicorn orquestador.main:app --host 127.0.0.1 --port $Puerto
} finally {
    Get-Job -Name "abrir-edge-demo" -ErrorAction SilentlyContinue | Remove-Job -Force
}

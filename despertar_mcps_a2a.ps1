<#
.SYNOPSIS
  Despierta la cadena del agente de Google Cloud antes de la demo (escena 8b).

.DESCRIPTION
  Los simuladores de Salesforce y ServiceNow son App Service en plan gratuito (F1, Central US): se duermen
  tras ~20 min sin uso y no admiten Always On (la suscripción no tiene cuota de B1 en esa región). Si el
  agente de GCP los llama dormidos, el MCP corta por tiempo («simulator_unreachable») y el agente responde
  que no encuentra la cuenta.

  El script, para cada simulador, llama de verdad a una herramienta del MCP (list_accounts y
  list_incidents) hasta que responde sin error, y comprueba el servidor A2A de Cloud Run.
  Con -Completa lanza además un análisis real por A2A. Con -Mantener repite cada pocos minutos hasta
  pulsar Ctrl+C (útil para dejarlo en una consola durante la demo).

.EXAMPLE
  .\despertar_mcps_a2a.ps1
  .\despertar_mcps_a2a.ps1 -Completa
  .\despertar_mcps_a2a.ps1 -Mantener -Minutos 10
#>
param(
    [switch]$Completa,
    [switch]$Mantener,
    [int]$Minutos = 10,
    [int]$EsperaMaxima = 240
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

# Las URL salen de .env (SALESFORCE_MCP_URL, SERVICENOW_MCP_URL y A2A_GCP_URL; ver .env.example).
function Get-EnvValue([string]$clave) {
    $linea = Get-Content (Join-Path $root ".env") -ErrorAction SilentlyContinue | Where-Object { $_ -match "^$clave=" } | Select-Object -First 1
    if (-not $linea) { throw "Falta $clave en .env" }
    return $linea.Substring($clave.Length + 1).Trim()
}
$mcps = @(
    @{ Nombre = "Salesforce"; Url = Get-EnvValue "SALESFORCE_MCP_URL"; Herramienta = "list_accounts" },
    @{ Nombre = "ServiceNow"; Url = Get-EnvValue "SERVICENOW_MCP_URL"; Herramienta = "list_incidents" }
)
$a2aUrl = (Get-EnvValue "A2A_GCP_URL").TrimEnd("/")

function Write-Paso($texto) { Write-Host "▶ $texto" -ForegroundColor Cyan }
function Write-Ok($texto) { Write-Host "  ✔ $texto" -ForegroundColor Green }
function Write-Aviso($texto) { Write-Host "  … $texto" -ForegroundColor DarkGray }
function Write-Fallo($texto) { Write-Host "  ✖ $texto" -ForegroundColor Red }

# MCP por HTTP «streamable»: la respuesta puede llegar como JSON o como eventos SSE (líneas «data:»).
function Invoke-Mcp($url, $cuerpo, $sesion, $timeout) {
    $headers = @{ Accept = "application/json, text/event-stream" }
    if ($sesion) { $headers["Mcp-Session-Id"] = $sesion }
    $resp = Invoke-WebRequest -Uri $url -Method Post -ContentType "application/json" -Headers $headers `
        -Body ($cuerpo | ConvertTo-Json -Depth 10 -Compress) -TimeoutSec $timeout -SkipHttpErrorCheck
    $texto = if ($resp.Content -is [byte[]]) { [Text.Encoding]::UTF8.GetString($resp.Content) } else { [string]$resp.Content }
    $json = ($texto -split "`n" | Where-Object { $_ -like "data:*" } | Select-Object -Last 1)
    $json = if ($json) { $json.Substring(5).Trim() } else { $texto.Trim() }
    $sesionResp = $resp.Headers["Mcp-Session-Id"] | Select-Object -First 1
    [pscustomobject]@{ Status = $resp.StatusCode; Json = $json; Sesion = $sesionResp }
}

function Test-Mcp($mcp) {
    $init = @{ jsonrpc = "2.0"; id = 1; method = "initialize"; params = @{
        protocolVersion = "2025-03-26"; capabilities = @{}; clientInfo = @{ name = "despertar"; version = "1" } } }
    $r = Invoke-Mcp $mcp.Url $init $null 60
    if ($r.Status -ne 200) { throw "initialize devolvió HTTP $($r.Status)" }
    $sesion = $r.Sesion
    Invoke-Mcp $mcp.Url @{ jsonrpc = "2.0"; method = "notifications/initialized" } $sesion 30 | Out-Null
    $llamada = @{ jsonrpc = "2.0"; id = 2; method = "tools/call"; params = @{ name = $mcp.Herramienta; arguments = @{} } }
    $r = Invoke-Mcp $mcp.Url $llamada $sesion 150
    if ($r.Status -ne 200) { throw "$($mcp.Herramienta) devolvió HTTP $($r.Status)" }
    $res = $r.Json | ConvertFrom-Json
    if ($res.error) { throw "$($mcp.Herramienta): $($res.error.message)" }
    $contenido = ($res.result.content | ForEach-Object { $_.text }) -join " "
    # Los datos pueden contener «timeout» (p. ej. en una incidencia): se mira solo el estado del simulador.
    $estado = if ($contenido -match '^\s*\{\s*"status"\s*:\s*(\d+)') { [int]$Matches[1] } else { 200 }
    if ($res.result.isError -or $estado -ge 400 -or $contenido -match "simulator_unreachable") {
        throw "$($mcp.Herramienta): $($contenido.Substring(0, [Math]::Min(160, $contenido.Length)))"
    }
    return $contenido.Length
}

function Wake-Mcp($mcp) {
    $inicio = Get-Date
    while ($true) {
        try {
            $bytes = Test-Mcp $mcp
            Write-Ok ("{0}: {1} responde ({2:N0} caracteres) en {3:N0} s" -f $mcp.Nombre, $mcp.Herramienta, $bytes, ((Get-Date) - $inicio).TotalSeconds)
            return $true
        } catch {
            $seg = ((Get-Date) - $inicio).TotalSeconds
            if ($seg -gt $EsperaMaxima) { Write-Fallo "$($mcp.Nombre): sigue sin responder tras $([int]$seg) s · $($_.Exception.Message)"; return $false }
            Write-Aviso ("{0}: aún despertando ({1:N0} s) · {2}" -f $mcp.Nombre, $seg, $_.Exception.Message)
            Start-Sleep 10
        }
    }
}

function Invoke-Ronda {
    Write-Paso "Simuladores MCP (Azure)"
    $ok = $true
    # En paralelo: cada simulador tiene su propio App Service.
    $jobs = foreach ($mcp in $mcps) {
        Start-ThreadJob -ArgumentList $mcp -InitializationScript ([scriptblock]::Create(
            "`$EsperaMaxima = $EsperaMaxima`n" +
            "function Write-Ok { ${function:Write-Ok} }`nfunction Write-Aviso { ${function:Write-Aviso} }`n" +
            "function Write-Fallo { ${function:Write-Fallo} }`nfunction Invoke-Mcp { ${function:Invoke-Mcp} }`n" +
            "function Test-Mcp { ${function:Test-Mcp} }`nfunction Wake-Mcp { ${function:Wake-Mcp} }"
        )) -ScriptBlock { param($m) Wake-Mcp $m }
    }
    foreach ($j in $jobs) { $res = Receive-Job $j -Wait -AutoRemoveJob; if (-not ($res | Select-Object -Last 1)) { $ok = $false } }

    Write-Paso "Servidor A2A (Cloud Run)"
    try {
        $h = Invoke-RestMethod "$a2aUrl/health" -TimeoutSec 30
        $card = Invoke-RestMethod "$a2aUrl/.well-known/agent-card.json" -TimeoutSec 30
        Write-Ok "$($card.name) · protocolo $($card.protocolVersion) · health=$($h.status)"
    } catch { Write-Fallo "Cloud Run no responde: $($_.Exception.Message)"; $ok = $false }
    return $ok
}

do {
    Write-Host ("`n{0:HH:mm:ss} · Despertando la cadena del agente de Google Cloud" -f (Get-Date)) -ForegroundColor White
    $ok = Invoke-Ronda
    if ($Completa -and $ok) {
        Write-Paso "Prueba completa por A2A (sin Work IQ): Fabrikam"
        $env:PYTHONIOENCODING = "utf-8"
        $salida = & "$root\.venv\Scripts\python.exe" "$root\gcp_a2a\probar_a2a.py" "Analiza el riesgo de renovación de Fabrikam" 2>&1 | Out-String
        $resumen = ($salida -split "`n" | Where-Object { $_ -match "HTTP |estado=|riesgo de renovación" } | Select-Object -First 3) -join "`n  "
        if ($salida -match "estado=completed" -and $salida -notmatch "simulator_unreachable") { Write-Ok $resumen }
        else { Write-Fallo "La prueba no ha ido bien:`n$salida"; $ok = $false }
    }
    if ($ok) { Write-Host "`nListo para la demo." -ForegroundColor Green } else { Write-Host "`nHay algo sin despertar: repite el script." -ForegroundColor Yellow }
    if ($Mantener) { Write-Aviso "Siguiente ronda en $Minutos min (Ctrl+C para parar)"; Start-Sleep ($Minutos * 60) }
} while ($Mantener)
if (-not $ok) { exit 1 }

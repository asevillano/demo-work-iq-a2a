# Funciones comunes de los scripts de setup. Se cargan con: . "$PSScriptRoot\_comun.ps1"

$ErrorActionPreference = "Stop"

$script:Root = Split-Path -Parent $PSScriptRoot
$script:EnvFile = Join-Path $Root ".env"
$script:WorkIQAppId = "fdcc1f02-fc51-4226-8753-f668596af7f7"
$script:WorkIQAskScopeId = "0b1715fd-f4bf-4c63-b16d-5be31f9847c2"
$script:GraphAppId = "00000003-0000-0000-c000-000000000000"

function Write-Paso([string]$texto) { Write-Host "`n▶ $texto" -ForegroundColor Cyan }
function Write-Ok([string]$texto) { Write-Host "  ✔ $texto" -ForegroundColor Green }

function Invoke-Az {
    # az devuelve códigos de salida, no excepciones; los convertimos.
    # En Windows PowerShell 5.1 con Stop, cualquier aviso de az por stderr abortaría el script.
    $ErrorActionPreference = "Continue"
    $salida = & az @args 2>&1
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') falló:`n$salida" }
    return ($salida | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] }) -join "`n"
}

function Initialize-EnvFile {
    if (-not (Test-Path $EnvFile)) {
        Copy-Item (Join-Path $Root ".env.example") $EnvFile
        Write-Ok "Creado .env a partir de .env.example"
    }
}

function Get-EnvValue([string]$clave) {
    if (-not (Test-Path $EnvFile)) { return "" }
    $linea = Get-Content $EnvFile | Where-Object { $_ -match "^$clave=" } | Select-Object -First 1
    if ($linea) { return $linea.Substring($clave.Length + 1).Trim() }
    return ""
}

function Set-EnvValue([string]$clave, [string]$valor) {
    Initialize-EnvFile
    $lineas = @(Get-Content $EnvFile)
    $encontrada = $false
    $lineas = $lineas | ForEach-Object {
        if ($_ -match "^$clave=") { $encontrada = $true; "$clave=$valor" } else { $_ }
    }
    if (-not $encontrada) { $lineas += "$clave=$valor" }
    Set-Content -Path $EnvFile -Value $lineas -Encoding utf8
}

function Assert-Tenant {
    Initialize-EnvFile
    $esperado = Get-EnvValue "TENANT_ID"
    $actual = Invoke-Az account show --query tenantId -o tsv
    $usuario = Invoke-Az account show --query user.name -o tsv
    if (-not $esperado -or $esperado.StartsWith("<")) {
        # .env recién copiado de .env.example: se usa el tenant de la sesión de az.
        Set-EnvValue "TENANT_ID" $actual
        $esperado = $actual
        Write-Ok "TENANT_ID tomado de az y guardado en .env"
    }
    if ($actual -ne $esperado) {
        throw "az está en el tenant $actual y .env espera $esperado. Ejecuta: az login --tenant $esperado --allow-no-subscriptions"
    }
    Write-Ok "Tenant $actual como $usuario"
}

function Get-OrCreateApp([string]$nombre, [string[]]$extra) {
    $existente = Invoke-Az ad app list --display-name $nombre --query "[0].appId" -o tsv
    if ($existente) {
        Write-Ok "La app '$nombre' ya existe: $existente (se reutiliza)"
        return $existente
    }
    $appId = Invoke-Az ad app create --display-name $nombre --sign-in-audience AzureADMyOrg @extra --query appId -o tsv
    Write-Ok "App '$nombre' creada: $appId"
    return $appId
}

function Confirm-ServicePrincipal([string]$appId) {
    $sp = Invoke-Az ad sp list --filter "appId eq '$appId'" --query "[0].id" -o tsv
    if (-not $sp) {
        Invoke-Az ad sp create --id $appId | Out-Null
        Write-Ok "Entidad de servicio creada"
    } else {
        Write-Ok "La entidad de servicio ya existe"
    }
}

function Invoke-GraphPatch([string]$url, [hashtable]$cuerpo) {
    # Pasar JSON a az rest desde PowerShell rompe las comillas; usamos un archivo temporal.
    $tmp = New-TemporaryFile
    try {
        $cuerpo | ConvertTo-Json -Depth 10 | Set-Content -Path $tmp -Encoding utf8
        Invoke-Az rest --method PATCH --url $url --headers "Content-Type=application/json" --body "@$tmp" | Out-Null
    } finally {
        Remove-Item $tmp -ErrorAction SilentlyContinue
    }
}

function Grant-AdminConsent([string]$appId) {
    # Recién creada la app, Entra puede tardar unos segundos en replicarla.
    $ErrorActionPreference = "Continue"
    for ($i = 1; $i -le 5; $i++) {
        & az ad app permission admin-consent --id $appId 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Ok "Consentimiento de administrador concedido"; return }
        Write-Host "  … reintento $i/5 en 15 s (replicación de Entra)" -ForegroundColor Yellow
        Start-Sleep -Seconds 15
    }
    throw "No se pudo conceder el consentimiento. Hazlo en Entra > Registros de aplicaciones > $appId > Permisos de API > Conceder consentimiento."
}

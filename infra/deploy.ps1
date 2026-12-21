<#
.SYNOPSIS
  Despliega el orquestador Work IQ A2A (caso 2) en Azure Container Apps con Bicep.

.DESCRIPTION
  Lee la configuración de ..\.env (la misma que usa start.ps1) y:
    1. Crea el grupo de recursos y despliega main.bicep sin la aplicación: Log Analytics, ACR,
       identidad administrada (AcrPull y «Cognitive Services OpenAI User» en Foundry) y entorno de Container Apps.
    2. Construye la imagen en el ACR (az acr build: no hace falta Docker en este equipo).
    3. Vuelve a desplegar main.bicep con la Container App y esa imagen.
    4. Añade https://<app>/ como redirección SPA en la aplicación de Entra del orquestador, sin quitar
       http://localhost:8000/, para que el inicio de sesión funcione en las dos.
    5. Espera a que la aplicación responda y muestra la URL.

  Volver a ejecutarlo actualiza la aplicación con el código actual (nueva imagen y nueva revisión).
  El secreto de cliente viaja en un fichero de parámetros temporal que se borra al terminar.

.EXAMPLE
  .\infra\deploy.ps1
  .\infra\deploy.ps1 -ResourceGroup rg-workiq-a2a-demo -Location francecentral
  .\infra\deploy.ps1 -SoloInfra
#>
param(
    [string]$ResourceGroup = "rg-workiq-a2a-demo",
    [string]$Location = "francecentral",
    [string]$Name = "workiq-a2a",
    [switch]$SoloInfra,
    [switch]$SinRedireccion
)

. "$PSScriptRoot\..\setup\_comun.ps1"
$here = $PSScriptRoot
$deploymentName = "workiq-a2a-" + (Get-Date -Format "yyyyMMdd-HHmmss")

function Get-Required([string]$clave) {
    $valor = Get-EnvValue $clave
    if (-not $valor) { throw "Falta $clave en .env" }
    return $valor
}

function Invoke-Deployment([hashtable]$parametros) {
    $doc = @{
        '$schema' = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
        contentVersion = "1.0.0.0"
        parameters = @{}
    }
    foreach ($k in $parametros.Keys) { $doc.parameters[$k] = @{ value = $parametros[$k] } }
    $tmp = Join-Path $env:TEMP "workiq-a2a-params-$([guid]::NewGuid()).json"
    try {
        $doc | ConvertTo-Json -Depth 5 | Set-Content -Path $tmp -Encoding utf8
        $json = Invoke-Az deployment group create -g $ResourceGroup -n $deploymentName `
            --template-file (Join-Path $here "main.bicep") --parameters "@$tmp" `
            --query properties.outputs -o json --only-show-errors
        return ($json | ConvertFrom-Json)
    } finally {
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
}

Write-Paso "Comprobaciones"
Assert-Tenant
$tenantId = Get-Required "TENANT_ID"
$endpoint = Get-Required "AZURE_OPENAI_ENDPOINT"
$foundryName = ([uri]$endpoint).Host.Split(".")[0]
$foundryId = Invoke-Az cognitiveservices account list --query "[?name=='$foundryName'].id | [0]" -o tsv
if (-not $foundryId) { throw "No encuentro el recurso de Foundry '$foundryName' (de AZURE_OPENAI_ENDPOINT) en la suscripción actual" }
Write-Ok "Foundry: $foundryId"

$parametros = @{
    location = $Location
    name = $Name
    tenantId = $tenantId
    orchAppId = Get-Required "ORCH_APP_ID"
    orchClientSecret = Get-Required "ORCH_CLIENT_SECRET"
    agentOperativaId = Get-Required "AGENT_OPERATIVA_ID"
    agentSoporteId = Get-Required "AGENT_SOPORTE_ID"
    agentRenovacionesId = Get-EnvValue "AGENT_RENOVACIONES_ID"
    foundryResourceId = $foundryId
    azureOpenAIEndpoint = $endpoint
    azureOpenAIDeployment = Get-Required "AZURE_OPENAI_DEPLOYMENT"
}
$opcionales = @{ AZURE_OPENAI_API_VERSION = "azureOpenAIApiVersion"; ROUTER_MODE = "routerMode"; ANSWER_STYLE = "answerStyle"; TIME_ZONE = "timeZone" }
foreach ($k in $opcionales.Keys) { if (Get-EnvValue $k) { $parametros[$opcionales[$k]] = Get-EnvValue $k } }
foreach ($k in @{ A2A_STREAMING = "a2aStreaming"; LLM_STREAMING = "llmStreaming"; SHOW_WIRE = "showWire" }.GetEnumerator()) {
    if (Get-EnvValue $k.Key) { $parametros[$k.Value] = (Get-EnvValue $k.Key) -ne "0" }
}

Write-Paso "1/4 · Grupo de recursos, registro, identidad y entorno ($ResourceGroup, $Location)"
Invoke-Az group create -n $ResourceGroup -l $Location --tags proyecto=demo-work-iq-a2a -o none | Out-Null
$infra = Invoke-Deployment ($parametros + @{ deployApp = $false })
$acrName = $infra.acrName.value
$loginServer = $infra.acrLoginServer.value
Write-Ok "ACR $loginServer · identidad $($infra.identityClientId.value)"
if ($SoloInfra) { Write-Paso "Listo (-SoloInfra)"; return }

Write-Paso "2/4 · Imagen en el ACR"
$tag = "orquestador:" + (Get-Date -Format "yyyyMMdd-HHmmss")
# --no-logs: az falla al volcar el log de ACR con la página de códigos de Windows.
$runId = Invoke-Az acr build -r $acrName -t $tag --platform linux/amd64 --no-logs --query runId -o tsv (Split-Path $here)
do {
    Start-Sleep -Seconds 15
    $estado = Invoke-Az acr task show-run -r $acrName --run-id $runId --query status -o tsv
    Write-Host "  … ACR $runId : $estado" -ForegroundColor DarkGray
} while ($estado -in "Queued", "Started", "Running")
if ($estado -ne "Succeeded") { throw "La construcción terminó en $estado. Log: az acr task logs -r $acrName --run-id $runId" }
$image = "$loginServer/$tag"
Write-Ok $image

Write-Paso "3/4 · Container App"
$salida = Invoke-Deployment ($parametros + @{ deployApp = $true; containerImage = $image })
$url = $salida.appUrl.value
Write-Ok "$($salida.appName.value) · $url"

if (-not $SinRedireccion) {
    Write-Paso "4/4 · Redirección SPA en Entra ($url/)"
    $appId = $parametros.orchAppId
    $objectId = Invoke-Az ad app show --id $appId --query id -o tsv
    $actuales = @((Invoke-Az ad app show --id $appId --query "spa.redirectUris" -o json) | ConvertFrom-Json)
    if ($actuales -contains "$url/") {
        Write-Ok "Ya estaba"
    } else {
        Invoke-GraphPatch "https://graph.microsoft.com/v1.0/applications/$objectId" @{ spa = @{ redirectUris = @($actuales + "$url/") } }
        Write-Ok "Añadida (se mantienen: $($actuales -join ', '))"
    }
}

Write-Paso "Esperando a que la aplicación responda"
for ($i = 0; $i -lt 40; $i++) {
    try {
        $cfg = Invoke-RestMethod "$url/api/config" -TimeoutSec 10
        Write-Ok "Responde: enrutador $($cfg.routerMode) $($cfg.routerModel), $(@($cfg.targets).Count) destinos"
        break
    } catch { Start-Sleep -Seconds 10 }
}
Write-Host "`nOrquestador en Azure: $url" -ForegroundColor Green
Write-Host "Logs: az containerapp logs show -n $($salida.appName.value) -g $ResourceGroup --tail 100" -ForegroundColor DarkGray

<#
.SYNOPSIS
  Despliega el agente ADK Renewal Risk Analyst como servidor A2A en Cloud Run (GCP).

.DESCRIPTION
  - Crea (si no existe) el secreto renewal-risk-a2a-api-key en Secret Manager con una clave
    aleatoria y la guarda también en ..\.env como A2A_GCP_API_KEY (para pruebas y para
    configurar Copilot Studio).
  - Da acceso al secreto a la cuenta de servicio del agente (la misma de Agent Engine).
  - Construye la imagen en Azure Container Registry (az acr build: la cuenta de GCP no tiene
    cloudbuild.builds.create y esta red bloquea files.pythonhosted.org), la trae con Docker
    Desktop y la sube a Artifact Registry. Con -Imagen se salta la construcción.
  - Despliega en Cloud Run sin comprobación IAM de invocador (la política de la organización
    no permite allUsers; la protección es la clave X-API-Key), con una sola instancia siempre
    caliente (sesiones en memoria) y timeout de 10 min.

  Requisitos: gcloud con acceso al proyecto, az login en la suscripción del ACR y Docker Desktop.
  Los valores del entorno salen de ..\.env (GCP_PROJECT, GCP_REGION, GCP_SERVICE_ACCOUNT, GCP_DOCS_BUCKET,
  GCP_BUILD_ACR, SALESFORCE_MCP_URL y SERVICENOW_MCP_URL; ver .env.example) o de los parámetros.
#>
param(
    [string]$Project = "",
    [string]$Region = "",
    [string]$Service = "renewal-risk-a2a",
    [string]$ServiceAccount = "",
    [string]$Secret = "renewal-risk-a2a-api-key",
    [string]$Acr = "",
    [string]$Imagen = ""
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$envFile = Join-Path (Split-Path $here) ".env"

function Get-EnvValue([string]$clave, [string]$valor = "") {
    if ($valor) { return $valor }
    $linea = Get-Content $envFile -ErrorAction SilentlyContinue | Where-Object { $_ -match "^$clave=" } | Select-Object -First 1
    if (-not $linea) { throw "Falta $clave en .env (o pásalo como parámetro)" }
    return $linea.Substring($clave.Length + 1).Trim()
}
$Project = Get-EnvValue "GCP_PROJECT" $Project
$Region = Get-EnvValue "GCP_REGION" $Region
$ServiceAccount = Get-EnvValue "GCP_SERVICE_ACCOUNT" $ServiceAccount
$Acr = Get-EnvValue "GCP_BUILD_ACR" $Acr
$docsBucket = Get-EnvValue "GCP_DOCS_BUCKET"
$salesforceMcp = Get-EnvValue "SALESFORCE_MCP_URL"
$servicenowMcp = Get-EnvValue "SERVICENOW_MCP_URL"

function Invoke-GCloud { & gcloud @args; if ($LASTEXITCODE) { throw "gcloud $($args -join ' ') falló ($LASTEXITCODE)" } }

$projectNumber = (& gcloud projects describe $Project --format="value(projectNumber)").Trim()
$publicUrl = "https://$Service-$projectNumber.$Region.run.app"

& gcloud secrets describe $Secret --project $Project *> $null
if ($LASTEXITCODE) {
    Write-Host "Creando secreto $Secret"
    $bytes = [byte[]]::new(36); [Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    $key = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
    $tmp = New-TemporaryFile
    try {
        [IO.File]::WriteAllText($tmp, $key)
        Invoke-GCloud secrets create $Secret --project $Project --replication-policy automatic --data-file $tmp
    } finally { Remove-Item $tmp -Force }
} else {
    $key = (& gcloud secrets versions access latest --secret $Secret --project $Project).Trim()
}
Invoke-GCloud secrets add-iam-policy-binding $Secret --project $Project `
    --member "serviceAccount:$ServiceAccount" --role roles/secretmanager.secretAccessor --format none

$lines = if (Test-Path $envFile) { @(Get-Content $envFile | Where-Object { $_ -notmatch '^A2A_GCP_(URL|API_KEY)=' }) } else { @() }
$lines += "A2A_GCP_URL=$publicUrl/", "A2A_GCP_API_KEY=$key"
Set-Content $envFile $lines -Encoding utf8
Write-Host "Clave y URL guardadas en $envFile"

$vars = @(
    "GOOGLE_CLOUD_PROJECT=$Project", "GOOGLE_CLOUD_LOCATION=$Region", "GOOGLE_GENAI_USE_VERTEXAI=TRUE",
    "GCP_PROJECT_NUMBER=$projectNumber", "GCP_DOCS_BUCKET=$docsBucket",
    "SALESFORCE_MCP_URL=$salesforceMcp",
    "SERVICENOW_MCP_URL=$servicenowMcp",
    "PUBLIC_URL=$publicUrl"
) -join "@@"

$image = $Imagen
if (-not $image) {
    & gcloud artifacts repositories describe $Service --project $Project --location $Region --format none *> $null
    if ($LASTEXITCODE) {
        Invoke-GCloud artifacts repositories create $Service --project $Project --location $Region `
            --repository-format docker --description "Servidor A2A del agente Renewal Risk Analyst"
    }
    Invoke-GCloud auth configure-docker "$Region-docker.pkg.dev" --quiet
    $tag = "${Service}:$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    # --no-logs: az falla al volcar el log de ACR con la página de códigos de Windows
    $runId = & az acr build -r $Acr -t $tag --platform linux/amd64 --no-logs --query runId -o tsv $here
    if ($LASTEXITCODE -or -not $runId) { throw "az acr build falló" }
    do {
        Start-Sleep 15
        $status = & az acr task show-run -r $Acr --run-id $runId --query status -o tsv
        Write-Host "ACR $runId : $status"
    } while ($status -in "Queued", "Started", "Running")
    if ($status -ne "Succeeded") { throw "La construcción en ACR terminó en $status (az acr task logs -r $Acr --run-id $runId)" }
    & az acr login -n $Acr
    if ($LASTEXITCODE) { throw "az acr login falló" }
    $source = "$Acr.azurecr.io/$tag"
    $image = "$Region-docker.pkg.dev/$Project/$Service/$tag"
    & docker pull $source
    if ($LASTEXITCODE) { throw "docker pull falló" }
    & docker tag $source $image
    & docker push $image
    if ($LASTEXITCODE) { throw "docker push falló" }
}
Invoke-GCloud run deploy $Service --project $Project --region $Region --image $image `
    --service-account $ServiceAccount --no-invoker-iam-check `
    --min-instances 1 --max-instances 1 --concurrency 20 --timeout 600 --cpu 1 --memory 1Gi `
    --set-env-vars "^@@^$vars" --set-secrets "A2A_API_KEY=${Secret}:latest" --quiet

Write-Host "`nEndpoint A2A: $publicUrl/"
Write-Host "Tarjeta:      $publicUrl/.well-known/agent-card.json"

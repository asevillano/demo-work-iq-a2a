# Caso 2: una app que es a la vez SPA (inicio de sesión en el navegador) y API confidencial
# (el orquestador FastAPI). El navegador pide un token para api://<app>/access_as_user y el
# orquestador lo cambia por uno de Work IQ con el flujo On-Behalf-Of (OBO).
param(
    [string]$Nombre = "WorkIQ Demo Orquestador (A2A)",
    [string]$BaseUrl = "http://localhost:8000",
    [switch]$RotarSecreto
)

. "$PSScriptRoot\_comun.ps1"

Write-Paso "Comprobando sesión de az"
Assert-Tenant
Confirm-ServicePrincipal $WorkIQAppId

Write-Paso "Registro de aplicación (SPA + API confidencial)"
$appId = Get-OrCreateApp $Nombre @()
$objectId = Invoke-Az ad app show --id $appId --query id -o tsv
$graphUrl = "https://graph.microsoft.com/v1.0/applications/$objectId"

Write-Paso "Exponiendo la API: api://$appId/access_as_user (tokens v2)"
# Si el scope ya existe se reutiliza su id: Entra no deja cambiar el id de un scope activo.
$scopeId = Invoke-Az ad app show --id $appId --query "api.oauth2PermissionScopes[?value=='access_as_user'].id | [0]" -o tsv
if (-not $scopeId) { $scopeId = [guid]::NewGuid().ToString() }

Invoke-GraphPatch $graphUrl @{
    identifierUris = @("api://$appId")
    api = @{
        requestedAccessTokenVersion = 2
        oauth2PermissionScopes = @(@{
            id = $scopeId
            value = "access_as_user"
            type = "User"
            isEnabled = $true
            adminConsentDisplayName = "Usar el orquestador Work IQ como el usuario"
            adminConsentDescription = "Permite a la página de la demo llamar al orquestador en nombre del usuario."
            userConsentDisplayName = "Usar el orquestador Work IQ en tu nombre"
            userConsentDescription = "Permite a la página de la demo llamar al orquestador en tu nombre."
        })
    }
    spa = @{ redirectUris = @("$BaseUrl/") }
}
Write-Ok "Scope access_as_user ($scopeId) y redirección SPA $BaseUrl/"

Confirm-ServicePrincipal $appId

Write-Paso "Permisos delegados: Work IQ, Graph (inicio de sesión) y el propio orquestador"
Invoke-GraphPatch $graphUrl @{
    requiredResourceAccess = @(
        @{ resourceAppId = $WorkIQAppId; resourceAccess = @(@{ id = $WorkIQAskScopeId; type = "Scope" }) },
        @{ resourceAppId = $GraphAppId; resourceAccess = @(
            @{ id = "37f7f235-527c-4136-accd-4a02d197296e"; type = "Scope" },  # openid
            @{ id = "14dad69e-099b-42c9-810b-d002981feec1"; type = "Scope" },  # profile
            @{ id = "7427e0e9-2fba-42fe-b0c0-848c9e6a8182"; type = "Scope" },  # offline_access
            @{ id = "e1fe6dd8-ba31-4d61-89e7-88639da4683d"; type = "Scope" }   # User.Read
        ) },
        @{ resourceAppId = $appId; resourceAccess = @(@{ id = $scopeId; type = "Scope" }) }
    )
}
Write-Ok "WorkIQAgent.Ask, openid, profile, offline_access, User.Read, access_as_user"
Grant-AdminConsent $appId

Write-Paso "Secreto de cliente (para OBO)"
if ((Get-EnvValue "ORCH_CLIENT_SECRET") -and (Get-EnvValue "ORCH_APP_ID") -eq $appId -and -not $RotarSecreto) {
    Write-Ok "Ya hay un secreto en .env para esta app (usa -RotarSecreto para crear otro)"
} else {
    $secreto = Invoke-Az ad app credential reset --id $appId --append --display-name "demo-orquestador" --years 1 --query password -o tsv
    Set-EnvValue "ORCH_CLIENT_SECRET" $secreto
    Write-Ok "Secreto creado (1 año) y guardado solo en .env"
}

Set-EnvValue "ORCH_APP_ID" $appId
Set-EnvValue "ORCH_BASE_URL" $BaseUrl
Write-Paso "Listo"
Write-Host "  ORCH_APP_ID=$appId guardado en .env"
Write-Host "  Arranca:  .\.venv\Scripts\python.exe -m uvicorn orquestador.main:app --port 8000" -ForegroundColor White

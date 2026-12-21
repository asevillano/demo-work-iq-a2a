# Caso 1: registro de cliente público para llamar a Work IQ y a los agentes desde la CLI.
# Equivale a la pestaña "CLI de Azure" del quickstart de Work IQ A2A.
param([string]$Nombre = "WorkIQ Demo Cliente (A2A)")

. "$PSScriptRoot\_comun.ps1"

Write-Paso "Comprobando sesión de az"
Assert-Tenant

Write-Paso "Comprobando la entidad de servicio de Work IQ en el tenant"
Confirm-ServicePrincipal $WorkIQAppId

Write-Paso "Registro de aplicación (cliente público)"
$appId = Get-OrCreateApp $Nombre @("--is-fallback-public-client", "true")
Confirm-ServicePrincipal $appId

Write-Paso "URI de redirección: navegador, MSAL nativo y broker WAM"
Invoke-Az ad app update --id $appId --is-fallback-public-client true --public-client-redirect-uris `
    "http://localhost" `
    "https://login.microsoftonline.com/common/oauth2/nativeclient" `
    "ms-appx-web://microsoft.aad.brokerplugin/$appId" | Out-Null
Write-Ok "Redirecciones configuradas y flujos de cliente público permitidos"

Write-Paso "Permiso delegado WorkIQAgent.Ask"
$tiene = Invoke-Az ad app show --id $appId --query "requiredResourceAccess[?resourceAppId=='$WorkIQAppId'].resourceAccess[].id" -o tsv
if ($tiene -notmatch $WorkIQAskScopeId) {
    Invoke-Az ad app permission add --id $appId --api $WorkIQAppId --api-permissions "$WorkIQAskScopeId=Scope" | Out-Null
}
Write-Ok "WorkIQAgent.Ask añadido"
Grant-AdminConsent $appId

Set-EnvValue "CLIENT_APP_ID" $appId
Write-Paso "Listo"
Write-Host "  CLIENT_APP_ID=$appId guardado en .env"
Write-Host "  Prueba:  .\.venv\Scripts\python.exe cliente\a2a_cli.py --agente workiq" -ForegroundColor White

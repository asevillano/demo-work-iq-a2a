// Despliegue del orquestador Work IQ A2A (caso 2) en Azure Container Apps.
//
// Crea: Log Analytics, Azure Container Registry, identidad administrada (AcrPull + rol en Foundry),
// entorno de Container Apps y la Container App (una sola réplica: las conversaciones viven en memoria).
// Lo lanza infra\deploy.ps1 en dos fases: deployApp=false (registro e identidad) → az acr build → deployApp=true.
targetScope = 'resourceGroup'

@description('Región de los recursos.')
param location string = resourceGroup().location

@description('Nombre base de los recursos (minúsculas y guiones).')
@minLength(3)
@maxLength(20)
param name string = 'workiq-a2a'

@description('false = solo registro, identidad y entorno (para poder construir la imagen); true = también la Container App.')
param deployApp bool = true

@description('Imagen del orquestador en el ACR (registro/repositorio:etiqueta). Obligatoria con deployApp=true.')
param containerImage string = ''

@description('Tenant de Microsoft Entra.')
param tenantId string = subscription().tenantId

@description('Id de cliente de la aplicación de Entra del orquestador (SPA + API, flujo OBO).')
param orchAppId string

@description('Secreto de cliente de esa aplicación (para OBO). Se guarda como secreto de la Container App.')
@secure()
param orchClientSecret string

@description('Identificadores A2A de los agentes (los de .env).')
param agentOperativaId string
param agentSoporteId string
param agentRenovacionesId string = ''

@description('Id de recurso de la cuenta de Foundry / Azure OpenAI (puede estar en otro grupo de recursos).')
param foundryResourceId string

@description('Endpoint de Azure OpenAI del recurso de Foundry.')
param azureOpenAIEndpoint string

param azureOpenAIDeployment string = 'gpt-5-mini'
param azureOpenAIApiVersion string = '2025-04-01-preview'

@allowed(['llm', 'rules'])
param routerMode string = 'llm'

@allowed(['apartados', 'integrada', 'agentes'])
param answerStyle string = 'apartados'

param a2aStreaming bool = true
param llmStreaming bool = true
param showWire bool = true
param timeZone string = 'Europe/Madrid'

param tags object = {
  proyecto: 'demo-work-iq-a2a'
}

var suffix = uniqueString(resourceGroup().id)
var appName = 'ca-${name}'
var acrPullRole = '7f951dda-4ed3-4680-a7ca-43fe172d538d'

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${name}-${suffix}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: take('acr${replace(name, '-', '')}${suffix}', 50)
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
  }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${name}'
  location: location
  tags: tags
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, identity.id, acrPullRole)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRole)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Rol «Cognitive Services OpenAI User» en el recurso de Foundry, que vive en su propio grupo de recursos.
module foundryRole 'modules/foundry-role.bicep' = {
  name: 'foundry-role-${suffix}'
  scope: resourceGroup(split(foundryResourceId, '/')[2], split(foundryResourceId, '/')[4])
  params: {
    accountName: last(split(foundryResourceId, '/'))
    principalId: identity.properties.principalId
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${name}'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: appName
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: identity.id
        }
      ]
      secrets: [
        {
          name: 'orch-client-secret'
          value: orchClientSecret
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'orquestador'
          image: containerImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            { name: 'TENANT_ID', value: tenantId }
            { name: 'ORCH_APP_ID', value: orchAppId }
            { name: 'ORCH_CLIENT_SECRET', secretRef: 'orch-client-secret' }
            { name: 'AGENT_OPERATIVA_ID', value: agentOperativaId }
            { name: 'AGENT_SOPORTE_ID', value: agentSoporteId }
            { name: 'AGENT_RENOVACIONES_ID', value: agentRenovacionesId }
            { name: 'ROUTER_MODE', value: routerMode }
            { name: 'AZURE_OPENAI_ENDPOINT', value: azureOpenAIEndpoint }
            { name: 'AZURE_OPENAI_DEPLOYMENT', value: azureOpenAIDeployment }
            { name: 'AZURE_OPENAI_API_VERSION', value: azureOpenAIApiVersion }
            { name: 'MANAGED_IDENTITY_CLIENT_ID', value: identity.properties.clientId }
            { name: 'ANSWER_STYLE', value: answerStyle }
            { name: 'A2A_STREAMING', value: a2aStreaming ? '1' : '0' }
            { name: 'LLM_STREAMING', value: llmStreaming ? '1' : '0' }
            { name: 'SHOW_WIRE', value: showWire ? '1' : '0' }
            { name: 'TIME_ZONE', value: timeZone }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/api/config', port: 8000 }
              periodSeconds: 5
              failureThreshold: 24
            }
            {
              type: 'Liveness'
              httpGet: { path: '/api/config', port: 8000 }
              periodSeconds: 30
              failureThreshold: 3
            }
          ]
        }
      ]
      // Una sola réplica: conversaciones y contextId de A2A se guardan en memoria.
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
  dependsOn: [
    acrPull
    foundryRole
  ]
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output identityClientId string = identity.properties.clientId
output appName string = deployApp ? app.name : ''
output appUrl string = deployApp ? 'https://${app!.properties.configuration.ingress.fqdn}' : ''

# Agente de GCP por A2A (Renewal Risk Analyst)

El agente ADK **Renewal Risk Analyst** (Gemini 2.5 Flash, Google Cloud) publicado como **servidor A2A** en
Cloud Run, para conectarlo desde **Copilot Studio** como *A2A agent* y llegar a él a través del gateway
de Work IQ.

```text
Orquestador ──A2A 1.0──► Gateway Work IQ ──► Agente Copilot Studio ──A2A 0.3──► Cloud Run (GCP)
                         (OBO, usuario)      «Horizonte Renovaciones»          renewal-risk-a2a
                                                                                 └─ ADK + Gemini
                                                                                    ├─ Salesforce MCP
                                                                                    ├─ ServiceNow MCP
                                                                                    └─ Vertex AI Search
```

> **Para montarlo en tu entorno:** este servidor y el agente están completos, pero el agente lee sus datos de servicios que no
> están en el repositorio (simuladores MCP de Salesforce y ServiceNow, Vertex AI Search y un bucket de contratos). Ver
> [Reproducirlo en tu entorno](../README.md#reproducirlo-en-tu-entorno).

¿Por qué Copilot Studio en medio? El gateway de Work IQ solo enruta a agentes del catálogo de Microsoft 365
Copilot del usuario, y no admite registrar URLs A2A externas. Copilot Studio sí consume agentes A2A
externos y sus agentes sí funcionan por el gateway (al contrario que los *custom engine agents*).

## Qué hay aquí

| Fichero | Para qué |
|---|---|
| `main.py` | `to_a2a(root_agent)` de ADK + tarjeta del agente + clave `X-API-Key` (middleware ASGI, no rompe SSE) |
| `renewal_risk_agent/agent.py` | Copia **sin cambios** del agente (la misma versión desplegada en Agent Engine para Agent 365) |
| `Dockerfile`, `requirements.txt` | Imagen Python 3.13 con `google-adk[a2a,mcp]==2.4.0` y `a2a-sdk==0.3.26` |
| `deploy.ps1` | Secreto, construcción (ACR → Artifact Registry) y despliegue en Cloud Run |
| `probar_a2a.py` | Cliente de prueba JSON-RPC (`message/send` y `message/stream`) |

## Despliegue

| Recurso | Valor |
|---|---|
| Servicio Cloud Run | `renewal-risk-a2a` · `us-central1` · proyecto `GCP_PROJECT` de `.env` |
| Endpoint A2A | `https://renewal-risk-a2a-<n.º-de-proyecto>.us-central1.run.app/` (la guarda `deploy.ps1` en `..\.env` como `A2A_GCP_URL`) |
| Tarjeta | `…/.well-known/agent-card.json` (y `agent.json`, `agentCard.json`…), pública y con CORS |
| Identidad | `GCP_SERVICE_ACCOUNT` de `.env` (la misma que en Agent Engine: Vertex AI, Discovery Engine, GCS) |
| Autenticación | Cabecera `X-API-Key`; valor en Secret Manager `renewal-risk-a2a-api-key` y en `..\.env` (`A2A_GCP_API_KEY`) |
| Escalado | 1 instancia fija (min = max = 1): sesiones ADK y tareas A2A en memoria, sin arranque en frío |

```powershell
.\gcp_a2a\deploy.ps1                 # construye y despliega
.\gcp_a2a\deploy.ps1 -Imagen <url>   # despliega una imagen ya subida a Artifact Registry
```

Notas del entorno:

- **Invocador público sin `allUsers`.** La política `iam.allowedPolicyMemberDomains` no permite `allUsers`,
  así que se usa `--no-invoker-iam-check` (permitido: `run.managed.requireInvokerIam` no se aplica).
  La protección es la clave.
- **La imagen se construye en Azure.** La cuenta de GCP no tiene `cloudbuild.builds.create` y esta red
  bloquea `files.pythonhosted.org`, así que se construye con `az acr build` en un ACR propio (`GCP_BUILD_ACR`)
  y se pasa con Docker Desktop a Artifact Registry (`us-central1-docker.pkg.dev/…/renewal-risk-a2a`).
- **Simuladores MCP.** Salesforce y ServiceNow (ACA, minReplicas = 1) dependen de dos App Service en plan
  gratuito que se duermen: antes de la demo, `..\despertar_mcps_a2a.ps1 -Completa`.

## Prueba

```powershell
.\.venv\Scripts\python.exe gcp_a2a\probar_a2a.py --card
.\.venv\Scripts\python.exe gcp_a2a\probar_a2a.py --sin-clave "hola"              # 401
.\.venv\Scripts\python.exe gcp_a2a\probar_a2a.py --stream "Analiza el riesgo de renovación de Fabrikam"
```

Resultados de validación: Contoso **Alto** (73 s, `message/send`, local); Fabrikam **Bajo** (24 s,
`message/stream`, Cloud Run). Responde en el idioma de la pregunta.

## Conexión desde Copilot Studio (hecha el 18/12/2026)

Agente **Horizonte Renovaciones** (en la demo se muestra como *Agente Renovaciones*), experiencia nueva de Copilot Studio. Instrucciones para pegar: [kit/agentes/horizonte-renovaciones.md](../kit/agentes/horizonte-renovaciones.md).

1. **Agentes conectados → + → Agente A2A**:
   - URL de la tarjeta: `<A2A_GCP_URL>.well-known/agent-card.json` (la URL de `A2A_GCP_URL` en `..\.env`)
     (Copilot Studio usa esta misma URL para enviar los mensajes; el servidor la acepta como endpoint).
   - Nombre: `Renewal_Risk_Analyst_GCP` (solo letras, números, `-` y `_`). Descripción: la de la tarjeta.
   - Autenticación: **Clave API**, **Encabezado**, `X-API-Key`; el valor es `A2A_GCP_API_KEY` del `..\.env`.
2. Instrucciones: delegar siempre en el agente A2A, pasar la petición tal cual, devolver la respuesta
   completa en español de España y no aprobar nunca el envío del correo.
3. **Disparadores → Copilot → Chat with the agent** (sin disparador no se ejecuta), **Publicar** y
   añadirlo en Microsoft 365 Copilot con **Copy can use link → Copilot**.
4. Id de agente en el gateway de Work IQ: `AGENT_RENOVACIONES_ID` en `..\.env` (sale de la URL de
   Microsoft 365 Copilot: `…/agents/copilotstudio/<id>/…`).

Comportamientos de Copilot Studio que el servidor tolera:

| Qué hace Copilot Studio | Qué hace el servidor |
|---|---|
| Lee la tarjeta desde el navegador (autorrelleno) y prueba `agentcard.json`, `agentCard.json`… | Sirve la tarjeta en todas esas rutas con CORS |
| Envía los mensajes JSON-RPC a la URL de la tarjeta | Los acepta allí (con la clave) igual que en `/` |
| Reenvía en cada turno el `task_id` de la tarea anterior, ya completada (error `-32602`) | Quita ese `taskId` y abre una tarea nueva en el mismo `contextId` |

Correcciones del servidor sobre ADK 2.4 (20/12/2026):

| Problema | Qué hace el servidor |
|---|---|
| **Sesión MCP caducada.** Si la réplica de un simulador MCP se reinicia, pierde sus sesiones en memoria y responde 404 a la anterior. ADK sigue considerándola viva y el agente se queda sin esas herramientas («Tool 'list_accounts' not found») hasta reiniciar Cloud Run | Si un toolset MCP no puede listar sus herramientas, cierra su sesión y lo reintenta una vez. Probado reiniciando `salesforce-mcp`: el log muestra «…no responde con la sesión actual (Session terminated): se abre una nueva» y la petición termina bien |
| **Error que se queda en «working».** Cuando el agente falla, el ejecutor A2A de ADK publica el error con `final=true` pero en estado `working`. Copilot Studio esperaba una respuesta que no llegaba y la app cortaba a los 3 minutos (`ReadTimeout`) | Si la respuesta final de una tarea está en `working`, la devuelve como `failed`, en `message/send` (JSON) y en `message/stream` (SSE). El error llega en segundos |

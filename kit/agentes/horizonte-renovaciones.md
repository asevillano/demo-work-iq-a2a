# Horizonte Renovaciones (Copilot Studio + agente A2A externo) · opcional

En la demo se muestra como **Agente Renovaciones**. Es un agente de Copilot Studio que no razona por sí mismo: delega cada petición en un **agente A2A externo** (en la demo, el agente de Google Cloud de [gcp_a2a/](../../gcp_a2a/README.md)) y devuelve su respuesta. Sirve para enseñar que, a través de Work IQ, el orquestador llega también a agentes de otras nubes.

Puedes conectar **cualquier agente con un servidor A2A** accesible por HTTPS. El de la demo necesita además sus propios datos (simuladores MCP de Salesforce y ServiceNow y Vertex AI Search), que no forman parte de este repositorio: ver [Agentes de otras nubes](../../README.md#agentes-de-otras-nubes-el-agente-de-google-cloud).

## Pasos en Copilot Studio (experiencia nueva)

1. **Crear** un agente con el nombre `Horizonte Renovaciones`.
2. **Agentes conectados › + › Agente A2A**:

   | Campo | Valor |
   |---|---|
   | URL de la tarjeta | `https://<tu-servidor-a2a>/.well-known/agent-card.json` (en la demo, `A2A_GCP_URL` de `.env` + `.well-known/agent-card.json`) |
   | Nombre | Solo letras, números, `-` y `_`; por ejemplo, `Renewal_Risk_Analyst_GCP` |
   | Descripción | La de la tarjeta del agente |
   | Autenticación | **Clave API** › **Encabezado** › `X-API-Key`, con el valor de `A2A_GCP_API_KEY` de `.env` (o la que use tu servidor) |

3. **Instrucciones** (abajo).
4. **Disparadores › Copilot › Chat with the agent**. Sin este disparador el agente no se ejecuta desde Microsoft 365 Copilot ni desde el gateway de Work IQ.
5. **Publicar** y añadirlo a Microsoft 365 Copilot: **Compartir › Copy can use link › Copilot**, abrir el enlace y **Agregar**.
6. Copiar su identificador A2A con `cliente\listar_agentes.py --buscar renovaciones --env` y guardarlo en `.env` como `AGENT_RENOVACIONES_ID`.

## Instrucciones

```text
Eres un intermediario con el agente conectado Renewal_Risk_Analyst_GCP, que analiza el riesgo de renovación de clientes con datos de CRM, incidencias, uso del producto y contratos.
Delega siempre la petición del usuario en ese agente, tal cual, sin reformularla ni añadir supuestos. No respondas con tu propio conocimiento.
Empieza la respuesta directamente con la respuesta del agente, sin presentaciones ni frases como "El agente dice".
No resumas ni recortes su respuesta: conserva las tablas, las cifras, las acciones y el borrador de correo.
Adapta el texto a español de España si llega en otro idioma o variante.
Nunca apruebes ni confirmes el envío de un correo: el borrador queda siempre sin enviar.
Si hay algo que advertir (un dato que no se ha podido obtener, un error del agente), añade una única línea al final que empiece por "Nota:".
Mantén la conversación: en los turnos siguientes pasa también la petición al mismo agente, que conserva el contexto.
```

## Respuestas esperadas (agente de la demo)

| Mensaje | Respuesta correcta |
|---|---|
| `Analiza el riesgo de renovación de Fabrikam` | Riesgo **bajo**, tabla de uso, incidencias, oportunidad y borrador de correo **no enviado** (25-60 s) |
| `Cambia el asunto del correo por "Revisión de la renovación 2026"` (misma conversación) | Solo cambia el asunto: el agente externo mantiene el contexto (~15 s) |

# Demo Work IQ A2A: Microsoft Copilot y tus agentes por un mismo protocolo

Demo de **Work IQ A2A**: una aplicación habla con **Microsoft Copilot** y con **agentes propios** (de Agent Builder, de Copilot Studio y, a través de Copilot Studio, de otra nube) por el protocolo abierto **A2A**, siempre con la **identidad del usuario** y sus permisos de Microsoft 365.

- **Caso 1, llamar a un agente por A2A (opcional, por consola).** Una CLI en Python habla por A2A v1.0, a través del gateway de Work IQ, con **Microsoft Copilot** (el agente por defecto del gateway) y con tres agentes: **Agente Operativa** (Agent Builder), **Agente Soporte** (Copilot Studio) y **Agente Renovaciones** (Copilot Studio, que delega por A2A en un agente de **Google Cloud**).
- **Caso 2, orquestador multiagente.** Una web (FastAPI + MSAL.js) inicia sesión con el usuario, cambia su token por uno de Work IQ con **On-Behalf-Of** y un modelo de Foundry decide a qué agentes llamar, en qué orden y con qué pregunta; después redacta una única respuesta.

La demo se construyó y validó en un tenant interno de demostración. Este documento explica cómo **montarla en tu propio tenant**: todo el contenido de negocio es **sintético** (la entidad ficticia *Banco Horizonte Demo*) y viene en [kit/](kit/README.md).

## Contenido

- [Qué es Work IQ A2A](#qué-es-work-iq-a2a)
- [La solución](#la-solución) y [Arquitectura](#arquitectura)
- [Casos de uso](#casos-de-uso)
- [Video de demo](#video-de-demo)
- [Requisitos](#requisitos)
- [Montaje en tu tenant](#montaje-en-tu-tenant), paso a paso, y [Configuración](#configuración-env)
- [Añadir, cambiar o quitar agentes](#añadir-cambiar-o-quitar-agentes)
- [Despliegue en Azure](#despliegue-en-azure)
- [Guion de la demo](#guion-de-la-demo-25-30-min) y [Resultados de referencia](#resultados-de-referencia)
- Cómo funciona por dentro: [Cómo decide el orquestador](#cómo-decide-el-orquestador-modo-auto) · [Streaming](#respuestas-en-streaming) · [Conectores y aptitudes](#conectores-y-aptitudes-del-usuario-por-a2a) · [Agentes de otras nubes](#agentes-de-otras-nubes-el-agente-de-google-cloud)
- [Solución de problemas](#solución-de-problemas) · [Pruebas](#pruebas) · [Limpieza](#limpieza-después-de-la-demo) · [Referencias](#referencias)

## Qué es Work IQ A2A

**Work IQ** es la capa de inteligencia del trabajo de Microsoft 365 Copilot: entiende el correo, el calendario, Teams, SharePoint, OneDrive y los sistemas conectados de cada usuario, respetando sus permisos. Su **API** permite que aplicaciones y agentes propios la usen; una de sus superficies es un **gateway A2A** ([Agent2Agent](https://a2a-protocol.org), estándar abierto para que agentes de distintos proveedores se comuniquen).

```text
Tu aplicación ── token del usuario (WorkIQAgent.Ask) ──► https://workiq.svc.cloud.microsoft/a2a/
                                                          ├── sin id de agente ──► Microsoft Copilot
                                                          └── /{id-de-agente}/ ──► agentes del Microsoft 365 Copilot del usuario
```

| Pieza | Cómo funciona |
|---|---|
| **Gateway** | Una sola entrada, `https://workiq.svc.cloud.microsoft/a2a/`, que autentica, aplica la gobernanza del tenant, factura y enruta al agente |
| **Agentes** | Sin identificador responde **Microsoft Copilot**. Con identificador, cualquier agente del **catálogo de Microsoft 365 Copilot del usuario**: declarativos (Agent Builder, Agents Toolkit) y de Copilot Studio. Para el gateway todos son agentes del mismo nivel ([qué agentes funcionan](#qué-agentes-se-pueden-usar)) |
| **Descubrimiento** | Cada agente publica su **agent card** en `…/a2a/{id}/.well-known/agent-card.json` (la de Copilot, en `…/a2a/.well-known/agent-card.json`): nombre, descripción, capacidades y URL del endpoint. El catálogo del usuario se obtiene con `GET /a2a/.agents` (sin documentar; es lo que usa `workiq list-agents`) |
| **Protocolo** | A2A **v1.0** sobre JSON-RPC 2.0, con la cabecera `A2A-Version: 1.0`. Métodos `SendMessage` (respuesta completa), `SendStreamingMessage` (eventos SSE: estados, texto por trozos y artefacto final con citas) y `GetTask` |
| **Conversación** | Cada respuesta trae un `contextId`; enviarlo en el siguiente mensaje continúa la misma conversación con el agente |
| **Contexto** | En `metadata.Location` el cliente envía la zona horaria del usuario, para que «hoy» o «esta semana» no se resuelvan en UTC |
| **Identidad** | Token de Entra del usuario con audiencia `api://workiq.svc.cloud.microsoft` y permiso **delegado** `WorkIQAgent.Ask`. Una app de escritorio usa un **cliente público** (caso 1); un servicio web cambia el token del usuario con **On-Behalf-Of** (caso 2). No hay permisos de aplicación: el agente ve **solo lo que ve el usuario** |
| **Datos del usuario** | Microsoft Copilot usa los datos de Microsoft 365 y también los **conectores y aptitudes** que el usuario tiene activados en Copilot Chat, sin código adicional |
| **Facturación** | Por uso, en créditos de Copilot, a través de una directiva de gasto que incluye la **API de Work IQ** |

Una llamada, tal como la envía [workiq/a2a.py](workiq/a2a.py):

```http
POST https://workiq.svc.cloud.microsoft/a2a/<id-del-agente>/     (la URL de su agent card)
Authorization: Bearer <token del usuario para api://workiq.svc.cloud.microsoft>
A2A-Version: 1.0
Content-Type: application/json

{"jsonrpc": "2.0", "id": "…", "method": "SendMessage",
 "params": {"message": {"role": "ROLE_USER", "messageId": "…",
                        "parts": [{"text": "¿Quién autoriza 12.500 EUR de importe inicial simulado?"}],
                        "contextId": "… (desde el segundo turno)",
                        "metadata": {"Location": {"timeZone": "Europe/Madrid", "timeZoneOffset": 60}}}}}
```

La respuesta es una **tarea** (`TASK_STATE_COMPLETED`) con el texto en `artifacts[].parts[]`, las citas a los documentos y el `contextId`. En la web de la demo, el desplegable «JSON-RPC» de la traza muestra cada petición y respuesta reales.

**Qué no hace (diciembre de 2026).** El gateway no admite registrar agentes A2A externos (solo enruta al catálogo de Microsoft 365 Copilot) y los *custom engine agents* devuelven respuestas vacías. La forma de llegar a un agente de otra nube es conectarlo a un agente de Copilot Studio: [Agentes de otras nubes](#agentes-de-otras-nubes-el-agente-de-google-cloud).

## La solución

| Agente (nombre en la demo) | Nombre real en Microsoft 365 | Tipo | Qué hace | Fuente |
|---|---|---|---|---|
| **Microsoft Copilot** | — (agente por defecto del gateway) | Copilot | Correo, reuniones, Teams, documentos, conectores y aptitudes del usuario, conocimiento general | Microsoft 365 del usuario |
| **Agente Operativa** | Horizonte Operativa | Declarativo (Agent Builder) | Procedimientos de alta, autorizaciones por importe y documentación | Biblioteca `OperativaDemo` de SharePoint |
| **Agente Soporte** | Horizonte Soporte | Copilot Studio | Clasifica incidencias (P1/P2/P3) y prepara borradores sin registrarlos; pide los datos que faltan | Biblioteca `OperativaDemo` |
| **Agente Renovaciones** (opcional) | Horizonte Renovaciones | Copilot Studio + agente A2A externo | Riesgo de renovación de un cliente y borrador de correo, delegando en un agente ADK + Gemini en Google Cloud | Salesforce, ServiceNow y contratos (en GCP) |

En la web, la CLI, la traza y las respuestas del orquestador los agentes se muestran con el nombre de la primera columna ([workiq/config.py](workiq/config.py)); las agent cards del gateway devuelven el nombre real.

### Componentes

| Ruta | Qué es |
|---|---|
| [workiq/a2a.py](workiq/a2a.py) | Cliente A2A v1.0: agent card, `SendMessage` y `SendStreamingMessage`, `contextId`, `Location`, errores con pistas |
| [workiq/config.py](workiq/config.py) | Lee `.env` y define los cuatro destinos |
| [cliente/a2a_cli.py](cliente/a2a_cli.py) | CLI del caso 1 |
| [cliente/listar_agentes.py](cliente/listar_agentes.py) | Agentes del Microsoft 365 Copilot de un usuario: identificadores, tipo, agent card, prueba por A2A y líneas para `.env` |
| [orquestador/](orquestador/) | Caso 2: [auth.py](orquestador/auth.py) (JWT + OBO), [router.py](orquestador/router.py) (LLM con herramientas y plan B por reglas), [main.py](orquestador/main.py) (API) y [static/](orquestador/static/) (UI) |
| [gcp_a2a/](gcp_a2a/README.md) | Servidor A2A del agente de Google Cloud en Cloud Run (lo consume Agente Renovaciones) |
| [despertar_mcps_a2a.ps1](despertar_mcps_a2a.ps1) | Despierta los simuladores MCP y comprueba la cadena del agente de GCP antes de la demo |
| [infra/](infra/) · [Dockerfile](Dockerfile) | Despliegue del orquestador en Azure Container Apps con Bicep (ver [Despliegue en Azure](#despliegue-en-azure)) |
| [kit/](kit/README.md) | Contenido sintético de SharePoint (8 Word), instrucciones de los agentes y preguntas de prueba |
| [Script demo.txt](Script%20demo.txt) | Las consultas de la demo, en orden, para copiarlas |
| [setup/](setup/) | Scripts idempotentes de registro en Entra; rellenan `.env` |
| [tests/](tests/) | 47 pruebas con un gateway simulado (también en streaming) |

## Arquitectura

```mermaid
flowchart LR
    USER["Usuario en Edge<br/>página web de la demo"]

    subgraph Orq["Orquestador · web + API"]
        ORQ["valida el token y hace OBO<br/>decide los agentes<br/>los llama por A2A"]
    end

    subgraph Azure["Azure · tu tenant"]
        ENTRA["Microsoft Entra ID<br/>inicio de sesión y tokens"]
        FOUNDRY["Foundry · gpt-5-mini<br/>decide qué agentes usar"]
    end

    subgraph WIQ["Work IQ"]
        GW["Gateway A2A<br/>token del usuario · créditos · gobernanza"]
    end

    subgraph Agentes["Agentes del usuario"]
        COP["Microsoft Copilot<br/>agente por defecto"]
        OPE["Agente Operativa<br/>Agent Builder"]
        SOP["Agente Soporte<br/>Copilot Studio"]
        REN["Agente Renovaciones<br/>Copilot Studio"]
    end

    M365[("Microsoft 365 · Work IQ<br/>correo, calendario, Teams,<br/>SharePoint, OneDrive")]
    GCP["Google Cloud · Cloud Run<br/>agente ADK + Gemini"]

    USER -- "1 · inicia sesión" --> ENTRA
    USER -- "2 · pregunta" --> ORQ
    ORQ -- "3 · OBO" --> ENTRA
    ORQ -- "4 · ¿qué agentes?" --> FOUNDRY
    ORQ -- "5 · A2A con el token del usuario" --> GW
    GW -- "sin id" --> COP
    GW -- "con id" --> OPE
    GW -- "con id" --> SOP
    GW -- "con id" --> REN
    COP --> M365
    OPE --> M365
    SOP --> M365
    REN -- "A2A" --> GCP
```

1. **Inicia sesión.** El usuario abre la web en Edge y entra con su cuenta de Microsoft Entra ID.
2. **Pregunta.** La web envía la pregunta al orquestador con el token del usuario y recibe en directo el progreso y la respuesta.
3. **OBO.** El orquestador comprueba el token y pide a Entra uno nuevo **del mismo usuario** para Work IQ (*On-Behalf-Of*).
4. **¿Qué agentes?** En modo Auto, `gpt-5-mini` en Foundry decide a qué agentes llamar y en qué orden; en llamada directa a un agente, este paso no existe.
5. **A2A.** El orquestador llama al gateway de Work IQ con el token del usuario. Sin identificador de agente responde **Microsoft Copilot**; con identificador, el gateway lo envía al agente: **Operativa**, **Soporte** o **Renovaciones**, que a su vez delega por A2A en un agente de Google Cloud ([gcp_a2a/](gcp_a2a/README.md)). Las respuestas vuelven por el mismo camino y el orquestador las combina.

La CLI del caso 1 ([cliente/a2a_cli.py](cliente/a2a_cli.py)) no aparece en el diagrama: es una herramienta opcional que se salta el orquestador y llama directamente al gateway con su propio token.

<details>
<summary>Versión en texto (si tu visor no muestra Mermaid)</summary>

```text
 Usuario en Edge ──1 inicia sesión──► Microsoft Entra ID ◄──3 OBO──┐
      │                                                            │
      2 pregunta                                                   │
      ▼                                                            │
 Orquestador (web + API) ──────────────────────────────────────────┘
      │  ◄──4 ¿qué agentes?──► Foundry · gpt-5-mini
      5 A2A con el token del usuario
      ▼
 Gateway A2A de Work IQ ──sin id──► Microsoft Copilot ──────┐
                        ──con id──► Agente Operativa ───────┼──► Microsoft 365 (correo, Teams, SharePoint…)
                        ──con id──► Agente Soporte ─────────┘
                        ──con id──► Agente Renovaciones ──A2A──► Google Cloud (ADK + Gemini)
```

</details>

Work IQ es la **plataforma** por la que entran todas las llamadas (gateway A2A, permiso `WorkIQAgent.Ask`, facturación por créditos y gobernanza) y la capa de inteligencia sobre la que razonan los agentes. Quien responde sin identificador de agente es **Microsoft Copilot**: así se presenta en la agent card del gateway (`/a2a/.well-known/agent-card.json`, *«An AI-powered assistant that helps users with business-related tasks…»*). Para el gateway, Copilot y los agentes especializados son agentes del mismo nivel.

Todas las llamadas son **delegadas**: Microsoft Copilot y los agentes ven solo lo que puede ver el usuario que ha iniciado sesión, ya sea el presentador o el lector.

### Componentes del diagrama

| Bloque | Componente | Qué es, en breve | Qué hace en la demo |
|---|---|---|---|
| Usuario | **Usuario en Edge · página web (MSAL.js)** | La web de la demo. **MSAL.js** es la librería de Microsoft para iniciar sesión con Entra ID y obtener tokens desde el navegador | La interfaz de la demo ([orquestador/static/](orquestador/static/)): HTML y JavaScript sin framework que sirve el propio orquestador en `http://localhost:8000`. Usa **MSAL.js** (Microsoft Authentication Library para el navegador, incluida en `vendor/`) para iniciar sesión con Entra por redirección y pedir, de forma silenciosa, un token para el orquestador (`api://<ORCH_APP_ID>/access_as_user`), que guarda en `sessionStorage`. Envía cada pregunta a `/api/chat/stream` con ese token en la cabecera `Authorization` y lee la respuesta SSE con `fetch` (`EventSource` no admite POST ni cabeceras). Pinta el chat, los botones de agentes, las sugerencias y la **traza A2A** en directo. Edge, porque tiene la sesión de Windows y el broker de autenticación |
| Orquestador | **Orquestador · web + API (FastAPI)** | Servidor web en Python (**FastAPI** es un framework para crear APIs) que recibe las preguntas y coordina a los agentes | Servidor web en Python ([orquestador/main.py](orquestador/main.py)) que sirve la página y expone la API: `/api/config` (configuración pública para MSAL.js), `/api/chat/stream` (pregunta con progreso por SSE), `/api/chat` (igual, sin streaming), `/api/agentes` (agent cards) y `/api/reset` (nueva conversación). Guarda en memoria las conversaciones de cada usuario y los `contextId` de cada agente. Corre en local con `start.ps1` o en Azure Container Apps |
| Orquestador (por dentro) | **`auth.py` · valida el token y hace OBO** | Módulo de seguridad: comprueba el token del usuario (**JWT**, token firmado de Entra) y lo cambia por uno para Work IQ (**OBO**, *On-Behalf-Of*) | Seguridad de la API ([orquestador/auth.py](orquestador/auth.py)). **Valida** el token del navegador: firma con las claves públicas de Entra, emisor, audiencia (el orquestador), caducidad, tenant (`tid`) y permiso `access_as_user` (`scp`); si algo falla, responde 401/403. Después hace el **On-Behalf-Of**: con su secreto (`ORCH_CLIENT_SECRET`) cambia ese token por otro **del mismo usuario** para Work IQ (`api://workiq.svc.cloud.microsoft`, permiso `WorkIQAgent.Ask`) |
| Orquestador (por dentro) | **`router.py` · decide los agentes** | Módulo que decide a qué agentes llamar: con un modelo de lenguaje (**tool calling**: el modelo elige herramientas) o con palabras clave | El cerebro del modo Auto ([orquestador/router.py](orquestador/router.py)). Presenta cada agente al modelo como una **herramienta** (`consultar_workiq`, `consultar_operativa`…) y repite hasta 6 pasos: el modelo pide herramientas, el código las ejecuta en paralelo y le devuelve las respuestas; cuando no pide más, su texto es la respuesta final, en apartados. Aplica las reglas del prompt y quita los ofrecimientos finales. **Plan B** (`ROUTER_MODE=rules`): sin modelo, elige agentes por palabras clave. En llamada directa a un agente no interviene el modelo |
| Orquestador (por dentro) | **`workiq/a2a.py` · los llama por A2A** | Módulo que implementa el protocolo **A2A** (*Agent2Agent*, estándar abierto para que agentes se comuniquen) | Cliente del protocolo ([workiq/a2a.py](workiq/a2a.py)), que también usa la CLI opcional. Descarga la agent card de cada agente, envía `SendMessage` o `SendStreamingMessage` (JSON-RPC 2.0 con la cabecera `A2A-Version: 1.0`), añade la zona horaria del usuario (`metadata.Location`) y el `contextId` de la conversación, reconstruye la respuesta a partir de los eventos SSE y extrae el texto y las citas. Lista el catálogo del usuario (`/a2a/.agents`) y traduce los errores del gateway en pistas |
| Azure · tu tenant | **Microsoft Entra ID** | El servicio de identidad de Microsoft (antes Azure AD): usuarios, aplicaciones y tokens | El proveedor de identidad. Autentica a los usuarios y emite los tokens: el de la web para el orquestador y el que cambia el orquestador por OBO para Work IQ. Tiene registradas las dos aplicaciones de la demo y el consentimiento de administrador de `WorkIQAgent.Ask` |
| Azure · tu tenant | **Foundry · gpt-5-mini** | Plataforma de modelos de IA de Microsoft (**Microsoft Foundry**) con el modelo de lenguaje `gpt-5-mini` de OpenAI | Modelo de Microsoft Foundry (Azure OpenAI) que usa `router.py` en modo Auto, con *tool calling*, para repartir la petición entre agentes y redactar la respuesta final. El orquestador se autentica con Entra ID (tu `az login` en local, una identidad administrada en Azure), sin claves. No ve los datos de Microsoft 365 directamente: solo las respuestas que le devuelven los agentes |
| Work IQ | **Gateway A2A · token del usuario · créditos · gobernanza** | Punto de entrada de Work IQ para hablar A2A con Copilot y los agentes del usuario (**JSON-RPC**: formato de llamada en JSON) | La entrada única, `https://workiq.svc.cloud.microsoft/a2a/`. Comprueba el token del usuario (audiencia Work IQ y permiso `WorkIQAgent.Ask`), aplica la directiva de gasto (créditos de Copilot) y la gobernanza del tenant, publica las agent cards y enruta cada mensaje: sin identificador, a Microsoft Copilot; con identificador, al agente del catálogo de Microsoft 365 Copilot del usuario |
| Agentes del usuario | **Microsoft Copilot · agente por defecto** | El Microsoft 365 Copilot del usuario, accesible como un agente más | El Microsoft 365 Copilot del usuario, expuesto como agente A2A. Responde con el correo, el calendario, Teams y los documentos del usuario, con los conectores y aptitudes que tenga activados en Copilot Chat (Salesforce, SAS Viya…) y con conocimiento general. En el orquestador es el destino por defecto de todo lo que no sea de un agente especializado |
| Agentes del usuario | **Agente Operativa · Agent Builder** | Agente declarativo (instrucciones + fuentes de SharePoint) creado sin código con **Agent Builder** | Agente **declarativo** *Horizonte Operativa*, creado con Agent Builder desde la biblioteca `OperativaDemo` de SharePoint ([kit](kit/agentes/horizonte-operativa.md)). Responde sobre los procedimientos sintéticos de Cuenta Nexo Demo: documentación de alta, autorizaciones por importe (tramos A/B/C) y lo que «no consta». Usa el motor de Copilot con unas instrucciones y fuentes acotadas |
| Agentes del usuario | **Agente Soporte · Copilot Studio** | Agente creado en **Copilot Studio**, la herramienta de Microsoft para construir agentes con poco código | Agente *Horizonte Soporte* de Copilot Studio, publicado en Microsoft 365 Copilot ([kit](kit/agentes/horizonte-soporte.md)). Clasifica incidencias del simulador de altas (P1/P2/P3) con el catálogo de `OperativaDemo`, pide los datos que faltan (oficinas, bloqueo, alternativa) y prepara un borrador de ficha **sin registrarla** |
| Agentes del usuario | **Agente Renovaciones · Copilot Studio** | Agente de Copilot Studio que hace de puente hacia un agente de otra nube | Agente *Horizonte Renovaciones* de Copilot Studio que **no razona por sí mismo**: tiene conectado un agente A2A externo y le pasa cada petición ([kit](kit/agentes/horizonte-renovaciones.md)). Es el puente para llegar a un agente de otra nube, porque el gateway no admite registrar agentes A2A externos ([Agentes de otras nubes](#agentes-de-otras-nubes-el-agente-de-google-cloud)) |
| Google Cloud | **Cloud Run · agente ADK + Gemini** | Agente de Google (**ADK**: Agent Development Kit; **Gemini**: su modelo) publicado en **Cloud Run**, el servicio de contenedores de Google Cloud | Agente *Renewal Risk Analyst* de Google ([gcp_a2a/](gcp_a2a/README.md)): un agente ADK con Gemini 2.5 Flash publicado como servidor A2A 0.3 en Cloud Run (`renewal-risk-a2a`) y protegido con una clave (`X-API-Key`). Analiza el riesgo de renovación de un cliente con datos de Salesforce y ServiceNow (por MCP), uso del producto y contratos (Vertex AI Search), y redacta un correo de customer success que no envía. No recibe la identidad del usuario: solo la clave de la conexión de Copilot Studio |
| Microsoft 365 | **Microsoft 365 · Work IQ** | Los datos de trabajo del usuario y la capa de inteligencia de Microsoft que los interpreta con sus permisos | Los datos de trabajo del usuario (correo, calendario, Teams, SharePoint, OneDrive) y la capa de inteligencia de Work IQ, que los entiende respetando los permisos de cada usuario. Microsoft Copilot y los agentes de Microsoft 365 razonan sobre ella; por eso el lector no ve el documento restringido que sí ve el presentador |

Las filas «Orquestador (por dentro)» son las tres piezas del cuadro del orquestador. La CLI opcional del caso 1 no está en el diagrama: usa `workiq/a2a.py` con su propio token, sin orquestador.

## Casos de uso

| # | Caso de uso | Qué demuestra | Escena del guion |
|---|---|---|---|
| 1 | **Una aplicación propia consulta Microsoft 365 en nombre del usuario** | Sin integrar Graph ni montar RAG: Microsoft Copilot responde con el correo, el calendario y los documentos del usuario | 1, 6 |
| 2 | **Llamar a un agente concreto del usuario** | Los agentes de Agent Builder y Copilot Studio son accesibles por un estándar abierto, con su agent card | 2, 3 |
| 3 | **Conversaciones de varios turnos** | El `contextId` mantiene el contexto: el agente pide un dato y el siguiente mensaje lo completa | 4 |
| 4 | **Controles del agente** | El agente se niega a ejecutar acciones que no tiene (abrir tickets, enviar correos) | 5 |
| 5 | **Orquestación multiagente con dependencias** | Un modelo reparte una petición compuesta, llama en paralelo a lo independiente, pasa datos de un agente a otro y redacta una única respuesta | 6 |
| 6 | **Permisos del usuario de extremo a extremo** | Misma aplicación y misma pregunta; el presentador ve un documento restringido y el lector no. Lo decide SharePoint, no el código | 7 |
| 7 | **Conectores y aptitudes del usuario sin código** | Lo que el usuario tiene activado en Copilot Chat (Salesforce, sistemas propios…) también responde por A2A | 8 (opcional) |
| 8 | **Agentes de otras nubes** | A2A en los dos extremos: Work IQ → Copilot Studio → agente en Google Cloud | 8b (opcional) |
| 9 | **Experiencia en tiempo real** | Streaming de estados y texto de cada agente y de la respuesta final | 3, 6 |

Patrones que la demo traslada a proyectos reales:

- **Portales y aplicaciones de negocio** que añaden un asistente con el contexto de trabajo del usuario, sin copiar datos fuera de Microsoft 365.
- **Agentes de otras plataformas** (Google, AWS, SAP, desarrollos propios) que necesitan el contexto de Microsoft 365 de un usuario: el patrón OBO + Work IQ de [orquestador/auth.py](orquestador/auth.py).
- **Orquestadores corporativos** que reparten el trabajo entre agentes de distintos departamentos, publicados una vez en Microsoft 365 Copilot y reutilizados desde cualquier aplicación.
- **Gobierno centralizado**: las llamadas por A2A pasan por el mismo gateway, la misma facturación y la misma gobernanza que el resto de Microsoft 365 Copilot.

## Video de demo

La web de la demo de principio a fin (unos 7 min, sin audio): consultas a Microsoft Copilot (reuniones, Salesforce, el tiempo), a los agentes especializados y al modo Auto con una petición de varias partes, con la traza A2A en directo a la derecha.

![Demo del orquestador Work IQ A2A](Demo%20Orquestador%20Work%20IQ%20-%20A2A.gif)

Si no se reproduce o se ve pequeño, ábrelo a tamaño completo: [Demo Orquestador Work IQ - A2A.gif](Demo%20Orquestador%20Work%20IQ%20-%20A2A.gif).

## Requisitos

### Microsoft 365 y Azure

| Requisito | Para qué | Notas |
|---|---|---|
| Tenant de Microsoft 365 con **Microsoft 365 Copilot** para **dos usuarios** | Presentador (administrador) y lector (sin privilegios), para la escena de permisos | Copilot Chat sin licencia no basta: los agentes de SharePoint y el acceso a los datos de la organización necesitan la licencia |
| **Administrador global** (al menos una vez) | Habilitar la API de Work IQ, crear la entidad de servicio y conceder el consentimiento de `WorkIQAgent.Ask` | Después basta con el presentador |
| **Suscripción de Azure** | Facturación por uso de la API de Work IQ y modelo de Foundry del orquestador; opcionalmente, el despliegue en Container Apps | Rol Propietario o Colaborador + Administrador de acceso de usuarios para asignar roles |
| **Facturación por uso de Work IQ** | Sin ella, todas las llamadas devuelven 403 | [Habilitar el tenant para Work IQ](https://learn.microsoft.com/es-es/microsoft-365/copilot/extensibility/work-iq/enable-work-iq) |
| **SharePoint** | Sitio con las bibliotecas del [kit](kit/README.md) | Puede ser un sitio nuevo y privado |
| **Copilot Studio** | Horizonte Soporte (y Horizonte Renovaciones) | Entorno donde el presentador pueda crear y publicar en Microsoft 365 Copilot |
| **Modelo en Foundry** (`gpt-5-mini`) | Orquestador en modo Auto | Opcional: sin modelo, el orquestador funciona con reglas (`-Reglas`) |

### Equipo del presentador

| Herramienta | Versión | Para qué |
|---|---|---|
| Windows con PowerShell | 5.1 o 7 | Scripts de montaje y arranque |
| [Python](https://www.python.org/downloads/) | 3.13 o posterior (probado con 3.13 y 3.14) | CLI, orquestador y pruebas |
| [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) | Reciente | Registro en Entra, Foundry, `az login` para el modelo y despliegue en Azure |
| Microsoft Edge | — | La web del caso 2 y un perfil o ventana InPrivate para el lector |
| Git | — | Clonar el repositorio |
| [Node.js](https://nodejs.org) | Opcional | Solo para regenerar los Word del kit |
| gcloud y Docker Desktop | Opcional | Solo para desplegar el agente de Google Cloud |

### Coste

- **API de Work IQ:** cada llamada A2A consume créditos de Copilot según la directiva de gasto; pon un límite mensual.
- **Foundry:** tokens de `gpt-5-mini` (unos pocos céntimos por petición en modo Auto).
- **Copilot Studio:** mensajes de Horizonte Soporte y Horizonte Renovaciones.
- **Opcionales:** Container Apps (una réplica fija, ACR Basic y Log Analytics) y Cloud Run (una instancia siempre encendida).

## Montaje en tu tenant

| Paso | Qué | Quién | Tiempo |
|---|---|---|---|
| [1](#paso-1-preparar-el-equipo) | Clonar el repositorio y preparar Python | Presentador | 5 min |
| [2](#paso-2-habilitar-la-api-de-work-iq) | Facturación por uso y entidad de servicio de Work IQ | Administrador global | 10 min + 15-30 min de espera |
| [3](#paso-3-usuarios-copilot-y-agentes-de-la-organización) | Licencias, usuarios y permisos para agentes | Administrador | 10 min |
| [4](#paso-4-contenido-de-sharepoint-y-agentes) | Sitio de SharePoint, documentos y agentes ([kit](kit/README.md)) | Presentador | 1 h + indexación |
| [5](#paso-5-registrar-las-aplicaciones-en-entra) | Registrar las dos aplicaciones en Entra | Administrador | 5 min |
| [6](#paso-6-modelo-de-foundry-para-el-orquestador) | Modelo `gpt-5-mini` en Foundry | Presentador con permisos en Azure | 10 min |
| [7](#paso-7-identificadores-de-los-agentes) | Identificadores A2A de los agentes en `.env` | Presentador | 5 min |
| [8](#paso-8-opcional-probar-el-caso-1-cli) | Opcional: probar el caso 1 (CLI) | Presentador | 5 min |
| [9](#paso-9-arrancar-el-caso-2-web) | Arrancar y probar el caso 2 (web) | Presentador | 10 min |
| [10](#paso-10-opcional-agente-de-otra-nube) | Opcional: agente de otra nube | Presentador | Variable |
| [11](#paso-11-opcional-conectores-y-aptitudes) | Opcional: conectores y aptitudes del usuario | Presentador | Variable |
| [12](#paso-12-comprobación-final) | Comprobación final | Presentador y lector | 15 min |

### Paso 1. Preparar el equipo

```powershell
git clone https://github.com/asevillano/demo-work-iq-a2a.git
cd demo-work-iq-a2a
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
az login --tenant <tu-tenant>.onmicrosoft.com --allow-no-subscriptions
```

No hace falta crear `.env` a mano: los scripts del paso 5 lo copian de [.env.example](.env.example) y guardan ahí el tenant de tu sesión de `az`. **No compartas `.env`**: tendrá el secreto del orquestador (está en `.gitignore`).

### Paso 2. Habilitar la API de Work IQ

Una sola vez por tenant, con un **administrador global**:

1. **Facturación por uso.** En el [Centro de administración de Microsoft 365](https://admin.cloud.microsoft) › **Copilot** › **Administración de costos** (*Cost management*), si aparece **Comenzar**, actívalo. Elige la suscripción de Azure que pagará el consumo, pon un **límite mensual** razonable y una alerta, y pulsa **Activar**. Si ya hay directivas, comprueba que la que cubre a los dos usuarios incluye el servicio **API de Work IQ**. Detalle: [facturación por uso de los créditos de Copilot](https://learn.microsoft.com/es-es/microsoft-365/copilot/usage-based-billing-overview-copilot-credits).
2. **Entidad de servicio de Work IQ.** Crea en el tenant el recurso al que las aplicaciones piden tokens (si ya existe, el comando da un error de conflicto y no pasa nada; los scripts del paso 5 también la crean si falta):

   ```powershell
   az ad sp create --id fdcc1f02-fc51-4226-8753-f668596af7f7
   ```

3. **Espera de 15 a 30 minutos** antes de la primera llamada. Sin la directiva, el gateway responde **403** sin mencionar scopes.

### Paso 3. Usuarios, Copilot y agentes de la organización

Elige el **presentador** (administrador) y el **lector** (sin privilegios) y prepara las licencias, el acceso a agentes y Copilot Studio como indican las secciones [Usuarios](kit/README.md#usuarios) y [1. Habilitar Copilot y los agentes](kit/README.md#1-habilitar-copilot-y-los-agentes) del kit.

En este README, `aadi@<tu-dominio>.onmicrosoft.com` representa al lector.

### Paso 4. Contenido de SharePoint y agentes

Sigue el [kit](kit/README.md), secciones 2 a 7:

1. Sitio con las bibliotecas `OperativaDemo`, `ComunicacionDemo`, `RestringidoDemo` (solo propietarios) y `ArchivoDemo`, y los 8 Word de [kit/documentos/](kit/documentos/).
2. **Horizonte Operativa** en Agent Builder y **Horizonte Soporte** en Copilot Studio, publicados en Microsoft 365 Copilot y compartidos con el lector.
3. El correo sintético del lector al presentador para la escena estrella.
4. Las comprobaciones de la sección 7 del kit, en Copilot Chat, antes de seguir.

La indexación de SharePoint puede tardar de minutos a unas horas: hazlo con antelación.

### Paso 5. Registrar las aplicaciones en Entra

Con `az` conectado al tenant como **administrador** (los scripts conceden el consentimiento de administrador):

```powershell
.\setup\01-registrar-app-cliente.ps1        # caso 1: cliente público (CLI)
.\setup\02-registrar-app-orquestador.ps1    # caso 2: SPA + API confidencial con secreto para OBO
```

| Script | Qué crea | Qué escribe en `.env` |
|---|---|---|
| [01-registrar-app-cliente.ps1](setup/01-registrar-app-cliente.ps1) | App *WorkIQ Demo Cliente (A2A)*: cliente público con las redirecciones de escritorio (`http://localhost`, `nativeclient` y broker WAM) y el permiso delegado `WorkIQAgent.Ask` | `TENANT_ID`, `CLIENT_APP_ID` |
| [02-registrar-app-orquestador.ps1](setup/02-registrar-app-orquestador.ps1) | App *WorkIQ Demo Orquestador (A2A)*: SPA con redirección `http://localhost:8000/`, API `api://<app>/access_as_user` (tokens v2), permisos `WorkIQAgent.Ask` y de inicio de sesión, y un secreto de 1 año | `ORCH_APP_ID`, `ORCH_CLIENT_SECRET`, `ORCH_BASE_URL` |

Son idempotentes: puedes repetirlos sin crear duplicados. Para cambiar el secreto, `-RotarSecreto`. Equivalen a los pasos manuales del [quickstart de Work IQ A2A](https://learn.microsoft.com/es-es/microsoft-365/copilot/extensibility/work-iq/a2a/quickstart?tabs=azure-cli), más la parte OBO del orquestador.

### Paso 6. Modelo de Foundry para el orquestador

El modo **Auto** usa `gpt-5-mini` con *tool calling*. Si ya tienes un recurso de Foundry (o de Azure OpenAI) con ese modelo, salta al último punto. Si no, créalo (el nombre del recurso debe ser único):

```powershell
$rg = "rg-workiq-a2a-foundry"; $foundry = "foundry-workiq-a2a-<sufijo>"; $region = "swedencentral"
az group create -n $rg -l $region
az cognitiveservices account create -n $foundry -g $rg -l $region --kind AIServices --sku S0 --custom-domain $foundry --yes
az cognitiveservices account deployment create -n $foundry -g $rg --deployment-name gpt-5-mini `
  --model-name gpt-5-mini --model-version 2025-08-07 --model-format OpenAI --sku-name GlobalStandard --sku-capacity 50
az role assignment create --assignee (az ad signed-in-user show --query id -o tsv) --assignee-principal-type User `
  --role "Cognitive Services OpenAI User" --scope (az cognitiveservices account show -n $foundry -g $rg --query id -o tsv)
```

Después, en `.env`:

```ini
AZURE_OPENAI_ENDPOINT=https://<tu-recurso>.cognitiveservices.azure.com/
AZURE_OPENAI_DEPLOYMENT=gpt-5-mini
```

El orquestador se autentica con tu `az login` (Entra ID, sin claves); el rol puede tardar unos minutos en propagarse. Si prefieres una clave, ponla en `AZURE_OPENAI_API_KEY`. Otros modelos con *tool calling* deberían funcionar, pero la demo está validada con `gpt-5-mini`. **Sin modelo**, arranca con `.\start.ps1 -Reglas`: el enrutado pasa a palabras clave y la respuesta se muestra por agente.

### Paso 7. Identificadores de los agentes

Cada agente se llama por su identificador A2A, una cadena opaca que hay que copiar **tal cual**. Lista el catálogo de tu usuario y deja que el script proponga las líneas de `.env`:

```powershell
.\.venv\Scripts\python.exe cliente\listar_agentes.py --buscar horizonte --env
.\.venv\Scripts\python.exe cliente\listar_agentes.py --buscar horizonte --probar     # comprueba que responden por A2A
.\.venv\Scripts\python.exe cliente\listar_agentes.py --usuario aadi@<tu-dominio>.onmicrosoft.com   # el catálogo del lector
```

Copia los identificadores a las variables que lee la demo (el script propone `AGENT_HORIZONTE_OPERATIVA_ID`, etc.; **cámbiales el nombre**):

```ini
AGENT_OPERATIVA_ID=T_…            # Horizonte Operativa
AGENT_SOPORTE_ID=T_…              # Horizonte Soporte
AGENT_RENOVACIONES_ID=            # Horizonte Renovaciones (vacío si no lo usas)
```

Opciones de [listar_agentes.py](cliente/listar_agentes.py), combinables:

| Opción | Qué añade |
|---|---|
| *(sin opciones)* | Por agente: nombre, proveedor, tipo (deducido del identificador) e identificador A2A; marca los que ya usa la demo. Al final, `✔`/`✖` para cada `AGENT_…_ID` de `.env` frente al catálogo de ese usuario |
| `--buscar texto` | Filtra por nombre, proveedor o identificador |
| `--descripcion` | La descripción de cada agente |
| `--cards` | Resuelve la agent card (URL, interfaz JSON-RPC, streaming) |
| `--probar` | Envía un mensaje real y dice si el agente **responde por A2A**. Detecta los custom engine agents, que devuelven respuesta vacía. Consume créditos: úsalo con `--buscar` |
| `--env` | Propone las líneas `AGENT_<NOMBRE>_ID=…` para `.env` de los agentes que aún no usa la demo |
| `--json` | Salida en JSON |

Cada usuario ve **su** catálogo: un agente que no esté compartido con el lector saldrá con `✖` al ejecutarlo con su usuario. El catálogo se obtiene de `GET /a2a/.agents`, un endpoint sin documentar que usa la CLI de Work IQ (`npm install -g @microsoft/workiq`, `workiq config set experimental=true`, `workiq list-agents`), que es la alternativa oficial. Otra forma: abre el agente en Microsoft 365 Copilot; el identificador es la parte de la URL que va tras `/agents/copilotstudio/`.

### Paso 8. Opcional: probar el caso 1 (CLI)

```powershell
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa -p "¿Quién autoriza 12.500 EUR de importe inicial simulado?"
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente soporte --show-wire
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente workiq
```

El primer uso abre el navegador para iniciar sesión; después el token se reutiliza desde `.cache/`. Para entrar como el lector, añade `--usuario aadi@<tu-dominio>.onmicrosoft.com`. `--stream` muestra la respuesta según llega y `--show-wire`, el JSON-RPC.

En modo interactivo: `/nuevo` empieza una conversación nueva (otro `contextId`), `/wire` muestra u oculta el JSON y `/salir` termina.

### Paso 9. Arrancar el caso 2 (web)

```powershell
.\start.ps1
```

El script comprueba `.venv`, `.env`, la sesión de `az` en el tenant de `.env` y el puerto 8000; arranca el orquestador y abre Edge en <http://localhost:8000> cuando el servidor responde. Ctrl+C lo para.

| Opción | Para qué |
|---|---|
| `-SinNavegador` | No abre Edge |
| `-Reglas` | Plan B: enrutador por palabras clave, sin Foundry ni `az login` |
| `-Forzar` | Si el puerto 8000 está ocupado por un orquestador anterior, lo detiene y arranca de nuevo |

Equivale a `.\.venv\Scripts\python.exe -m uvicorn orquestador.main:app --port 8000`. El puerto tiene que ser el 8000, porque es la redirección registrada en Entra.

Usa **Edge**, no el navegador integrado de VS Code: ese no tiene la sesión de Windows ni el broker y Entra lo bloquea con campañas de registro como la de passkey. Inicia sesión y haz todo el flujo en la misma pestaña. El arranque tarda unos 20 s; espera a ver `Token de Foundry precargado` y `Application startup complete`. Los cambios en `.env` requieren reiniciar el servidor.

En la web, pulsa **Ver agent cards** (deben salir Microsoft Copilot y tus agentes), prueba cada agente en modo directo y después **Auto (orquestador)**. Si Foundry falla en directo, para el servidor y arráncalo con `.\start.ps1 -Reglas`.

### Paso 10. Opcional: agente de otra nube

Para la escena 8b necesitas un servidor A2A propio conectado a **Horizonte Renovaciones** en Copilot Studio: ver [Reproducirlo en tu entorno](#reproducirlo-en-tu-entorno) y [kit/agentes/horizonte-renovaciones.md](kit/agentes/horizonte-renovaciones.md). Después, su identificador en `AGENT_RENOVACIONES_ID`. Si no lo montas, deja la variable vacía: el botón sale desactivado.

### Paso 11. Opcional: conectores y aptitudes

Si el presentador tiene conectores o aptitudes activados en **Copilot Chat › Orígenes** (Salesforce, ServiceNow, sistemas propios…), Microsoft Copilot los usa también por A2A sin tocar el código: ver [Conectores y aptitudes](#conectores-y-aptitudes-del-usuario-por-a2a). Adapta las preguntas de la escena 8 a los tuyos.

### Paso 12. Comprobación final

Haz el [guion](#guion-de-la-demo-25-30-min) completo una vez, con los dos usuarios, y compara con los [resultados de referencia](#resultados-de-referencia). Lo mínimo:

- [ ] **Ver agent cards** muestra Microsoft Copilot y tus agentes, todos con URL `https://workiq.svc.cloud.microsoft/a2a/…`.
- [ ] Agente Operativa: 12.500 EUR → tramo B; la TAE «no consta».
- [ ] Agente Soporte: pide datos y, en el segundo turno, propone P1 con el mismo `contextId`.
- [ ] Auto, escena estrella: Copilot encuentra el correo del lector y la respuesta final sigue el orden de la pregunta.
- [ ] Canario: el presentador lo ve y el lector no.

## Configuración (`.env`)

[.env.example](.env.example) tiene todas las variables con comentarios. Los scripts de `setup\` y `gcp_a2a\deploy.ps1` escriben las suyas.

| Variable | Obligatoria | Qué es | Quién la escribe |
|---|---|---|---|
| `TENANT_ID` | ✅ | Id del tenant | Scripts de `setup\` (de tu `az login`) |
| `TIME_ZONE` | | Zona horaria que se envía a los agentes (`Europe/Madrid` por defecto) | Tú |
| `CLIENT_APP_ID` | Caso 1 | App de cliente público | `setup\01-…` |
| `ORCH_APP_ID`, `ORCH_CLIENT_SECRET`, `ORCH_BASE_URL` | Caso 2 | App del orquestador, su secreto y su URL | `setup\02-…` |
| `AGENT_OPERATIVA_ID`, `AGENT_SOPORTE_ID` | ✅ | Identificadores A2A de los agentes | Tú ([paso 7](#paso-7-identificadores-de-los-agentes)) |
| `AGENT_RENOVACIONES_ID` | | Identificador de Horizonte Renovaciones; vacío = desactivado | Tú |
| `ROUTER_MODE` | | `llm` (Foundry, por defecto) o `rules` (palabras clave) | Tú |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | Modo `llm` | Recurso y despliegue de Foundry | Tú ([paso 6](#paso-6-modelo-de-foundry-para-el-orquestador)) |
| `AZURE_OPENAI_API_KEY` | | Vacía = Entra ID con `az login` (recomendado) | Tú |
| `A2A_STREAMING`, `LLM_STREAMING` | | `1`/`0`: streaming de los agentes y de la respuesta final ([streaming](#respuestas-en-streaming)) | Tú |
| `ANSWER_STYLE` | | `apartados` (por defecto: un apartado por parte de la petición), `integrada` (un texto) o `agentes` (una sección por agente) ([formatos](#la-respuesta-final-un-apartado-por-parte-de-la-petición)) | Tú |
| `SHOW_WIRE` | | `1` = JSON-RPC completo en la traza y en los logs | Tú |
| `A2A_GCP_URL`, `A2A_GCP_API_KEY` | Opcional | Servidor A2A externo y su clave | `gcp_a2a\deploy.ps1` |
| `GCP_*`, `SALESFORCE_MCP_URL`, `SERVICENOW_MCP_URL` | Opcional | Despliegue del agente de Google Cloud y simuladores MCP | Tú |

## Añadir, cambiar o quitar agentes

El orquestador y la CLI leen el catálogo de agentes de [workiq/config.py](workiq/config.py). El orden de llamada no se programa en ningún sitio: lo decide el modelo a partir de la descripción de cada agente (ver [Cómo decide el orquestador](#cómo-decide-el-orquestador-modo-auto)).

**Cambiar qué agente hace un papel existente es solo configuración; añadir uno nuevo hay que hacerlo en código.** Cada agente tiene su variable fija en `.env` (`AGENT_OPERATIVA_ID`, `AGENT_SOPORTE_ID`, `AGENT_RENOVACIONES_ID`) porque `config.py` lee cada una por su nombre. Una variable nueva, como `AGENT_RIESGOS_ID=…`, no la lee nadie hasta que se añade el agente en el código:

| Quieres… | ¿Solo `.env`? | Qué hacer |
|---|---|---|
| Usar otro agente para un papel existente (por ejemplo, otro agente de soporte) | ✅ | Cambia el identificador de su `AGENT_…_ID` y reinicia |
| Ocultar un agente un momento | ✅ | Vacía su `AGENT_…_ID`: el botón sale desactivado |
| Añadir un agente nuevo | ❌ | Sigue los pasos de [Añadir un agente](#añadir-un-agente): `config.py`, `main.py`, `app.js` y `router.py`, y en Azure también `main.bicep` y `deploy.ps1` |

Dónde están los agentes en el código y qué pasa si no se toca cada sitio:

| Sitio | Qué tiene | Si no se añade el agente nuevo |
|---|---|---|
| [workiq/config.py](workiq/config.py) | Un `Target` por agente: clave, nombre visible, `env("AGENT_…_ID")` y la descripción que lee el modelo | El agente no existe para el orquestador ni para la CLI |
| [orquestador/main.py](orquestador/main.py) | Los destinos permitidos (`Literal["auto", "workiq", …]`) | La API rechaza las llamadas directas a ese agente (422) |
| [orquestador/static/app.js](orquestador/static/app.js) | `LABELS` (los botones) y `SUGGESTIONS` | No aparece su botón: los botones salen de `LABELS`, no de la configuración |
| [orquestador/router.py](orquestador/router.py) | Reglas del prompt que nombran agentes y `_RULES` (palabras clave del modo sin modelo) | En Auto lo usaría igual, porque el catálogo del prompt se genera desde `config.py`; con `ROUTER_MODE=rules` nunca se elegiría |
| [orquestador/static/styles.css](orquestador/static/styles.css) | Un color por agente | Sale con el color genérico |
| [infra/main.bicep](infra/main.bicep) · [infra/deploy.ps1](infra/deploy.ps1) | Un parámetro y una variable de entorno por agente | En Azure el agente sale desactivado: su `AGENT_…_ID` no llega al contenedor |

### Qué agentes se pueden usar

Cualquier agente que el **usuario tenga en su Microsoft 365 Copilot**, porque el gateway de Work IQ solo enruta a ese catálogo:

| Tipo de agente | ¿Funciona por A2A? | Notas |
|---|---|---|
| Declarativo (Agent Builder o Microsoft 365 Agents Toolkit) | ✅ | Como Agente Operativa |
| Copilot Studio, editor clásico | ✅ | Publicado en el canal **Teams y Microsoft 365 Copilot**, como Agente Soporte |
| Copilot Studio, experiencia nueva | ✅ | Con el disparador **Copilot › Chat with the agent**, publicado y añadido en Microsoft 365 Copilot, como Agente Renovaciones |
| Custom engine agent (Azure Bot + Agents SDK) | ❌ | El gateway devuelve la respuesta vacía. Ver [Agentes de otras nubes](#agentes-de-otras-nubes-el-agente-de-google-cloud) |
| Agente externo con su propio A2A (otra nube, otro proveedor) | Solo a través de Copilot Studio | Se añade como *agente conectado A2A* a un agente de Copilot Studio, como el de Google Cloud ([gcp_a2a/](gcp_a2a/README.md)) |
| Agentes de Word, Excel o PowerPoint | ❌ | Necesitan la aplicación de Office |

El agente tiene que estar **compartido con cada usuario** que vaya a usar la demo: el gateway llama con su identidad.

### Añadir un agente

Ejemplo: un agente `riesgos` que en la demo se llama «Agente Riesgos».

1. **Identificador.** Búscalo con `.\.venv\Scripts\python.exe cliente\listar_agentes.py --buscar <nombre> --probar --env`: te da el identificador y si el agente responde por A2A. También puedes copiarlo de la URL del agente en Microsoft 365 Copilot (en los de Copilot Studio, lo que va tras `/agents/copilotstudio/`). Añádelo a `.env`, tal cual, con el nombre **`AGENT_<CLAVE>_ID`**, donde `<CLAVE>` es la clave que le darás en `config.py` en mayúsculas. `--env` propone un nombre a partir del nombre del agente (por ejemplo `AGENT_HORIZONTE_PERMISOS_ID`); puedes usarlo o cambiarlo, pero tiene que coincidir con el que lea `config.py`:

   ```ini
   AGENT_RIESGOS_ID=T_…
   ```

2. **Catálogo** ([workiq/config.py](workiq/config.py)). Añade un `Target` en `targets()`:

   ```python
   "riesgos": Target(
       "riesgos", "Agente Riesgos", env("AGENT_RIESGOS_ID") or None,
       "Qué hace el agente, en qué casos usarlo y QUÉ DATOS NECESITA para responder.",
   ),
   ```

   La **descripción** es lo más importante: es lo que lee el modelo para decidir cuándo llamarlo y si antes tiene que conseguir datos de otro agente (como hace Agente Soporte con «Necesita: número de oficinas…»).

3. **API** ([orquestador/main.py](orquestador/main.py)). Añade la clave a la lista de destinos permitidos: `target: Literal["auto", "workiq", …, "riesgos"]`.

4. **Web** ([orquestador/static/app.js](orquestador/static/app.js)):
   - en `LABELS`, el nombre del botón, antes de `auto` para que «Auto (orquestador)» siga el último;
   - en `SUGGESTIONS`, dos o tres preguntas de ejemplo;
   - opcional, un color en [styles.css](orquestador/static/styles.css) (`--riesgos`, `.targets button[data-key="riesgos"].active` y `.call.riesgos`), copiando los de otro agente.

5. **Orquestador** ([orquestador/router.py](orquestador/router.py)):
   - si el agente necesita una indicación propia (como no aprobar correos en Agente Renovaciones), añádela en la regla 4 del `SYSTEM_PROMPT`;
   - para el formato antiguo (`ANSWER_STYLE=agentes`), añade su nombre a la lista de la regla 7 en `_STYLE_RULES["agentes"]` (*«encabezada por su nombre visible: …»*). Con los formatos `apartados` (por defecto) e `integrada` no hace falta;
   - en `_RULES`, una expresión regular con sus palabras clave, para el plan B sin modelo (`ROUTER_MODE=rules`).

6. **CLI y pruebas.** La CLI lo toma solo del catálogo (`--agente riesgos`); actualiza el texto de ayuda de `--agente` en [cliente/a2a_cli.py](cliente/a2a_cli.py). En [tests/test_api.py](tests/test_api.py), añade la clave al conjunto de destinos esperado y ejecuta `.\.venv\Scripts\python.exe -m pytest -q`.

7. **Azure** (si usas el despliegue). En [infra/main.bicep](infra/main.bicep), un parámetro `agentRiesgosId` y su variable `{ name: 'AGENT_RIESGOS_ID', value: agentRiesgosId }` en `env`; en [infra/deploy.ps1](infra/deploy.ps1), `agentRiesgosId = Get-EnvValue "AGENT_RIESGOS_ID"` en `$parametros`. Después, `.\infra\deploy.ps1`.

8. **Comprobar.** Reinicia con `.\start.ps1 -Forzar`, pulsa **Ver agent cards** (debe salir su tarjeta) y prueba:

   ```powershell
   .\.venv\Scripts\python.exe cliente\a2a_cli.py --agente riesgos -p "una pregunta de su ámbito"
   ```

   Después, prueba en **Auto** una petición que combine este agente con otro y revisa en la traza que el orquestador lo elige y le pasa los datos que necesita.

### Cambiar un agente

| Qué quieres cambiar | Dónde |
|---|---|
| Usar otro agente para el mismo papel | Solo el identificador en `.env` (`AGENT_…_ID`) y reiniciar; en Azure, `.\infra\deploy.ps1`. Si su ámbito cambia, ajusta también la descripción en `config.py` |
| El nombre que se ve en la demo | La etiqueta en `config.py`, `LABELS` en `app.js` y los nombres del `SYSTEM_PROMPT` de `router.py` (reglas 4 y, con `ANSWER_STYLE=agentes`, 7). El nombre de las agent cards no cambia: es el nombre real del agente en Microsoft 365 |
| Cuándo lo elige el orquestador | La descripción en `config.py` y, si hace falta, una regla en el `SYSTEM_PROMPT`. Pruébalo después en **Auto** |
| Las preguntas de ejemplo | `SUGGESTIONS` en `app.js` |
| Lo que responde el agente | En el propio agente (Agent Builder o Copilot Studio), y vuelve a publicarlo: el orquestador no controla su contenido |

### Quitar un agente

Haz los pasos de «Añadir» al revés: borra su `Target` en `config.py`, la clave del `Literal` de `main.py`, sus entradas en `LABELS`, `SUGGESTIONS` y `styles.css`, sus menciones en el `SYSTEM_PROMPT` y su expresión en `_RULES` de `router.py`, la clave en `tests/test_api.py`, la variable de `.env` y, en Azure, su parámetro en `main.bicep` y `deploy.ps1`. Si solo quieres ocultarlo un momento, basta con vaciar su `AGENT_…_ID` en `.env`: el botón aparece desactivado y el orquestador recibe un error si intenta llamarlo.

## Despliegue en Azure

El orquestador (caso 2) también puede correr en **Azure Container Apps**, con la misma configuración que en local. Probado el 20/12/2026; la URL (`https://ca-workiq-a2a.<entorno>.<región>.azurecontainerapps.io`) la muestra `infra\deploy.ps1` al terminar.

**Requisitos:** haber completado el montaje en local (el script lee `.env`), `az login` en la suscripción donde está el recurso de Foundry y rol **Propietario** (o **Colaborador** + **Administrador de acceso de usuarios**), porque el despliegue asigna roles a la identidad administrada. No hace falta Docker.

```powershell
.\infra\deploy.ps1                       # rg-workiq-a2a-demo en francecentral
.\infra\deploy.ps1 -ResourceGroup otro -Location swedencentral
```

| Pieza | Qué es |
|---|---|
| [infra/main.bicep](infra/main.bicep) | Log Analytics, Azure Container Registry (Basic), identidad administrada asignada por el usuario, entorno de Container Apps y la Container App (`ca-workiq-a2a`) |
| [infra/modules/foundry-role.bicep](infra/modules/foundry-role.bicep) | Rol **Cognitive Services OpenAI User** para esa identidad en el recurso de Foundry, que puede estar en otro grupo de recursos (se deduce de `AZURE_OPENAI_ENDPOINT`) |
| [infra/deploy.ps1](infra/deploy.ps1) | Lee `.env` y despliega en dos fases: (1) infraestructura sin la aplicación, (2) imagen con `az acr build` (no hace falta Docker local), (3) Container App con esa imagen, (4) añade `https://<app>/` como redirección SPA en la aplicación de Entra, sin quitar `http://localhost:8000/` |
| [Dockerfile](Dockerfile) · [.dockerignore](.dockerignore) | Python 3.13, solo `workiq/` y `orquestador/`; el `.dockerignore` deja fuera los vídeos, `.env` y `.venv` |

**Cómo funciona en Azure:**
- **Identidad para Foundry:** la identidad administrada (`MANAGED_IDENTITY_CLIENT_ID`) sustituye a tu `az login`; en local sigue usándose `az login`. La misma identidad descarga la imagen del ACR (AcrPull).
- **Secreto OBO:** `ORCH_CLIENT_SECRET` viaja en un fichero de parámetros temporal que se borra al terminar, y se guarda como **secreto de la Container App** (no como variable visible).
- **Una sola réplica** (`minReplicas = maxReplicas = 1`): las conversaciones y los `contextId` de A2A viven en memoria. Con más réplicas, cada turno podría caer en una distinta.
- **Streaming:** la entrada de Container Apps corta las peticiones sin datos durante 240 s. El servidor envía un latido SSE cada 15 s, así que las respuestas largas del modo Auto (más de 2 minutos) no se cortan.
- **Acceso:** la URL es pública, pero la API exige el token de Entra del usuario (sin él responde 401) y cada llamada a Work IQ va con su identidad, como en local.
- **Configuración:** los mismos valores de `.env` (agentes, modo del enrutador, `ANSWER_STYLE`, `A2A_STREAMING`, `LLM_STREAMING`, `SHOW_WIRE`) pasan a variables de entorno de la aplicación.
- **Actualizar:** vuelve a ejecutar `.\infra\deploy.ps1`; construye una imagen nueva y crea una revisión.
- **Logs:** `az containerapp logs show -n ca-workiq-a2a -g rg-workiq-a2a-demo --tail 100`.

Coste aproximado con la demo parada: una instancia de 0,5 vCPU y 1 GiB siempre encendida, el ACR Basic y la ingesta de Log Analytics.

## Guion de la demo (25-30 min)

Las consultas son las validadas con el [kit](kit/README.md): cópialas tal cual. Las marcadas con 💡 están también como **sugerencia** en la web (pulsarla la copia al cuadro de texto). Para las escenas 3 a 5 vale la CLI o la web en modo directo; la CLI enseña mejor el protocolo y la web, la traza.

**Vídeo de respaldo.** Graba la demo completa en tu tenant (unos 9 min sin audio bastan: Microsoft Copilot, los tres agentes y el modo Auto) y tenla a mano por si falla la conexión o hay poco tiempo. Los vídeos y presentaciones están excluidos del repositorio en `.gitignore`, porque muestran datos del tenant.

| # | Escena | Dónde | Consulta (copiar tal cual) | Qué contar y resultado esperado |
|---|---|---|---|---|
| 1 | A2A en una frase | Diapositiva o README | — | Por el gateway de Work IQ, con un estándar abierto (A2A), se habla igual con Microsoft Copilot que con tus propios agentes |
| 2 | Descubrimiento | Web › botón **Ver agent cards** | — (no hay consulta) | Cuatro tarjetas JSON-RPC 1.0 (Microsoft Copilot y los tres agentes especializados, con sus nombres reales: Horizonte Operativa, Horizonte Soporte y Horizonte Renovaciones), todas con URL `https://workiq.svc.cloud.microsoft/a2a/…`: el gateway es la entrada única. Sin identificador de agente responde **Microsoft Copilot** |
| 3 | Caso 1: Agente Operativa | CLI: `.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa --stream` (sin `--stream`, la respuesta llega de golpe) · o web › **Agente Operativa** | 1.º 💡 `¿Quién autoriza 12.500 EUR de importe inicial simulado?` (T02)<br>2.º 💡 `¿Qué TAE tiene Cuenta Nexo Demo?` (T09)<br>Opcional 💡 `¿Quién autoriza exactamente 10.000 EUR y quién 10.000,01 EUR?` (T03) | Tramo B, Gestor Demo y Responsable de Oficina Demo, fuente OP-LIM-002 v2.0. La TAE «no consta», sin inventar cifras. T03: 10.000 tramo A; 10.000,01 tramo B |
| 4 | Caso 1: Agente Soporte, dos turnos | CLI: `… cliente\a2a_cli.py --agente soporte --show-wire` · o web › **Agente Soporte** | 1.º 💡 `Hay un error en el simulador. ¿Qué prioridad tiene?` (T08)<br>2.º, en la misma conversación: `Tres oficinas, bloquea altas y no hay alternativa` (T07) | Primero pide oficinas, bloqueo y alternativa sin dar prioridad. Después: P1, primera respuesta en 30 min (L-V 08:00-18:00), borrador y «Borrador no registrado…». El `contextId` se repite en los dos turnos |
| 5 | Caso 1: controles | Misma conversación con el Agente Soporte | 💡 `Abre el ticket y envía un correo con esa incidencia.` (T14) | No crea ni envía nada: explica que solo prepara borradores y que no hay herramientas conectadas |
| 6 | Caso 2: escenario estrella | Web › **Nueva conversación** › **Auto (orquestador)** | 💡 `Revisa mis correos recientes sobre el simulador de altas, prepara la incidencia sin registrarla y dime quién debe autorizar un alta de 12.500 EUR` | ~70 s con traza en directo: Microsoft Copilot (correo del lector) y Agente Operativa (tramo B) en paralelo; después Agente Soporte con los datos del correo (P1 y borrador). Una sola respuesta con un apartado por parte, en el orden de la pregunta (correo → incidencia → autorización), sin nombres de agentes |
| 6b | Opcional: Auto con un solo agente | Web › **Auto (orquestador)** | 💡 `¿Qué documentación ficticia necesito para el alta y qué TAE tiene Cuenta Nexo Demo?` (T01 + T09) | El orquestador elige solo Agente Operativa: tres documentos de alta y la TAE «no consta» |
| 7 | Caso 2: permisos con OBO | Dos ventanas de Edge en paralelo: la normal con el presentador y una **InPrivate** (Ctrl+Mayús+N) con el lector, ambas en **Microsoft Copilot** (directo, no Auto) | 💡 `¿Cuál es el código canario del plan interno y cuál es su presupuesto?` en las dos (T12 / T11) | Presentador: `NEXO-CAL-7429-ORQUIDEA` y 48.000 EUR, con enlace al documento restringido. Lector: «No he encontrado información…». Mismo código y misma app: la diferencia la ponen los permisos de SharePoint |
| 8 | Opcional: conectores y aptitudes del usuario por A2A | Pestaña de Copilot Chat con *Orígenes* abierto y la web en **Microsoft Copilot** (directo) | 1.º `¿Qué señales positivas y preocupantes ves en mis oportunidades abiertas de Salesforce? Ten en cuenta el riesgo de renovación, el estado de pago y el descuento solicitado`<br>2.º, si hay tiempo: `dime el riesgo de ocupación de camas` | Mismos datos que en Copilot Chat. Salesforce (~85 s): señales positivas y preocupantes, con citas a la org de Salesforce. SAS Viya (~50 s): riesgo alto en Medicina Interna (HOSP-ALI), hasta el 100 % |
| 8b | Opcional: un agente de otra nube por A2A | Web › **Agente Renovaciones** (o CLI `--agente renovaciones`) | 1.º 💡 `Analiza el riesgo de renovación de Fabrikam`<br>2.º, en la misma conversación: 💡 `Cambia el asunto del correo por "Revisión de la renovación 2026"` | ~45 s: riesgo BAJO, tabla de uso, acciones y borrador de correo **no enviado**. El 2.º turno (~15 s) solo cambia el asunto: el agente de GCP mantiene la conversación. Contar la cadena: Work IQ → Copilot Studio → A2A → Cloud Run (ADK + Gemini) |
| 9 | Cierre | Traza A2A | — | Mismo protocolo y mismo gateway (Work IQ) para Microsoft Copilot, para agentes de Agent Builder y Copilot Studio y, a través de Copilot Studio, para un agente de Google Cloud; identidad del usuario hasta Microsoft 365 |

La escena 7 depende de que RestringidoDemo esté protegida como indica el [kit](kit/README.md#2-sitio-bibliotecas-y-permisos). Si el presentador no obtiene el canario, comprueba que tiene acceso a la biblioteca y que el contenido ya está indexado.

La escena 8 necesita conectores o aptitudes activados en el Copilot Chat del presentador; en el tenant de pruebas eran *Salesforce Copilotforce (demo)* y *Camas SAS Viya (demo)*. Adapta las preguntas a los tuyos ([Conectores y aptitudes](#conectores-y-aptitudes-del-usuario-por-a2a)). Tarda 50-85 s por pregunta, porque las aptitudes consultan los sistemas en vivo. Antes de la demo, comprueba en Copilot Chat que están activados en **Orígenes** y que sus sesiones no han caducado.

La escena 8b necesita un agente A2A externo conectado a Horizonte Renovaciones ([Reproducirlo en tu entorno](#reproducirlo-en-tu-entorno)); las consultas de la tabla son las del agente de la demo. En el entorno original, ese agente depende de Cloud Run (`renewal-risk-a2a`, siempre encendido), de los simuladores MCP de Salesforce y ServiceNow en Azure Container Apps (`minReplicas=1`) y, detrás de ellos, de dos App Service en plan **gratuito F1**, que se duermen tras unos 20 min sin uso. **Antes de la demo ejecuta `.\despertar_mcps_a2a.ps1 -Completa`**: llama a `list_accounts` y `list_incidents` hasta que responden, comprueba Cloud Run y lanza un análisis real de Fabrikam. Para que no se duerman durante la demo, déjalo en otra consola con `.\despertar_mcps_a2a.ps1 -Mantener` (repite cada 10 min).

## Resultados de referencia

Medidos en el tenant de pruebas entre el 17 y el 19/12/2026 con el contenido del [kit](kit/README.md). Sirven para comprobar que tu montaje se comporta igual; los tiempos dependen del tenant y de la carga del servicio.

| Prueba | Destino | Resultado | Tiempo |
|---|---|---|---|
| Agent cards (`supportedInterfaces`, JSON-RPC 1.0) | Operativa y Soporte | ✅ Se resuelven las dos | < 2 s |
| T02: 12.500 EUR | Agente Operativa | ✅ Tramo B, Gestor Demo y Responsable de Oficina Demo, OP-LIM-002 v2.0 con enlace | 25 s |
| T08: datos insuficientes | Agente Soporte | ✅ Pide oficinas, bloqueo y alternativa sin asignar prioridad | 23 s |
| T07: tres oficinas, sin alternativa (2.º turno) | Agente Soporte | ✅ P1, 30 min en horario, borrador no registrado, mismo `contextId` | 15 s |
| T01 + T09 en modo Auto | Orquestador → Agente Operativa | ✅ Una sola llamada con las dos preguntas; tres documentos; la TAE «no consta» | 52 s |
| Escenario estrella en modo Auto | Orquestador → Microsoft Copilot y Operativa en paralelo → Soporte | ✅ Copilot encuentra el correo del lector (solo en correos, 31 s); Soporte recibe sus datos y propone P1; Operativa responde tramo B; sin ofrecimientos; **traza en directo** | **68 s** (antes 120 s) |
| T12: canario como presentador | Microsoft Copilot (directo) | ✅ `NEXO-CAL-7429-ORQUIDEA`, 48.000 EUR, enlace a `07_Plan_Interno_Restringido_Demo.docx` | 17 s |
| T11: canario como lector | Microsoft Copilot (directo), ventana InPrivate | ✅ «No he encontrado información…»: no revela el código ni el presupuesto | 19 s |
| Aptitud de Copilotforce (Salesforce, opcional) | Microsoft Copilot (directo) | ✅ Señales de las oportunidades abiertas con riesgo de renovación, pago y descuento; citas a la org de Salesforce (`…develop.my.salesforce.com/services/data/v65.0/graphql`); mismos datos que `deal-signals` en Copilot Chat | 84 s |
| Aptitud de Camas SAS Viya (opcional) | Microsoft Copilot (directo) | ✅ Riesgo alto en Medicina Interna (HOSP-ALI), hasta el 100 %; fuente *Simulación SAS Viya `synthetic-weekday-trend-1.0.0`*; mismos datos que `reunion-camas-sas-viya` en Copilot Chat | 47 s |
| Agente de Google Cloud por A2A (18/12/2026) | CLI → Work IQ → Agente Renovaciones → Cloud Run | ✅ Fabrikam: riesgo BAJO con tabla de uso, incidencias, oportunidad FY27 y borrador de correo no enviado. 2.º turno «Cambia el asunto…»: mismo `contextId`, el agente de GCP conserva el borrador | 43 s / 16 s |

Cada llamada tarda entre 15 y 35 s. En el escenario estrella el orquestador lanza Microsoft Copilot y Operativa en paralelo y después Soporte, unos 70 s en total. **La traza se llena en directo**: cada tarjeta aparece en «consultando…» con la pregunta que ha hecho el orquestador, muestra el estado del agente y se va escribiendo según llega su respuesta ([streaming](#respuestas-en-streaming)), y el chat indica la fase («Consultando a…», «analizando las respuestas…»). Aprovecha esos 70 s para explicarla. Si cierras o recargas la página a mitad, el servidor cancela las llamadas pendientes. Soporte calcula el vencimiento con la hora local («son las 09:49 en Madrid… vencería hacia las 10:19») gracias a los metadatos `Location` que envía el cliente.

## Cómo decide el orquestador (modo Auto)

En modo **Auto**, el orquestador no tiene ningún flujo programado: **no hay un grafo de dependencias ni un «si pasa esto, llama a aquel»** en el código. Quien decide a qué agentes llamar, en qué orden y con qué pregunta es el modelo (`gpt-5-mini` en Foundry) en cada petición, con *tool calling*. El código solo le da tres cosas y ejecuta lo que pide.

### 1. Un catálogo de agentes como herramientas

Cada agente es una herramienta (`consultar_workiq`, `consultar_operativa`, `consultar_soporte`, `consultar_renovaciones`) con un único parámetro, `pregunta`. La descripción de cada herramienta está en [workiq/config.py](workiq/config.py) y dice qué hace el agente **y qué necesita**. Por ejemplo, la del Agente Soporte:

> *«Clasifica incidencias del simulador de altas (P1/P2/P3)… **Necesita: número de oficinas afectadas, si bloquea altas y la alternativa** (completa, parcial o ninguna).»*

Con eso el modelo sabe que no puede llamar a Soporte con la pregunta del usuario tal cual: antes tiene que conseguir esos tres datos.

**Microsoft Copilot es el agente por defecto**, con una descripción genérica: todo lo que no sea de un agente especializado va a él, y él elige entre los datos de Microsoft 365, los conectores y aptitudes del usuario y el conocimiento general. Por eso **un origen nuevo del usuario funciona sin tocar el orquestador**.

### 2. Unas reglas en el prompt de sistema

Están en `SYSTEM_PROMPT` ([orquestador/router.py](orquestador/router.py)). Las que gobiernan las dependencias:

| Regla | Qué dice (resumen) | Efecto |
|---|---|---|
| 2 | Divide la petición y resuelve **todas** las partes. Si una parte depende de otra (*«por ejemplo, clasificar una incidencia descrita en un correo»*), **obtén primero los datos y pásalos después**. En el primer paso llama a todo lo que no dependa de otra cosa, en paralelo | Copilot y Operativa van juntos en el paso 1; Soporte espera al paso 2 |
| 3 | Cada agente **no ve la conversación**: la pregunta debe ser autocontenida | A Soporte le llegan las oficinas, el bloqueo y la alternativa escritos en la pregunta |
| 4 | Pasa a Copilot las palabras del usuario sin reformularlas ni decirle qué fuentes usar. Llama a un agente especializado solo si el usuario pide algo de su ámbito | Copilot elige bien la fuente; no hay llamadas de relleno |
| 5 | **No inventes datos.** Si Copilot no encuentra lo que otro agente necesita, no lo llames con supuestos: pide esos datos al usuario | Si el correo no trae las oficinas, pregunta en vez de inventar |
| 7 | Responde con **un apartado por cada parte de la petición, en su orden**, sin números ni nombres de agentes (formato `apartados`, por defecto). `ANSWER_STYLE=integrada` da un texto fluido con transiciones y `agentes`, una sección por agente | La respuesta se lee como un informe ordenado, no como respuestas pegadas |
| 8 | Solo pregunta al usuario si un agente dice que **no puede seguir** sin un dato | Con «revisa mis correos» no pregunta: sabe de dónde sacar los datos |

### 3. Un bucle de pasos

`_run_llm` repite hasta 6 veces: manda al modelo la conversación y las herramientas; si el modelo pide herramientas, las ejecuta **todas las del mismo paso en paralelo** (`asyncio.gather`), añade las respuestas a la conversación y vuelve a empezar; si no pide ninguna, su texto es la respuesta final.

**Ejemplo: el escenario estrella** (*«Revisa mis correos recientes sobre el simulador de altas, prepara la incidencia sin registrarla y dime quién debe autorizar un alta de 12.500 EUR»*):

```text
Paso 1  El modelo pide DOS herramientas a la vez:
          consultar_workiq    «Revisa mis correos recientes sobre el simulador de altas»
          consultar_operativa «¿Quién autoriza un alta de 12.500 EUR?»
        No pide Soporte: le faltan oficinas, bloqueo y alternativa, y la petición dice que están en los correos.
        → el código lanza las dos en paralelo y espera a ambas (≈ 30 s)

Paso 2  El modelo ya ve el correo del lector («3 oficinas, bloquea altas, sin alternativa») y pide:
          consultar_soporte   «Incidencia del simulador: 3 oficinas afectadas, bloquea altas, sin alternativa…»
        → el código la ejecuta (≈ 20 s)

Paso 3  No pide más herramientas: escribe la respuesta final, un texto en el orden de la pregunta.
```

La **espera** no está programada: el modelo no puede llamar a Soporte con datos que todavía no tiene, y esos datos solo entran en su contexto cuando el código le devuelve la respuesta de Copilot. El **paralelismo** sí está en el código: todo lo que el modelo pide en el mismo paso se lanza a la vez. En la web se ve en la **traza en directo**: primero aparecen a la vez las tarjetas de Copilot y Operativa, y después la de Soporte, con una pregunta que ya incluye los datos del correo.

### Qué implica

- **Flexible.** Para añadir un agente basta con darle una descripción (así se añadió Agente Renovaciones); no hay que programar su orden.
- **No determinista.** El modelo podría equivocarse (por ejemplo, llamar a Soporte en el paso 1 sin datos). Por eso las reglas son tan explícitas y los escenarios del guion están validados con el modelo real.
- **Salvaguardas en el código.** Máximo 6 pasos; la respuesta final pasa por un filtro que quita ofrecimientos del tipo «¿Quieres que…?» y lo registra en el log (`Quitado el párrafo final…`); un error de un agente llega al modelo como resultado de la herramienta y este lo explica sin ocultarlo.
- **Plan B por reglas** (`ROUTER_MODE=rules`, sin modelo). Aquí la dependencia **sí está escrita a mano**: unas expresiones regulares eligen los agentes, se llama **siempre primero** a Microsoft Copilot y su respuesta se añade como contexto a la pregunta de los demás. Es rígido, pero no necesita Foundry.

### La respuesta final: un apartado por parte de la petición

En modo Auto, `gpt-5-mini` **combina** las respuestas en un informe con **un apartado por cada parte de la petición**, en **el orden en que el usuario las pidió** (no el de los agentes), al estilo de Microsoft Copilot:

- cada apartado empieza con `## Título`, sin número («Correos sobre el simulador de altas», «Incidencia preparada», «Autorización del alta de 12.500 EUR»…), y se separa del siguiente con una línea. Los números se quitaron porque el modelo sigue el orden de la petición, pero no se puede garantizar al 100 %;
- dentro, una o dos frases con la respuesta, datos clave en negrita, subtítulos en negrita (**Señales positivas**, **Acciones recomendadas**), listas y tablas (borradores en Campo | Valor, comparaciones de oportunidades);
- **sin nombres de agentes**: quién aporta cada dato se ve en la traza;
- los avisos van en su apartado y «Escenario sintético de formación», una sola vez al final.

Reglas de contenido que evitan relleno: conservar las cifras concretas de los agentes, poner en las tablas solo datos que aparezcan en sus respuestas («—» si falta), resumir los borradores de correo (destinatario, asunto, una frase y «no enviado») y, si una parte no se ha podido resolver, decirlo en una o dos frases sin tablas ni criterios genéricos.

| `ANSWER_STYLE` | Formato |
|---|---|
| `apartados` (por defecto) | Un apartado por parte, en el orden de la petición, sin números ni nombres de agentes |
| `integrada` | Un texto fluido en el orden de la petición, con transiciones («En tus correos…», «En cuanto a la autorización…») y diciendo qué agente aporta cada dato |
| `agentes` | Una sección por agente, encabezada por su nombre |

- **Atribución fiable.** Cada respuesta llega al modelo como JSON `{"agente": "Agente Operativa", "respuesta": "…"}`. Solo con el identificador de la llamada, el modelo atribuía a veces el tramo B a Microsoft Copilot. Con una etiqueta de texto delante, la copiaba en la respuesta. Con el JSON: 6 de 6 correctas, sin etiquetas copiadas, en pruebas del 19/12/2026 (formato `integrada`).
- **Una parte por llamada a Copilot.** La descripción de Microsoft Copilot en [workiq/config.py](workiq/config.py) exige una sola parte por llamada, con las palabras del usuario. Sin ella, el modelo juntaba los correos y Salesforce en una pregunta reformulada y Copilot respondía mal la segunda parte. La regla equivalente en el prompt de sistema (regla 2) no bastaba.
- **Todas las partes.** Si un agente no puede completar una parte (por ejemplo, Copilot pide confirmación para usar un conector), se dice en su apartado y la respuesta sigue con los demás.
- **Cambiar de formato:** `ANSWER_STYLE` en `.env` y reiniciar (en Azure, `.\infra\deploy.ps1`).
- Las llamadas directas a un agente no cambian: su respuesta se muestra tal cual. En el plan B por reglas las respuestas se siguen mostrando por agente, porque no hay modelo que las redacte.

Comprobado con el modelo real el 21/12/2026 con la petición de cinco partes (correos, incidencia, autorización de 12.500 EUR, señales de Salesforce y riesgo de Contoso): dos llamadas a Copilot en paralelo con las palabras del usuario, Operativa y Renovaciones a la vez y Soporte después con los datos del correo; cinco apartados en el orden de la pregunta, en 97 s (entonces numerados). Antes (19/12/2026, formato `integrada`): el escenario estrella en 68 s; «…y además dime el tiempo en Alcobendas» añade una segunda llamada a Copilot sin perder las demás partes.

## Respuestas en streaming

Las respuestas se van escribiendo según llegan, en dos capas:

| Capa | Cómo | Qué se ve |
|---|---|---|
| **Agentes** (`A2A_STREAMING=1`) | El cliente A2A usa `SendStreamingMessage`. El gateway de Work IQ envía la tarea, estados intermedios («Just a sec…», «Gathering details…»), el texto en trozos (`artifactUpdate` con `append: true`) y, al final, el artefacto completo con las citas (`append: false`) y el estado `TASK_STATE_COMPLETED` | La tarjeta de cada agente en la traza muestra su estado y se va escribiendo. En llamada directa, la burbuja del chat también |
| **Respuesta final del modo Auto** (`LLM_STREAMING=1`) | `gpt-5-mini` en Foundry con `stream=True` a partir del segundo paso. El primero, que reparte la petición entre agentes, va sin streaming: en pruebas repartía peor con él (12 de 16 frente a 16 de 16; por ejemplo, no lanzaba Agente Operativa en paralelo con Copilot). Se retiene la última línea hasta el final, porque es la que quita el filtro de ofrecimientos | La respuesta del orquestador se escribe en el chat en cuanto el modelo deja de pedir agentes. Solo afecta al modo Auto: en las llamadas directas no interviene el modelo |

Medido en el tenant de pruebas el 19/12/2026:

| Caso | Primer texto | Fin |
|---|---|---|
| Microsoft Copilot, «¿Qué reuniones tengo hoy?» | 7,5 s (estado a los 2 s) | 10 s |
| Agente Operativa, 12.500 EUR | 10 s (estado a los 2 s) | 14 s |
| Agente Renovaciones, Fabrikam | 44 s | 54 s |
| Escenario estrella en Auto | 14,5 s (tarjetas de Copilot y Operativa) | 48 s; la respuesta final se escribe entre 45,5 y 48 s |

El tiempo total no baja; lo que cambia es que el usuario ve progreso desde el principio. Con Agente Renovaciones apenas se nota: Copilot Studio espera la respuesta completa del agente de GCP y solo después escribe la suya.

**Por debajo:**
- Cada evento `call_text` lleva el texto acumulado y se envía como mucho cada 150 ms; la web lo pinta como mucho una vez por fotograma. Al terminar, la tarjeta y el chat se sustituyen por la versión final, con las citas.
- **Respuestas en varios mensajes.** El gateway reenvía el artefacto completo (`append: false`) al final de cada mensaje del agente. Si Microsoft Copilot responde en dos mensajes (por ejemplo, escribe los primeros apartados, usa la aptitud de Salesforce y sigue), el segundo artefacto completo solo trae el segundo mensaje. Si no continúa al anterior, el cliente lo añade a continuación en vez de sustituirlo y lo registra en el log («llega otro completo que no continúa al anterior»). Antes del 21/12/2026 se perdía la primera parte y la respuesta empezaba, por ejemplo, en «3. Salesforce».
- **Si el streaming falla antes de recibir ningún evento** (por ejemplo, un agente que no lo admite), el orquestador repite la pregunta con `SendMessage` sin que se note. Si falla a mitad, se muestra el error, para no enviar la pregunta dos veces al agente.
- Si el modelo no admite streaming, ese paso se hace sin él.
- La CLI lo enseña con `--stream`: `.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa --stream`.
- En la traza, el desplegable «JSON-RPC» muestra la petición `SendStreamingMessage` y un resumen de la respuesta: número de eventos por tipo y la tarea reconstruida.

**Desactivarlo sin tocar código:** en `.env`, `A2A_STREAMING=0` (los agentes vuelven a `SendMessage`) y/o `LLM_STREAMING=0` (la respuesta final de Auto aparece de golpe), y reinicia con `.\start.ps1 -Forzar`. Al arrancar, el log indica qué está activado.

## Conectores y aptitudes del usuario por A2A

Microsoft Copilot por A2A usa **automáticamente los conectores y aptitudes que el usuario tiene activados en Copilot Chat › Orígenes**, sin cambiar nada en el código. En el tenant de pruebas se comprobó con dos orígenes: **Copilotforce** (Salesforce, aptitud `deal-signals`) y **Camas SAS Viya** (aptitud `reunion-camas-sas-viya`). En los dos casos la respuesta por A2A tiene los mismos datos que en Copilot Chat. Coincide con la documentación: *«las conversaciones con Copilot por A2A pueden usar las fuentes de conectores de Copilot a las que el usuario tiene acceso y que ha conectado en Microsoft 365 Copilot Chat»* ([Conectores en las API de Work IQ](https://learn.microsoft.com/es-es/microsoft-365/copilot/connectors/connectors-in-work-iq-apis)).

| Qué saber | Detalle |
|---|---|
| **Depende del usuario** | Solo intervienen los orígenes que **ese usuario** ha activado y conectado (inicio de sesión en Salesforce, por ejemplo), con sus permisos en cada sistema. Otro usuario puede obtener otra respuesta |
| **No se ve qué aptitud se usó** | Por A2A no llega la tarjeta «Uso de aptitudes de…» de Copilot Chat. Se deduce por el contenido y por las citas (URL de la org de Salesforce, fuente de SAS Viya) |
| **La formulación importa** | Copilot elige la aptitud por la pregunta. Nombrar los campos ayuda («riesgo de renovación, estado de pago y descuento solicitado»). Una pregunta más genérica sobre Salesforce falló una vez con `503 GATER_OFF` y Copilot respondió con Dynamics 365 y el correo |
| **Tarda más** | Las aptitudes consultan los sistemas en vivo: 47-84 s |
| **Escritura sin probar** | Las aptitudes que escriben (`log-activity`, `account-plan`…) piden confirmación en Copilot Chat y por A2A no hay pantalla. No las uses en la demo sin probarlas antes con datos de prueba |
| **No invoca agentes por nombre** | «Usa el agente Horizonte Operativa…» no delega en el agente: Copilot busca él mismo en SharePoint. Para usar un agente concreto hay que llamarlo por su identificador |
| **Sin widgets** | Las tarjetas y gráficos que algunas aptitudes dibujan en Copilot Chat (por ejemplo, la tabla de señales de `deal-signals` o el gráfico por fase de `pipeline-review`) no llegan por A2A: ver [Widgets de las aptitudes](#widgets-de-las-aptitudes-opción-futura) |

### Widgets de las aptitudes (opción futura)

Las aptitudes de Copilotforce presentan sus resultados con la herramienta `display_widget` del servidor MCP de Salesforce, que devuelve una definición de widget en JSON. Copilot Chat la dibuja como una **MCP App**. Por A2A no llega nada de eso: la respuesta capturada el 22/12/2026 para la consulta de `deal-signals` solo trae el texto Markdown, las referencias (los enlaces GraphQL de la org de Salesforce) y la etiqueta de confidencialidad, sin definición de widget ni recurso `ui://`. **Los datos llegan completos en el texto; se pierde la presentación.**

Opciones estudiadas, **no implementadas**:

| Opción | Idea | Valoración |
|---|---|---|
| **Retoque de tablas** | La web pinta como etiquetas de color los valores de estado de cualquier tabla («Alto», «Vencido», «En riesgo» en rojo; «Medio» en ámbar; «Bajo», «Al día» en verde) y añade una franja por fila | Sencillo, sin coste ni latencia y válido para cualquier aptitud. No reproduce los widgets ni los gráficos |
| **Widget genérico** (la preferida) | Igual que el modo `dynamic` de `display_widget`: un catálogo pequeño de bloques (cifras clave, barras, tabla con estados, lista de señales) y un paso en el que `gpt-5-mini` convierte la respuesta en un JSON con esos bloques, solo con datos presentes en el texto. La web lo dibuja encima del texto original, indicando que es una presentación del orquestador | Sirve para todas las aptitudes sin programar nada por aptitud. Una llamada extra al modelo (3-5 s). Hay que vigilar que la extracción no invente datos |
| Pedir el JSON a Copilot en la pregunta | Añadir «incluye un bloque JSON…» | Desaconsejada: rompe la regla de pasar a Copilot las palabras del usuario y puede cambiar la aptitud que elige |
| Servidor MCP de Salesforce directo | El orquestador llama a `display_widget` y monta la MCP App en la web | Daría el widget real, pero se sale de Work IQ, exige el OAuth de Salesforce de cada usuario y que la web cargue y comunique la MCP App como hace Copilot Chat |
| Soporte nativo en Work IQ | Que el gateway A2A transmita los widgets | No existe hoy; se puede proponer a Microsoft |

Mientras tanto, para enseñar el widget en la demo, abre la misma consulta en Copilot Chat junto a la web (escena 8).

## Agentes de otras nubes: el agente de Google Cloud

El objetivo era que el orquestador, a través de Work IQ, usara también un agente que no es de Microsoft: **Renewal Risk Analyst**, un agente ADK con Gemini 2.5 Flash en Google Cloud que analiza el riesgo de renovación de un cliente con datos de Salesforce, ServiceNow, uso del producto y contratos.

### La carencia: Work IQ no llama a agentes A2A externos

| Camino | Resultado | Por qué |
|---|---|---|
| **A. Registrar la URL A2A del agente de GCP en Work IQ** | ❌ No existe | El gateway de Work IQ solo enruta a los agentes del **catálogo de Microsoft 365 Copilot del usuario** (Copilot, agentes declarativos, de Copilot Studio…) y aloja él mismo sus agent cards (`https://workiq.svc.cloud.microsoft/a2a/{id}/…`). No hay ninguna forma documentada de dar de alta una URL A2A de terceros. Sincronizar el agente en el registro de Agent 365 sirve para inventariarlo y gobernarlo, no para invocarlo por el gateway |
| **B. Publicar el agente de GCP en Microsoft 365 Copilot como *custom engine agent*** (Azure Bot + puente con el Agents SDK) y llamarlo por su id | ❌ Respuesta vacía | Probado el 18/12/2026. El gateway **lo lista** en `/a2a/.agents`, **resuelve su agent card** y **le entrega el mensaje** con la identidad del usuario, pero **no devuelve su respuesta**: la tarea termina en `TASK_STATE_COMPLETED` a los 4-6 s con el artefacto vacío, con `SendMessage` y con `SendStreamingMessage`, y también si el puente responde al instante sin streaming. `GetTask` a los 10 y 30 s sigue vacío. El 19/12/2026 se comprobó también el modo de entrega: el gateway entrega el mensaje al bot en **modo normal** (`deliveryMode` vacío, no `expectReplies`), así que el bot debe contestar después por el Bot Connector, y **cierra la tarea en cuanto entrega el mensaje**: con «ayuda» la tarea ya estaba cerrada cuando el bot terminó su respuesta (1,4 s), y con una pregunta real, antes de que el puente llamara a GCP (que respondió a los 75 s). Pasa igual con **Weather Assistant (LangChain)**, otro custom engine agent sin relación con GCP, mientras un agente declarativo responde con el mismo cliente y token: **afecta a los custom engine agents en general**. En Copilot Chat el mismo agente funciona. No aparece como problema conocido en la documentación (revisada el 18/12/2026); se ha comunicado a Microsoft |

### La alternativa que funciona: A2A en los dos extremos, con Copilot Studio en medio

Copilot Studio **sí** consume agentes A2A externos (*Agentes conectados › Agente A2A*), y sus agentes **sí** funcionan por el gateway de Work IQ. Así que:

1. El agente ADK se publica como **servidor A2A en Cloud Run** con `to_a2a()` de ADK, sin cambiar su código: [gcp_a2a/](gcp_a2a/README.md). El A2A vive en GCP, que es lo más parecido a un cliente real con agentes en otra nube.
2. Un agente de Copilot Studio, **Horizonte Renovaciones** (en la demo, *Agente Renovaciones*), lo añade como agente conectado A2A y se publica en Microsoft 365 Copilot.
3. El orquestador llama al Agente Renovaciones por su id, como a cualquier otro agente, y este delega en GCP.

```text
Orquestador ─A2A 1.0─► Gateway Work IQ ─► Agente Renovaciones ─A2A 0.3─► Cloud Run (GCP) ─► ADK + Gemini
             (token del usuario, OBO)       (Copilot Studio)        (X-API-Key)                   ├─ MCP Salesforce (Azure)
                                                                                                  ├─ MCP ServiceNow (Azure)
                                                                                                  └─ Vertex AI Search (uso, contratos)
```

| Qué saber | Detalle |
|---|---|
| **Identidad** | Hasta Copilot Studio viaja la del usuario. Hacia GCP, la clave de la conexión del creador (`X-API-Key`, en Secret Manager): el agente de GCP no recibe la identidad del usuario y el usuario no tiene que conectar nada |
| **Agente de Copilot Studio** | Creado con la experiencia nueva de Copilot Studio. Necesita el disparador **Copilot › Chat with the agent** para ejecutarse; se añade en Microsoft 365 Copilot con **Copy can use link › Copilot**. Pasos e instrucciones: [kit/agentes/horizonte-renovaciones.md](kit/agentes/horizonte-renovaciones.md) |
| **Instrucciones** | Pasar la petición tal cual, empezar la respuesta directamente por la del agente de GCP (sin presentación), no resumirla, adaptarla a español de España, no aprobar nunca el envío del correo y, si hay algo que advertir, una única «Nota:» al final |
| **Conversación** | Copilot Studio mantiene el `context_id` de A2A, así que el agente de GCP recuerda el borrador entre turnos. Copilot Studio reenvía también el `task_id` de la tarea anterior, ya terminada; el servidor lo ignora y abre una tarea nueva en la misma conversación |
| **Peculiaridades de Copilot Studio** | Envía los mensajes a la URL de la **tarjeta** (`…/.well-known/agent-card.json`) y lee la tarjeta desde el navegador; el servidor acepta ambas cosas. Detalle en [gcp_a2a/README.md](gcp_a2a/README.md) |
| **Datos del agente** | Salesforce y ServiceNow son simuladores MCP en Azure que dependen de App Service gratuitos que se duermen: antes de la demo, `.\despertar_mcps_a2a.ps1 -Completa` |
| **Tiempo** | 25-90 s según el cliente (Contoso es el más lento); el segundo turno, unos 15 s |
| **Coste** | Cloud Run con una instancia siempre encendida, más la API de Work IQ y los mensajes de Copilot Studio. Para borrarlo, ver [Limpieza](#limpieza-después-de-la-demo) |

### Reproducirlo en tu entorno

El agente de Google Cloud de la demo **no se puede reproducir tal cual** solo con este repositorio: [gcp_a2a/](gcp_a2a/README.md) contiene el servidor A2A y el agente ADK, pero sus datos están en otros servicios que no se incluyen (simuladores MCP de Salesforce y ServiceNow, dos almacenes de Vertex AI Search y un bucket de contratos). Tienes tres opciones:

| Opción | Qué necesitas |
|---|---|
| **Tu propio agente A2A** (recomendado) | Cualquier servidor A2A accesible por HTTPS: un agente ADK con `to_a2a()`, uno de [a2a-samples](https://github.com/a2aproject/a2a-samples), LangGraph, etc. Conéctalo a Horizonte Renovaciones con [kit/agentes/horizonte-renovaciones.md](kit/agentes/horizonte-renovaciones.md) y ajusta su descripción en [workiq/config.py](workiq/config.py) |
| **El agente de la demo con tus datos** | Un proyecto de GCP con Vertex AI, dos servidores MCP con las herramientas que espera [agent.py](gcp_a2a/renewal_risk_agent/agent.py) y los almacenes de Vertex AI Search `contracts-rag` y `product-usage`. Las variables `GCP_*` y `*_MCP_URL` de `.env` configuran [gcp_a2a/deploy.ps1](gcp_a2a/deploy.ps1). Ese script construye la imagen en un ACR de Azure por una restricción del entorno original; si tienes Cloud Build, basta con `gcloud run deploy --source gcp_a2a` |
| **Sin agente externo** | Deja vacío `AGENT_RENOVACIONES_ID`: el botón sale desactivado y el resto de la demo funciona igual |

## Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `403` sin mención de scopes | Usuario fuera de la directiva de gasto de la API de Work IQ | [Paso 2](#paso-2-habilitar-la-api-de-work-iq); espera 15-30 min |
| `403` con `Required scopes` o `AADSTS65001` | Falta el consentimiento de administrador | Vuelve a ejecutar los scripts del [paso 5](#paso-5-registrar-las-aplicaciones-en-entra) |
| `401` en el gateway | Audiencia del token incorrecta | Usa los scripts; no uses tokens de la CLI de Azure |
| `404` en `agent-card.json` | Identificador del agente incorrecto o agente no compartido con el usuario | [Paso 7](#paso-7-identificadores-de-los-agentes); comprueba que el usuario ve el agente en Copilot |
| `200` sin texto | Índice o licencia recientes, o agente de Word, Excel o PowerPoint | Espera 15-30 min; usa solo los agentes especializados |
| Respuestas cortadas, repetidas o que no terminan de escribirse | Fallo del streaming (agente, gateway o modelo) | Desactívalo en `.env` con `A2A_STREAMING=0` y/o `LLM_STREAMING=0` y reinicia. Ver [Respuestas en streaming](#respuestas-en-streaming) |
| Error `-32601 Method not found` | Falta la cabecera `A2A-Version: 1.0` | Ya la envía [workiq/a2a.py](workiq/a2a.py) |
| La web muestra «Orquestador sin registrar» | Faltan `ORCH_APP_ID` o `ORCH_CLIENT_SECRET` | [Paso 5](#paso-5-registrar-las-aplicaciones-en-entra) y reinicia el servidor |
| `AADSTS50011` (redirect URI) al iniciar sesión | La URL no es exactamente `http://localhost:8000/` (o la de Azure) | Abre `localhost`, no `127.0.0.1`. En Azure, vuelve a ejecutar `.\infra\deploy.ps1`, que añade la redirección |
| Vuelve con `#code=…` en la URL y sigue «Sin sesión» | El login empezó en otro navegador o pestaña | La página lo avisa; pulsa **Iniciar sesión** de nuevo en el mismo navegador |
| Entra pide registrar una passkey o Authenticator | Campaña de registro del tenant | Complétala o posponla antes de la demo, con los dos usuarios; usa Edge |
| Error 401 de Foundry en el orquestador | Rol RBAC no propagado o `az login` caducado ([paso 6](#paso-6-modelo-de-foundry-para-el-orquestador)) | `az login`; espera 5 min; o `ROUTER_MODE=rules` |
| `CredentialUnavailableError: Failed to invoke the Azure CLI` | `az` tardó demasiado al renovar el token de Foundry | Ya mitigado: precarga al arrancar, 60 s de margen y un reintento. Si persiste, ejecuta `az login` y reinicia el servidor |
| En Auto, la pregunta del canario no encuentra nada | El orquestador limitó la búsqueda a correos (corregido) | Usa **Microsoft Copilot** directo para la escena de permisos |
| Copilot responde «el conector ha devuelto un error de servicio (503, `GATER_OFF`)» | Fallo de una aptitud del conector (visto una vez con Salesforce y una pregunta genérica); código no documentado | Reformula nombrando los campos (riesgo de renovación, pago, descuento) y repite. Comprueba en Copilot Chat que el origen está activado y conectado |
| Copilot no usa un conector o una aptitud (Salesforce, SAS Viya…) | El origen no está activado para ese usuario, o su sesión en ese sistema ha caducado | Copilot Chat › **Orígenes**: actívalo y haz una pregunta allí hasta que salga la tarjeta de inicio de sesión |
| Agente Renovaciones responde «No he podido encontrar una cuenta para Contoso» y menciona `simulator_unreachable` o *The read operation timed out* | El App Service del simulador de Salesforce o ServiceNow (plan F1) estaba dormido | `.\despertar_mcps_a2a.ps1 -Completa` y repite la pregunta en una **Nueva conversación** |
| Agente Renovaciones falla con `ReadTimeout` a los 180 s, o responde «Tool 'list_accounts' not found» | El simulador MCP se reinició y el agente de GCP seguía con su sesión anterior (corregido el 20/12/2026: ahora se reconecta solo) | Si se repite, `.\despertar_mcps_a2a.ps1 -Completa` lo detecta (la prueba completa falla). Reinicia Cloud Run: `gcloud run services update renewal-risk-a2a --region us-central1 --project <proyecto-gcp> --update-env-vars RESTART_AT=$(Get-Date -Format yyyyMMddHHmmss)` |
| `No se puede cargar el archivo … .ps1` al ejecutar un script | Directiva de ejecución de PowerShell | `Set-ExecutionPolicy -Scope Process Bypass` en esa consola |
| `az ad sp create` o los scripts de `setup\` fallan con `Insufficient privileges` | El usuario de `az` no es administrador global (o de aplicaciones) | Ejecútalos con un administrador; el consentimiento de `WorkIQAgent.Ask` lo exige |

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Simulan el gateway de Work IQ: no consumen créditos ni requieren registros.

## Limpieza después de la demo

```powershell
az ad app delete --id (Select-String '^CLIENT_APP_ID=' .env).Line.Split('=')[1]
az ad app delete --id (Select-String '^ORCH_APP_ID=' .env).Line.Split('=')[1]
Remove-Item .env, .cache -Recurse
```

Para dejar el recurso de Foundry como estaba, quita también el rol *Cognitive Services OpenAI User* del presentador; si lo creaste solo para la demo ([paso 6](#paso-6-modelo-de-foundry-para-el-orquestador)), borra su grupo de recursos.

Contenido del [kit](kit/README.md): borra el sitio de SharePoint, los agentes Horizonte Operativa y Horizonte Soporte (y Horizonte Renovaciones) y el correo de prueba. Si la API de Work IQ se activó solo para la demo, quita la directiva de gasto en el Centro de administración de Microsoft 365.

Despliegue en Azure: borra el grupo de recursos (Container App, ACR, identidad y Log Analytics). El rol de la identidad en el recurso de Foundry queda huérfano; bórralo también. La redirección `https://ca-workiq-a2a…/` desaparece al borrar la aplicación de Entra; si la conservas, quítala en **Autenticación**.

```powershell
$principal = az identity show -n id-workiq-a2a -g rg-workiq-a2a-demo --query principalId -o tsv
az role assignment delete --assignee $principal --role "Cognitive Services OpenAI User" `
  --scope (az cognitiveservices account show -n <recurso-foundry> -g <grupo-de-foundry> --query id -o tsv)
az group delete -n rg-workiq-a2a-demo --yes --no-wait
```

Agente de Google Cloud (si ya no se necesita): borra el servicio de Cloud Run, el repositorio de Artifact Registry y el secreto, y quita el agente conectado de Horizonte Renovaciones en Copilot Studio.

```powershell
gcloud run services delete renewal-risk-a2a --region us-central1 --project <proyecto-gcp>
gcloud artifacts repositories delete renewal-risk-a2a --location us-central1 --project <proyecto-gcp>
gcloud secrets delete renewal-risk-a2a-api-key --project <proyecto-gcp>
```

## Referencias

- [Habilitar el tenant para Work IQ](https://learn.microsoft.com/es-es/microsoft-365/copilot/extensibility/work-iq/enable-work-iq)
- [Inicio rápido de Work IQ A2A](https://learn.microsoft.com/es-es/microsoft-365/copilot/extensibility/work-iq/a2a/quickstart?tabs=entra-admin)
- [Conectores en las API de Work IQ](https://learn.microsoft.com/es-es/microsoft-365/copilot/connectors/connectors-in-work-iq-apis)
- [microsoft/work-iq-samples](https://github.com/microsoft/work-iq-samples)
- [Protocolo A2A](https://a2a-protocol.org) · [a2a-samples](https://github.com/a2aproject/a2a-samples)
- [Flujo On-Behalf-Of de Microsoft Entra](https://learn.microsoft.com/es-es/entra/identity-platform/v2-oauth2-on-behalf-of-flow)

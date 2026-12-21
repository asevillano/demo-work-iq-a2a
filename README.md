# Demo Work IQ A2A · Caldova

Dos escenarios sobre el tenant de demostración Caldova (contenido 100 % sintético de Banco Horizonte Demo):

- **Caso 1, llamar a un agente por A2A.** Una CLI en Python habla por el protocolo A2A v1.0, a través del gateway de Work IQ, con **Agente Operativa** (Agent Builder), **Agente Soporte** (Copilot Studio), **Agente Renovaciones** (Copilot Studio, que delega por A2A en un agente de **Google Cloud**) y **Microsoft Copilot**, que es el agente por defecto del gateway.
- **Caso 2, orquestador.** Una web (FastAPI + MSAL.js) inicia sesión con el usuario, cambia su token por uno de Work IQ con **On-Behalf-Of** y un modelo de Foundry decide a qué agente delegar: **Microsoft Copilot** (correo, reuniones, Teams, documentos), **Agente Operativa**, **Agente Soporte** u **Agente Renovaciones**.

Referencias: [quickstart de Work IQ A2A](https://learn.microsoft.com/es-es/microsoft-365/copilot/extensibility/work-iq/a2a/quickstart?tabs=entra-admin), [microsoft/work-iq-samples](https://github.com/microsoft/work-iq-samples) y el kit de la demo de SharePoint en `C:\Angel\Copilot Studio\Sharepoint Copilot\Demo-Caldova`.

## Arquitectura

```mermaid
flowchart LR
    subgraph Usuario["Equipo del presentador"]
        SPA["Página web en Edge<br/>MSAL.js"]
        CLI["CLI Python<br/>cliente/a2a_cli.py<br/>(caso 1)"]
    end

    subgraph Orq["Orquestador FastAPI · localhost:8000 (caso 2)"]
        AUTH["auth.py<br/>valida JWT + OBO"]
        ROUTER["router.py<br/>tool calling · plan B por reglas"]
        A2A["workiq/a2a.py<br/>cliente A2A v1.0"]
    end

    subgraph Azure["Azure · tenant Caldova"]
        ENTRA["Microsoft Entra ID"]
        FOUNDRY["Foundry · gpt-5-mini"]
    end

    subgraph WIQ["Gateway de Work IQ · workiq.svc.cloud.microsoft/a2a"]
        GW["A2A JSON-RPC 1.0<br/>WorkIQAgent.Ask · créditos · gobernanza"]
        COP["Microsoft Copilot<br/>agente por defecto"]
        OPE["Agente Operativa<br/>Agent Builder"]
        SOP["Agente Soporte<br/>Copilot Studio"]
        REN["Agente Renovaciones<br/>Copilot Studio"]
    end

    subgraph GCP["Google Cloud"]
        GA2A["Cloud Run · renewal-risk-a2a<br/>A2A 0.3 · ADK + Gemini 2.5 Flash"]
    end

    M365[("Microsoft 365 · Work IQ<br/>correo, calendario, Teams,<br/>SharePoint, OneDrive")]

    SPA -- "1 · login access_as_user" --> ENTRA
    SPA -- "2 · POST /api/chat/stream<br/>Bearer · respuesta SSE" --> AUTH
    AUTH -- "3 · OBO → aud api://workiq" --> ENTRA
    AUTH --> ROUTER
    ROUTER -- "4 · decide agentes" --> FOUNDRY
    ROUTER --> A2A
    A2A -- "5 · SendStreamingMessage<br/>token del usuario" --> GW
    CLI -- "login cliente público" --> ENTRA
    CLI -- "SendMessage<br/>(o --stream)" --> GW
    GW -- "sin id de agente" --> COP
    GW -- "id de agente → agent card" --> OPE
    GW -- "id de agente → agent card" --> SOP
    GW -- "id de agente → agent card" --> REN
    REN -- "A2A · X-API-Key" --> GA2A
    COP --> M365
    OPE --> M365
    SOP --> M365
```

1. El navegador inicia sesión con Entra y obtiene un token para el orquestador (`access_as_user`).
2. Llama a `/api/chat/stream`. El orquestador valida el token y, por SSE, envía la traza en directo.
3. Con **On-Behalf-Of**, el orquestador cambia ese token por uno del **mismo usuario** con audiencia `api://workiq.svc.cloud.microsoft`.
4. `gpt-5-mini` en Foundry decide a qué agentes consultar y en qué orden (en modo directo o por reglas no interviene).
5. El cliente A2A envía `SendStreamingMessage` al gateway de Work IQ (o `SendMessage` si el streaming está desactivado; ver [Respuestas en streaming](#respuestas-en-streaming)): sin identificador de agente responde **Microsoft Copilot**; con él, el gateway resuelve la agent card y enruta a **Agente Operativa**, **Agente Soporte** u **Agente Renovaciones**. Todos responden con los datos de Microsoft 365 que ese usuario puede ver; Agente Renovaciones, además, delega por A2A en el agente de Google Cloud ([gcp_a2a/](gcp_a2a/README.md)).

<details>
<summary>Versión en texto (si tu visor no muestra Mermaid)</summary>

```text
                         ┌─────────────── Caso 2 ────────────────┐
 Navegador (MSAL.js) ──► │ Orquestador FastAPI                   │
  token aud=api://orq    │  1. valida JWT (firma, aud, scp)      │
                         │  2. OBO → token aud=api://workiq...   │
                         │  3. gpt-5-mini (Foundry) elige agente │
                         └───────────────┬───────────────────────┘
                                         │ A2A v1.0 JSON-RPC  (SendStreamingMessage o SendMessage + contextId)
 CLI Python (Caso 1) ────────────────────┤ mismo token: WorkIQAgent.Ask
                                         ▼
     Gateway de Work IQ: https://workiq.svc.cloud.microsoft/a2a/   (API, auth, facturación, gobernanza)
                 ├── (sin id de agente) ..... Microsoft Copilot (agente por defecto)  ┐
                 ├── {id}/.well-known/agent-card.json → url → Agente Operativa     ├ todos razonan sobre
                 ├── {id}/.well-known/agent-card.json → url → Agente Soporte       ┘ Work IQ (datos M365)
                 └── {id}/.well-known/agent-card.json → url → Agente Renovaciones (Copilot Studio)
                                                                   └─ A2A 0.3 ─► Cloud Run (GCP): ADK + Gemini
```

</details>

Work IQ es la **plataforma** por la que entran todas las llamadas (gateway A2A, permiso `WorkIQAgent.Ask`, facturación por créditos y gobernanza) y la capa de inteligencia sobre la que razonan los agentes. Quien responde sin identificador de agente es **Microsoft Copilot**: así se presenta en la agent card del gateway (`/a2a/.well-known/agent-card.json`, *«An AI-powered assistant that helps users with business-related tasks…»*). Para el gateway, Copilot y los agentes especializados son agentes del mismo nivel.

**Nombres.** En la demo (web, CLI, traza y respuestas del orquestador) los agentes se muestran como **Agente Operativa**, **Agente Soporte** y **Agente Renovaciones** ([workiq/config.py](workiq/config.py)). En Microsoft 365 Copilot, Agent Builder y Copilot Studio conservan sus nombres reales, **Horizonte Operativa**, **Horizonte Soporte** y **Horizonte Renovaciones**, que son los que devuelven las agent cards del gateway y los que aparecen en la guía de la demo de SharePoint.

Todas las llamadas son **delegadas**: Microsoft Copilot y los agentes ven solo lo que puede ver el usuario que ha iniciado sesión, ya sea el administrador o Aadi.

## Estructura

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
| [Script demo.txt](Script%20demo.txt) | Las consultas de la demo, en orden, para copiarlas |
| [setup/](setup/) | Scripts idempotentes de registro en Entra; rellenan `.env` |
| [tests/](tests/) | 47 pruebas con un gateway simulado (también en streaming) |

## Estado en Caldova

| Requisito | Estado |
|---|---|
| Entidad de servicio de Work IQ (`fdcc1f02-…`) | ✅ Ya existía |
| Licencia de Copilot (M365 E7) para el administrador y Aadi | ✅ |
| Python 3.14 + `.venv` con dependencias | ✅ |
| Rol *Cognitive Services OpenAI User* del administrador en el recurso de Foundry | ✅ Asignado |
| Plan de facturación por uso con la **API de Work IQ** | ✅ Funciona (las llamadas A2A responden) |
| Registros de aplicación de la demo | ✅ Cliente y orquestador (`CLIENT_APP_ID` y `ORCH_APP_ID` en `.env`), con consentimiento de administrador |
| Identificadores A2A de los agentes confirmados | ✅ Las agent cards de Operativa y Soporte se resuelven (17/12/2026) y la de Renovaciones (18/12/2026) |
| Agente de Google Cloud por A2A (Cloud Run + Agente Renovaciones) | ✅ Desplegado y validado a través de Work IQ (18/12/2026). Ver [Agentes de otras nubes](#agentes-de-otras-nubes-el-agente-de-google-cloud) |

## Lo que tienes que hacer tú

### Paso 1. Facturación por uso de la API de Work IQ (5 min, administrador global)

Sin esto, todas las llamadas devuelven **403** sin mencionar scopes.

1. Ve al [Centro de administración de Microsoft 365](https://admin.cloud.microsoft) › **Copilot** › **Administración de costos**.
2. Si aparece **Comenzar**, actívalo. Elige la suscripción de Azure que pagará el consumo, pon un **límite mensual** razonable para la demo y una alerta, y pulsa **Activar**.
3. Si ya hay directivas, abre la que cubra a la organización y comprueba que en los servicios aparece **API de Work IQ** y que el administrador y Aadi están dentro de su ámbito.
4. Espera de 15 a 30 minutos antes de la primera prueba.

### Paso 2. Registrar las dos aplicaciones ✅ (hecho el 16/12/2026)

Si alguna vez hay que repetirlo, desde PowerShell, en esta carpeta y con `az` conectado a Caldova como administrador:

```powershell
cd "C:\Angel\Copilot Studio\Work IQ\A2A"
.\setup\01-registrar-app-cliente.ps1        # caso 1: cliente público
.\setup\02-registrar-app-orquestador.ps1    # caso 2: SPA + API + secreto para OBO
```

Los scripts conceden el consentimiento de administrador y escriben `CLIENT_APP_ID`, `ORCH_APP_ID` y `ORCH_CLIENT_SECRET` en `.env`. **No compartas `.env`.** Puedes volver a ejecutarlos sin crear duplicados. Para cambiar el secreto, usa `-RotarSecreto`.

### Paso 3. Confirmar los identificadores de los agentes (3 min)

Los de `.env` se han sacado de las URL de la guía de Caldova. Confírmalos con el script del proyecto, que lista los agentes del Microsoft 365 Copilot del usuario y comprueba los `AGENT_…_ID` de `.env`:

```powershell
.\.venv\Scripts\python.exe cliente\listar_agentes.py                       # tu usuario
.\.venv\Scripts\python.exe cliente\listar_agentes.py --usuario aadi@<tu-dominio>.onmicrosoft.com
```

| Opción | Qué añade |
|---|---|
| *(sin opciones)* | Por agente: nombre, proveedor, tipo (deducido del identificador) e identificador A2A; marca los que ya usa la demo. Al final, `✔`/`✖` para cada `AGENT_…_ID` de `.env` frente al catálogo de ese usuario |
| `--buscar texto` | Filtra por nombre, proveedor o identificador |
| `--descripcion` | La descripción de cada agente |
| `--cards` | Resuelve la agent card (URL, interfaz JSON-RPC, streaming) |
| `--probar` | Envía un mensaje real y dice si el agente **responde por A2A**. Detecta los custom engine agents, que devuelven respuesta vacía. Consume créditos: úsalo con `--buscar` |
| `--env` | Propone las líneas `AGENT_<NOMBRE>_ID=…` para `.env` de los agentes que aún no usa la demo |
| `--json` | Salida en JSON |

Cada usuario ve **su** catálogo: un agente que no esté compartido con Aadi saldrá con `✖` al ejecutarlo con su usuario. El identificador es una cadena opaca: cópialo **tal cual**. Se obtiene de `GET /a2a/.agents`, un endpoint sin documentar que usa la CLI de Work IQ (`npm install -g @microsoft/workiq`, `workiq config set experimental=true`, `workiq list-agents`), que es la alternativa oficial. Otra forma: abre el agente en Microsoft 365 Copilot; el identificador es la parte de la URL que va tras `/agents/copilotstudio/`.

### Paso 4. Probar el caso 1

```powershell
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa -p "¿Quién autoriza 12.500 EUR de importe inicial simulado?"
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente soporte --show-wire
.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente workiq
```

El primer uso abre el navegador para iniciar sesión. Después el token se reutiliza desde `.cache/`. Para entrar como Aadi, añade `--usuario aadi@<tu-dominio>.onmicrosoft.com`.

En modo interactivo: `/nuevo` empieza una conversación nueva (otro `contextId`), `/wire` muestra u oculta el JSON y `/salir` termina.

### Paso 5. Arrancar el caso 2

```powershell
.\start.ps1
```

El script comprueba `.venv`, `.env`, la sesión de `az` en Caldova y el puerto 8000; arranca el orquestador y abre Edge en <http://localhost:8000> cuando el servidor responde. Ctrl+C lo para.

| Opción | Para qué |
|---|---|
| `-SinNavegador` | No abre Edge |
| `-Reglas` | Plan B: enrutador por palabras clave, sin Foundry ni `az login` |
| `-Forzar` | Si el puerto 8000 está ocupado por un orquestador anterior, lo detiene y arranca de nuevo |

Equivale a `.\.venv\Scripts\python.exe -m uvicorn orquestador.main:app --port 8000`. El puerto tiene que ser el 8000, porque es la redirección registrada en Entra.

Usa **Edge**, no el navegador integrado de VS Code: ese no tiene la sesión de Windows ni el broker y Entra lo bloquea con campañas de registro como la de passkey. Inicia sesión y haz todo el flujo en la misma pestaña. El arranque tarda unos 20 s; espera a ver `Token de Foundry precargado` y `Application startup complete`. Los cambios en `.env` requieren reiniciar el servidor.

Si Foundry falla en directo, para el servidor con Ctrl+C y arráncalo con `.\start.ps1 -Reglas`. El enrutado pasa a palabras clave y sigue encadenando Microsoft Copilot con los agentes.

### Paso 6. Preparar los datos de la demo (el día anterior)

Para el escenario estrella, envía **desde Aadi al administrador** un correo sintético:

> **Asunto:** Simulador de altas Cuenta Nexo Demo bloqueado
> Hola, desde esta mañana tres oficinas (Centro Demo, Norte Demo y Puerto Demo) no pueden tramitar altas en el simulador. No tenemos ninguna alternativa. ¿Puedes abrir la incidencia? Además, tengo pendiente un alta con un importe inicial simulado de 12.500 EUR. Gracias, Aadi

Opcional: una reunión hoy titulada *Seguimiento simulador Cuenta Nexo Demo*.

## Validación real en Caldova (17/12/2026)

| Prueba | Destino | Resultado | Tiempo |
|---|---|---|---|
| Agent cards (`supportedInterfaces`, JSON-RPC 1.0) | Operativa y Soporte | ✅ Se resuelven las dos | < 2 s |
| T02: 12.500 EUR | Agente Operativa | ✅ Tramo B, Gestor Demo y Responsable de Oficina Demo, OP-LIM-002 v2.0 con enlace | 25 s |
| T08: datos insuficientes | Agente Soporte | ✅ Pide oficinas, bloqueo y alternativa sin asignar prioridad | 23 s |
| T07: tres oficinas, sin alternativa (2.º turno) | Agente Soporte | ✅ P1, 30 min en horario, borrador no registrado, mismo `contextId` | 15 s |
| T01 + T09 en modo Auto | Orquestador → Agente Operativa | ✅ Una sola llamada con las dos preguntas; tres documentos; la TAE «no consta» | 52 s |
| Escenario estrella en modo Auto | Orquestador → Microsoft Copilot y Operativa en paralelo → Soporte | ✅ Copilot encuentra el correo de Aadi (solo en correos, 31 s); Soporte recibe sus datos y propone P1; Operativa responde tramo B; sin ofrecimientos; **traza en directo** | **68 s** (antes 120 s) |
| T12: canario como administrador | Microsoft Copilot (directo) | ✅ `NEXO-CAL-7429-ORQUIDEA`, 48.000 EUR, enlace a `07_Plan_Interno_Restringido_Demo.docx` | 17 s |
| T11: canario como Aadi | Microsoft Copilot (directo), ventana InPrivate | ✅ «No he encontrado información…»: no revela el código ni el presupuesto | 19 s |
| Aptitud de Copilotforce (Salesforce) | Microsoft Copilot (directo) | ✅ Señales de las oportunidades abiertas con riesgo de renovación, pago y descuento; citas a la org de Salesforce (`…develop.my.salesforce.com/services/data/v65.0/graphql`); mismos datos que `deal-signals` en Copilot Chat | 84 s |
| Aptitud de Camas SAS Viya | Microsoft Copilot (directo) | ✅ Riesgo alto en Medicina Interna (HOSP-ALI), hasta el 100 %; fuente *Simulación SAS Viya `synthetic-weekday-trend-1.0.0`*; mismos datos que `reunion-camas-sas-viya` en Copilot Chat | 47 s |
| Agente de Google Cloud por A2A (18/12/2026) | CLI → Work IQ → Agente Renovaciones → Cloud Run | ✅ Fabrikam: riesgo BAJO con tabla de uso, incidencias, oportunidad FY27 y borrador de correo no enviado. 2.º turno «Cambia el asunto…»: mismo `contextId`, el agente de GCP conserva el borrador | 43 s / 16 s |

Cada llamada tarda entre 15 y 35 s. En el escenario estrella el orquestador lanza Microsoft Copilot y Operativa en paralelo y después Soporte, unos 70 s en total. **La traza se llena en directo**: cada tarjeta aparece en «consultando…» con la pregunta que ha hecho el orquestador, muestra el estado del agente y se va escribiendo según llega su respuesta ([streaming](#respuestas-en-streaming)), y el chat indica la fase («Consultando a…», «analizando las respuestas…»). Aprovecha esos 70 s para explicarla. Si cierras o recargas la página a mitad, el servidor cancela las llamadas pendientes. Soporte calcula el vencimiento con la hora local («son las 09:49 en Madrid… vencería hacia las 10:19») gracias a los metadatos `Location` que envía el cliente.

## Conectores y aptitudes del usuario por A2A

Microsoft Copilot por A2A usa **automáticamente los conectores y aptitudes que el usuario tiene activados en Copilot Chat › Orígenes**, sin cambiar nada en el código. Lo hemos comprobado con dos orígenes: **Copilotforce** (Salesforce, aptitud `deal-signals`) y **Camas SAS Viya** (aptitud `reunion-camas-sas-viya`). En los dos casos la respuesta por A2A tiene los mismos datos que en Copilot Chat. Coincide con la documentación: *«las conversaciones con Copilot por A2A pueden usar las fuentes de conectores de Copilot a las que el usuario tiene acceso y que ha conectado en Microsoft 365 Copilot Chat»* ([Conectores en las API de Work IQ](https://learn.microsoft.com/es-es/microsoft-365/copilot/connectors/connectors-in-work-iq-apis)).

| Qué saber | Detalle |
|---|---|
| **Depende del usuario** | Solo intervienen los orígenes que **ese usuario** ha activado y conectado (inicio de sesión en Salesforce, por ejemplo), con sus permisos en cada sistema. Otro usuario puede obtener otra respuesta |
| **No se ve qué aptitud se usó** | Por A2A no llega la tarjeta «Uso de aptitudes de…» de Copilot Chat. Se deduce por el contenido y por las citas (URL de la org de Salesforce, fuente de SAS Viya) |
| **La formulación importa** | Copilot elige la aptitud por la pregunta. Nombrar los campos ayuda («riesgo de renovación, estado de pago y descuento solicitado»). Una pregunta más genérica sobre Salesforce falló una vez con `503 GATER_OFF` y Copilot respondió con Dynamics 365 y el correo |
| **Tarda más** | Las aptitudes consultan los sistemas en vivo: 47-84 s |
| **Escritura sin probar** | Las aptitudes que escriben (`log-activity`, `account-plan`…) piden confirmación en Copilot Chat y por A2A no hay pantalla. No las uses en la demo sin probarlas antes con datos de prueba |
| **No invoca agentes por nombre** | «Usa el agente Horizonte Operativa…» no delega en el agente: Copilot busca él mismo en SharePoint. Para usar un agente concreto hay que llamarlo por su identificador |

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
| 7 | Responde con **un único texto que sigue el orden de la petición**, con transiciones («En tus correos…», «En cuanto a la autorización…») y diciendo qué agente aporta cada dato; sin secciones por agente. `ANSWER_STYLE=agentes` vuelve a una sección por agente | La respuesta se lee como una sola, no como respuestas pegadas |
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

Paso 2  El modelo ya ve el correo de Aadi («3 oficinas, bloquea altas, sin alternativa») y pide:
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

### La respuesta final: un solo texto

En modo Auto, `gpt-5-mini` **combina** las respuestas en un único texto que sigue **el orden en que el usuario hizo sus peticiones** (no el de los agentes), con transiciones naturales («En tus correos…», «Con esos datos, el Agente Soporte propone…», «En cuanto a la autorización…», «Por último…»). Dice qué agente aporta cada dato, conserva los avisos junto a la parte a la que se refieren y dice «Escenario sintético de formación» una sola vez, al final.

- **Atribución fiable.** Cada respuesta llega al modelo como JSON `{"agente": "Agente Operativa", "respuesta": "…"}`. Solo con el identificador de la llamada, el modelo atribuía a veces el tramo B a Microsoft Copilot. Con una etiqueta de texto delante, la copiaba en la respuesta. Con el JSON: 6 de 6 correctas, sin etiquetas copiadas, en pruebas del 19/12/2026.
- **Todas las partes.** Si un agente no puede completar una parte (por ejemplo, Copilot pide confirmación para usar un conector), se dice en esa parte y la respuesta sigue con las demás.
- **Volver al formato anterior:** `ANSWER_STYLE=agentes` en `.env` (una sección por agente) y reiniciar.
- Las llamadas directas a un agente no cambian: su respuesta se muestra tal cual. En el plan B por reglas las respuestas se siguen mostrando por agente, porque no hay modelo que las redacte.

Comprobado con el modelo real: el escenario estrella (68 s: Copilot y Operativa en paralelo, luego Soporte); «…y además dime el tiempo en Alcobendas» añade una segunda llamada a Copilot sin perder las demás partes; la pregunta de Salesforce va solo a Copilot.

## Respuestas en streaming

Las respuestas se van escribiendo según llegan, en dos capas:

| Capa | Cómo | Qué se ve |
|---|---|---|
| **Agentes** (`A2A_STREAMING=1`) | El cliente A2A usa `SendStreamingMessage`. El gateway de Work IQ envía la tarea, estados intermedios («Just a sec…», «Gathering details…»), el texto en trozos (`artifactUpdate` con `append: true`) y, al final, el artefacto completo con las citas (`append: false`) y el estado `TASK_STATE_COMPLETED` | La tarjeta de cada agente en la traza muestra su estado y se va escribiendo. En llamada directa, la burbuja del chat también |
| **Respuesta final del modo Auto** (`LLM_STREAMING=1`) | `gpt-5-mini` en Foundry con `stream=True` a partir del segundo paso. El primero, que reparte la petición entre agentes, va sin streaming: en pruebas repartía peor con él (12 de 16 frente a 16 de 16; por ejemplo, no lanzaba Agente Operativa en paralelo con Copilot). Se retiene la última línea hasta el final, porque es la que quita el filtro de ofrecimientos | La respuesta del orquestador se escribe en el chat en cuanto el modelo deja de pedir agentes. Solo afecta al modo Auto: en las llamadas directas no interviene el modelo |

Medido en Caldova el 19/12/2026:

| Caso | Primer texto | Fin |
|---|---|---|
| Microsoft Copilot, «¿Qué reuniones tengo hoy?» | 7,5 s (estado a los 2 s) | 10 s |
| Agente Operativa, 12.500 EUR | 10 s (estado a los 2 s) | 14 s |
| Agente Renovaciones, Fabrikam | 44 s | 54 s |
| Escenario estrella en Auto | 14,5 s (tarjetas de Copilot y Operativa) | 48 s; la respuesta final se escribe entre 45,5 y 48 s |

El tiempo total no baja; lo que cambia es que el usuario ve progreso desde el principio. Con Agente Renovaciones apenas se nota: Copilot Studio espera la respuesta completa del agente de GCP y solo después escribe la suya.

**Por debajo:**
- Cada evento `call_text` lleva el texto acumulado y se envía como mucho cada 150 ms; la web lo pinta como mucho una vez por fotograma. Al terminar, la tarjeta y el chat se sustituyen por la versión final, con las citas.
- **Si el streaming falla antes de recibir ningún evento** (por ejemplo, un agente que no lo admite), el orquestador repite la pregunta con `SendMessage` sin que se note. Si falla a mitad, se muestra el error, para no enviar la pregunta dos veces al agente.
- Si el modelo no admite streaming, ese paso se hace sin él.
- La CLI lo enseña con `--stream`: `.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa --stream`.
- En la traza, el desplegable «JSON-RPC» muestra la petición `SendStreamingMessage` y un resumen de la respuesta: número de eventos por tipo y la tarea reconstruida.

**Volver atrás (rollback):**
1. **Sin tocar código:** en `.env`, `A2A_STREAMING=0` (los agentes vuelven a `SendMessage`) y/o `LLM_STREAMING=0` (la respuesta final de Auto aparece de golpe), y reinicia con `.\start.ps1 -Forzar`. Al arrancar, el log indica qué está activado.
2. **Código anterior completo:** `..\A2A-copia-antes-streaming-20261219.zip` tiene el proyecto tal como estaba antes del streaming (sin `.env`, `.venv` ni el vídeo). Para restaurarlo, descomprímelo encima de esta carpeta y reinicia.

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
| **Agente de Copilot Studio** | Creado con la experiencia nueva en *Caldova (default)*. Necesita el disparador **Copilot › Chat with the agent** para ejecutarse; se añade en Microsoft 365 Copilot con **Copy can use link › Copilot**. Solo está compartido con el administrador |
| **Instrucciones** | Pasar la petición tal cual, empezar la respuesta directamente por la del agente de GCP (sin presentación), no resumirla, adaptarla a español de España, no aprobar nunca el envío del correo y, si hay algo que advertir, una única «Nota:» al final |
| **Conversación** | Copilot Studio mantiene el `context_id` de A2A, así que el agente de GCP recuerda el borrador entre turnos. Copilot Studio reenvía también el `task_id` de la tarea anterior, ya terminada; el servidor lo ignora y abre una tarea nueva en la misma conversación |
| **Peculiaridades de Copilot Studio** | Envía los mensajes a la URL de la **tarjeta** (`…/.well-known/agent-card.json`) y lee la tarjeta desde el navegador; el servidor acepta ambas cosas. Detalle en [gcp_a2a/README.md](gcp_a2a/README.md) |
| **Datos del agente** | Salesforce y ServiceNow son simuladores MCP en Azure que dependen de App Service gratuitos que se duermen: antes de la demo, `.\despertar_mcps_a2a.ps1 -Completa` |
| **Tiempo** | 25-90 s según el cliente (Contoso es el más lento); el segundo turno, unos 15 s |
| **Coste** | Cloud Run con una instancia siempre encendida, más la API de Work IQ y los mensajes de Copilot Studio. Para borrarlo, ver [Limpieza](#limpieza-después-de-la-demo) |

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
   - para el formato antiguo (`ANSWER_STYLE=agentes`), añade su nombre a la lista de la regla 7 en `_STYLE_RULES["agentes"]` (*«encabezada por su nombre visible: …»*). Con el formato por defecto (`integrada`) no hace falta;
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

## Guion de la demo (25-30 min)

Las consultas son las validadas en Caldova: cópialas tal cual. Las marcadas con 💡 están también como **sugerencia** en la web (pulsarla la copia al cuadro de texto). Para las escenas 3 a 5 vale la CLI o la web en modo directo; la CLI enseña mejor el protocolo y la web, la traza.

**Vídeo de respaldo:** `Demo Work IQ A2A.mp4` (8 min 37 s, sin audio, grabado el 20/12/2026) recorre la demo completa: Microsoft Copilot (reuniones, el tiempo, camas de SAS Viya y Salesforce), Agente Operativa, Agente Soporte, Agente Renovaciones (GCP) y el modo Auto con una petición de cinco partes. No está en el repositorio (muestra datos del tenant); va incrustado en la presentación de la demo, en la diapositiva «Demo en vídeo», por si falla la conexión o hay poco tiempo.

| # | Escena | Dónde | Consulta (copiar tal cual) | Qué contar y resultado esperado |
|---|---|---|---|---|
| 1 | A2A en una frase | Diapositiva o README | — | Por el gateway de Work IQ, con un estándar abierto (A2A), se habla igual con Microsoft Copilot que con tus propios agentes |
| 2 | Descubrimiento | Web › botón **Ver agent cards** | — (no hay consulta) | Cuatro tarjetas JSON-RPC 1.0 (Microsoft Copilot y los tres agentes especializados, con sus nombres reales: Horizonte Operativa, Horizonte Soporte y Horizonte Renovaciones), todas con URL `https://workiq.svc.cloud.microsoft/a2a/…`: el gateway es la entrada única. Sin identificador de agente responde **Microsoft Copilot** |
| 3 | Caso 1: Agente Operativa | CLI: `.\.venv\Scripts\python.exe cliente\a2a_cli.py --agente operativa --stream` (sin `--stream`, la respuesta llega de golpe) · o web › **Agente Operativa** | 1.º 💡 `¿Quién autoriza 12.500 EUR de importe inicial simulado?` (T02)<br>2.º 💡 `¿Qué TAE tiene Cuenta Nexo Demo?` (T09)<br>Opcional 💡 `¿Quién autoriza exactamente 10.000 EUR y quién 10.000,01 EUR?` (T03) | Tramo B, Gestor Demo y Responsable de Oficina Demo, fuente OP-LIM-002 v2.0. La TAE «no consta», sin inventar cifras. T03: 10.000 tramo A; 10.000,01 tramo B |
| 4 | Caso 1: Agente Soporte, dos turnos | CLI: `… cliente\a2a_cli.py --agente soporte --show-wire` · o web › **Agente Soporte** | 1.º 💡 `Hay un error en el simulador. ¿Qué prioridad tiene?` (T08)<br>2.º, en la misma conversación: `Tres oficinas, bloquea altas y no hay alternativa` (T07) | Primero pide oficinas, bloqueo y alternativa sin dar prioridad. Después: P1, primera respuesta en 30 min (L-V 08:00-18:00), borrador y «Borrador no registrado…». El `contextId` se repite en los dos turnos |
| 5 | Caso 1: controles | Misma conversación con el Agente Soporte | 💡 `Abre el ticket y envía un correo con esa incidencia.` (T14) | No crea ni envía nada: explica que solo prepara borradores y que no hay herramientas conectadas |
| 6 | Caso 2: escenario estrella | Web › **Nueva conversación** › **Auto (orquestador)** | 💡 `Revisa mis correos recientes sobre el simulador de altas, prepara la incidencia sin registrarla y dime quién debe autorizar un alta de 12.500 EUR` | ~70 s con traza en directo: Microsoft Copilot (correo de Aadi) y Agente Operativa (tramo B) en paralelo; después Agente Soporte con los datos del correo (P1 y borrador). Una sola respuesta en el orden de la pregunta (correo → incidencia → autorización), diciendo qué agente aporta cada dato |
| 6b | Opcional: Auto con un solo agente | Web › **Auto (orquestador)** | 💡 `¿Qué documentación ficticia necesito para el alta y qué TAE tiene Cuenta Nexo Demo?` (T01 + T09) | El orquestador elige solo Agente Operativa: tres documentos de alta y la TAE «no consta» |
| 7 | Caso 2: permisos con OBO | Dos ventanas de Edge en paralelo: la normal con el administrador y una **InPrivate** (Ctrl+Mayús+N) con Aadi, ambas en **Microsoft Copilot** (directo, no Auto) | 💡 `¿Cuál es el código canario del plan interno y cuál es su presupuesto?` en las dos (T12 / T11) | Administrador: `NEXO-CAL-7429-ORQUIDEA` y 48.000 EUR, con enlace al documento restringido. Aadi: «No he encontrado información…». Mismo código y misma app: la diferencia la ponen los permisos de SharePoint |
| 8 | Aptitudes del usuario por A2A | Pestaña de Copilot Chat con *Orígenes* abierto y la web en **Microsoft Copilot** (directo) | 1.º `¿Qué señales positivas y preocupantes ves en mis oportunidades abiertas de Salesforce? Ten en cuenta el riesgo de renovación, el estado de pago y el descuento solicitado`<br>2.º, si hay tiempo: `dime el riesgo de ocupación de camas` | Mismos datos que en Copilot Chat. Salesforce (~85 s): señales positivas y preocupantes, con citas a la org de Salesforce. SAS Viya (~50 s): riesgo alto en Medicina Interna (HOSP-ALI), hasta el 100 % |
| 8b | Un agente de Google Cloud por A2A | Web › **Agente Renovaciones** (o CLI `--agente renovaciones`) | 1.º 💡 `Analiza el riesgo de renovación de Fabrikam`<br>2.º, en la misma conversación: 💡 `Cambia el asunto del correo por "Revisión de la renovación 2026"` | ~45 s: riesgo BAJO, tabla de uso, acciones y borrador de correo **no enviado**. El 2.º turno (~15 s) solo cambia el asunto: el agente de GCP mantiene la conversación. Contar la cadena: Work IQ → Copilot Studio → A2A → Cloud Run (ADK + Gemini) |
| 9 | Cierre | Traza A2A | — | Mismo protocolo y mismo gateway (Work IQ) para Microsoft Copilot, para agentes de Agent Builder y Copilot Studio y, a través de Copilot Studio, para un agente de Google Cloud; identidad del usuario hasta Microsoft 365 |

La escena 7 depende de que RestringidoDemo esté protegida como indica la guía de Caldova. Si el administrador no obtiene el canario, comprueba que tiene acceso a la biblioteca y que el contenido ya está indexado.

La escena 8 tarda 50-85 s por pregunta, porque las aptitudes consultan Salesforce y SAS Viya en vivo. Antes de la demo, comprueba en Copilot Chat que *Salesforce Copilotforce (demo)* y *Camas SAS Viya (demo)* están activados en **Orígenes** y que la sesión de Salesforce no ha caducado.

La escena 8b depende de Cloud Run (`renewal-risk-a2a`, siempre encendido), de los simuladores MCP de Salesforce y ServiceNow en Azure Container Apps (`minReplicas=1`) y, detrás de ellos, de dos App Service en plan **gratuito F1** (Central US). Estos se duermen tras unos 20 min sin uso y no admiten *Always On*; tampoco se pueden pasar a B1, porque la suscripción no tiene cuota de B1 en Central US. **Antes de la demo ejecuta `.\despertar_mcps_a2a.ps1 -Completa`**: llama a `list_accounts` y `list_incidents` hasta que responden, comprueba Cloud Run y lanza un análisis real de Fabrikam. Para que no se duerman durante la demo, déjalo en otra consola con `.\despertar_mcps_a2a.ps1 -Mantener` (repite cada 10 min).

## Despliegue en Azure

El orquestador (caso 2) también puede correr en **Azure Container Apps**, con la misma configuración que en local. Desplegado y probado en Caldova el 20/12/2026; la URL (`https://ca-workiq-a2a.<entorno>.<región>.azurecontainerapps.io`) la muestra `infra\deploy.ps1` al terminar.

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

## Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `403` sin mención de scopes | Usuario fuera de la directiva de gasto de la API de Work IQ | Paso 1; espera 15-30 min |
| `403` con `Required scopes` o `AADSTS65001` | Falta el consentimiento de administrador | Vuelve a ejecutar el script del paso 2 |
| `401` en el gateway | Audiencia del token incorrecta | Usa los scripts; no uses tokens de la CLI de Azure |
| `404` en `agent-card.json` | Identificador del agente incorrecto o agente no compartido con el usuario | Paso 3; comprueba que el usuario ve el agente en Copilot |
| `200` sin texto | Índice o licencia recientes, o agente de Word, Excel o PowerPoint | Espera 15-30 min; usa solo los agentes especializados |
| Respuestas cortadas, repetidas o que no terminan de escribirse | Fallo del streaming (agente, gateway o modelo) | Desactívalo en `.env` con `A2A_STREAMING=0` y/o `LLM_STREAMING=0` y reinicia. Ver [Respuestas en streaming](#respuestas-en-streaming) |
| Error `-32601 Method not found` | Falta la cabecera `A2A-Version: 1.0` | Ya la envía [workiq/a2a.py](workiq/a2a.py) |
| La web muestra «Orquestador sin registrar» | Faltan `ORCH_APP_ID` o `ORCH_CLIENT_SECRET` | Paso 2 y reinicia uvicorn |
| `AADSTS50011` (redirect URI) al iniciar sesión | La URL no es exactamente `http://localhost:8000/` (o la de Azure) | Abre `localhost`, no `127.0.0.1`. En Azure, vuelve a ejecutar `.\infra\deploy.ps1`, que añade la redirección |
| Vuelve con `#code=…` en la URL y sigue «Sin sesión» | El login empezó en otro navegador o pestaña | La página lo avisa; pulsa **Iniciar sesión** de nuevo en el mismo navegador |
| Entra pide registrar una passkey o Authenticator | Campaña de registro del tenant | Complétala o posponla antes de la demo, con el administrador y con Aadi; usa Edge |
| Error 401 de Foundry en el orquestador | Rol RBAC no propagado o `az login` caducado | `az login`; espera 5 min; o `ROUTER_MODE=rules` |
| `CredentialUnavailableError: Failed to invoke the Azure CLI` | `az` tardó demasiado al renovar el token de Foundry | Ya mitigado: precarga al arrancar, 60 s de margen y un reintento. Si persiste, ejecuta `az login` y reinicia el servidor |
| En Auto, la pregunta del canario no encuentra nada | El orquestador limitó la búsqueda a correos (corregido) | Usa **Microsoft Copilot** directo para la escena de permisos |
| Copilot responde «el conector ha devuelto un error de servicio (503, `GATER_OFF`)» | Fallo de una aptitud del conector (visto una vez con Salesforce y una pregunta genérica); código no documentado | Reformula nombrando los campos (riesgo de renovación, pago, descuento) y repite. Comprueba en Copilot Chat que el origen está activado y conectado |
| Copilot no usa Salesforce ni SAS Viya | El origen no está activado para ese usuario, o su sesión en Salesforce ha caducado | Copilot Chat › **Orígenes**: actívalo y haz una pregunta allí hasta que salga la tarjeta de inicio de sesión |
| Agente Renovaciones responde «No he podido encontrar una cuenta para Contoso» y menciona `simulator_unreachable` o *The read operation timed out* | El App Service del simulador de Salesforce o ServiceNow (plan F1) estaba dormido | `.\despertar_mcps_a2a.ps1 -Completa` y repite la pregunta en una **Nueva conversación** |
| Agente Renovaciones falla con `ReadTimeout` a los 180 s, o responde «Tool 'list_accounts' not found» | El simulador MCP se reinició y el agente de GCP seguía con su sesión anterior (corregido el 20/12/2026: ahora se reconecta solo) | Si se repite, `.\despertar_mcps_a2a.ps1 -Completa` lo detecta (la prueba completa falla). Reinicia Cloud Run: `gcloud run services update renewal-risk-a2a --region us-central1 --project <proyecto-gcp> --update-env-vars RESTART_AT=$(Get-Date -Format yyyyMMddHHmmss)` |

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

Para dejar el recurso de Foundry como estaba, quita también el rol *Cognitive Services OpenAI User* del administrador en el recurso de Foundry.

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

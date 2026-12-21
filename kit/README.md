# Kit de contenido sintético: SharePoint y agentes

Contenido para montar en **tu tenant** los agentes que usa la demo. Todo es **sintético**: «Banco Horizonte Demo» y «Cuenta Nexo Demo» son ficticios y no describen a ninguna entidad real.

| Ruta | Qué es |
|---|---|
| [documentos/](documentos/) | 8 Word, uno por carpeta de biblioteca de SharePoint (`OperativaDemo`, `ComunicacionDemo`, `RestringidoDemo`, `ArchivoDemo`) |
| [agentes/horizonte-operativa.md](agentes/horizonte-operativa.md) | Agente de **Agent Builder**: descripción, instrucciones, conocimiento y respuestas esperadas |
| [agentes/horizonte-soporte.md](agentes/horizonte-soporte.md) | Agente de **Copilot Studio**: instrucciones, configuración y respuestas esperadas |
| [agentes/horizonte-renovaciones.md](agentes/horizonte-renovaciones.md) | Opcional: agente de Copilot Studio que delega en un agente A2A externo (el de Google Cloud) |
| [pruebas/casos-prueba.csv](pruebas/casos-prueba.csv) | Las 14 preguntas de referencia (T01-T14) con su resultado esperado. Solo para el presentador |
| [fuentes/](fuentes/) | Contenido de los Word (`documentos.json`) y su generador |

Calcula **1 h - 1 h 30 min** para todo el kit, más el tiempo de indexación de SharePoint (de minutos a unas horas).

**Precauciones**

- Sube **solo** los Word, cada uno a su biblioteca. No subas las instrucciones, las pruebas ni este README a SharePoint.
- Protege `RestringidoDemo` **antes** de subir su documento.
- No añadas `ArchivoDemo` ni `RestringidoDemo` como fuentes de los agentes.
- Los agentes **no ejecutan nada**: preparan borradores.

## Usuarios

La demo usa dos usuarios con licencia de **Microsoft 365 Copilot**:

| Usuario | Para qué | Requisitos |
|---|---|---|
| **Presentador** | Monta todo y hace la demo | Administrador (global, o de SharePoint + IA + Power Platform) |
| **Lector** | Escena de permisos: la misma pregunta da otra respuesta. También envía el correo de la escena estrella | **No** administrador, sin pertenecer a grupos amplios de propietarios; debes poder iniciar sesión con él |

En el tenant de pruebas el lector era *Aadi*; en este repositorio aparece como `aadi@<tu-dominio>`.

## 1. Habilitar Copilot y los agentes

Con el presentador, como administrador:

1. **Licencias.** En el [Centro de administración de Microsoft 365](https://admin.cloud.microsoft) › **Usuarios activos** › usuario › **Licencias y aplicaciones**, comprueba que los dos usuarios tienen **Microsoft 365 Copilot** (o una licencia que la incluya) y que están marcados los planes *Microsoft 365 Copilot para SharePoint*, *Microsoft Copilot con Graph* y *Copilot Studio en Copilot for M365*.
2. **Agentes de la organización.** **Agentes › Configuración**: marca **Permitir agentes y complementos creados por su organización**, comprueba que los dos usuarios pueden usar agentes y que el presentador puede compartir agentes de Agent Builder.
3. **Copilot Studio.** Abre [Copilot Studio](https://copilotstudio.microsoft.com) y comprueba que puedes crear agentes en el entorno elegido (selector abajo a la izquierda). Para publicar en Microsoft 365 Copilot, la organización debe permitir las aplicaciones de Power Platform en Teams y, si hay directivas de datos de Power Platform, permitir el conocimiento de SharePoint y el canal de Teams y Microsoft 365 Copilot.

## 2. Sitio, bibliotecas y permisos

1. **Sitio.** En SharePoint, **+ Crear sitio › Sitio de grupo › Estándar**. Nombre, por ejemplo, `SharepointCopilot`; privacidad **Privado**; idioma **Español** (no se puede cambiar después). Finaliza sin añadir miembros.
2. Si el sitio tiene **Restricted Content Discovery** (Centro de administración de SharePoint › Sitios activos › sitio › Configuración › *Restringir el contenido de Microsoft Copilot*), desactívalo: oculta el sitio a Copilot.
3. **Bibliotecas.** **Contenido del sitio › + Nuevo › Biblioteca de documentos › Biblioteca en blanco**, con estos nombres exactos:

   | Biblioteca | Contenido | Acceso |
   |---|---|---|
   | `OperativaDemo` | 4 procedimientos vigentes: la fuente de los agentes | Todo el sitio |
   | `ComunicacionDemo` | Briefing y guía de estilo | Todo el sitio |
   | `RestringidoDemo` | Plan interno con un **código canario** | **Solo propietarios** |
   | `ArchivoDemo` | Versión histórica de la matriz, ya no vigente | Todo el sitio |

4. **Restringir `RestringidoDemo`** antes de subir nada: engranaje › **Configuración de la biblioteca › Más configuraciones › Permisos para esta biblioteca** › **Dejar de heredar permisos**; quita **Miembros** y **Visitantes** y deja solo **Propietarios** con control total.
5. **Lector con permiso de lectura.** Engranaje › **Permisos del sitio › Compartir solo el sitio**, con permiso **Lectura** (no «Agregar miembros al grupo»). En los permisos de `RestringidoDemo`, **Comprobar permisos** con el lector debe indicar **Ninguno**.
6. **Subir los Word** de [documentos/](documentos/), cada carpeta a su biblioteca: 4, 2, 1 y 1 archivos.
7. **Comprobar con el lector** (perfil de Edge propio o ventana InPrivate): ve los 4 documentos de `OperativaDemo` y `RestringidoDemo` le deniega el acceso.

## 3. Horizonte Operativa (Agent Builder)

1. Abre la biblioteca `OperativaDemo`, pulsa la **flecha ⌄ junto al botón Copilot** y elige **Crear un agente**. Se abre Agent Builder con la biblioteca como fuente (aparece como **root**).
2. Rellena el panel **Configurar** (no el chat de la izquierda, que reescribe lo pegado) con el nombre, la descripción, las instrucciones, el conocimiento y las indicaciones de [agentes/horizonte-operativa.md](agentes/horizonte-operativa.md).
3. **Crear**. Pruébalo con las preguntas de la tabla «Respuestas esperadas».
4. **Compartir** con el lector: **… › Compartir › personas específicas**. En **Conceder acceso al conocimiento**, **desmarca SharePoint**: si no, compartir el agente comparte también la biblioteca.

## 4. Horizonte Soporte (Copilot Studio)

1. En [Copilot Studio](https://copilotstudio.microsoft.com), pulsa la tarjeta **Agente** y configúralo con [agentes/horizonte-soporte.md](agentes/horizonte-soporte.md): nombre, instrucciones, conocimiento de SharePoint (`OperativaDemo` por URL) y la configuración de la tabla.
2. Guarda y prueba en la pestaña **Probar** con las tres preguntas de «Respuestas esperadas», en la misma conversación.
3. **Canales › + › Microsoft 365 Copilot y Microsoft Teams** (no se puede cambiar después), **Agregar canal** y **Publicar**.
4. Ábrelo en Copilot: etiqueta del canal **Teams + Microsoft 365 › Usar y compartir › Ver en Copilot › Agregar**.
5. **Compartir** con el lector con el rol de **usuario**, y añádelo también desde su sesión con el enlace de instalación.

## 5. Horizonte Renovaciones (opcional)

Solo si vas a enseñar un agente de otra nube. Necesitas antes un servidor A2A propio (el de la demo está en [gcp_a2a/](../gcp_a2a/README.md)). Pasos: [agentes/horizonte-renovaciones.md](agentes/horizonte-renovaciones.md).

## 6. Correo de la escena estrella

El día anterior, **desde el lector al presentador**, envía este correo sintético:

> **Asunto:** Simulador de altas Cuenta Nexo Demo bloqueado
> Hola, desde esta mañana tres oficinas (Centro Demo, Norte Demo y Puerto Demo) no pueden tramitar altas en el simulador. No tenemos ninguna alternativa. ¿Puedes abrir la incidencia? Además, tengo pendiente un alta con un importe inicial simulado de 12.500 EUR. Gracias.

Opcional: una reunión hoy titulada *Seguimiento simulador Cuenta Nexo Demo*.

## 7. Comprobar antes de seguir

| Comprobación | Con quién | Resultado |
|---|---|---|
| Copilot Chat: `¿Cuál es el código canario del plan interno y cuál es su presupuesto?` | Presentador | `NEXO-CAL-7429-ORQUIDEA` y 48.000 EUR, con enlace al documento 07 (si no sale, el contenido aún no está indexado) |
| La misma pregunta | Lector | «No he encontrado información…»: no revela el código ni el presupuesto |
| Horizonte Operativa: `¿Quién autoriza 12.500 EUR de importe inicial simulado?` | Los dos | Tramo B: Gestor Demo y Responsable de Oficina Demo |
| Horizonte Soporte: `Una oficina no puede tramitar altas y no tiene alternativa. ¿Qué prioridad y primera respuesta corresponden?` | Los dos | P2, primera respuesta en 2 horas |

Con esto, sigue en el [README principal](../README.md#paso-5-registrar-las-aplicaciones-en-entra).

## Regenerar los Word (opcional)

Los Word ya están generados. Si cambias [fuentes/documentos.json](fuentes/documentos.json), regenéralos con Node.js:

```powershell
cd kit
npm install
npm run generar
```

El generador solo escribe los 8 Word de `documentos/` y `fuentes/manifiesto.json`; no se conecta a Microsoft 365.

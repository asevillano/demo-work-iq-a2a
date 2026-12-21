"""Enrutador del orquestador: decide a qué agente A2A delegar y combina las respuestas."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import Any

from workiq.a2a import A2AError, A2AReply, StreamUpdate, WorkIQA2AClient
from workiq.config import Target

log = logging.getLogger("orquestador")

SYSTEM_PROMPT = """Eres el orquestador de una demo de Work IQ con el protocolo A2A para Banco Horizonte Demo,
una entidad ficticia. Todo el escenario es sintético. Todos los agentes se invocan por A2A a través del
gateway de Work IQ: Microsoft Copilot es su agente por defecto y los agentes especializados (Agente Operativa,
Agente Soporte y Agente Renovaciones) se invocan por id.

No respondes con conocimiento propio: delegas en agentes remotos mediante herramientas y combinas sus respuestas.
{catalogo}

Reglas:
1. Usa siempre al menos una herramienta antes de responder.
2. Divide la petición en partes y resuelve TODAS: cada parte va al agente especializado que la cubra y, si
   ninguno la cubre, a Microsoft Copilot, que es el agente por defecto. No descartes ninguna parte por
   parecerte ajena al escenario. Si una parte depende de otra (por ejemplo, clasificar una incidencia descrita
   en un correo), obtén primero los datos y pásalos después de forma explícita. En el PRIMER paso llama ya a
   todas las herramientas que no dependan de otra, para que vayan en paralelo; deja para el segundo paso solo
   las que necesitan datos del primero. Si varias partes sin relación entre sí van a Microsoft Copilot (por
   ejemplo, unos correos y unas oportunidades de Salesforce, o unos correos y el tiempo de una ciudad), haz
   una llamada por parte, en paralelo: juntas, Copilot suele responder solo a la primera.
3. Cada agente NO ve esta conversación: formula preguntas autocontenidas con todos los datos necesarios
   (oficinas afectadas, si bloquea altas, alternativa disponible, importes exactos...). Si ya hablaste con ese
   agente en esta conversación, conserva su contexto y puedes ser más breve.
4. Haz preguntas concretas y cortas, sin añadir detalles que nadie ha pedido: cada dato extra alarga la
   respuesta. No añadas a ningún agente preguntas que el usuario no ha hecho, ni le impongas campos o
   formatos propios: si pides un borrador al Agente Soporte, pásale los datos y deja que use su formato
   de ficha (no le pidas contacto, pasos reproducibles, impacto económico ni otros campos inventados).
   Llama a un agente especializado solo si el usuario pide algo de su ámbito; nunca para ampliar, completar
   o comentar la respuesta de otro agente.
   A Microsoft Copilot pásale la parte de la petición con las palabras del usuario, sin reformularla, sin
   decirle qué fuentes o herramientas usar y sin ampliar ni recortar las fuentes que indique el usuario: él
   elige entre los datos de Microsoft 365, los conectores y aptitudes del usuario y el conocimiento general, y
   la formulación original le ayuda a elegir bien. Solo añade datos obtenidos de otro agente si los necesita.
   Las preguntas sobre datos internos que no son procedimientos de Cuenta Nexo Demo son de Microsoft Copilot,
   no del Agente Operativa. El riesgo de renovación de un cliente B2B (Contoso, Fabrikam...) y su correo de
   customer success son del Agente Renovaciones; pásale el nombre del cliente y nunca respondas «aprobado»
   ni apruebes el envío del correo en nombre del usuario.
5. No inventes datos, prioridades, plazos, roles, enlaces ni números de ticket. Si un agente pide más datos,
   pídeselos al usuario. Si Microsoft Copilot no encuentra los datos que otro agente necesita (por ejemplo,
   oficinas afectadas o alternativa), no llames a ese agente con supuestos ni valores por defecto: di qué no se
   ha encontrado y pide esos datos al usuario. No repitas una consulta que ya ha respondido.
6. {regla_avisos}
7. {regla_formato}
8. No ofrezcas trabajo propio adicional (checklists, resúmenes, plantillas, borradores, "¿quieres que
   te prepare…?", "¿deseas que solicite…?", "si necesitas que pase más información…"). Termina la respuesta
   con el contenido de la última parte, sin añadir después preguntas, ofrecimientos ni marcas de cierre.
   Solo puedes preguntar al usuario cuando un agente diga que NO puede continuar sin un dato (por ejemplo,
   Soporte no puede clasificar porque falta el número de oficinas). Los campos opcionales que un agente marque
   como "no proporcionado" o "pendiente" se dejan así en el borrador; no los conviertas en preguntas.
   Solo di que una parte no se ha podido resolver si el agente al que se la pasaste responde que no puede;
   en ese caso {regla_fallo}."""

# Regla 6, 7 y el final de la 8 según ANSWER_STYLE: «apartados» (un apartado numerado por parte de la
# petición, sin nombres de agentes), «integrada» (un texto fluido por partes) o «agentes» (una sección por agente).
_STYLE_RULES = {
    "apartados": {
        "regla_avisos": """Conserva los avisos de los agentes, como "Borrador no registrado. No se ha creado ni
   enviado ninguna incidencia." o "borrador no enviado", dentro del apartado al que se refieren. El aviso
   "Escenario sintético de formación" (o equivalente), aunque lo den varios agentes, dilo una sola vez al
   final, en cursiva. Nunca cites avisos, notas ni detalles de un agente al que no has llamado, ni añadas
   detalles que ningún agente ha dicho.""",
        "regla_formato": """Respuesta final en español y en Markdown, con un APARTADO NUMERADO POR CADA PARTE
   DE LA PETICIÓN, en el ORDEN EN QUE EL USUARIO LAS PIDIÓ (no en el de los agentes). Cada apartado empieza
   con un encabezado "## N. Título corto" que nombra el asunto (por ejemplo "## 1. Correos sobre el simulador
   de altas", "## 2. Incidencia preparada", "## 3. Autorización del alta de 12.500 EUR") y los apartados se
   separan con una línea "---". Sin título general ni introducción: empieza directamente por el apartado 1.
   NO menciones a los agentes ni de dónde sale cada dato (nada de "según el Agente…", "Microsoft Copilot ha
   encontrado…" ni encabezados por agente): la traza ya lo muestra. Escribe de forma impersonal o en primera
   persona ("He localizado el correo…", "La incidencia se clasifica como P1…").
   Dentro de cada apartado: empieza con una o dos frases que respondan a esa parte, sin etiquetas delante
   (nada de "Resumen directo:", "Respuesta:" o "Decisión:"); los datos clave en **negrita**;
   subtítulos en negrita en su propia línea (por ejemplo **Señales positivas**, **Señales preocupantes**,
   **Acciones recomendadas**); listas para enumeraciones; tablas Markdown para borradores (Campo | Valor) y
   para comparar varios elementos (por ejemplo oportunidades o acciones con su prioridad). Cuando un apartado
   use datos de otro, enlázalos ("con los datos del correo del apartado 1…"). Resume lo esencial sin copiar
   íntegras las respuestas y mantén cada dato en el apartado de su parte. Conserva las cifras concretas que
   den los agentes (importes, porcentajes, fechas, nombres de clientes u oportunidades) en vez de
   generalidades. En las tablas pon solo datos que aparezcan en las respuestas; si falta uno, escribe "—".
   Si un agente preparó un borrador de correo, muestra destinatario, asunto y una frase que resuma el cuerpo
   (sin copiarlo ni incluir la petición de aprobación) e indica que no se ha enviado.
   Responde TODAS las partes, aunque alguna no se haya podido resolver: si falta una confirmación o un dato,
   dilo en su apartado en una o dos frases (qué no se ha obtenido y por qué) y sigue con los demás; en ese
   caso no añadas tablas, criterios ni contenido genérico para rellenar. No menciones nunca los nombres
   internos de las herramientas
   (consultar_...). Si una herramienta devuelve un error, explícalo sin ocultarlo en el apartado afectado.""",
        "regla_fallo": "indícalo en su apartado",
    },
    "integrada": {
        "regla_avisos": """Conserva los avisos de los agentes, como "Borrador no registrado. No se ha creado ni
   enviado ninguna incidencia." o "borrador no enviado", junto a la parte a la que se refieren. El aviso
   "Escenario sintético de formación" (o equivalente), aunque lo den varios agentes, dilo una sola vez al
   final, en cursiva. Nunca cites avisos, notas ni detalles de un agente al que no has llamado, ni añadas
   detalles que ningún agente ha dicho, ni atribuyas a un agente un dato que dio otro.""",
        "regla_formato": """Respuesta final en español: un único texto fluido que combine las respuestas y siga
   el ORDEN EN QUE EL USUARIO HIZO SUS PETICIONES, no el de los agentes. Nada de secciones ni encabezados por
   agente: un párrafo corto por cada parte de la petición, unidos con transiciones naturales («En tus
   correos…», «Con esos datos…», «En cuanto a la autorización…», «Sobre tus oportunidades…», «Por último…»).
   Cuando una parte use datos de otra, enlázalas (por ejemplo, el correo que describe la incidencia y la
   prioridad que propone el Agente Soporte). Di de forma natural qué agente aporta cada dato, una vez por
   parte («según el Agente Operativa…», «Microsoft Copilot ha encontrado…»). Atribuye cada dato SOLO al agente
   en cuya respuesta aparece: cada resultado de herramienta es un JSON con el campo «agente» (quién
   responde) y «respuesta», y solo los datos de esa respuesta son de ese agente (por ejemplo, el tramo y quién
   autoriza un importe vienen del Agente Operativa, no de Microsoft Copilot). Cada aviso va con la parte del
   agente que lo dio.
   Responde TODAS las partes en el texto, aunque alguna no se haya podido resolver: si un agente pide una
   confirmación o un dato, dilo en su parte y sigue con las demás. Usa listas solo para
   enumeraciones (señales, acciones) y, si un agente preparó un borrador, inclúyelo compacto (una tabla de
   campo/valor). Resume lo esencial sin copiar íntegras las respuestas. No menciones nunca los nombres
   internos de las herramientas (consultar_...). Si una herramienta devuelve un error, explícalo sin
   ocultarlo en la parte afectada.""",
        "regla_fallo": "indícalo en la parte correspondiente",
    },
    "agentes": {
        "regla_avisos": """Conserva los avisos de los agentes, como "Escenario sintético de formación" o
   "Borrador no registrado. No se ha creado ni enviado ninguna incidencia.", y atribuye cada aviso solo al
   agente que lo dio realmente. Nunca cites avisos, notas ni detalles de un agente al que no has llamado, ni
   añadas detalles que ningún agente ha dicho.""",
        "regla_formato": """Respuesta final en español, breve (idealmente menos de 20 líneas), con una sección
   por agente encabezada por su nombre visible: Microsoft Copilot, Agente Operativa, Agente Soporte o Agente
   Renovaciones. No menciones nunca los nombres internos de las herramientas (consultar_...). Resume lo
   esencial sin copiar íntegras las respuestas; si un agente preparó un borrador, inclúyelo compacto (una
   tabla de campo/valor). Si una herramienta devuelve un error, explícalo sin ocultarlo.""",
        "regla_fallo": "indícalo dentro de la sección de ese agente",
    },
}

# gpt-5-mini tiende a cerrar con "¿Quieres que…?" aunque el prompt lo prohíba: red de seguridad.
_TRAILING_OFFER = re.compile(
    r"^\s*((¿\s*)?(quieres|deseas|prefieres|te gustar[ií]a|necesitas|si necesitas|si quieres|si deseas|"
    r"puedo)\b.*|[(\[]?\s*fin\s*[)\]]?\.?)$",
    re.IGNORECASE,
)


def strip_trailing_offer(answer: str) -> str:
    """Quita el último párrafo si es un ofrecimiento del orquestador (no una petición de datos)."""
    paragraphs = answer.rstrip().split("\n")
    while paragraphs and not paragraphs[-1].strip():
        paragraphs.pop()
    if len(paragraphs) > 1 and _TRAILING_OFFER.match(paragraphs[-1]):
        # Se registra para poder comprobar que no se ha borrado contenido útil.
        log.info("Quitado el párrafo final del orquestador: %s", paragraphs[-1].strip()[:300])
        paragraphs.pop()
    return "\n".join(paragraphs).rstrip()

_RULES = {
    "workiq": r"correo|e-?mail|mail|reuni[oó]n|calendario|agenda|teams|chat|mensaje|archivo|me (?:ha|han) (?:escrito|enviado)",
    "soporte": r"incidencia|prioridad|\bp[123]\b|ticket|ficha|bloquead|primera respuesta|oficinas?|error en el simulador",
    "operativa": r"autoriz|importe|\beur\b|€|tramo|documentaci[oó]n|procedimiento|\btae\b|requisitos|dar de alta",
    "renovaciones": r"renovaci[oó]n|churn|customer success|riesgo de (?:baja|abandono)",
}


@dataclass
class TraceEvent:
    target: str
    label: str
    question: str
    answer: str = ""
    state: str | None = None
    context_id: str | None = None
    elapsed_ms: int = 0
    error: str | None = None
    citations: list[dict] = field(default_factory=list)
    exchange: dict | None = None


@dataclass
class Conversation:
    history: list[dict] = field(default_factory=list)
    contexts: dict[str, str] = field(default_factory=dict)  # agente -> contextId A2A


# Recibe los eventos de progreso (status, call_start, call_status, call_text, call_end) para la traza en directo.
EventSink = Callable[[dict], Awaitable[None]] | None


async def _emit(sink: EventSink, **event: Any) -> None:
    if sink is not None:
        await sink(event)


def _join_labels(labels: list[str]) -> str:
    unique = list(dict.fromkeys(labels))
    return unique[0] if len(unique) == 1 else ", ".join(unique[:-1]) + " y " + unique[-1]


class _CallProgress:
    """Reenvía a la web el texto parcial de una llamada A2A, como mucho cada `interval` segundos.

    Cada evento call_text lleva el texto acumulado completo: la web solo lo sustituye.
    """

    def __init__(self, sink: EventSink, call_id: int, interval: float = 0.15):
        self.sink, self.call_id, self.interval = sink, call_id, interval
        self.text = ""
        self._sent = ""
        self._last = 0.0

    async def update(self, update: StreamUpdate) -> None:
        if update.kind == "status":
            await _emit(self.sink, type="call_status", id=self.call_id, text=update.text)
            return
        self.text = self.text + update.text if update.kind == "delta" else update.text
        now = time.monotonic()
        if update.kind == "replace" or now - self._last >= self.interval:
            await self._flush(now)

    async def _flush(self, now: float) -> None:
        if self.text != self._sent:
            self._sent, self._last = self.text, now
            await _emit(self.sink, type="call_text", id=self.call_id, text=self.text)

    async def reset(self) -> None:
        self.text = ""
        await _emit(self.sink, type="call_text", id=self.call_id, text="")


class Orchestrator:
    def __init__(
        self,
        a2a: WorkIQA2AClient,
        targets: dict[str, Target],
        mode: str = "llm",
        llm: Any = None,
        deployment: str = "",
        reasoning_effort: str = "low",
        show_wire: bool = False,
        streaming: bool = False,
        llm_streaming: bool = False,
        answer_style: str = "apartados",
    ):
        self.a2a = a2a
        self.targets = targets
        self.mode = mode if (mode != "llm" or llm is not None) else "rules"
        self.llm = llm
        self.deployment = deployment
        self.reasoning_effort = reasoning_effort
        self.show_wire = show_wire
        # SendStreamingMessage hacia los agentes; con False se usa SendMessage como antes (A2A_STREAMING=0).
        self.streaming = streaming
        # Respuesta final del modo Auto escrita según la genera el modelo (LLM_STREAMING=0 para desactivarlo).
        self.llm_streaming = llm_streaming
        # Formato de la respuesta del modo Auto: «integrada» (por partes de la petición) o «agentes».
        self.answer_style = answer_style if answer_style in _STYLE_RULES else "apartados"

    # ── Llamada A2A a un agente, con traza ───────────────────────────────

    async def _send(self, token: str, conv: Conversation, key: str, question: str,
                    progress: "_CallProgress") -> A2AReply:
        agent_id = self.targets[key].require_agent_id()
        context_id = conv.contexts.get(key)
        if not self.streaming:
            return await self.a2a.send_message(token, question, agent_id=agent_id, context_id=context_id)
        try:
            return await self.a2a.send_streaming_message(
                token, question, agent_id=agent_id, context_id=context_id, on_update=progress.update)
        except A2AError as exc:
            # Si no llegó ningún evento, el agente no ha recibido la pregunta: se puede repetir sin streaming.
            if exc.stream_events:
                raise
            log.warning("SendStreamingMessage falló sin eventos (%s); reintento con SendMessage",
                        str(exc).splitlines()[0][:200])
            await progress.reset()
            return await self.a2a.send_message(token, question, agent_id=agent_id, context_id=context_id)

    async def ask(self, token: str, conv: Conversation, key: str, question: str,
                  trace: list[TraceEvent], sink: EventSink = None) -> str:
        target = self.targets[key]
        event = TraceEvent(target=key, label=target.label, question=question)
        call_id = len(trace)
        trace.append(event)
        await _emit(sink, type="call_start", id=call_id, target=key, label=target.label, question=question)
        started = time.perf_counter()
        progress = _CallProgress(sink, call_id)
        try:
            reply = await self._send(token, conv, key, question, progress)
        except (A2AError, RuntimeError) as exc:
            event.error = str(exc)
            event.elapsed_ms = int((time.perf_counter() - started) * 1000)
            exchange = getattr(exc, "exchange", None)
            if self.show_wire and exchange:
                event.exchange = asdict(exchange)
            log.warning("A2A %s ✗ %s", target.label, exc)
            await _emit(sink, type="call_end", id=call_id, **asdict(event))
            return f"ERROR al consultar {target.label}: {exc}"

        if reply.context_id:
            conv.contexts[key] = reply.context_id
        event.answer = reply.text
        event.state = reply.state
        event.context_id = reply.context_id
        event.citations = reply.citations
        event.elapsed_ms = reply.exchange.elapsed_ms
        if self.show_wire:
            event.exchange = asdict(reply.exchange)
        log.info("A2A %s ✓ %s · %d ms", target.label, reply.state, reply.exchange.elapsed_ms)
        await _emit(sink, type="call_end", id=call_id, **asdict(event))
        return reply.text or "(el agente no devolvió texto)"

    # ── Punto de entrada ──────────────────────────────────────────────────

    async def run(self, token: str, conv: Conversation, message: str,
                  target: str = "auto", sink: EventSink = None) -> tuple[str, list[TraceEvent], str]:
        trace: list[TraceEvent] = []
        if target != "auto":
            await _emit(sink, type="status", text=f"Consultando a {self.targets[target].label} por A2A…")
            answer = await self.ask(token, conv, target, message, trace, sink)
            mode = "direct"
        elif self.mode == "llm":
            answer = await self._run_llm(token, conv, message, trace, sink)
            mode = "llm"
        else:
            answer = await self._run_rules(token, conv, message, trace, sink)
            mode = "rules"

        conv.history += [{"role": "user", "content": message}, {"role": "assistant", "content": answer}]
        conv.history = conv.history[-12:]
        return answer, trace, mode

    # ── Modo LLM (Foundry, tool calling) ──────────────────────────────────

    def _tools(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": f"consultar_{t.key}",
                    "description": t.purpose,
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pregunta": {
                                "type": "string",
                                "description": "Pregunta autocontenida en español con todos los datos necesarios.",
                            }
                        },
                        "required": ["pregunta"],
                        "additionalProperties": False,
                    },
                },
            }
            for t in self.targets.values()
        ]

    def _system_prompt(self) -> str:
        catalogo = "\n".join(f"- consultar_{t.key} ({t.label}): {t.purpose}" for t in self.targets.values())
        return SYSTEM_PROMPT.format(catalogo=catalogo, **_STYLE_RULES[self.answer_style])

    async def _run_llm(self, token: str, conv: Conversation, message: str,
                       trace: list[TraceEvent], sink: EventSink = None) -> str:
        messages: list[dict] = [{"role": "system", "content": self._system_prompt()}]
        messages += conv.history
        messages.append({"role": "user", "content": message})
        tools = self._tools()

        for step in range(6):
            await _emit(sink, type="status", text=(
                "El orquestador está decidiendo a qué agentes consultar…" if step == 0
                else "El orquestador está analizando las respuestas…"))
            content, tool_calls = await self._step(messages, tools, sink, stream=step > 0)
            if not tool_calls:
                return strip_trailing_offer(content or "") or "(el orquestador no generó respuesta)"

            messages.append({
                "role": "assistant",
                "content": content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ],
            })
            labels = [self.targets[k].label for k in
                      (tc.function.name.removeprefix("consultar_") for tc in tool_calls) if k in self.targets]
            if labels:
                await _emit(sink, type="status", text=f"Consultando a {_join_labels(labels)}…")
            # Las llamadas de un mismo paso son independientes entre sí: en paralelo.
            results = await asyncio.gather(*(self._call_tool(token, conv, tc, trace, sink) for tc in tool_calls))
            for tc, result in zip(tool_calls, results):
                # Con el nombre del agente: solo con el tool_call_id, el modelo a veces atribuía un dato (p. ej.
                # el tramo B de Agente Operativa) a otro agente. En JSON, porque una etiqueta de texto la copiaba.
                key = tc.function.name.removeprefix("consultar_")
                label = self.targets[key].label if key in self.targets else tc.function.name
                messages.append({"role": "tool", "tool_call_id": tc.id,
                                 "content": json.dumps({"agente": label, "respuesta": result}, ensure_ascii=False)})

        return "He alcanzado el número máximo de pasos sin una respuesta final. Revisa la traza."

    async def _step(self, messages: list[dict], tools: list[dict], sink: EventSink,
                    stream: bool = True) -> tuple[str, list]:
        """Un paso del modelo: devuelve (texto, tool_calls).

        Con llm_streaming, el texto de la respuesta final se envía a la web (answer_text) según llega. Se
        retiene la última línea hasta que termina: es la que quita strip_trailing_offer si es un ofrecimiento.
        El primer paso va sin streaming: es el que reparte la petición entre agentes, y en pruebas con
        gpt-5-mini en Foundry repartía peor en streaming (12/16 frente a 16/16). Casi nunca es la respuesta final.
        """
        kwargs = dict(model=self.deployment, messages=messages, tools=tools,
                      reasoning_effort=self.reasoning_effort, max_completion_tokens=6000)
        if self.llm_streaming and stream:
            try:
                stream = await self._complete(stream=True, **kwargs)
            except Exception as exc:  # p. ej. el despliegue no admite streaming: este paso, sin él
                log.warning("Streaming del modelo no disponible (%s); paso sin streaming", exc)
            else:
                return await self._read_stream(stream, sink)
        msg = (await self._complete(**kwargs)).choices[0].message
        return msg.content or "", list(msg.tool_calls or [])

    async def _read_stream(self, stream: Any, sink: EventSink) -> tuple[str, list]:
        content = ""
        calls: dict[int, dict] = {}
        sent, last = "", 0.0
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            for tc in delta.tool_calls or []:
                slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                slot["id"] = tc.id or slot["id"]
                if tc.function:
                    slot["name"] += tc.function.name or ""
                    slot["arguments"] += tc.function.arguments or ""
            if delta.content:
                content += delta.content
                visible = content[: content.rfind("\n") + 1]
                now = time.monotonic()
                if not calls and visible != sent and now - last >= 0.15:
                    sent, last = visible, now
                    await _emit(sink, type="answer_text", text=visible)
        if calls and sent:  # empezó a escribir y al final pidió herramientas: se borra lo mostrado
            await _emit(sink, type="answer_text", text="")
        tool_calls = [SimpleNamespace(id=c["id"], function=SimpleNamespace(name=c["name"], arguments=c["arguments"]))
                      for _, c in sorted(calls.items())]
        return content, tool_calls

    async def _complete(self, **kwargs):
        # Un fallo puntual de az al renovar el token de Foundry no debe tumbar la pregunta.
        try:
            return await self.llm.chat.completions.create(**kwargs)
        except Exception as exc:
            name = type(exc).__name__
            if "Credential" not in name and "ClientAuthentication" not in name:
                raise
            log.warning("Credencial de Foundry no disponible (%s); reintento", exc)
            await asyncio.sleep(1)
            return await self.llm.chat.completions.create(**kwargs)

    async def _call_tool(self, token: str, conv: Conversation, tool_call: Any,
                         trace: list[TraceEvent], sink: EventSink = None) -> str:
        key = tool_call.function.name.removeprefix("consultar_")
        if key not in self.targets:
            return f"ERROR: herramienta desconocida {tool_call.function.name}"
        try:
            question = json.loads(tool_call.function.arguments or "{}").get("pregunta", "").strip()
        except json.JSONDecodeError:
            question = ""
        if not question:
            return "ERROR: falta el argumento 'pregunta'."
        return await self.ask(token, conv, key, question, trace, sink)

    # ── Modo reglas (sin modelo, plan B) ──────────────────────────────────

    @staticmethod
    def route_by_rules(message: str) -> list[str]:
        text = message.lower()
        keys = [k for k, pattern in _RULES.items() if re.search(pattern, text)]
        return keys or ["workiq"]

    async def _run_rules(self, token: str, conv: Conversation, message: str,
                         trace: list[TraceEvent], sink: EventSink = None) -> str:
        keys = self.route_by_rules(message)
        sections: list[str] = []
        context_from_workiq = ""
        if "workiq" in keys:
            await _emit(sink, type="status", text=f"Consultando a {self.targets['workiq'].label}…")
            answer = await self.ask(token, conv, "workiq", message, trace, sink)
            sections.append(f"**{self.targets['workiq'].label}**\n\n{answer}")
            context_from_workiq = answer
        for key in (k for k in keys if k != "workiq"):
            question = message
            if context_from_workiq:
                question += f"\n\nContexto obtenido de Microsoft 365 ({self.targets['workiq'].label}):\n{context_from_workiq}"
            await _emit(sink, type="status", text=f"Consultando a {self.targets[key].label}…")
            answer = await self.ask(token, conv, key, question, trace, sink)
            sections.append(f"**{self.targets[key].label}**\n\n{answer}")
        return "\n\n---\n\n".join(sections)

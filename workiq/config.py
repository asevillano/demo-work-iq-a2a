from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    agent_id: str | None  # None = agente por defecto del gateway (Work IQ)
    purpose: str

    def require_agent_id(self) -> str | None:
        if self.key != "workiq" and not self.agent_id:
            raise RuntimeError(f"Falta el identificador de {self.label} en .env (AGENT_{self.key.upper()}_ID).")
        return self.agent_id


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def targets() -> dict[str, Target]:
    return {
        "workiq": Target(
            "workiq", "Microsoft Copilot", None,
            # Genérica a propósito: Copilot decide qué datos, conectores o aptitudes usar, así que un origen
            # nuevo del usuario funciona sin tocar el orquestador.
            "Agente por defecto: asistente general del usuario. Responde con sus datos de Microsoft 365, con "
            "los orígenes y conectores que el usuario tenga activados y con conocimiento general. Úsalo para "
            "cualquier petición, o parte de una petición, que no sea del ámbito de los agentes especializados. "
            "Cada llamada lleva UNA sola parte de la petición, con las palabras del usuario sin reformular: si "
            "hay varias partes para este agente (por ejemplo, unos correos y unas oportunidades de Salesforce), "
            "haz una llamada por parte, en paralelo.",
        ),
        "operativa": Target(
            "operativa", "Agente Operativa", env("AGENT_OPERATIVA_ID") or None,
            "Agente de Agent Builder. Procedimientos sintéticos de Cuenta Nexo Demo: documentación "
            "de alta, quién autoriza cada importe inicial simulado (tramos A/B/C) y preguntas frecuentes.",
        ),
        "soporte": Target(
            "soporte", "Agente Soporte", env("AGENT_SOPORTE_ID") or None,
            "Agente de Copilot Studio. Clasifica incidencias del simulador de altas (P1/P2/P3), da el "
            "objetivo de primera respuesta y prepara un borrador de ficha. Necesita: número de oficinas "
            "afectadas, si bloquea altas y la alternativa (completa, parcial o ninguna). No registra nada.",
        ),
        "renovaciones": Target(
            "renovaciones", "Agente Renovaciones", env("AGENT_RENOVACIONES_ID") or None,
            "Agente de Copilot Studio que delega por A2A en un agente ADK de Google Cloud (Gemini). Analiza "
            "el riesgo de renovación de un cliente B2B (Contoso, Fabrikam…) con datos de Salesforce, "
            "ServiceNow, uso del producto y contratos: puntúa el riesgo, recomienda acciones y redacta un "
            "correo de customer success que no envía sin aprobación. Tarda 30-90 s.",
        ),
    }

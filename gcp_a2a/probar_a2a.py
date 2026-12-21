"""Cliente de prueba del endpoint A2A (0.3, JSON-RPC) del agente de GCP.

  python gcp_a2a\\probar_a2a.py --card
  python gcp_a2a\\probar_a2a.py "Analiza el riesgo de renovación de Contoso"
  python gcp_a2a\\probar_a2a.py --stream "Analiza el riesgo de renovación de Contoso"

URL y clave: --url / A2A_GCP_URL y A2A_GCP_API_KEY (o el .env del proyecto).
"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text("utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())


def text_of(obj: dict) -> str:
    parts = []
    for artifact in obj.get("artifacts") or []:
        parts += artifact.get("parts") or []
    parts += obj.get("parts") or []
    return "\n".join(p.get("text", "") for p in parts if p.get("kind") == "text")


def main() -> None:
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("message", nargs="?", default="Analiza el riesgo de renovación de Contoso")
    ap.add_argument("--url", default=os.environ.get("A2A_GCP_URL", "http://localhost:8080/"))
    ap.add_argument("--card", action="store_true", help="solo muestra la tarjeta del agente")
    ap.add_argument("--stream", action="store_true", help="usa message/stream (SSE)")
    ap.add_argument("--context", help="contextId para continuar una conversación")
    ap.add_argument("--task", help="taskId de la tarea anterior (como hace Copilot Studio)")
    ap.add_argument("--sin-clave", action="store_true", help="envía sin X-API-Key (debe dar 401)")
    args = ap.parse_args()
    url = args.url.rstrip("/") + "/"

    with httpx.Client(timeout=httpx.Timeout(600, connect=15)) as http:
        card = http.get(url + ".well-known/agent-card.json")
        card.raise_for_status()
        card = card.json()
        print(f"Tarjeta: {card['name']} · protocolo {card.get('protocolVersion')} · url {card['url']}")
        if args.card:
            print(json.dumps(card, indent=2, ensure_ascii=False))
            return

        headers = {} if args.sin_clave else {"X-API-Key": os.environ["A2A_GCP_API_KEY"]}
        message = {"role": "user", "messageId": str(uuid.uuid4()),
                   "parts": [{"kind": "text", "text": args.message}]}
        if args.context:
            message["contextId"] = args.context
        if args.task:
            message["taskId"] = args.task
        body = {"jsonrpc": "2.0", "id": 1,
                "method": "message/stream" if args.stream else "message/send",
                "params": {"message": message}}
        start = time.time()

        if not args.stream:
            resp = http.post(url, json=body, headers=headers)
            print(f"HTTP {resp.status_code} en {time.time() - start:.1f} s")
            data = resp.json()
            if "error" in data or resp.status_code != 200:
                print(json.dumps(data, indent=2, ensure_ascii=False))
                sys.exit(1)
            result = data["result"]
            state = (result.get("status") or {}).get("state", result.get("kind"))
            print(f"estado={state} contextId={result.get('contextId')} taskId={result.get('id')}\n")
            print(text_of(result))
            return

        with http.stream("POST", url, json=body, headers=headers) as resp:
            print(f"HTTP {resp.status_code}")
            if resp.status_code != 200:
                print(resp.read().decode())
                sys.exit(1)
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                result = event.get("result") or {}
                kind = result.get("kind")
                elapsed = f"[{time.time() - start:5.1f} s]"
                if kind == "status-update":
                    status = result.get("status") or {}
                    msg = text_of(status.get("message") or {})
                    print(f"{elapsed} estado={status.get('state')} {msg[:120]!r}"
                          f"{' (final)' if result.get('final') else ''}")
                elif kind == "artifact-update":
                    print(f"{elapsed} artefacto:\n{text_of({'artifacts': [result.get('artifact')]})}")
                else:
                    print(f"{elapsed} {kind}: {json.dumps(event, ensure_ascii=False)[:300]}")


if __name__ == "__main__":
    main()

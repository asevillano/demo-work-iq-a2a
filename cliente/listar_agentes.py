"""Lista los agentes del Microsoft 365 Copilot de un usuario y lo necesario para configurar la demo.

Cada usuario ve su propio catálogo (agentes compartidos con él, de Microsoft, de la tienda...), así que
conviene ejecutarlo con cada usuario de la demo. Muestra, por agente: nombre, proveedor, tipo e
identificador A2A, y comprueba los AGENT_*_ID de .env contra ese catálogo.

Ejemplos (desde la raíz del proyecto):
    .venv\\Scripts\\python.exe cliente\\listar_agentes.py
    .venv\\Scripts\\python.exe cliente\\listar_agentes.py --usuario aadi@contoso.onmicrosoft.com
    .venv\\Scripts\\python.exe cliente\\listar_agentes.py --buscar horizonte --env
    .venv\\Scripts\\python.exe cliente\\listar_agentes.py --buscar horizonte --cards --probar
    .venv\\Scripts\\python.exe cliente\\listar_agentes.py --json > agentes.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from a2a_cli import acquire_token  # noqa: E402
from workiq.a2a import A2AError, WorkIQA2AClient  # noqa: E402
from workiq.config import env, targets  # noqa: E402

GREY, CYAN, GREEN, YELLOW, RED, BOLD, RESET = ("\033[90m", "\033[96m", "\033[92m", "\033[93m", "\033[91m",
                                               "\033[1m", "\033[0m")
PROBE_TEXT = "Prueba de conectividad A2A: responde solo «ok»."


def agent_type(agent_id: str) -> str:
    """Tipo deducido del identificador: las agent cards de todos los tipos son iguales."""
    if agent_id == "bizchat-as-gpt-scenario":
        return "Microsoft Copilot (por defecto)"
    origin = "Microsoft o tienda" if agent_id.startswith("P_") else "organización" if agent_id.startswith("T_") else "?"
    if ".gpt." in agent_id:
        return f"Agent Builder · {origin}"
    if agent_id.endswith(".declarativeAgent") or agent_id.endswith("Agent") or agent_id.endswith("chat"):
        return f"Declarativo · {origin}"
    if re.fullmatch(r"[PT]_[0-9a-f-]{36}\.[0-9a-f-]{36}", agent_id):
        return f"Copilot Studio o motor propio · {origin}"
    return origin


def env_key(name: str) -> str:
    """Nombre de variable para .env a partir del nombre del agente: «Horizonte Soporte» → AGENT_HORIZONTE_SOPORTE_ID."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "_", plain).strip("_").upper()
    return f"AGENT_{slug[:40]}_ID"


def configured() -> dict[str, tuple[str, str]]:
    """agentId → (clave en config.py, variable de .env) de los agentes que ya usa la demo."""
    return {t.agent_id: (t.key, f"AGENT_{t.key.upper()}_ID") for t in targets().values() if t.agent_id}


async def with_retry(call, attempts: int = 3):
    """El gateway responde 429 si se encadenan muchas llamadas: reintenta con espera creciente."""
    for i in range(attempts):
        try:
            return await call()
        except A2AError as exc:
            status = exc.exchange.status_code if exc.exchange else None
            if status != 429 or i == attempts - 1:
                raise
            await asyncio.sleep(10 * (i + 1))


async def probe(client: WorkIQA2AClient, token: str, agent_id: str) -> dict:
    started = time.perf_counter()
    try:
        reply = await with_retry(lambda: client.send_message(
            token, PROBE_TEXT, agent_id=None if agent_id == "bizchat-as-gpt-scenario" else agent_id))
    except A2AError as exc:
        return {"ok": False, "detail": str(exc).splitlines()[0][:160], "seconds": round(time.perf_counter() - started)}
    text = (reply.text or "").strip()
    return {"ok": bool(text), "state": (reply.state or "").replace("TASK_STATE_", ""), "chars": len(text),
            "seconds": round(time.perf_counter() - started),
            "detail": "" if text else "respuesta vacía: típico de un custom engine agent (Azure Bot), no usable por A2A"}


async def run(args: argparse.Namespace) -> None:
    app_id, tenant = env("CLIENT_APP_ID"), env("TENANT_ID")
    if not app_id:
        raise SystemExit("Falta CLIENT_APP_ID en .env. Ejecuta antes setup\\01-registrar-app-cliente.ps1")
    token, who = acquire_token(app_id, tenant, args.usuario)
    client = WorkIQA2AClient(time_zone=env("TIME_ZONE", "Europe/Madrid"))
    try:
        try:
            agents = await with_retry(lambda: client.list_agents(token))
        except A2AError as exc:
            raise SystemExit(f"{RED}No se pudo obtener la lista de agentes: {exc}{RESET}") from None
        if args.buscar:
            needle = args.buscar.lower()
            agents = [a for a in agents if needle in f"{a.get('name', '')} {a.get('provider', '')} {a['agentId']}".lower()]
        known = configured()
        for a in agents:
            a["type"] = agent_type(a["agentId"])
            a["demo"] = "workiq" if a["agentId"] == "bizchat-as-gpt-scenario" else known.get(a["agentId"], (None, None))[0]
        sem = asyncio.Semaphore(4)

        async def enrich(a: dict) -> None:
            async with sem:
                if args.cards:
                    try:
                        card = await with_retry(lambda: client.get_agent_card(
                            token, None if a["agentId"] == "bizchat-as-gpt-scenario" else a["agentId"]))
                        a["card"] = {"url": card.url, "interface": f"{card.binding} {card.protocol_version}".strip(),
                                     "streaming": card.streaming, "tenant": card.tenant}
                    except A2AError as exc:
                        a["card"] = {"error": str(exc).splitlines()[0][:160]}
                if args.probar:
                    a["probe"] = await probe(client, token, a["agentId"])

        if args.cards or args.probar:
            if args.probar and not args.json:
                print(f"{GREY}Probando {len(agents)} agente(s) con un mensaje real (consume créditos)…{RESET}")
            await asyncio.gather(*(enrich(a) for a in agents))

        if args.json:
            print(json.dumps({"user": who, "agents": agents}, ensure_ascii=False, indent=2))
            return
        report(who, agents, known, args)
    finally:
        await client.aclose()


def report(who: str, agents: list[dict], known: dict, args: argparse.Namespace) -> None:
    print(f"{CYAN}Usuario: {who}{RESET}")
    filtro = f" que contienen «{args.buscar}»" if args.buscar else ""
    print(f"{BOLD}{len(agents)} agentes en su Microsoft 365 Copilot{filtro}{RESET}\n")
    for i, a in enumerate(agents, 1):
        demo = f"  {GREEN}✔ en la demo ({a['demo']}){RESET}" if a.get("demo") else ""
        print(f"{BOLD}{i:>2}. {a.get('name', '?')}{RESET}  {GREY}· {a.get('provider') or '—'} · {a['type']}{RESET}{demo}")
        print(f"    {a['agentId']}")
        if args.descripcion and a.get("description"):
            print(f"    {GREY}{a['description'][:200]}{RESET}")
        card = a.get("card")
        if card:
            if card.get("error"):
                print(f"    {RED}agent card: {card['error']}{RESET}")
            else:
                print(f"    {GREY}agent card: {card['interface']} · streaming={card['streaming']} · {card['url']}"
                      f"{' · tenant=' + card['tenant'] if card.get('tenant') else ''}{RESET}")
        pr = a.get("probe")
        if pr:
            mark = f"{GREEN}✔ responde por A2A" if pr["ok"] else f"{RED}✖ no usable por A2A"
            extra = f"{pr.get('state', '')} · {pr.get('chars', 0)} caracteres · " if pr.get("state") else ""
            print(f"    {mark}{RESET} {GREY}({extra}{pr['seconds']} s){RESET}"
                  + (f" {YELLOW}{pr['detail']}{RESET}" if pr.get("detail") else ""))

    # Comprobación de la configuración actual (.env) contra el catálogo de este usuario.
    if not args.buscar:
        listed = {a["agentId"] for a in agents}
        print(f"\n{BOLD}Configuración de la demo (.env){RESET}")
        for t in targets().values():
            if t.key == "workiq":
                continue
            var = f"AGENT_{t.key.upper()}_ID"
            if not t.agent_id:
                print(f"  {YELLOW}○ {var} vacío{RESET}: {t.label} aparecerá desactivado")
            elif t.agent_id in listed:
                name = next(a.get("name") for a in agents if a["agentId"] == t.agent_id)
                print(f"  {GREEN}✔ {var}{RESET} → {name}")
            else:
                print(f"  {RED}✖ {var}{RESET} no está en el catálogo de este usuario: no lo tiene compartido o el "
                      f"identificador ha cambiado")

    if args.env:
        new = [a for a in agents if not a.get("demo") and a["agentId"] != "bizchat-as-gpt-scenario"]
        print(f"\n{BOLD}Líneas para .env{RESET} {GREY}(cambia el nombre de la variable si quieres otra clave){RESET}")
        for a in agents:
            if a.get("demo") and a["demo"] != "workiq":
                print(f"{GREY}# ya configurado: AGENT_{a['demo'].upper()}_ID ({a.get('name')}){RESET}")
        for a in new:
            print(f"{env_key(a.get('name', 'agente'))}={a['agentId']}")
        if new:
            print(f"{GREY}Para añadirlo a la demo: README › «Añadir, cambiar o quitar agentes» (config.py, main.py, "
                  f"app.js y router.py).{RESET}")


def main() -> None:
    if os.name == "nt":
        os.system("")  # activa las secuencias ANSI en la consola clásica de Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Agentes del Microsoft 365 Copilot de un usuario, para configurar la demo Work IQ A2A.")
    parser.add_argument("--usuario", help="UPN con el que iniciar sesión (cada usuario ve su catálogo)")
    parser.add_argument("--buscar", help="Filtra por texto en nombre, proveedor o identificador")
    parser.add_argument("--descripcion", action="store_true", help="Muestra la descripción de cada agente")
    parser.add_argument("--cards", action="store_true", help="Resuelve la agent card de cada agente (URL e interfaz)")
    parser.add_argument("--probar", action="store_true",
                        help="Envía un mensaje real a cada agente para ver si responde por A2A (consume créditos; "
                             "úsalo con --buscar)")
    parser.add_argument("--env", action="store_true", help="Propone las líneas AGENT_…_ID para .env")
    parser.add_argument("--json", action="store_true", help="Salida en JSON (para scripts)")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()

"""Caso 1 de la demo: hablar por A2A con Work IQ o con un agente concreto.

Ejemplos (desde la raíz del proyecto):
    .venv\\Scripts\\python.exe cliente\\a2a_cli.py --agente operativa
    .venv\\Scripts\\python.exe cliente\\a2a_cli.py --agente soporte --show-wire
    .venv\\Scripts\\python.exe cliente\\a2a_cli.py --agente soporte -p "Hay un error en el simulador" -p "Tres oficinas, bloquea altas, sin alternativa"
    .venv\\Scripts\\python.exe cliente\\a2a_cli.py --agente workiq --usuario aadi@contoso.onmicrosoft.com
    .venv\\Scripts\\python.exe cliente\\a2a_cli.py --agente operativa --stream -p "¿Quién autoriza 12.500 EUR?"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import msal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workiq.a2a import WORKIQ_SCOPE, A2AError, WorkIQA2AClient  # noqa: E402
from workiq.config import ROOT, env, targets  # noqa: E402

CACHE_FILE = ROOT / ".cache" / "msal_cliente.json"

GREY, CYAN, GREEN, YELLOW, RED, RESET = "\033[90m", "\033[96m", "\033[92m", "\033[93m", "\033[91m", "\033[0m"


def acquire_token(app_id: str, tenant: str, username: str | None) -> tuple[str, str]:
    cache = msal.SerializableTokenCache()
    if CACHE_FILE.exists():
        cache.deserialize(CACHE_FILE.read_text(encoding="utf-8"))

    app = msal.PublicClientApplication(
        app_id,
        authority=f"https://login.microsoftonline.com/{tenant}",
        token_cache=cache,
    )
    scopes = [WORKIQ_SCOPE]

    accounts = app.get_accounts(username=username) if username else app.get_accounts()
    result = app.acquire_token_silent(scopes, account=accounts[0]) if accounts else None
    if not result or "access_token" not in result:
        print(f"{GREY}Abriendo el navegador para iniciar sesión…{RESET}")
        result = app.acquire_token_interactive(
            scopes,
            login_hint=username,
            prompt=None if username else "select_account",
        )

    if cache.has_state_changed:
        CACHE_FILE.parent.mkdir(exist_ok=True)
        CACHE_FILE.write_text(cache.serialize(), encoding="utf-8")

    if "access_token" not in result:
        raise SystemExit(f"{RED}No se obtuvo token: {result.get('error')}: {result.get('error_description')}{RESET}")
    who = (result.get("id_token_claims") or {}).get("preferred_username") or (accounts[0]["username"] if accounts else "?")
    return result["access_token"], who


def dump(title: str, payload) -> None:
    print(f"{GREY}── {title} {'─' * max(0, 60 - len(title))}")
    print(json.dumps(payload, ensure_ascii=False, indent=2) if not isinstance(payload, str) else payload)
    print(f"{'─' * 64}{RESET}")


async def run(args: argparse.Namespace) -> None:
    target = targets()[args.agente]
    agent_id = target.require_agent_id()
    tenant = env("TENANT_ID")

    if args.token:
        token, who = args.token, "(token proporcionado)"
    else:
        app_id = env("CLIENT_APP_ID")
        if not app_id:
            raise SystemExit("Falta CLIENT_APP_ID en .env. Ejecuta antes setup\\01-registrar-app-cliente.ps1")
        token, who = acquire_token(app_id, tenant, args.usuario)

    client = WorkIQA2AClient(time_zone=env("TIME_ZONE", "Europe/Madrid"))
    show_wire = args.show_wire
    try:
        print(f"{CYAN}Usuario: {who}{RESET}")
        if agent_id:
            card = await client.get_agent_card(token, agent_id)
            print(f"{CYAN}Agent card de {target.label}{RESET}")
            print(f"  id         {agent_id}")
            print(f"  name       {card.name}")
            print(f"  url        {card.url}")
            print(f"  interfaz   {card.binding} {card.protocol_version}".rstrip())
            if card.tenant:
                print(f"  tenant     {card.tenant}")
            print(f"  streaming  {card.streaming}")
            if show_wire:
                dump("agent-card.json", card.raw)
        else:
            print(f"{CYAN}Destino: {target.label} (agente por defecto del gateway) → {client.gateway_url}{RESET}")
            try:
                card = await client.get_agent_card(token, None)
                print(f"  name       {card.name}")
                print(f"  descr.     {card.description[:110]}")
                print(f"  interfaz   {card.binding} {card.protocol_version}".rstrip())
                if show_wire:
                    dump("agent-card.json (gateway)", card.raw)
            except A2AError as exc:
                print(f"{GREY}  (el gateway no devolvió agent card: {str(exc).splitlines()[0][:120]}){RESET}")

        context_id: str | None = None
        scripted = list(args.pregunta or [])
        if not scripted:
            print("Escribe un mensaje. Comandos: /nuevo (nueva conversación), /wire (ver JSON), /salir\n")

        while True:
            if scripted:
                text = scripted.pop(0)
                print(f"\nTú > {text}")
            elif args.pregunta:
                break
            else:
                try:
                    text = input("\nTú > ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
            if not text:
                continue
            if text in ("/salir", "quit", "exit"):
                break
            if text == "/nuevo":
                context_id = None
                print(f"{GREY}(nueva conversación){RESET}")
                continue
            if text == "/wire":
                show_wire = not show_wire
                print(f"{GREY}(JSON {'visible' if show_wire else 'oculto'}){RESET}")
                continue

            try:
                if args.stream:
                    printed = {"text": ""}

                    async def on_update(update) -> None:
                        if update.kind == "status":
                            print(f"{GREY}  ({update.text}){RESET}", flush=True)
                            return
                        if not printed["text"]:
                            print(f"{GREEN}{target.label} >{RESET} ", end="", flush=True)
                        new = update.text if update.kind == "delta" else update.text[len(printed["text"]):]
                        if update.kind == "replace" and not update.text.startswith(printed["text"]):
                            # El texto final del gateway añade marcas de cita en medio: no se reescribe entero.
                            new = f"\n{GREY}(el texto final añade citas; completo con --show-wire){RESET}"
                        printed["text"] = printed["text"] + update.text if update.kind == "delta" else update.text
                        print(new, end="", flush=True)

                    reply = await client.send_streaming_message(token, text, agent_id=agent_id,
                                                                context_id=context_id, on_update=on_update)
                    if printed["text"]:
                        print()
                else:
                    reply = await client.send_message(token, text, agent_id=agent_id, context_id=context_id)
            except A2AError as exc:
                if show_wire and exc.exchange:
                    dump(f"{exc.exchange.method} {exc.exchange.status_code}", exc.exchange.response)
                print(f"{RED}{exc}{RESET}")
                continue

            if show_wire:
                dump(f"▶ POST {reply.exchange.url}", reply.exchange.request)
                dump(f"◀ {reply.exchange.status_code}", reply.exchange.response)
            context_id = reply.context_id
            if not (args.stream and reply.text):  # en streaming el texto ya se ha ido escribiendo
                print(f"{GREEN}{target.label} >{RESET} {reply.text or YELLOW + '(sin texto)' + RESET}")
            for cite in reply.citations:
                print(f"  {GREY}↳ {cite['title']}: {cite['url']}{RESET}")
            print(f"{GREY}  [{reply.state} · contextId={context_id} · {reply.exchange.elapsed_ms} ms]{RESET}")
    finally:
        await client.aclose()


def main() -> None:
    if os.name == "nt":
        os.system("")  # activa las secuencias ANSI en la consola clásica de Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Cliente A2A para Work IQ y los agentes especializados.")
    parser.add_argument("--agente", choices=list(targets()), default="workiq",
                        help="workiq (por defecto), operativa, soporte o renovaciones")
    parser.add_argument("--usuario", help="UPN con el que iniciar sesión (p. ej. usuario@contoso.onmicrosoft.com)")
    parser.add_argument("-p", "--pregunta", action="append",
                        help="Pregunta no interactiva; repítela para encadenar turnos")
    parser.add_argument("--show-wire", action="store_true", help="Muestra el JSON-RPC completo")
    parser.add_argument("--stream", action="store_true",
                        help="Usa SendStreamingMessage y escribe la respuesta según llega")
    parser.add_argument("--token", help="JWT ya obtenido (audiencia api://workiq.svc.cloud.microsoft)")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()

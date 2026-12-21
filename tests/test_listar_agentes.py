import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cliente"))

from listar_agentes import agent_type, env_key  # noqa: E402


def test_agent_type_from_identifier():
    assert agent_type("bizchat-as-gpt-scenario") == "Microsoft Copilot (por defecto)"
    assert agent_type("T_11111111-1111-1111-1111-111111111111.22222222-2222-2222-2222-222222222222.gpt."
                      "33333333-3333-3333-3333-333333333333") == "Agent Builder · organización"
    assert agent_type("P_44444444-4444-4444-4444-444444444444.declarativeAgent") == "Declarativo · Microsoft o tienda"
    assert agent_type("P_55555555-5555-5555-5555-555555555555.saleschat") == "Declarativo · Microsoft o tienda"
    assert agent_type("T_66666666-6666-6666-6666-666666666666.77777777-7777-7777-7777-777777777777") \
        == "Copilot Studio o motor propio · organización"


def test_env_key_from_name():
    assert env_key("Horizonte Permisos") == "AGENT_HORIZONTE_PERMISOS_ID"
    assert env_key("Práctica MCP GCP VNet") == "AGENT_PRACTICA_MCP_GCP_VNET_ID"
    assert env_key("Weather Assistant (LangChain)") == "AGENT_WEATHER_ASSISTANT_LANGCHAIN_ID"

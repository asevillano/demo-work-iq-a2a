from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def no_entra_discovery(monkeypatch):
    """msal.ConfidentialClientApplication consulta Entra al crearse: las pruebas no deben depender de la red
    ni de un tenant real. Cada prueba que necesite el OBO sustituye después `auth._cca`."""
    monkeypatch.setattr("orquestador.auth.msal.ConfidentialClientApplication",
                        lambda *a, **k: SimpleNamespace(acquire_token_on_behalf_of=lambda *a, **k: {}))

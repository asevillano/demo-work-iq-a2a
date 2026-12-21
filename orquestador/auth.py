"""Validación del token del navegador e intercambio On-Behalf-Of hacia Work IQ."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import jwt
import msal

from workiq.a2a import WORKIQ_SCOPE

REQUIRED_SCOPE = "access_as_user"


class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 401):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class User:
    oid: str
    name: str
    username: str
    assertion: str  # token entrante, se reenvía a Entra en el OBO


class Authenticator:
    def __init__(self, tenant_id: str, app_id: str, client_secret: str):
        authority = f"https://login.microsoftonline.com/{tenant_id}"
        self.tenant_id = tenant_id
        self.issuer = f"{authority}/v2.0"
        self.audiences = [app_id, f"api://{app_id}"]
        self._jwks = jwt.PyJWKClient(f"{authority}/discovery/v2.0/keys", cache_keys=True)
        self._cca = msal.ConfidentialClientApplication(
            app_id, client_credential=client_secret, authority=authority
        )

    def _validate(self, token: str) -> dict:
        try:
            key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=self.audiences,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"Token no válido: {exc}") from exc

        if claims.get("tid") != self.tenant_id:
            raise AuthError("El token es de otro tenant.")
        if REQUIRED_SCOPE not in (claims.get("scp") or "").split():
            raise AuthError(f"Al token le falta el scope {REQUIRED_SCOPE}.", 403)
        return claims

    async def authenticate(self, authorization: str | None) -> User:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise AuthError("Falta la cabecera Authorization: Bearer <token>.")
        token = authorization.split(" ", 1)[1].strip()
        # PyJWKClient descarga las claves por red la primera vez: fuera del event loop.
        claims = await asyncio.to_thread(self._validate, token)
        return User(
            oid=claims.get("oid", ""),
            name=claims.get("name", ""),
            username=claims.get("preferred_username", ""),
            assertion=token,
        )

    async def workiq_token(self, user: User) -> str:
        result = await asyncio.to_thread(
            self._cca.acquire_token_on_behalf_of, user.assertion, [WORKIQ_SCOPE]
        )
        if "access_token" not in result:
            desc = result.get("error_description", "")
            hint = ""
            if "AADSTS65001" in desc:
                hint = " Falta el consentimiento de administrador: vuelve a ejecutar setup\\02-registrar-app-orquestador.ps1."
            raise AuthError(f"OBO hacia Work IQ falló: {result.get('error')}: {desc}{hint}", 403)
        return result["access_token"]

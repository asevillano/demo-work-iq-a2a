import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from orquestador.auth import AuthError, Authenticator

TENANT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
APP = "11111111-2222-3333-4444-555555555555"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(**overrides):
    now = int(time.time())
    claims = {
        "aud": APP, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "tid": TENANT,
        "iat": now, "exp": now + 600, "scp": "access_as_user", "oid": "oid-1",
        "name": "Aadi Kapoor", "preferred_username": "aadi@contoso.onmicrosoft.com",
    }
    claims.update(overrides)
    return jwt.encode(claims, KEY, algorithm="RS256")


@pytest.fixture
def auth():
    a = Authenticator(TENANT, APP, "secret")
    a._jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _: SimpleNamespace(key=KEY.public_key()))
    return a


async def test_valid_token(auth):
    user = await auth.authenticate(f"Bearer {make_token()}")
    assert (user.oid, user.username) == ("oid-1", "aadi@contoso.onmicrosoft.com")


async def test_api_uri_audience_accepted(auth):
    await auth.authenticate(f"Bearer {make_token(aud=f'api://{APP}')}")


@pytest.mark.parametrize("overrides, status", [
    ({"aud": "otra-app"}, 401),
    ({"iss": "https://sts.windows.net/x/"}, 401),
    ({"exp": int(time.time()) - 10}, 401),
    ({"tid": "otro-tenant"}, 401),
    ({"scp": "User.Read"}, 403),
])
async def test_rejected_tokens(auth, overrides, status):
    with pytest.raises(AuthError) as info:
        await auth.authenticate(f"Bearer {make_token(**overrides)}")
    assert info.value.status_code == status


async def test_missing_header(auth):
    with pytest.raises(AuthError):
        await auth.authenticate(None)


async def test_obo_success_and_consent_error(auth):
    user = await auth.authenticate(f"Bearer {make_token()}")
    seen = {}

    def ok(assertion, scopes):
        seen.update(assertion=assertion, scopes=scopes)
        return {"access_token": "workiq-token"}

    auth._cca = SimpleNamespace(acquire_token_on_behalf_of=ok)
    assert await auth.workiq_token(user) == "workiq-token"
    assert seen == {"assertion": user.assertion, "scopes": ["api://workiq.svc.cloud.microsoft/.default"]}

    auth._cca = SimpleNamespace(acquire_token_on_behalf_of=lambda a, s: {
        "error": "invalid_grant", "error_description": "AADSTS65001: consent required"})
    with pytest.raises(AuthError, match="consentimiento") as info:
        await auth.workiq_token(user)
    assert info.value.status_code == 403

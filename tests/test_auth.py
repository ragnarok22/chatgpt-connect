"""Exercise real PKCE, callback binding and RS256 verification."""

import json
from base64 import urlsafe_b64encode
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from chatgpt_connect import (
    AuthenticationError,
    AuthorizationRequest,
    ChatGPTClient,
    ChatGPTError,
    Credentials,
    ErrorKind,
    create_authorization_request,
    new_host_id,
)

from .conftest import CLIENT, SCOPES, Transport


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def login() -> AuthorizationRequest:
    return create_authorization_request(
        app_name="Test App", host_id=new_host_id(), port=6071
    )


def callback(login: AuthorizationRequest, **overrides: str) -> str:
    return (
        login.redirect_uri
        + "?"
        + urlencode(
            {
                "state": login.state,
                "client_id": CLIENT,
                "code": "once",
                **overrides,
            }
        )
    )


def grant(
    login: AuthorizationRequest, key: rsa.RSAPrivateKey, **claims: object
) -> list[httpx2.Response]:
    token = jwt.encode(
        {
            "sub": "user",
            "aud": CLIENT,
            "nonce": login.nonce,
            "iss": "https://auth.openai.com",
            "email": "user@example.org",
            "exp": datetime.now(UTC) + timedelta(hours=1),
            **claims,
        },
        key,
        algorithm="RS256",
        headers={"kid": "test"},
    )
    jwk = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return [
        httpx2.Response(
            200,
            json={
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "expires_in": 3600,
                "scope": SCOPES,
                "id_token": token,
            },
        ),
        httpx2.Response(200, json={"keys": [{**jwk, "kid": "test"}]}),
    ]


async def test_pkce(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    params = parse_qs(urlsplit(login.url).query)
    assert login.url.startswith("https://auth.openai.com/api/accounts/authorize?")
    assert params["redirect_uri"] == ["http://127.0.0.1:6071/auth/callback"]
    assert params["client_id"] == ["dynamic_agent_client"]
    assert params["agent_name_hint"] == ["Test App"]
    assert params["ext_agent_host_id"] == [login.host_id]
    assert params["nonce"] == [login.nonce]
    assert params["code_challenge_method"] == ["S256"]
    assert login.state not in repr(login)
    future = datetime.now(UTC) + timedelta(seconds=5)
    service.responses = grant(login, signing_key, nbf=future, iat=future)
    record = await login.exchange(callback(login), http_client=http)
    exchange, jwks = service.requests
    assert str(exchange.url) == "https://auth.openai.com/api/accounts/oauth/token"
    assert str(jwks.url) == "https://auth.openai.com/.well-known/jwks.json"
    form = parse_qs(exchange.content.decode())
    verifier = form.pop("code_verifier")[0]
    digest = sha256(verifier.encode()).digest()
    assert 43 <= len(verifier) <= 128
    assert params["code_challenge"] == [urlsafe_b64encode(digest).rstrip(b"=").decode()]
    assert form == {
        "client_id": [CLIENT],
        "grant_type": ["authorization_code"],
        "code": ["once"],
        "redirect_uri": [login.redirect_uri],
        "resource": ["https://api.openai.com/v1"],
    }
    assert record.unique_id == f"user:{CLIENT}"
    assert record.email == "user@example.org"
    assert Credentials.from_dict(json.loads(json.dumps(record.to_dict()))) == record
    assert all(
        value not in repr(record)
        for value in (record.id_token, record.refresh_token, record.access_token)
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"state": "unrelated"},
        {"client_id": "dynamic_agent_client"},
        {"error": "access_denied"},
        {"code": " "},
        {"client_id": "oaiapp_"},
        {"client_id": "oaiapp_a/b"},
    ],
)
async def test_reject_callback(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    changes: dict[str, str],
) -> None:
    with pytest.raises(AuthenticationError):
        await login.exchange(callback(login, **changes), http_client=http)
    assert not service.requests


async def test_redirect_binding(
    login: AuthorizationRequest, http: httpx2.AsyncClient, service: Transport
) -> None:
    url = callback(login)
    for bad in [
        url.replace("127.0.0.1", "localhost"),
        url.replace("6071", "6072"),
        url + "#",
        url + "&code=extra",
        url + "&state=" + login.state,
        url + "&bad",
        url.replace("&client_id=" + CLIENT, ""),
        url.replace("/auth/", "/"),
    ]:
        with pytest.raises(AuthenticationError):
            await login.exchange(bad, http_client=http)
    assert not service.requests


async def test_returning_user(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    again = create_authorization_request(
        host_id=login.host_id, client_id=CLIENT, id_token_hint="secret"
    )
    assert login.state != again.state and login.nonce != again.nonce
    assert "agent_name_hint" not in again.url
    assert "id_token_hint=secret" in again.url
    assert "secret" not in repr(again)
    with pytest.raises(AuthenticationError):
        await again.exchange(
            callback(again, client_id="oaiapp_swapped"), http_client=http
        )
    assert not service.requests
    service.responses = grant(again, signing_key)
    saved = await again.exchange(
        callback(again).replace("&client_id=" + CLIENT, ""), http_client=http
    )
    assert saved.client_id == CLIENT


@pytest.mark.parametrize(
    "changes",
    [
        {"nonce": "wrong"},
        {"iss": "https://invalid.test"},
        {"aud": "other"},
        {"azp": "other"},
        {"sub": ""},
        {"sub": True},
        {"exp": 1},
        {"nbf": 4102444800},
        {"iat": 4102444800},
    ],
)
async def test_invalid_identity(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
    changes: dict[str, object],
) -> None:
    service.responses = grant(login, signing_key, **changes)
    with pytest.raises(AuthenticationError):
        await login.exchange(callback(login), http_client=http)


async def test_signature(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    service.responses = [grant(login, other)[0], grant(login, signing_key)[1]]
    with pytest.raises(AuthenticationError):
        await login.exchange(callback(login), http_client=http)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"keys": []},
        {"keys": 1},
        {"keys": [{}]},
        {"keys": [None]},
        {"keys": [{"kty": "RSA", "e": "xx", "n": "zz"}]},
    ],
)
async def test_issuer_failure(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
    bad: object,
) -> None:
    service.responses = [grant(login, signing_key)[0], httpx2.Response(200, json=bad)]
    with pytest.raises(ChatGPTError) as caught:
        await login.exchange(callback(login), http_client=http)
    assert caught.value.kind is ErrorKind.UNAVAILABLE


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (
            httpx2.Response(400, json={"error": "invalid_grant"}),
            ErrorKind.AUTHENTICATION,
        ),
        (httpx2.Response(401), ErrorKind.AUTHENTICATION),
        (httpx2.Response(200, json={"scope": "openid"}), ErrorKind.AUTHENTICATION),
        (httpx2.Response(200, json={}), ErrorKind.UNAVAILABLE),
        (httpx2.Response(200, text="sensitive"), ErrorKind.UNAVAILABLE),
        (httpx2.Response(503, json={"error": "sensitive"}), ErrorKind.UNAVAILABLE),
        (
            httpx2.Response(307, headers={"location": "https://invalid.test"}),
            ErrorKind.UNAVAILABLE,
        ),
    ],
)
async def test_exchange_failure(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    response: httpx2.Response,
    kind: ErrorKind,
) -> None:
    service.responses = [response]
    with pytest.raises(ChatGPTError) as caught:
        await login.exchange(callback(login), http_client=http)
    assert caught.value.kind is kind
    assert "sensitive" not in str(caught.value)
    assert len(service.requests) == 1


async def test_rotated_identity(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
    current: Credentials,
) -> None:
    original = replace(current, expires_at=datetime.now(UTC))
    saved: list[Credentials] = []
    client = ChatGPTClient(original, http_client=http, on_update=saved.append)
    service.responses = grant(login, signing_key, sub="stranger")
    with pytest.raises(AuthenticationError):
        await client.access_token()
    assert client.credentials == original and not saved


def test_invalid_registration() -> None:
    with pytest.raises(ValueError):
        create_authorization_request(host_id="", app_name="Test App")
    with pytest.raises(ValueError):
        create_authorization_request(
            host_id=new_host_id(), client_id="dynamic_agent_client"
        )
    with pytest.raises(ValueError):
        create_authorization_request(host_id=new_host_id())


async def test_key_service_outage(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    service.responses = [grant(login, signing_key)[0], httpx2.Response(401)]
    with pytest.raises(ChatGPTError) as caught:
        await login.exchange(callback(login), http_client=http)
    assert caught.value.kind is ErrorKind.UNAVAILABLE


async def test_empty_key_id(
    login: AuthorizationRequest,
    http: httpx2.AsyncClient,
    service: Transport,
    signing_key: rsa.RSAPrivateKey,
) -> None:
    response, keys = grant(login, signing_key)
    token = jwt.encode(
        {"sub": "user"}, signing_key, algorithm="RS256", headers={"kid": ""}
    )
    service.responses = [
        httpx2.Response(200, json={**response.json(), "id_token": token}),
        keys,
    ]
    with pytest.raises(AuthenticationError):
        await login.exchange(callback(login), http_client=http)

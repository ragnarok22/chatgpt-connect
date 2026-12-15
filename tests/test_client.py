"""Plan-specific behavior using the actual OpenAI SDK with mock HTTP."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx2
import openai
import pytest

from chatgpt_connect import (
    AuthenticationError,
    ChatGPTClient,
    ChatGPTError,
    Credentials,
    ErrorKind,
    Model,
    list_models,
    normalize_error,
    provider_error,
)

from .conftest import CLIENT, Transport

ROTATION = {
    "access_token": "access-2",
    "refresh_token": "refresh-2",
    "expires_in": 3600,
}
CATALOG = {
    "models": [
        {"visibility": "hide", "slug": "secret"},
        {"visibility": "list", "slug": "one", "display_name": "First"},
        {"visibility": "list", "slug": "one"},
        {"visibility": "list", "slug": "two", "display_name": 5},
        {"visibility": "list", "slug": ""},
        {"visibility": "list"},
        {"slug": "invisible"},
        None,
    ]
}


@pytest.fixture
def expired(current: Credentials) -> Credentials:
    return replace(current, expires_at=datetime.now(UTC) - timedelta(seconds=1))


async def test_concurrent_refresh(
    http: httpx2.AsyncClient,
    service: Transport,
    expired: Credentials,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "wrong")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://invalid.test")
    saved: list[Credentials] = []
    client = ChatGPTClient(expired, http_client=http, on_update=saved.append)
    service.responses = [
        httpx2.Response(200, json=ROTATION),
        httpx2.Response(200, json=CATALOG),
        httpx2.Response(200, json=CATALOG),
    ]
    first, second = await asyncio.gather(
        list_models(client.sdk), list_models(client.sdk)
    )
    assert first == second == [Model("one", "First"), Model("two", "two")]
    refresh, *catalogs = service.requests
    assert parse_qs(refresh.content.decode()) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["refresh-1"],
        "client_id": [CLIENT],
        "resource": ["https://api.openai.com/v1"],
    }
    assert len(catalogs) == 2
    for request in catalogs:
        assert request.headers["authorization"] == "Bearer access-2"
        assert str(request.url) == "https://api.openai.com/v1/models"
    assert saved == [client.credentials]
    assert saved[0].refresh_token == "refresh-2"
    assert saved[0].scopes == expired.scopes
    assert saved[0].id_token == expired.id_token
    assert saved[0].unique_id == expired.unique_id
    assert not http.is_closed


async def test_refresh_window(
    http: httpx2.AsyncClient, service: Transport, current: Credentials
) -> None:
    saved: list[Credentials] = []
    now = datetime.now(UTC)
    earliest = now + timedelta(seconds=10)
    record = replace(
        current, expires_at=now + timedelta(seconds=30), earliest_refresh_at=earliest
    )
    assert Credentials.from_dict(record.to_dict()) == record
    client = ChatGPTClient(record, http_client=http, on_update=saved.append)
    assert await client.access_token() == "access-1"
    blocked = ChatGPTClient(
        replace(record, expires_at=now), http_client=http, on_update=saved.append
    )
    with pytest.raises(ChatGPTError):
        await blocked.access_token()
    assert not service.requests
    service.responses = [
        httpx2.Response(
            200,
            json={
                "access_token": "next",
                "expires_in": 3600,
                "earliest_refresh_at": earliest.isoformat(),
            },
        )
    ]
    early = ChatGPTClient(
        replace(record, earliest_refresh_at=None),
        http_client=http,
        on_update=saved.append,
    )
    assert await early.access_token() == "next"
    assert saved[0].refresh_token == "refresh-1"
    assert saved[0].earliest_refresh_at == earliest


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (
            httpx2.Response(400, json={"error": "refresh_token_reused"}),
            ErrorKind.AUTHENTICATION,
        ),
        (
            httpx2.Response(200, json={**ROTATION, "scope": "openid"}),
            ErrorKind.AUTHENTICATION,
        ),
        (httpx2.Response(503), ErrorKind.UNAVAILABLE),
        (
            httpx2.Response(200, json={**ROTATION, "expires_in": 10**20}),
            ErrorKind.UNAVAILABLE,
        ),
        (
            httpx2.Response(200, json={**ROTATION, "access_token": ""}),
            ErrorKind.UNAVAILABLE,
        ),
        (
            httpx2.Response(200, json={**ROTATION, "expires_in": False}),
            ErrorKind.UNAVAILABLE,
        ),
        (
            httpx2.Response(200, json={**ROTATION, "expires_in": 0}),
            ErrorKind.UNAVAILABLE,
        ),
        (
            httpx2.Response(200, json={**ROTATION, "earliest_refresh_at": "bad"}),
            ErrorKind.UNAVAILABLE,
        ),
        (
            httpx2.Response(
                200, json={**ROTATION, "earliest_refresh_at": "2026-01-15"}
            ),
            ErrorKind.UNAVAILABLE,
        ),
        (None, ErrorKind.UNAVAILABLE),
    ],
)
async def test_failed_refresh(
    http: httpx2.AsyncClient,
    service: Transport,
    expired: Credentials,
    response: httpx2.Response | None,
    kind: ErrorKind,
) -> None:
    saved: list[Credentials] = []
    client = ChatGPTClient(expired, http_client=http, on_update=saved.append)
    if response is not None:
        service.responses = [response]
    with pytest.raises(ChatGPTError) as caught:
        await list_models(client.sdk)
    assert caught.value.kind is kind
    assert client.credentials == expired
    assert not saved
    assert len(service.requests) == 1


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (401, "ignored", ErrorKind.AUTHENTICATION),
        (403, "subscription_sharing_invalid_user", ErrorKind.AUTHENTICATION),
        (403, "subscription_sharing_user_not_eligible", ErrorKind.INELIGIBLE),
        (403, "subscription_sharing_usage_limit_exceeded", ErrorKind.LIMIT),
        (429, "unknown", ErrorKind.LIMIT),
        (400, "subscription_sharing_unsupported_capability", ErrorKind.UNSUPPORTED),
        (400, "secret-token", ErrorKind.REQUEST),
        (503, "subscription_sharing_usage_unavailable", ErrorKind.UNAVAILABLE),
    ],
)
async def test_errors(
    http: httpx2.AsyncClient,
    service: Transport,
    current: Credentials,
    status: int,
    code: str,
    kind: ErrorKind,
) -> None:
    client = ChatGPTClient(current, http_client=http, on_update=lambda _: None)
    service.responses = [
        httpx2.Response(
            status, json={"error": {"code": code, "message": "secret-token"}}
        )
    ]
    with pytest.raises(ChatGPTError) as caught:
        await list_models(client.sdk)
    issue = caught.value
    assert issue.kind is kind and issue.status == status
    assert "secret-token" not in str(issue)
    assert normalize_error(issue) is issue
    if issue.code:
        assert provider_error(issue.code).kind is kind


@pytest.mark.parametrize(
    "body", [b"not JSON", b"[]", b'{"data":[]}', b'{"models":"bad"}']
)
async def test_invalid_catalog(
    http: httpx2.AsyncClient, service: Transport, current: Credentials, body: bytes
) -> None:
    client = ChatGPTClient(current, http_client=http, on_update=lambda _: None)
    service.responses = [httpx2.Response(200, content=body)]
    with pytest.raises(ChatGPTError):
        await list_models(client.sdk)


async def test_sdk_responses(
    http: httpx2.AsyncClient, service: Transport, current: Credentials
) -> None:
    client = ChatGPTClient(current, http_client=http, on_update=lambda _: None)
    service.responses = [
        httpx2.Response(
            429, json={"error": {"code": "rate_limit_exceeded", "message": "wait"}}
        )
    ]
    with pytest.raises(openai.RateLimitError) as caught:
        await client.sdk.responses.create(
            model="one",
            input=[{"role": "user", "content": "Hello"}],
            stream=True,
            store=False,
        )
    assert normalize_error(caught.value).kind is ErrorKind.LIMIT
    assert str(service.requests[0].url) == "https://api.openai.com/v1/responses"
    assert service.requests[0].headers["authorization"] == "Bearer access-1"


@pytest.mark.parametrize(
    "changes",
    [
        {"scopes": []},
        {"client_id": "dynamic_agent_client"},
        {"access_token": "bad\nline"},
        {"refresh_token": None},
        {"expires_at": "0"},
        {"scopes": ""},
    ],
)
def test_corrupt_storage(current: Credentials, changes: dict[str, object]) -> None:
    with pytest.raises(AuthenticationError):
        Credentials.from_dict({**current.to_dict(), **changes})


def test_timestamps(current: Credentials) -> None:
    restored = Credentials.from_dict(
        {**current.to_dict(), "earliest_refresh_at": 1800000000}
    )
    assert restored.earliest_refresh_at == datetime.fromtimestamp(1800000000, UTC)
    with pytest.raises(ChatGPTError):
        replace(current, expires_at=current.expires_at.replace(tzinfo=None))

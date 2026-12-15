"""A test issuer and a local HTTP transport, without real account data."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from chatgpt_connect import Credentials

CLIENT = "oaiapp_test"
SCOPES = "openid offline_access resource.invoke chatgpt.tokens.use.direct"


class Transport:
    def __init__(self) -> None:
        self.responses: list[httpx2.Response] = []
        self.requests: list[httpx2.Request] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if not self.responses:
            raise httpx2.ConnectError("offline", request=request)
        return self.responses.pop(0)


@pytest.fixture
def service() -> Transport:
    return Transport()


@pytest.fixture
async def http(service: Transport) -> AsyncIterator[httpx2.AsyncClient]:
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(service), follow_redirects=True
    ) as client:
        yield client


@pytest.fixture
def current() -> Credentials:
    return Credentials(
        client_id=CLIENT,
        sub="user",
        ext_agent_host_id="urn:uuid:test",
        access_token="access-1",
        refresh_token="refresh-1",
        id_token="identity-1",
        scopes=tuple(SCOPES.split()),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

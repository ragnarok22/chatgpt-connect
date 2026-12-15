"""A single rotating grant for the OpenAI SDK and plan model discovery."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx2
import openai

from .auth import RESOURCE, refresh_credentials
from .credentials import Credentials
from .errors import ChatGPTError, normalize_error


@dataclass(frozen=True, slots=True)
class Model:
    """A selectable model in the account's catalog."""

    slug: str
    display_name: str


async def list_models(sdk: openai.AsyncOpenAI) -> list[Model]:
    """Read the plan-specific catalog in server order, one entry per visible slug."""
    try:
        response = await sdk.models.with_raw_response.list(timeout=10.0)
        data = response.http_response.json()
    except openai.OpenAIError as error:
        raise normalize_error(error) from None
    except ValueError:
        raise ChatGPTError from None
    items = data.get("models") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ChatGPTError
    models: dict[str, Model] = {}
    for item in items:
        if not isinstance(item, dict) or item.get("visibility") != "list":
            continue
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug.strip() or slug in models:
            continue
        name = item.get("display_name")
        models[slug] = Model(
            slug, name if isinstance(name, str) and name.strip() else slug
        )
    return list(models.values())


class ChatGPTClient:
    """Share one instance per saved connection, with a caller-owned HTTP client."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        http_client: httpx2.AsyncClient,
        on_update: Callable[[Credentials], None],
    ) -> None:
        self._credentials = credentials
        self._http = http_client
        self._on_update = on_update
        self._lock = asyncio.Lock()
        self.sdk = openai.AsyncOpenAI(
            api_key=self.access_token,
            http_client=http_client,
            base_url=RESOURCE,
            max_retries=0,
        )

    @property
    def credentials(self) -> Credentials:
        """Get the latest complete token set."""
        return self._credentials

    async def access_token(self) -> str:
        """Serialize refresh and persist the replacement before returning a token."""
        async with self._lock:
            record = self._credentials
            now = datetime.now(UTC)
            if record.earliest_refresh_at and now < record.earliest_refresh_at:
                if now >= record.expires_at:
                    raise ChatGPTError
                return record.access_token
            if record.expires_at - now <= timedelta(seconds=60):
                self._credentials = await refresh_credentials(self._http, record)
                self._on_update(self._credentials)
            return self._credentials.access_token

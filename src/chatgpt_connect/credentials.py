"""Validated account records. The application owns their protected storage."""

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .errors import AuthenticationError, ChatGPTError

PLAN_SCOPE = "chatgpt.tokens.use.direct"


def validate_scopes(scopes: tuple[str, ...]) -> None:
    if PLAN_SCOPE not in scopes or "resource.invoke" not in scopes:
        raise AuthenticationError


def issued_client(value: str) -> bool:
    return re.fullmatch(r"oaiapp_[A-Za-z0-9_-]+", value) is not None


def required(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ChatGPTError
    return value


def timestamp(value: object) -> datetime:
    """Accept an absolute time with an explicit time zone."""
    try:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, UTC)
        parsed = datetime.fromisoformat(required(value))
    except ValueError, OSError, OverflowError:
        raise ChatGPTError from None
    if parsed.tzinfo is None:
        raise ChatGPTError
    return parsed


@dataclass(frozen=True, slots=True, repr=False, kw_only=True)
class Credentials:
    """One verified connection. Treat the complete record as secret."""

    client_id: str
    ext_agent_host_id: str
    sub: str
    access_token: str
    refresh_token: str
    id_token: str
    expires_at: datetime
    scopes: tuple[str, ...]
    email: str | None = None
    earliest_refresh_at: datetime | None = None

    def __post_init__(self) -> None:
        validate_scopes(self.scopes)
        if not issued_client(self.client_id):
            raise AuthenticationError
        if self.expires_at.tzinfo is None or (
            self.earliest_refresh_at and self.earliest_refresh_at.tzinfo is None
        ):
            raise ChatGPTError
        for field in (
            self.ext_agent_host_id,
            self.sub,
            self.access_token,
            self.refresh_token,
            self.id_token,
        ):
            required(field)
        if not self.access_token.isascii() or not self.access_token.isprintable():
            raise ChatGPTError

    @property
    def unique_id(self) -> str:
        """Identify a connection independently of its rotating tokens."""
        return f"{self.sub}:{self.client_id}"

    def to_dict(self) -> dict[str, object]:
        """Export a JSON-compatible, sensitive record for atomic persistence."""
        data = {key: val for key, val in asdict(self).items() if val is not None}
        data.update(
            auth_method="chatgpt",
            scopes=list(self.scopes),
            expires_at=self.expires_at.isoformat(),
        )
        if self.earliest_refresh_at:
            data["earliest_refresh_at"] = self.earliest_refresh_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Credentials:
        """Restore a previously verified record from trusted storage."""
        scopes = data.get("scopes")
        if not isinstance(scopes, (tuple, list)):
            raise AuthenticationError
        try:
            return cls(
                client_id=required(data.get("client_id")),
                ext_agent_host_id=required(data.get("ext_agent_host_id")),
                sub=required(data.get("sub")),
                access_token=required(data.get("access_token")),
                refresh_token=required(data.get("refresh_token")),
                id_token=required(data.get("id_token")),
                scopes=tuple(required(s) for s in scopes),
                expires_at=timestamp(data.get("expires_at")),
                earliest_refresh_at=timestamp(data["earliest_refresh_at"])
                if "earliest_refresh_at" in data
                else None,
                email=required(data["email"]) if "email" in data else None,
            )
        except ChatGPTError:
            raise AuthenticationError from None

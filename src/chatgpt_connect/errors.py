"""Safe, stable errors for OAuth, SDK calls and streamed failures."""

from enum import StrEnum

import openai


class ErrorKind(StrEnum):
    """Action the caller can take after a failure."""

    AUTHENTICATION = "authentication"
    LIMIT = "limit"
    UNAVAILABLE = "unavailable"
    INELIGIBLE = "ineligible"
    UNSUPPORTED = "unsupported"
    REQUEST = "request"


_AUTH_CODES = {
    "invalid_grant",
    "invalid_client",
    "invalid_token",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
    "subscription_sharing_invalid_user",
}
_KINDS = {
    **dict.fromkeys(_AUTH_CODES, ErrorKind.AUTHENTICATION),
    "subscription_sharing_usage_limit_exceeded": ErrorKind.LIMIT,
    "rate_limit_exceeded": ErrorKind.LIMIT,
    "subscription_sharing_user_not_eligible": ErrorKind.INELIGIBLE,
    "subscription_sharing_unsupported_capability": ErrorKind.UNSUPPORTED,
    "subscription_sharing_route_not_supported": ErrorKind.UNSUPPORTED,
    "subscription_sharing_usage_unavailable": ErrorKind.UNAVAILABLE,
    "subscription_sharing_user_unavailable": ErrorKind.UNAVAILABLE,
    "server_error": ErrorKind.UNAVAILABLE,
    "chatpass_v2_scope_not_authorized": ErrorKind.REQUEST,
    "chatpass_v2_invalid_authorization_context": ErrorKind.REQUEST,
    "invalid_request_error": ErrorKind.REQUEST,
}


class ChatGPTError(Exception):
    """Contains no OAuth credentials, request body or provider message."""

    def __init__(
        self,
        kind: ErrorKind = ErrorKind.UNAVAILABLE,
        *,
        status: int | None = None,
        code: str | None = None,
    ) -> None:
        self.kind = kind
        self.status = status
        self.code = code if code in _KINDS else None
        super().__init__(self.code or kind.value)


class AuthenticationError(ChatGPTError):
    """The authorization attempt or saved credentials are invalid."""

    def __init__(self, *, status: int | None = None, code: str | None = None) -> None:
        super().__init__(ErrorKind.AUTHENTICATION, status=status, code=code)


def provider_error(code: object, *, status: int | None = None) -> ChatGPTError:
    """Translate OAuth, HTTP and Responses stream errors without leaking payloads."""
    known = code if isinstance(code, str) and code in _KINDS else None
    kind = _KINDS.get(known) if known else None
    if status == 401 or kind is ErrorKind.AUTHENTICATION:
        return AuthenticationError(status=status, code=known)
    if status == 429:
        kind = ErrorKind.LIMIT
    if kind is None and status is not None and 400 <= status < 500 and status != 408:
        kind = ErrorKind.REQUEST
    return ChatGPTError(kind or ErrorKind.UNAVAILABLE, status=status, code=known)


def normalize_error(error: openai.OpenAIError | ChatGPTError) -> ChatGPTError:
    """Map a raised SDK error to the same categories as a stream event."""
    if isinstance(error, ChatGPTError):
        return error
    status = error.status_code if isinstance(error, openai.APIStatusError) else None
    return provider_error(
        error.code if isinstance(error, openai.APIError) else None, status=status
    )

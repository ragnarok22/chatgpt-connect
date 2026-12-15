"""Sign in with ChatGPT using dynamic registration, PKCE and OpenID Connect."""

import asyncio
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlencode
from uuid import uuid4

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from .credentials import (
    PLAN_SCOPE,
    Credentials,
    issued_client,
    required,
    timestamp,
    validate_scopes,
)
from .errors import AuthenticationError, ChatGPTError, provider_error

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
_REGISTER = "dynamic_agent_client"


def new_host_id() -> str:
    """Generate once per installation and store before the first sign-in."""
    return uuid4().urn


@dataclass(frozen=True, slots=True, repr=False)
class AuthorizationRequest:
    """State for a single sign-in attempt. Only expose the URL to its user."""

    url: str
    redirect_uri: str
    client_id: str
    host_id: str
    state: str
    nonce: str
    _verifier: str

    def _callback(self, url: str) -> tuple[str, str]:
        target, separator, query = url.strip().partition("?")
        if target != self.redirect_uri or not separator or "#" in query:
            raise AuthenticationError
        try:
            fields = parse_qs(
                query, strict_parsing=True, keep_blank_values=True, max_num_fields=32
            )
        except ValueError:
            raise AuthenticationError from None
        if (
            fields.get("state") != [self.state]
            or "error" in fields
            or any(len(items) != 1 for items in fields.values())
        ):
            raise AuthenticationError
        code = fields.get("code", [""])[0]
        client = fields.get("client_id", [self.client_id])[0]
        if not code.strip() or not issued_client(client):
            raise AuthenticationError
        if self.client_id != _REGISTER and self.client_id != client:
            raise AuthenticationError
        return code, client

    async def exchange(
        self, callback_url: str, *, http_client: httpx2.AsyncClient
    ) -> Credentials:
        """Validate the full redirect and exchange its one-time authorization code."""
        code, client = self._callback(callback_url)
        return await _grant(
            http_client,
            client,
            self.host_id,
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": self._verifier,
                "redirect_uri": self.redirect_uri,
            },
            nonce=self.nonce,
        )


def create_authorization_request(
    *,
    host_id: str,
    app_name: str | None = None,
    client_id: str | None = None,
    port: int = 1455,
    id_token_hint: str | None = None,
) -> AuthorizationRequest:
    """Register an app or authorize an already issued client for this host."""
    if not host_id.strip() or not 1 <= port <= 65535:
        raise ValueError("A host identifier and a valid callback port are required")
    if client_id is not None and not issued_client(client_id):
        raise ValueError("Expected a previously issued client ID")
    if client_id is None and (not app_name or not app_name.strip() or id_token_hint):
        raise ValueError("New registrations require an app name and no login hint")

    verifier = token_urlsafe(48)
    challenge = (
        urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    params = {
        "response_type": "code",
        "client_id": client_id or _REGISTER,
        "ext_agent_host_id": host_id,
        "redirect_uri": f"http://127.0.0.1:{port}/auth/callback",
        "scope": f"openid profile email offline_access resource.invoke {PLAN_SCOPE}",
        "resource": RESOURCE,
        "state": token_urlsafe(),
        "nonce": token_urlsafe(),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if client_id is None and app_name:
        params["agent_name_hint"] = app_name
    if id_token_hint:
        params["id_token_hint"] = id_token_hint
    return AuthorizationRequest(
        url=f"{ISSUER}/api/accounts/authorize?{urlencode(params)}",
        redirect_uri=params["redirect_uri"],
        client_id=params["client_id"],
        host_id=host_id,
        state=params["state"],
        nonce=params["nonce"],
        _verifier=verifier,
    )


async def _request(
    http: httpx2.AsyncClient, path: str, form: dict[str, str] | None = None
) -> dict[str, object]:
    """Keep grants on the issuer origin and discard any sensitive error text."""
    try:
        response = await http.request(
            "POST" if form else "GET",
            ISSUER + path,
            data=form,
            timeout=10,
            follow_redirects=False,
        )
    except httpx2.HTTPError:
        raise ChatGPTError from None
    try:
        body = response.json()
    except ValueError:
        body = None
    if not response.is_success:
        if not form:
            raise ChatGPTError(status=response.status_code)
        error = body.get("error") if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else error
        raise provider_error(code, status=response.status_code)
    if not isinstance(body, dict):
        raise ChatGPTError
    return body


def _signing_keys(jwks: dict[str, object]) -> dict[str, jwt.PyJWK]:
    """A provider with no usable public signing keys is temporarily unavailable."""
    keys = jwks.get("keys")
    if (
        not isinstance(keys, list)
        or not keys
        or not all(isinstance(k, dict) for k in keys)
    ):
        raise ChatGPTError
    try:
        key_set = jwt.PyJWKSet.from_dict(jwks)
    except jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError:
        raise ChatGPTError from None
    usable = {
        key.key_id: key
        for key in key_set.keys
        if isinstance(key.key_id, str)
        and key.key_id
        and key.algorithm_name == "RS256"
        and key.public_key_use in (None, "sig")
        and isinstance(key.key, RSAPublicKey)
        and key.key.key_size >= 2048
    }
    if not usable:
        raise ChatGPTError
    return usable


def _identity(
    token: str, jwks: dict[str, object], client_id: str, nonce: str | None
) -> tuple[str, str | None]:
    """Verify the token against the issuer's public keys before reading claims."""
    signing_keys = _signing_keys(jwks)
    try:
        kid = jwt.get_unverified_header(token)["kid"]
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError
        key = signing_keys[kid]
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client_id,
            options={"require": ["exp", "sub"]},
            leeway=10,
        )
    except jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError:
        raise AuthenticationError from None
    if nonce is not None and claims.get("nonce") != nonce:
        raise AuthenticationError
    if not claims["sub"].strip() or claims.get("azp", client_id) != client_id:
        raise AuthenticationError
    email = claims.get("email")
    return claims["sub"], email if isinstance(email, str) and email else None


async def _grant(
    http: httpx2.AsyncClient,
    client_id: str,
    host_id: str,
    form: dict[str, str],
    *,
    nonce: str | None = None,
    previous: Credentials | None = None,
) -> Credentials:
    data = await _request(
        http,
        "/api/accounts/oauth/token",
        {
            **form,
            "client_id": client_id,
            "resource": RESOURCE,
        },
    )
    scopes = (
        previous.scopes
        if previous and "scope" not in data
        else tuple(required(data.get("scope")).split())
    )
    validate_scopes(scopes)
    access = required(data.get("access_token"))
    refresh = required(
        data.get("refresh_token", previous.refresh_token if previous else None)
    )
    lifetime = data.get("expires_in")
    if type(lifetime) is not int or lifetime <= 0:
        raise ChatGPTError
    try:
        expires = datetime.now(UTC) + timedelta(seconds=lifetime)
    except OverflowError:
        raise ChatGPTError from None
    if previous and "id_token" not in data:
        token, subject, email = previous.id_token, previous.sub, previous.email
    else:
        token = required(data.get("id_token"))
        jwks = await _request(http, "/.well-known/jwks.json")
        subject, email = await asyncio.to_thread(
            _identity, token, jwks, client_id, nonce
        )
        if previous and subject != previous.sub:
            raise AuthenticationError
    earliest = data.get("earliest_refresh_at")
    return Credentials(
        client_id=client_id,
        ext_agent_host_id=host_id,
        sub=subject,
        email=email,
        access_token=access,
        refresh_token=refresh,
        id_token=token,
        scopes=scopes,
        expires_at=expires,
        earliest_refresh_at=timestamp(earliest) if earliest is not None else None,
    )


async def refresh_credentials(
    http: httpx2.AsyncClient, current: Credentials
) -> Credentials:
    """Exchange a refresh token for a complete replacement connection."""
    return await _grant(
        http,
        current.client_id,
        current.ext_agent_host_id,
        {"grant_type": "refresh_token", "refresh_token": current.refresh_token},
        previous=current,
    )

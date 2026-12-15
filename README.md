# ChatGPT Connect

[![CI](https://github.com/ragnarok22/chatgpt-connect/actions/workflows/ci.yml/badge.svg)](https://github.com/ragnarok22/chatgpt-connect/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/chatgpt-connect)](https://pypi.org/project/chatgpt-connect/)

Add **Sign in with ChatGPT** to a local, open-source Python application. Let users pick a model from their ChatGPT plan and send streaming Responses requests through the OpenAI Python SDK.

This independent library implements OpenAI's [direct sign-in flow](https://developers.openai.com/siwc/token-sharing-open-source/sign-in). It handles dynamic client registration, PKCE, signed ID tokens, token rotation and the plan-specific model catalog. Your app owns the browser, loopback redirect, HTTP client and credential storage.

## Install

Requires Python 3.14 or newer.

```sh
uv add chatgpt-connect
```

## Connect an account

Generate a host identifier once with `new_host_id()` and persist it before the first sign-in. Reuse it for every connection on this installation. Use the same app name across installations.

Start a loopback listener on `127.0.0.1` with the path `/auth/callback`. Supply its port when creating the request. Open the returned URL in the user's browser. Keep the pending request in memory and pass the complete callback URL back to that same request.

```python
import httpx2
from chatgpt_connect import create_authorization_request


async def connect(http: httpx2.AsyncClient, host_id: str, browser, listener, vault):
    login = create_authorization_request(
        host_id=host_id, app_name="My local assistant", port=listener.port
    )
    await browser.open(login.url)
    callback_url = await listener.receive_url()
    account = await login.exchange(callback_url, http_client=http)
    vault.replace(account.unique_id, account.to_dict())
    return account.unique_id
```

Here `browser`, `listener` and `vault` are interfaces supplied by the host application. Use a fresh request for each attempt. The exchange checks the exact redirect, state and issued client ID before sending the code. It verifies the ID token's signature against the issuer's public keys and checks issuer, audience, expiry, nonce and subject.

When the browser runs on a different device, the loopback redirect targets that device. An application can accept the complete redirect URL through a private input field. Treat it as a one-time secret.

## Use the connection

Create one client per saved account and share it across concurrent requests. Supply a synchronous, nonblocking `on_update` callback that replaces the complete credential record atomically. Keeping the client alive allows concurrent requests to share one refresh.

```python
from chatgpt_connect import ChatGPTClient, Credentials, list_models


def restore(http, vault, account_id):
    return ChatGPTClient(
        Credentials.from_dict(vault.read(account_id)),
        http_client=http,
        on_update=lambda updated: vault.replace(account_id, updated.to_dict()),
    )


async def ask(client: ChatGPTClient, prompt: str) -> str:
    models = await list_models(client.sdk)
    if not models:
        raise RuntimeError("No selectable models for this account")

    stream = await client.sdk.responses.create(
        model=models[0].slug,
        input=[{"role": "user", "content": prompt}],
        store=False,
        stream=True,
    )
    parts = []
    async with stream:
        async for event in stream:
            if event.type == "response.output_text.delta":
                parts.append(event.delta)
            elif event.type == "response.completed":
                return "".join(parts)
            elif event.type in {"response.failed", "response.incomplete", "error"}:
                raise RuntimeError("The response did not complete")
    raise RuntimeError("Stream closed before completion")
```

Pass an `httpx2.AsyncClient` owned by your application and close it at shutdown. The SDK uses the connection's access token for both model discovery and inference. Plan support depends on the account, workspace and [available capabilities](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations). Keep API key billing separate.

## Errors and reauthorization

- Catch `AuthenticationError` for invalid credentials or an invalid login. For a returning account pass its stored `client_id` and `ext_agent_host_id` as `client_id` and `host_id` to `create_authorization_request`. Confirm that the new `unique_id` matches the selected record before replacing it.
- Other `ChatGPTError` instances distinguish temporary outages, usage limits, account eligibility, unsupported capabilities and invalid requests through `error.kind`.
- For direct SDK calls, catch `openai.OpenAIError` and call `normalize_error(exc)`. After a stream starts, use `provider_error(event.response.error.code)` for a failed response with an error, or `provider_error(event.code)` for an error event. Only a completed event confirms success.
- Keep credentials during service outages and usage limits. Follow the [recovery guidance](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery) for the specific error.

Never log callback URLs, token hints, credentials or raw provider responses. Store each record under access controls appropriate for secrets. Only restore data from trusted storage. This library writes nothing to disk.

## Development

```sh
uv sync --locked
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest --cov=chatgpt_connect --cov-branch
uv build
```

Tests use locally generated RSA keys and mocked HTTP transports. They require no account or network access after installation.

## Contributing

See the [contributing guide](https://github.com/ragnarok22/chatgpt-connect/blob/main/CONTRIBUTING.md) and [code of conduct](https://github.com/ragnarok22/chatgpt-connect/blob/main/CODE_OF_CONDUCT.md).
To report a vulnerability privately, follow the [security policy](https://github.com/ragnarok22/chatgpt-connect/blob/main/SECURITY.md).

## License

[MIT](https://github.com/ragnarok22/chatgpt-connect/blob/main/LICENSE)

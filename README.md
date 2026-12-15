# ChatGPT Connect

[![PyPI version](https://img.shields.io/pypi/v/chatgpt-connect?logo=pypi&logoColor=white)][pypi]
[![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![CI](https://github.com/ragnarok22/chatgpt-connect/actions/workflows/ci.yml/badge.svg?branch=main)][ci]
[![MIT license](https://img.shields.io/github/license/ragnarok22/chatgpt-connect)][license]

Add **Sign in with ChatGPT** to a local, open-source Python app. Users can choose
a model from their ChatGPT plan and stream replies through the OpenAI Python SDK
without entering an API key.

[Install](#install) · [Quickstart](#quickstart) · [Integration](#add-it-to-your-app) · [Troubleshooting](#troubleshooting) · [Contributing](#contributing)

## Install

Requires **Python 3.14+**. Install with [uv] or pip:

```sh
uv add chatgpt-connect
```

```sh
python -m pip install chatgpt-connect
```

## Quickstart

Try the [model listing example][example] on a computer with a browser.
[uv] installs the dependencies for you, so you can skip the install step above.

```sh
git clone https://github.com/ragnarok22/chatgpt-connect.git
cd chatgpt-connect
uv run --locked examples/list_models.py
```

Your browser opens the ChatGPT sign-in page. Once you sign in, the terminal
lists each available model's display name and ID. The example sends no prompts.
It saves an installation ID in `~/.chatgpt-connect-example-host` and keeps
credentials in memory only.

Model access depends on your account, workspace, and [plan capabilities][limits].
ChatGPT plan usage is separate from API key billing.

## Add it to your app

ChatGPT Connect is an independent implementation of OpenAI's [direct sign-in
flow][sign-in]. It handles client registration, PKCE, ID token verification, and
token refresh. Your app controls the browser, local callback, and credential storage.

The examples below use three objects your app supplies:

| Object | What it does |
| --- | --- |
| `http` | An `httpx2.AsyncClient` you keep open until app shutdown. |
| `listener` | Listens on `127.0.0.1` at `/auth/callback`. Exposes its `port` and returns the full redirect URL from `await listener.receive_url()`. |
| `vault` | Reads protected records by key and replaces each record atomically. `read()` returns `None` for a missing key. |

### 1. Sign in and save the account

Start the listener first. Reuse one host ID per installation and the same app
name across installations. Create a fresh login request for each sign-in attempt.

```python
import asyncio
import webbrowser

from chatgpt_connect import create_authorization_request, new_host_id


async def sign_in(http, listener, vault):
    host_id = vault.read("host_id")
    if host_id is None:
        host_id = new_host_id()
        vault.replace("host_id", host_id)

    login = create_authorization_request(
        host_id=host_id, app_name="My local assistant", port=listener.port
    )
    if not await asyncio.to_thread(webbrowser.open, login.url):
        raise RuntimeError("Could not open the browser")

    callback_url = await listener.receive_url()
    account = await login.exchange(callback_url, http_client=http)
    vault.replace(account.unique_id, account.to_dict())
    return account.unique_id
```

`exchange()` checks the redirect, state, and client ID, then verifies the ID
token's signature, issuer, audience, expiry, nonce, and subject. **Keep callback
URLs and credentials private.** Disable callback access logs and never log token
hints or raw provider responses.

### 2. Restore a saved connection

Use the ID returned by `sign_in()` to load the account from trusted storage.
Share one `ChatGPTClient` per account so concurrent requests share a single
token refresh. The `on_update` callback must be synchronous and nonblocking.

```python
from chatgpt_connect import ChatGPTClient, Credentials


def restore(http, vault, account_id):
    record = vault.read(account_id)
    if record is None:
        raise LookupError("No saved account. Sign in first.")
    return ChatGPTClient(
        Credentials.from_dict(record),
        http_client=http,
        on_update=lambda updated: vault.replace(account_id, updated.to_dict()),
    )
```

### 3. Choose a model and stream a reply

Use `model.display_name` in a picker and `model.slug` in requests. This example
uses the first available model and prints text as it arrives.

```python
from chatgpt_connect import list_models


async def ask(client, prompt):
    models = await list_models(client.sdk)
    if not models:
        raise RuntimeError("No selectable models for this account")

    stream = await client.sdk.responses.create(
        model=models[0].slug,
        input=[{"role": "user", "content": prompt}],
        store=False,
        stream=True,
    )
    async with stream:
        async for event in stream:
            if event.type == "response.output_text.delta":
                print(event.delta, end="", flush=True)
            elif event.type == "response.completed":
                print()
                return
            elif event.type in {"response.failed", "response.incomplete", "error"}:
                break
    raise RuntimeError("The response did not complete")
```

Putting the three steps together inside your app:

```python
import httpx2


async def first_run(listener, vault):
    async with httpx2.AsyncClient() as http:
        account_id = await sign_in(http, listener, vault)
        client = restore(http, vault, account_id)
        await ask(client, "Why does the Moon have phases?")
```

On later runs, pass the saved account ID directly to `restore()`.

## Troubleshooting

Catch `ChatGPTError` and check `error.kind` to decide what to do next.

| Symptom or error kind | Next step |
| --- | --- |
| Browser can't reach the callback | Run the browser on the same computer as the listener. `127.0.0.1` points to the browser's device. |
| `authentication` (`AuthenticationError`) | Start a new sign-in. For a saved account, pass its `client_id` and `ext_agent_host_id` as `client_id` and `host_id`. Verify that `unique_id` matches before replacing the record. |
| `limit` or `unavailable` | Keep the credentials and retry after the limit resets or the service recovers. |
| `ineligible` or `unsupported` | Check [account eligibility and supported capabilities][limits]. |
| `request` | Review the request parameters against the [provider guidance][recovery]. |

For direct SDK calls, convert `openai.OpenAIError` with `normalize_error(exc)`.
For streamed failures, use `provider_error(event.response.error.code)` when a
`response.failed` event includes an error, or `provider_error(event.code)` for
an `error` event. Only `response.completed` confirms success.

## Contributing

- **Found a bug or have an idea?** [Search issues][issues] or [open a report][new-issue].
- **Want to send a patch?** Read the [contributing guide][contributing] and [code of conduct][conduct], then fork and clone the repository.
- **Found a vulnerability?** Follow the [security policy][security] to report it privately.

### Development

With [uv] installed, run these commands from the repository root:

```sh
uv sync --locked
uv run pytest
```

The tests use local signing keys and mocked HTTP responses. After installation
you can run them offline without a ChatGPT account.

Before opening a pull request against `main`, run these [CI][ci] checks:

```sh
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest -q --cov=chatgpt_connect --cov-branch --cov-fail-under=95
uv build
```

## License

[MIT][license]

[pypi]: https://pypi.org/project/chatgpt-connect/
[ci]: https://github.com/ragnarok22/chatgpt-connect/actions/workflows/ci.yml
[license]: https://github.com/ragnarok22/chatgpt-connect/blob/main/LICENSE
[uv]: https://docs.astral.sh/uv/getting-started/installation/
[example]: https://github.com/ragnarok22/chatgpt-connect/blob/main/examples/list_models.py
[sign-in]: https://developers.openai.com/siwc/token-sharing-open-source/sign-in
[limits]: https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations
[recovery]: https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery
[issues]: https://github.com/ragnarok22/chatgpt-connect/issues
[new-issue]: https://github.com/ragnarok22/chatgpt-connect/issues/new/choose
[contributing]: https://github.com/ragnarok22/chatgpt-connect/blob/main/CONTRIBUTING.md
[conduct]: https://github.com/ragnarok22/chatgpt-connect/blob/main/CODE_OF_CONDUCT.md
[security]: https://github.com/ragnarok22/chatgpt-connect/blob/main/SECURITY.md

"""Sign in locally and print the models available on your ChatGPT plan."""

import asyncio
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

import httpx2

from chatgpt_connect import (
    AuthorizationRequest,
    ChatGPTClient,
    ChatGPTError,
    create_authorization_request,
    list_models,
    new_host_id,
)


def browser_login() -> tuple[AuthorizationRequest, str]:
    host_file = Path.home() / ".chatgpt-connect-example-host"
    if not host_file.exists():
        host_file.write_text(new_host_id())

    callbacks: Queue[str] = Queue()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if not self.path.startswith("/auth/callback?"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to your terminal to see the result.")
            callbacks.put(f"http://{self.headers.get('Host')}{self.path}")

        def log_message(self, format: str, *args: object) -> None:
            # The default access log would include the one-time authorization code.
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), CallbackHandler) as server:
        login = create_authorization_request(
            host_id=host_file.read_text().strip(),
            app_name="ChatGPT Connect Example",
            port=server.server_port,
        )
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            print("Complete sign-in in your browser.")
            if not webbrowser.open(login.url):
                raise SystemExit("Could not open a browser on this computer.")
            return login, callbacks.get(timeout=180)
        except Empty:
            raise SystemExit("Sign-in timed out. Run the example again.") from None
        finally:
            server.shutdown()


async def show_models(login: AuthorizationRequest, callback_url: str) -> None:
    async with httpx2.AsyncClient() as http:
        account = await login.exchange(callback_url, http_client=http)
        # This one-shot example keeps credentials in memory only.
        client = ChatGPTClient(account, http_client=http, on_update=lambda _: None)
        models = await list_models(client.sdk)
        if not models:
            print("No models are available for this account.")
        for model in models:
            print(f"{model.display_name} ({model.slug})")


if __name__ == "__main__":
    try:
        request, callback = browser_login()
        asyncio.run(show_models(request, callback))
    except ChatGPTError as error:
        raise SystemExit(f"Could not list models: {error.kind}") from None

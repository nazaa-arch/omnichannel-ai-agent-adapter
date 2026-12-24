"""Lightweight zero-dependency HTTP webhook server for local development and testing."""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .exceptions import PayloadParseError, SignatureVerificationError, UnsupportedChannelError
from .router import OmnichannelRouter


def make_handler(router: OmnichannelRouter, dry_run: bool = True) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to a specific OmnichannelRouter instance."""

    class WebhookHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence default stderr access logs during embedded test runs; CLI prints startup info.
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            encoded = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Web-Signature, X-Telegram-Bot-Api-Secret-Token, X-Goog-Signature")
            self.end_headers()
            self.wfile.write(encoded)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Web-Signature, X-Telegram-Bot-Api-Secret-Token, X-Goog-Signature")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "channels": router.list_channels(),
                        "dry_run": dry_run,
                    },
                )
                return
            if path == "/sessions":
                self._send_json(HTTPStatus.OK, {"sessions": router.sessions.snapshot()})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            prefix = "/webhooks/"
            if not path.startswith(prefix):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
                return

            channel = path[len(prefix) :].strip("/")
            content_length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(content_length) if content_length > 0 else b""
            headers = {k: v for k, v in self.headers.items()}

            try:
                result = router.handle_webhook(channel, headers, raw_body, dry_run=dry_run)
                self._send_json(HTTPStatus.OK, result.to_dict())
            except UnsupportedChannelError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except SignatureVerificationError as exc:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
            except PayloadParseError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return WebhookHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    router: OmnichannelRouter | None = None,
    dry_run: bool = True,
) -> ThreadingHTTPServer:
    """Instantiate a ThreadingHTTPServer without blocking."""
    active_router = router or OmnichannelRouter()
    handler_cls = make_handler(active_router, dry_run=dry_run)
    return ThreadingHTTPServer((host, port), handler_cls)

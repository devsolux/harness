"""A loopback-only fake model provider for zero-cost native host fidelity checks.

It speaks just enough of the Anthropic Messages and OpenAI Responses streaming
protocols for Claude Code and Codex CLI to finish one turn. Every request is
recorded so a test can prove which instructions a real CLI actually sent. It
never forwards anything, needs no credential, and binds 127.0.0.1 only.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REPLY = "HARNESS_FAKE_PROVIDER_REPLY"


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def anthropic_stream(text: str = REPLY, *, model: str = "fake-model") -> bytes:
    return b"".join(
        (
            _sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_fake",
                        "type": "message",
                        "role": "assistant",
                        "model": model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 11, "output_tokens": 1},
                    },
                },
            ),
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": text},
                },
            ),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": 7},
                },
            ),
            _sse("message_stop", {"type": "message_stop"}),
        )
    )


def anthropic_message(text: str = REPLY, *, model: str = "fake-model") -> bytes:
    return json.dumps(
        {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 11, "output_tokens": 7},
        }
    ).encode()


def responses_stream(text: str = REPLY) -> bytes:
    item = {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    usage = {
        "input_tokens": 13,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 5,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 18,
    }
    response = {"id": "resp_fake", "object": "response", "status": "in_progress", "output": []}
    return b"".join(
        (
            _sse("response.created", {"type": "response.created", "response": response}),
            _sse(
                "response.output_item.added",
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {**item, "status": "in_progress", "content": []},
                },
            ),
            _sse(
                "response.output_text.delta",
                {
                    "type": "response.output_text.delta",
                    "item_id": "msg_fake",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": text,
                },
            ),
            _sse(
                "response.output_item.done",
                {"type": "response.output_item.done", "output_index": 0, "item": item},
            ),
            _sse(
                "response.completed",
                {
                    "type": "response.completed",
                    "response": {
                        **response,
                        "status": "completed",
                        "output": [item],
                        "usage": usage,
                    },
                },
            ),
        )
    )


class FakeProvider:
    """Record requests and answer one turn; use as a context manager."""

    def __init__(self, text: str = REPLY, *, status: int = 200):
        self.text = text
        self.status = status
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002 - http.server API
                return

            def _record(self, body: bytes) -> dict[str, Any]:
                try:
                    parsed = json.loads(body) if body else None
                except ValueError:
                    parsed = None
                entry = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": parsed,
                    "raw_size": len(body),
                }
                with owner._lock:
                    owner.requests.append(entry)
                return entry

            def _send(self, status: int, body: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802 - http.server API
                self._record(b"")
                path = self.path.split("?", 1)[0].rstrip("/")
                if path.endswith("/backend-api/codex/models"):
                    # The ChatGPT backend catalog shape; empty means "use the bundled models".
                    self._send(200, json.dumps({"models": []}).encode(), "application/json")
                    return
                if path.endswith("/models"):
                    listing = {"object": "list", "data": [], "has_more": False}
                    self._send(200, json.dumps(listing).encode(), "application/json")
                    return
                self._send(404, b'{"error":{"message":"not found"}}', "application/json")

            def do_POST(self):  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                entry = self._record(body)
                if owner.status != 200:
                    kind = (
                        "invalid_request_error" if owner.status == 400 else "authentication_error"
                    )
                    rejection = {
                        "type": "error",
                        "error": {"type": kind, "message": "fake rejection"},
                    }
                    self._send(owner.status, json.dumps(rejection).encode(), "application/json")
                    return
                path = self.path.split("?", 1)[0]
                payload = entry["body"] if isinstance(entry["body"], dict) else {}
                if path.endswith("/messages/count_tokens"):
                    self._send(200, b'{"input_tokens":11}', "application/json")
                elif path.endswith("/messages"):
                    if payload.get("stream"):
                        self._send(200, anthropic_stream(owner.text), "text/event-stream")
                    else:
                        self._send(200, anthropic_message(owner.text), "application/json")
                elif path.endswith("/responses"):
                    self._send(200, responses_stream(owner.text), "text/event-stream")
                else:
                    self._send(404, b'{"error":{"message":"not found"}}', "application/json")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        # Aborted client connections are expected in gateway tests; do not print them.
        self._server.handle_error = lambda request, client_address: None
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> FakeProvider:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def request_text(self) -> str:
        """Everything the CLI sent, as one searchable string."""
        with self._lock:
            return json.dumps([r["body"] for r in self.requests], ensure_ascii=False)

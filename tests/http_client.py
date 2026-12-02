"""An in-process ASGI client with a body and headers, so tests need no HTTP client dependency."""

import json
from dataclasses import dataclass

from fastapi import FastAPI
from starlette.types import Message


@dataclass(frozen=True)
class Reply:
    status: int
    body: object


async def call(
    app: FastAPI,
    method: str,
    path: str,
    json_body: object | None = None,
    headers: dict[str, str] | None = None,
    query: str = "",
) -> Reply:
    raw = b"" if json_body is None else json.dumps(json_body).encode()
    head = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
    head += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": query.encode(),
        "headers": head,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)  # type: ignore[arg-type]
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return Reply(int(start["status"]), json.loads(body) if body else None)

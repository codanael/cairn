"""Serve the built web UI (Angular) from the API's own origin: no CORS, no second service.

The files come from the directory in `CAIRN_UI_DIR` (set in the image). Without it, `/ui/` answers 404 and the API
works alone. Any `/ui/...` path that is not a file gets `index.html`, so reloading a deep link shows the same page.
`index.html` is never cached; files with a content hash in their name are cached for a year.
"""

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse, RedirectResponse, Response

router = APIRouter(include_in_schema=False)

_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
_HASHED = re.compile(r"-[A-Za-z0-9]{8}\.[a-z0-9]+$")
_INDEX = "index.html"


def _file_response(path: Path) -> Response:
    cache = "public, max-age=31536000, immutable" if _HASHED.search(path.name) else "no-cache"
    return FileResponse(
        path,
        media_type=_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"},
    )


@router.api_route("/", methods=["GET", "HEAD"])
async def root() -> RedirectResponse:
    return RedirectResponse("/ui/", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.api_route("/ui", methods=["GET", "HEAD"])
async def ui_without_slash() -> RedirectResponse:
    return RedirectResponse("/ui/", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.api_route("/ui/{path:path}", methods=["GET", "HEAD"])
async def ui(path: str, request: Request) -> Response:
    configured: str | None = request.app.state.settings.ui_dir
    if not configured:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the web UI is not installed")
    root = Path(configured).resolve()
    candidate = (root / path).resolve()
    if candidate.is_relative_to(root) and candidate.is_file():
        return _file_response(candidate)
    if Path(path).suffix:  # a missing asset is a real 404; only page routes fall back to the app
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such file")
    index = root / _INDEX
    if not index.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the web UI is not installed")
    return _file_response(index)

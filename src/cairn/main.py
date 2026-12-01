"""Entry point: `uvicorn --factory cairn.main:create_app` (see the Dockerfile)."""

from cairn.app import create_app

__all__ = ["create_app"]

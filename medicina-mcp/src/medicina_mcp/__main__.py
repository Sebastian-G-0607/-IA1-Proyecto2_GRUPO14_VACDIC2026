"""Punto de entrada CLI para ejecutar medicina-mcp sobre Uvicorn."""

from __future__ import annotations

import uvicorn

from .config import Settings
from .server import create_asgi_app


def main() -> None:
    """Inicia el servidor Streamable HTTP de Medicina."""
    settings = Settings()
    app = create_asgi_app(settings=settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()

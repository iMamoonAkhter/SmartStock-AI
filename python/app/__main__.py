"""Development launcher that respects BACKEND_HOST and BACKEND_PORT."""

from pathlib import Path

import uvicorn

from app.core.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.backend_host,
        port=settings.backend_port,
        reload=settings.app_env == "development",
        reload_dirs=[str(Path(__file__).resolve().parent)],
    )

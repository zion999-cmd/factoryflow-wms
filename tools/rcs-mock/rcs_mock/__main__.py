"""Run the mock: ``python -m rcs_mock``."""

import uvicorn

from rcs_mock.config import settings

if __name__ == "__main__":
    uvicorn.run(
        "rcs_mock.app:app",
        host=settings.host,
        port=settings.port,
        log_level="info",
    )

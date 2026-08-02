from __future__ import annotations

from pathlib import Path

import uvicorn

from agent_sql_holmes.config import settings


def main() -> None:
    """Run the complete local application."""
    frontend_index = Path(__file__).resolve().parent / "web" / "index.html"
    if not frontend_index.is_file():
        raise SystemExit(
            "Frontend assets are missing. From the repository root, run:\n"
            "  npm.cmd ci --prefix frontend\n"
            "  npm.cmd run build --prefix frontend"
        )
    uvicorn.run(
        "agent_sql_holmes.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()

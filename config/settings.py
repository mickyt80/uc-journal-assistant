"""Project settings, read from environment variables (and .env if present).

Amounts and thresholds do NOT live here: they live in config/rates.json.
"""

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
except ImportError:  # python-dotenv not installed: plain environment variables still work
    pass


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None
    db_path: Path
    mcp_host: str
    mcp_port: int
    mcp_url: str
    rates_path: Path


def load_settings() -> Settings:
    db_path = Path(os.getenv("UCJ_DB_PATH", "data/ucj.db"))
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path
    host = os.getenv("MCP_SERVER_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_SERVER_PORT", "8765"))
    return Settings(
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        db_path=db_path,
        mcp_host=host,
        mcp_port=port,
        mcp_url=os.getenv("MCP_SERVER_URL", f"http://{host}:{port}/mcp"),
        rates_path=PROJECT_ROOT / "config" / "rates.json",
    )


settings = load_settings()

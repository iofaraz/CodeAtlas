"""Shared backend environment loading and configuration validation."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CODEATLAS_ROOT_ENV = "CODEATLAS_ROOT"
CODEATLAS_CORS_ORIGINS_ENV = "CODEATLAS_CORS_ORIGINS"
DEFAULT_CORS_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


def load_backend_environment(dotenv_path: str | Path | None = None) -> bool:
    """Load the repository .env without overriding explicit process settings."""
    path = Path(dotenv_path) if dotenv_path is not None else PROJECT_ROOT / ".env"
    return load_dotenv(dotenv_path=path, override=False)


# Load from a stable repository-root location, independent of the shell's cwd.
load_backend_environment()


def configured_data_root() -> Path:
    """Resolve CODEATLAS_ROOT, rejecting an explicitly empty value."""
    configured = os.environ.get(CODEATLAS_ROOT_ENV)
    if configured is None:
        return PROJECT_ROOT
    if not configured.strip():
        raise ValueError(f"{CODEATLAS_ROOT_ENV} must be omitted or set to a data-root path")
    return Path(configured.strip()).expanduser().resolve()


def configured_cors_origins() -> list[str]:
    """Parse explicit HTTP(S) origins; an absent setting uses local defaults."""
    configured = os.environ.get(CODEATLAS_CORS_ORIGINS_ENV)
    if configured is None:
        return DEFAULT_CORS_ORIGINS.copy()

    raw_origins = configured.split(",")
    if not raw_origins or any(not origin.strip() for origin in raw_origins):
        raise ValueError(f"{CODEATLAS_CORS_ORIGINS_ENV} must contain comma-separated origins")

    origins: list[str] = []
    for raw_origin in raw_origins:
        origin = raw_origin.strip()
        if "*" in origin:
            raise ValueError(f"{CODEATLAS_CORS_ORIGINS_ENV} must list explicit origins, not '*'")
        parsed = urlsplit(origin)
        try:
            _ = parsed.port
        except ValueError as error:
            raise ValueError(f"Invalid CORS origin: {origin!r}") from error
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(f"Invalid CORS origin: {origin!r}")

        normalized = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        if normalized not in origins:
            origins.append(normalized)
    return origins

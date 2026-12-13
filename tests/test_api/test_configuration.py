from pathlib import Path

import pytest

from backend.config import PROJECT_ROOT, configured_data_root, load_backend_environment
from backend.app.main import create_app


def test_backend_environment_file_loads_without_overriding_process_environment(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    file_root = tmp_path / "from-file"
    process_root = tmp_path / "from-process"
    env_file.write_text(
        f"CODEATLAS_ROOT={file_root}\nCODEATLAS_CORS_ORIGINS=https://ui.example\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("CODEATLAS_ROOT", raising=False)
    monkeypatch.delenv("CODEATLAS_CORS_ORIGINS", raising=False)

    assert load_backend_environment(env_file)
    assert configured_data_root() == file_root.resolve()

    monkeypatch.setenv("CODEATLAS_ROOT", str(process_root))
    load_backend_environment(env_file)
    assert configured_data_root() == process_root.resolve()


def test_data_root_defaults_to_repository_and_rejects_empty_configuration(monkeypatch):
    monkeypatch.delenv("CODEATLAS_ROOT", raising=False)
    assert configured_data_root() == PROJECT_ROOT

    monkeypatch.setenv("CODEATLAS_ROOT", "  ")
    with pytest.raises(ValueError, match="must be omitted or set"):
        configured_data_root()

    with pytest.raises(ValueError, match="must be omitted or set"):
        create_app()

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


def test_process_runtime_shares_generation_publisher_per_resolved_root(tmp_path, monkeypatch):
    import backend.app.runtime as runtime

    runtime._publisher_for_root.cache_clear()
    constructed = []

    class FakeState:
        def __init__(self, root):
            self.root = root

    class FakePublisher:
        def __init__(self, state):
            constructed.append(state)

    monkeypatch.setattr(runtime, "DynamicStateStore", FakeState)
    monkeypatch.setattr(runtime, "GenerationPublisher", FakePublisher)

    root = tmp_path / "data-root"
    first = runtime.get_generation_publisher(root)
    second = runtime.get_generation_publisher(root / "child" / "..")

    assert first is second
    assert len(constructed) == 1
    assert constructed[0].root == root.resolve()
    runtime._publisher_for_root.cache_clear()


def test_process_runtime_initializes_publisher_once_for_concurrent_first_access(
    tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock
    import time

    import backend.app.runtime as runtime

    runtime._publisher_for_root.cache_clear()
    calls = []
    calls_lock = Lock()

    class FakeState:
        def __init__(self, root):
            with calls_lock:
                calls.append(root)
            time.sleep(0.02)

    class FakePublisher:
        def __init__(self, state):
            self.state = state

    monkeypatch.setattr(runtime, "DynamicStateStore", FakeState)
    monkeypatch.setattr(runtime, "GenerationPublisher", FakePublisher)
    root = tmp_path / "data-root"
    barrier = Barrier(8)

    def get_publisher():
        barrier.wait()
        return runtime.get_generation_publisher(root)

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            publishers = list(pool.map(lambda _index: get_publisher(), range(8)))
        assert all(publisher is publishers[0] for publisher in publishers)
        assert calls == [root.resolve()]
    finally:
        runtime._publisher_for_root.cache_clear()


def test_application_startup_warms_autocomplete_before_serving_requests(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from fastapi.testclient import TestClient
    import backend.app.main as main

    service = Mock()
    monkeypatch.setattr(main, "get_autocomplete_service", lambda: service)
    search_service = Mock()
    search_service.capture_generation_snapshot = lambda: nullcontext("snapshot")
    monkeypatch.setattr(main, "build_search_service", lambda: search_service)
    semantic_retriever = Mock()
    import backend.app.api.semantic_search as semantic_api

    monkeypatch.setattr(
        semantic_api,
        "build_semantic_retriever",
        lambda _search_service: semantic_retriever,
    )

    with TestClient(main.create_app()) as client:
        assert client.get("/health").json() == {"status": "healthy"}

    service.suggest.assert_called_once_with("", limit=5)
    semantic_retriever.coverage_for.assert_called_once_with("snapshot")

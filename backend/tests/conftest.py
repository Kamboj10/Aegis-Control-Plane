"""Shared pytest fixtures.

Environment variables are set *before* importing the application so the
Pydantic settings and the async engine point at an isolated temporary SQLite
database.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from pathlib import Path

DB_PATH = Path(tempfile.gettempdir()) / f"aegis_test_{uuid.uuid4().hex}.db"

os.environ.update(
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{DB_PATH.as_posix()}",
        "ENVIRONMENT": "test",
        "SECRET_KEY": "test-secret-key-that-is-long-enough-for-hmac",
        "ADMIN_BOOTSTRAP_KEY": "sk-aegis-test-admin-key",
        "REGISTRY_SYNC_ON_STARTUP": "false",
        "REGISTRY_SYNC_INTERVAL_MINUTES": "600",
        "TELEMETRY_INTERVAL_SECONDS": "3600",
        "OLLAMA_HEALTH_INTERVAL_SECONDS": "3600",
        "OLLAMA_BASE_URL": "http://127.0.0.1:59999",
        "CLOUD_API_KEY": "test-cloud-master-key",
        "CLOUD_BASE_URL": "http://127.0.0.1:59998/v1",
        "CLOUD_DEFAULT_MODEL": "gpt-4o-mini",
        "LOG_LEVEL": "WARNING",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import utcnow  # noqa: E402
from app.errors import ProviderError  # noqa: E402
from app.main import app  # noqa: E402
from app.registry import ModelRegistrySync  # noqa: E402
from app.router import circuit_breaker, quota_manager  # noqa: E402
from app.telemetry.health import ProviderState  # noqa: E402

ADMIN_KEY = "sk-aegis-test-admin-key"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_KEY}"}


class FakeOllama:
    def __init__(self) -> None:
        self.healthy = True
        self.fail_chat = False
        self.fail_stream = False
        self.fail_embed = False
        self.models: list[dict] = [
            {
                "name": "llama3.1:latest",
                "size": 4_000_000_000,
                "digest": "sha256:abc",
                "details": {"family": "llama", "parameter_size": "8B", "quantization_level": "Q4_K_M"},
            }
        ]
        self.last_chat_payload: dict | None = None
        self.chat_response = "local answer"
        self.embedding = [0.1, 0.2, 0.3]
        self.requests: list[dict] = []

    async def health(self, timeout: float = 3.0) -> dict:
        return {
            "healthy": self.healthy,
            "version": "0.0-test",
            "latency_ms": 1.0,
            "detail": "ok" if self.healthy else "unreachable",
        }

    async def list_models(self, timeout: float | None = None) -> list[dict]:
        if not self.healthy:
            raise ProviderError("local", "ollama unreachable", status_code=503)
        return list(self.models)

    async def show_model(self, name: str, timeout: float = 5.0) -> dict | None:
        return {
            "details": {"family": "llama", "parameter_size": "8B", "quantization_level": "Q4_K_M"},
            "model_info": {"llama.context_length": 8192},
            "capabilities": ["completion"],
        }

    async def chat(self, payload: dict) -> dict:
        self.last_chat_payload = payload
        self.requests.append(payload)
        if self.fail_chat:
            raise ProviderError("local", "local chat exploded", status_code=503)
        return {
            "message": {"role": "assistant", "content": self.chat_response},
            "prompt_eval_count": 10,
            "eval_count": 5,
            "done": True,
            "done_reason": "stop",
        }

    async def stream_chat(self, payload: dict):
        self.last_chat_payload = payload
        self.requests.append(payload)
        if self.fail_stream:
            raise ProviderError("local", "local stream exploded", status_code=503)
        yield {"message": {"role": "assistant", "content": "Hel"}, "done": False}
        yield {"message": {"role": "assistant", "content": "lo"}, "done": False}
        yield {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 4,
            "eval_count": 2,
        }

    async def embed(self, model: str, inputs: list[str]) -> dict:
        if self.fail_embed:
            raise ProviderError("local", "embedding unavailable", status_code=503)
        return {"embeddings": [list(self.embedding) for _ in inputs], "prompt_eval_count": len(inputs) * 3}

    async def close(self) -> None:
        return None


class FakeCloud:
    def __init__(self) -> None:
        self.enabled = True
        self.healthy = True
        self.fail_chat = False
        self.fail_stream = False
        self.models = [{"id": "gpt-4o-mini", "owned_by": "openai", "created": 1700000000}]
        self.last_chat_payload: dict | None = None
        self.chat_text = "cloud answer"
        self.requests: list[dict] = []

    async def health(self, timeout: float = 4.0) -> dict:
        if not self.enabled:
            return {"healthy": False, "detail": "disabled", "latency_ms": None}
        return {"healthy": self.healthy, "detail": "ok" if self.healthy else "down", "latency_ms": 2.0}

    async def list_models(self, timeout: float | None = None) -> list[dict]:
        if not self.enabled:
            return []
        if not self.healthy:
            raise ProviderError("cloud", "cloud unreachable", status_code=503)
        return list(self.models)

    async def chat(self, payload: dict) -> dict:
        self.last_chat_payload = payload
        self.requests.append(payload)
        if self.fail_chat:
            raise ProviderError("cloud", "cloud chat exploded", status_code=503)
        return {
            "id": "chatcmpl-cloud",
            "object": "chat.completion",
            "created": 1700000001,
            "model": payload.get("model", "gpt-4o-mini"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": self.chat_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
        }

    async def stream_chat(self, payload: dict):
        self.last_chat_payload = payload
        self.requests.append(payload)
        if self.fail_stream:
            raise ProviderError("cloud", "cloud stream exploded", status_code=503)
        yield {
            "id": "chunk-1",
            "object": "chat.completion.chunk",
            "model": payload.get("model", "gpt-4o-mini"),
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Cloud"}, "finish_reason": None}],
        }
        yield {
            "id": "chunk-2",
            "object": "chat.completion.chunk",
            "model": payload.get("model", "gpt-4o-mini"),
            "choices": [{"index": 0, "delta": {"content": " reply"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
        }

    async def embed(self, payload: dict) -> dict:
        return {
            "object": "list",
            "data": [{"object": "embedding", "index": 0, "embedding": [0.5, 0.6]}],
            "model": payload.get("model"),
            "usage": {"prompt_tokens": 4, "completion_tokens": 0, "total_tokens": 4},
        }

    async def close(self) -> None:
        return None


fake_ollama = FakeOllama()
fake_cloud = FakeCloud()


def set_health(*, local: bool = True, cloud: bool = False) -> None:
    now = time.monotonic()
    app.state.health.local = ProviderState("local", True, local, "test", 1.0, now, 1)
    app.state.health.cloud = ProviderState(
        "cloud", fake_cloud.enabled, cloud and fake_cloud.enabled, "test", 1.0, now, 1 if cloud else 0
    )


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="session")
def client() -> TestClient:
    with TestClient(app) as test_client:
        app.state.ollama = fake_ollama
        app.state.cloud = fake_cloud
        app.state.registry_sync = ModelRegistrySync(fake_ollama, fake_cloud, app.state.health)
        set_health(local=True, cloud=False)
        yield test_client


@pytest.fixture(autouse=True)
def reset_runtime(client: TestClient) -> None:
    # Depend on ``client`` so the session-scoped app lifespan (which populates
    # ``app.state.health``) is guaranteed to have run before this fixture.
    _ = client
    quota_manager.reset()
    circuit_breaker.reset()
    fake_ollama.healthy = True
    fake_ollama.fail_chat = False
    fake_ollama.fail_stream = False
    fake_ollama.fail_embed = False
    fake_ollama.chat_response = "local answer"
    fake_ollama.models = [
        {
            "name": "llama3.1:latest",
            "size": 4_000_000_000,
            "digest": "sha256:abc",
            "details": {"family": "llama", "parameter_size": "8B", "quantization_level": "Q4_K_M"},
        }
    ]
    fake_cloud.enabled = True
    fake_cloud.healthy = True
    fake_cloud.fail_chat = False
    fake_cloud.fail_stream = False
    fake_cloud.chat_text = "cloud answer"
    fake_cloud.models = [{"id": "gpt-4o-mini", "owned_by": "openai", "created": 1700000000}]
    set_health(local=True, cloud=False)
    yield
    quota_manager.reset()
    circuit_breaker.reset()


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return dict(ADMIN_HEADERS)


def create_tenant(client: TestClient, name: str | None = None, **overrides) -> tuple[dict, str]:
    payload = {"name": name or uniq("tenant"), "role": "operator", "rpm_limit": 600}
    payload.update(overrides)
    response = client.post("/api/keys", json=payload, headers=ADMIN_HEADERS)
    assert response.status_code == 201, response.text
    body = response.json()
    return body, body["api_key"]


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


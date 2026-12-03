"""Model-registry, knowledge-base and sync tests."""

from __future__ import annotations

from conftest import ADMIN_HEADERS, auth, create_tenant, fake_ollama


def test_registry_sync_populates_models_and_knowledge(client) -> None:
    result = client.post("/api/registry/sync", headers=ADMIN_HEADERS)
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["local_models"] >= 1
    assert payload["cloud_models"] >= 1
    assert payload["knowledge_entries"] >= 1
    assert payload["errors"] == []
    assert payload["cloud_enabled"] is True

    models = client.get("/api/registry/models", headers=ADMIN_HEADERS).json()
    by_name = {(row["provider"], row["name"]): row for row in models}
    local = by_name[("local", "llama3.1:latest")]
    assert local["family"] == "llama"
    assert local["parameter_size"] == "8B"
    assert local["quantization"] == "Q4_K_M"
    assert local["context_length"] == 8192
    assert local["capabilities"] == ["completion"]

    cloud = by_name[("cloud", "gpt-4o-mini")]
    assert "completion" in cloud["capabilities"]

    knowledge = client.get("/api/registry/knowledge", headers=ADMIN_HEADERS).json()
    assert knowledge
    categories = {row["category"] for row in knowledge}
    assert {"system", "routing", "security"} <= categories

    filtered = client.get(
        "/api/registry/knowledge", params={"category": "routing"}, headers=ADMIN_HEADERS
    ).json()
    assert filtered and all(row["category"] == "routing" for row in filtered)


def test_registry_status_reports_counts_and_sync_age(client) -> None:
    client.post("/api/registry/sync", headers=ADMIN_HEADERS)

    status = client.get("/api/registry/status", headers=ADMIN_HEADERS)
    assert status.status_code == 200
    body = status.json()
    assert body["local_models"] >= 1
    assert body["cloud_models"] >= 1
    assert body["knowledge_entries"] >= 1
    assert body["last_sync_age_seconds"] is not None

    sync_status = client.get("/api/registry/sync/status", headers=ADMIN_HEADERS).json()
    assert sync_status["available"] is True
    assert sync_status["last_result"] is not None


def test_sync_survives_a_local_provider_outage(client) -> None:
    fake_ollama.healthy = False

    response = client.post("/api/registry/sync", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["local_models"] == 0
    assert payload["errors"]  # local failure recorded, cloud still attempted
    assert payload["cloud_models"] >= 1


def test_registry_model_filters(client) -> None:
    client.post("/api/registry/sync", headers=ADMIN_HEADERS)

    local_only = client.get(
        "/api/registry/models", params={"provider": "local"}, headers=ADMIN_HEADERS
    ).json()
    assert local_only and all(row["provider"] == "local" for row in local_only)


def test_registry_rbac(client) -> None:
    _, viewer_key = create_tenant(client, role="viewer")
    _, operator_key = create_tenant(client, role="operator")

    assert client.get("/api/registry/models", headers=auth(viewer_key)).status_code == 200
    assert client.post("/api/registry/sync", headers=auth(viewer_key)).status_code == 403
    assert client.post("/api/registry/sync", headers=auth(operator_key)).status_code == 200

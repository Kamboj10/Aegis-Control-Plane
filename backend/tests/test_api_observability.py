"""Audit ledger, system, dashboard and telemetry API tests."""

from __future__ import annotations

from conftest import ADMIN_HEADERS, auth, create_tenant, uniq


def _generate_traffic(client, name: str) -> str:
    """Create a tenant and make one gateway call, returning the tenant name."""
    _, key = create_tenant(client, name=name)
    response = client.post(
        "/v1/chat/completions",
        json={"model": "llama3.1", "messages": [{"role": "user", "content": "audit me"}]},
        headers=auth(key),
    )
    assert response.status_code == 200
    return name


# --------------------------------------------------------------------- audit
def test_audit_requires_auditor_role(client) -> None:
    _, viewer_key = create_tenant(client, role="viewer")
    _, auditor_key = create_tenant(client, role="auditor")

    assert client.get("/api/audit", headers=auth(viewer_key)).status_code == 403
    assert client.get("/api/audit", headers=auth(auditor_key)).status_code == 200


def test_audit_filtering_by_tenant_action_and_status(client) -> None:
    name = _generate_traffic(client, uniq("audit-tenant"))

    by_tenant = client.get(
        "/api/audit", params={"tenant": name}, headers=ADMIN_HEADERS
    ).json()
    assert by_tenant["total"] >= 1
    assert all(row["tenant_name"] == name for row in by_tenant["items"])

    by_action = client.get(
        "/api/audit", params={"tenant": name, "action": "chat.completions"}, headers=ADMIN_HEADERS
    ).json()
    assert by_action["total"] >= 1
    assert all(row["action"] == "chat.completions" for row in by_action["items"])

    by_status = client.get(
        "/api/audit", params={"tenant": name, "status": "success"}, headers=ADMIN_HEADERS
    ).json()
    assert by_status["total"] >= 1

    nothing = client.get(
        "/api/audit", params={"tenant": name, "status": "blocked"}, headers=ADMIN_HEADERS
    ).json()
    assert nothing["total"] == 0


def test_audit_search_hours_and_pagination(client) -> None:
    name = _generate_traffic(client, uniq("search-tenant"))

    found = client.get(
        "/api/audit", params={"search": name}, headers=ADMIN_HEADERS
    ).json()
    assert found["total"] >= 1

    recent = client.get("/api/audit", params={"hours": 24}, headers=ADMIN_HEADERS).json()
    assert recent["total"] >= 1

    page_one = client.get(
        "/api/audit", params={"limit": 1, "offset": 0}, headers=ADMIN_HEADERS
    ).json()
    page_two = client.get(
        "/api/audit", params={"limit": 1, "offset": 1}, headers=ADMIN_HEADERS
    ).json()
    assert page_one["limit"] == 1 and page_one["offset"] == 0
    if page_one["total"] > 1:
        assert page_one["items"][0]["id"] != page_two["items"][0]["id"]


def test_audit_validation_and_facets(client) -> None:
    bad = client.get("/api/audit", params={"limit": 0}, headers=ADMIN_HEADERS)
    assert bad.status_code == 422

    facets = client.get("/api/audit/facets", headers=ADMIN_HEADERS)
    assert facets.status_code == 200
    body = facets.json()
    assert set(body) == {"actions", "statuses", "tenants", "last_24h"}
    assert isinstance(body["actions"], list)
    assert body["last_24h"] >= 1


# -------------------------------------------------------------------- system
def test_healthz_is_public_and_reports_ok(client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["environment"] == "test"


def test_system_config_never_leaks_secrets(client) -> None:
    response = client.get("/api/system/config", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    body = response.json()

    assert set(body) == {"config", "limits", "security", "roles", "tools"}
    serialized = str(body)
    assert "test-secret-key" not in serialized
    assert "test-cloud-master-key" not in serialized
    assert body["config"]["cloud_enabled"] is True
    assert body["limits"]["max_request_tokens"] > 0
    assert body["security"]["injection_action"] == "block"
    assert len(body["tools"]) == 15
    assert {tool["name"] for tool in body["tools"]} >= {"system_status", "revoke_tenant"}


def test_system_health_reports_database_and_uptime(client) -> None:
    response = client.get("/api/system/health", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] is True
    assert body["ollama_healthy"] is True
    assert body["uptime_seconds"] >= 0.0


def test_system_endpoints_require_viewer(client) -> None:
    assert client.get("/api/system/config").status_code == 401
    _, viewer_key = create_tenant(client, role="viewer")
    assert client.get("/api/system/config", headers=auth(viewer_key)).status_code == 200


# ----------------------------------------------------------------- dashboard
def test_dashboard_overview_aggregates_traffic(client) -> None:
    name = _generate_traffic(client, uniq("dash-tenant"))
    assert name

    response = client.get("/api/dashboard/overview", headers=ADMIN_HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["requests_24h"] >= 1
    assert body["total_keys"] >= 1
    assert body["active_keys"] >= 1
    assert body["local_requests_24h"] >= 1
    assert body["avg_latency_ms"] >= 0.0
    assert len(body["timeseries"]) == 12
    assert len(body["providers"]) == 2
    assert {provider["name"] for provider in body["providers"]} == {"local", "cloud"}
    assert isinstance(body["hardware"], dict)
    assert body["top_models"]
    assert body["recent_audit"]


def test_dashboard_requires_authentication(client) -> None:
    assert client.get("/api/dashboard/overview").status_code == 401


# ----------------------------------------------------------------- telemetry
def test_telemetry_snapshot_and_providers(client) -> None:
    client.post("/api/registry/sync", headers=ADMIN_HEADERS)

    snapshot = client.get("/api/telemetry/snapshot", headers=ADMIN_HEADERS)
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert isinstance(body["hardware"], dict)
    assert isinstance(body["history"], list)
    assert len(body["providers"]) == 2
    assert body["cloud_enabled"] is True
    assert "llama3.1:latest" in body["local_models"]

    providers = client.get("/api/telemetry/providers", headers=ADMIN_HEADERS).json()
    assert {item["name"] for item in providers} == {"local", "cloud"}
    local = next(item for item in providers if item["name"] == "local")
    assert local["models"] >= 1

    history = client.get(
        "/api/telemetry/history", params={"limit": 5}, headers=ADMIN_HEADERS
    ).json()
    assert history["count"] == len(history["points"])
    assert history["count"] <= 5


def test_telemetry_requires_viewer(client) -> None:
    assert client.get("/api/telemetry/snapshot").status_code == 401


def test_whoami_returns_current_identity(client) -> None:
    response = client.get("/api/system/me", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "bootstrap-admin"
    assert body["role"] == "admin"
    assert body["is_active"] is True
    assert body["key_prefix"].startswith("sk-aegis-")
    assert "key_hash" not in body
    assert "api_key" not in body


def test_whoami_requires_authentication(client) -> None:
    assert client.get("/api/system/me").status_code == 401
    assert client.get("/api/system/me", headers={"Authorization": "Bearer sk-aegis-nope"}).status_code == 401



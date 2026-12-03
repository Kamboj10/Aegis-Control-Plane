"""Routing-policy administration tests."""

from __future__ import annotations

from conftest import ADMIN_HEADERS, auth, create_tenant, uniq


def _create(client, **overrides) -> dict:
    payload = {
        "name": uniq("policy"),
        "priority": 10,
        "match_pattern": "unit-test-*",
        "strategy": "auto",
    }
    payload.update(overrides)
    response = client.post("/api/policies", json=payload, headers=ADMIN_HEADERS)
    assert response.status_code == 201, response.text
    return response.json()


def test_default_policies_are_seeded(client) -> None:
    rows = client.get("/api/policies", headers=ADMIN_HEADERS).json()
    names = {row["name"] for row in rows}
    assert {"local-first", "cloud-embeddings"} <= names


def test_create_policy_persists_all_fields(client) -> None:
    created = _create(
        client,
        description="unit policy",
        local_model="llama3.1",
        cloud_model="gpt-4o",
        max_cost_per_million=1.25,
        require_approval=True,
    )
    assert created["description"] == "unit policy"
    assert created["local_model"] == "llama3.1"
    assert created["cloud_model"] == "gpt-4o"
    assert created["max_cost_per_million"] == 1.25
    assert created["require_approval"] is True
    assert created["is_active"] is True


def test_duplicate_policy_name_is_rejected(client) -> None:
    created = _create(client)
    response = client.post(
        "/api/policies",
        json={"name": created["name"], "match_pattern": "*"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 409


def test_policy_validation_rejects_bad_strategy(client) -> None:
    response = client.post(
        "/api/policies",
        json={"name": uniq("bad"), "strategy": "quantum"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 422


def test_get_and_update_policy(client) -> None:
    created = _create(client)
    fetched = client.get(f"/api/policies/{created['id']}", headers=ADMIN_HEADERS)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == created["name"]

    updated = client.patch(
        f"/api/policies/{created['id']}",
        json={"priority": 7, "strategy": "cost_aware", "is_active": False},
        headers=ADMIN_HEADERS,
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["priority"] == 7
    assert body["strategy"] == "cost_aware"
    assert body["is_active"] is False

    missing = client.get("/api/policies/unknown-id", headers=ADMIN_HEADERS)
    assert missing.status_code == 404


def test_rename_to_existing_name_is_rejected(client) -> None:
    first = _create(client)
    second = _create(client)
    response = client.patch(
        f"/api/policies/{second['id']}",
        json={"name": first["name"]},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 409


def test_delete_policy_is_a_soft_delete(client) -> None:
    created = _create(client)
    response = client.delete(f"/api/policies/{created['id']}", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    assert response.json()["ok"] is True

    row = client.get(f"/api/policies/{created['id']}", headers=ADMIN_HEADERS).json()
    assert row["is_active"] is False

    active = client.get(
        "/api/policies", params={"include_inactive": False}, headers=ADMIN_HEADERS
    ).json()
    assert all(item["id"] != created["id"] for item in active)


def test_policy_rbac_and_visibility(client) -> None:
    _, viewer_key = create_tenant(client, role="viewer")
    _, operator_key = create_tenant(client, role="operator")

    assert client.get("/api/policies", headers=auth(viewer_key)).status_code == 200

    denied = client.post(
        "/api/policies",
        json={"name": uniq("denied"), "match_pattern": "*"},
        headers=auth(operator_key),
    )
    assert denied.status_code == 403

    created = _create(client)
    assert (
        client.delete(f"/api/policies/{created['id']}", headers=auth(viewer_key)).status_code
        == 403
    )

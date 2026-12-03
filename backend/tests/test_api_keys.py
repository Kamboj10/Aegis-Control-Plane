"""Tenant API-key lifecycle and RBAC tests."""

from __future__ import annotations

from conftest import ADMIN_HEADERS, auth, create_tenant, uniq


def _admin_id(client) -> str:
    rows = client.get("/api/keys", headers=ADMIN_HEADERS).json()
    admin = next(row for row in rows if row["name"] == "bootstrap-admin")
    return admin["id"]


# ------------------------------------------------------------------ creation
def test_create_key_returns_secret_once_and_persists_hash_only(client) -> None:
    name = uniq("tenant")
    body, secret = create_tenant(client, name=name, role="operator", notes="unit")

    assert secret.startswith("sk-aegis-")
    assert body["name"] == name
    assert body["role"] == "operator"
    assert body["is_active"] is True
    assert body["budget_remaining"] == body["daily_budget_usd"]
    assert "key_hash" not in body
    # The creation response is the only place the plaintext secret appears.
    assert body["api_key"] == secret

    fetched = client.get(f"/api/keys/{body['id']}", headers=ADMIN_HEADERS).json()
    assert "api_key" not in fetched
    assert "key_hash" not in fetched
    assert secret not in str(fetched)

    # The secret authenticates against the gateway...
    assert client.get("/v1/models", headers=auth(secret)).status_code == 200


def test_duplicate_tenant_name_is_rejected(client) -> None:
    name = uniq("dupe")
    create_tenant(client, name=name, role="viewer")
    response = client.post(
        "/api/keys", json={"name": name, "role": "viewer"}, headers=ADMIN_HEADERS
    )
    assert response.status_code == 409


def test_create_key_validates_payload(client) -> None:
    short = client.post("/api/keys", json={"name": "x"}, headers=ADMIN_HEADERS)
    assert short.status_code == 422

    bad_role = client.post(
        "/api/keys", json={"name": uniq("role"), "role": "superuser"}, headers=ADMIN_HEADERS
    )
    assert bad_role.status_code == 422

    bad_budget = client.post(
        "/api/keys",
        json={"name": uniq("budget"), "daily_budget_usd": -1},
        headers=ADMIN_HEADERS,
    )
    assert bad_budget.status_code == 422


# ------------------------------------------------------------------- reading
def test_list_keys_never_exposes_secrets(client) -> None:
    create_tenant(client, role="viewer")
    response = client.get("/api/keys", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    for row in response.json():
        assert set(row).isdisjoint({"api_key", "key_hash", "secret"})
        assert row["key_prefix"].startswith("sk-aegis-")


def test_get_key_404_for_unknown_id(client) -> None:
    response = client.get("/api/keys/not-a-real-id", headers=ADMIN_HEADERS)
    assert response.status_code == 404


# -------------------------------------------------------------------- update
def test_update_key_changes_role_budget_and_rate_limit(client) -> None:
    body, _ = create_tenant(client, role="viewer")

    response = client.patch(
        f"/api/keys/{body['id']}",
        json={"role": "operator", "rpm_limit": 42, "daily_budget_usd": 1.5, "notes": "lifted"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["role"] == "operator"
    assert updated["rpm_limit"] == 42
    assert updated["daily_budget_usd"] == 1.5
    assert updated["notes"] == "lifted"


def test_admin_cannot_deactivate_or_revoke_their_own_key(client) -> None:
    admin_id = _admin_id(client)

    deactivate = client.patch(
        f"/api/keys/{admin_id}", json={"is_active": False}, headers=ADMIN_HEADERS
    )
    assert deactivate.status_code == 400

    revoke = client.delete(f"/api/keys/{admin_id}", headers=ADMIN_HEADERS)
    assert revoke.status_code == 400

    demote = client.patch(
        f"/api/keys/{admin_id}", json={"role": "operator"}, headers=ADMIN_HEADERS
    )
    assert demote.status_code == 400


# -------------------------------------------------------------------- rotate
def test_rotate_issues_a_new_secret_and_invalidates_the_old_one(client) -> None:
    body, old_secret = create_tenant(client, role="operator")

    rotated = client.post(f"/api/keys/{body['id']}/rotate", headers=ADMIN_HEADERS)
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["api_key"]
    assert new_secret != old_secret
    assert new_secret.startswith("sk-aegis-")

    assert client.get("/v1/models", headers=auth(old_secret)).status_code == 401
    assert client.get("/v1/models", headers=auth(new_secret)).status_code == 200


# -------------------------------------------------------------------- revoke
def test_revoke_deactivates_the_key(client) -> None:
    body, secret = create_tenant(client, role="operator")

    response = client.delete(f"/api/keys/{body['id']}", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    assert response.json()["ok"] is True

    assert client.get("/v1/models", headers=auth(secret)).status_code == 401
    row = client.get(f"/api/keys/{body['id']}", headers=ADMIN_HEADERS).json()
    assert row["is_active"] is False
    assert row["revoked_at"] is not None

    # Revoked keys are excluded when requested.
    active = client.get(
        "/api/keys", params={"include_revoked": False}, headers=ADMIN_HEADERS
    ).json()
    assert all(item["id"] != body["id"] for item in active)


# ---------------------------------------------------------------------- RBAC
def test_viewer_cannot_manage_keys_but_auditor_can_read(client) -> None:
    _, viewer_key = create_tenant(client, role="viewer")
    _, auditor_key = create_tenant(client, role="auditor")

    assert client.get("/api/keys", headers=auth(viewer_key)).status_code == 403
    assert client.get("/api/keys", headers=auth(auditor_key)).status_code == 200

    response = client.post(
        "/api/keys",
        json={"name": uniq("nope"), "role": "viewer"},
        headers=auth(auditor_key),
    )
    assert response.status_code == 403

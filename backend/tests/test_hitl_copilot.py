"""AI copilot planner and human-in-the-loop approval tests."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

from conftest import (
    ADMIN_HEADERS,
    auth,
    create_tenant,
    fake_cloud,
    fake_ollama,
    set_health,
    uniq,
)


def _plan(reply: str, steps: list[dict]) -> str:
    return json.dumps({"reply": reply, "steps": steps})


def _force_heuristic() -> None:
    """Make every LLM attempt fail so the deterministic planner is used."""
    fake_ollama.fail_chat = True
    fake_cloud.enabled = False


# ----------------------------------------------------------------- tool catalog
def test_copilot_tool_catalog_requires_operator(client) -> None:
    _, viewer_key = create_tenant(client, role="viewer")
    _, operator_key = create_tenant(client, role="operator")

    assert client.get("/api/copilot/tools", headers=auth(viewer_key)).status_code == 403

    response = client.get("/api/copilot/tools", headers=auth(operator_key))
    assert response.status_code == 200
    tools = response.json()
    assert len(tools) == 15
    for tool in tools:
        assert set(tool) == {
            "name",
            "description",
            "permission",
            "requires_approval",
            "risk_level",
            "parameters",
        }
    privileged = next(tool for tool in tools if tool["name"] == "revoke_tenant")
    assert privileged["permission"] == "admin"
    assert privileged["requires_approval"] is True
    assert privileged["risk_level"] == "critical"


# ------------------------------------------------------------- heuristic planner
def test_heuristic_planner_executes_a_safe_read_only_tool(client) -> None:
    _force_heuristic()

    response = client.post(
        "/api/copilot/chat",
        json={"message": "show me the system status"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["provider"] == "heuristic"
    assert body["model"] == "deterministic-planner"
    assert body["plan"][0]["tool"] == "system_status"
    assert body["tool_results"][0]["status"] == "success"
    assert body["tool_results"][0]["output"]["version"]
    assert "system_status" in body["reply"]
    assert body["tickets"] == []


def test_heuristic_planner_can_plan_without_executing(client) -> None:
    _force_heuristic()

    response = client.post(
        "/api/copilot/chat",
        json={"message": "list routing policies", "execute_safe_tools": False},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["plan"][0]["tool"] == "list_policies"
    assert body["tool_results"][0]["status"] == "planned"
    assert body["tool_results"][0]["output"]["arguments"] == {}


def test_heuristic_planner_handles_unrecognised_requests(client) -> None:
    _force_heuristic()

    response = client.post(
        "/api/copilot/chat", json={"message": "tell me a joke"}, headers=ADMIN_HEADERS
    )
    assert response.status_code == 200
    body = response.json()
    assert body["plan"] == []
    assert body["tool_results"] == []
    assert body["reply"]


# ------------------------------------------------------------- LLM plan parsing
def test_llm_plan_creates_a_ticket_for_privileged_tools(client) -> None:
    tenant_name = uniq("copilot-tenant")
    fake_ollama.chat_response = _plan(
        "Creating that tenant requires your approval.",
        [
            {
                "tool": "create_tenant",
                "arguments": {"name": tenant_name, "role": "operator"},
                "rationale": "operator asked for a new tenant",
            }
        ],
    )

    response = client.post(
        "/api/copilot/chat",
        json={"message": "create a tenant for the design team"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["provider"] == "local"
    step = body["plan"][0]
    assert step["tool"] == "create_tenant"
    assert step["requires_approval"] is True
    assert step["risk_level"] == "high"

    result = body["tool_results"][0]
    assert result["status"] == "pending_approval"
    assert result["output"]["risk_level"] == "high"

    assert len(body["tickets"]) == 1
    ticket = body["tickets"][0]
    assert ticket["status"] == "pending"
    assert ticket["action_type"] == "create_tenant"
    assert tenant_name in ticket["title"]
    # Secrets are not issued until approval.
    assert ticket["result"] is None


def test_llm_plan_denies_tools_above_the_actor_role(client) -> None:
    _, operator_key = create_tenant(client, role="operator")
    fake_ollama.chat_response = _plan(
        "Trying a privileged action.",
        [{"tool": "revoke_tenant", "arguments": {"name": "anything"}}],
    )

    response = client.post(
        "/api/copilot/chat",
        json={"message": "revoke that tenant"},
        headers=auth(operator_key),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tool_results"][0]["status"] == "denied"
    assert body["tickets"] == []


def test_llm_plan_validation_errors_are_reported_not_raised(client) -> None:
    fake_ollama.chat_response = _plan(
        "Attempting an invalid call.",
        [{"tool": "create_tenant", "arguments": {"name": "x"}}],
    )

    response = client.post(
        "/api/copilot/chat", json={"message": "make a tenant"}, headers=ADMIN_HEADERS
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tool_results"][0]["status"] == "error"
    assert "name" in body["tool_results"][0]["error"]


def test_malformed_llm_output_is_handled_gracefully(client) -> None:
    fake_ollama.chat_response = "I am not JSON at all."

    response = client.post(
        "/api/copilot/chat", json={"message": "hello"}, headers=ADMIN_HEADERS
    )
    assert response.status_code == 200
    body = response.json()
    assert body["plan"] == []
    assert "not JSON" in body["reply"]


def test_copilot_falls_back_to_cloud_for_planning(client) -> None:
    set_health(local=True, cloud=True)
    fake_ollama.fail_chat = True
    fake_cloud.chat_text = _plan(
        "Cloud planner ready.", [{"tool": "system_status", "arguments": {}}]
    )

    response = client.post(
        "/api/copilot/chat", json={"message": "status please"}, headers=ADMIN_HEADERS
    )
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "cloud"
    assert body["model"] == "gpt-4o-mini"
    assert body["tool_results"][0]["status"] == "success"


def test_copilot_writes_an_audit_entry(client) -> None:
    _force_heuristic()
    client.post(
        "/api/copilot/chat", json={"message": "show status"}, headers=ADMIN_HEADERS
    )

    audit = client.get(
        "/api/audit", params={"action": "copilot.chat"}, headers=ADMIN_HEADERS
    ).json()
    assert audit["total"] >= 1
    assert audit["items"][0]["detail"]["plan"]


# ----------------------------------------------------------------------- HITL
def _create_ticket(client, *, name: str | None = None) -> dict:
    tenant_name = name or uniq("ticket-tenant")
    fake_ollama.chat_response = _plan(
        "Approval required.",
        [{"tool": "create_tenant", "arguments": {"name": tenant_name, "role": "operator"}}],
    )
    response = client.post(
        "/api/copilot/chat",
        json={"message": "create tenant"},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200, response.text
    tickets = response.json()["tickets"]
    assert len(tickets) == 1
    ticket = tickets[0]
    ticket["_tenant_name"] = tenant_name
    return ticket


def test_approve_ticket_executes_the_tool_and_reveals_the_secret_to_admins(client) -> None:
    ticket = _create_ticket(client)

    approved = client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": True, "note": "approved for onboarding"},
        headers=ADMIN_HEADERS,
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["decided_by"].startswith("bootstrap-admin")
    assert body["decision_note"] == "approved for onboarding"
    assert body["result"]["tenant"]["name"] == ticket["_tenant_name"]
    assert body["result"]["api_key"].startswith("sk-aegis-")

    # The tenant now exists and the secret works.
    keys = client.get("/api/keys", headers=ADMIN_HEADERS).json()
    created = next(row for row in keys if row["name"] == ticket["_tenant_name"])
    assert created["is_active"] is True

    # A second decision is a conflict.
    again = client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": True},
        headers=ADMIN_HEADERS,
    )
    assert again.status_code == 409


def test_reject_ticket_does_not_execute_the_tool(client) -> None:
    ticket = _create_ticket(client)

    rejected = client.post(
        f"/api/hitl/tickets/{ticket['id']}/reject",
        json={"confirm": True, "note": "not now"},
        headers=ADMIN_HEADERS,
    )
    assert rejected.status_code == 200
    body = rejected.json()
    assert body["status"] == "rejected"
    assert body["result"] is None

    keys = client.get("/api/keys", headers=ADMIN_HEADERS).json()
    assert all(row["name"] != ticket["_tenant_name"] for row in keys)


def test_auditor_sees_masked_secrets_and_admin_sees_plaintext(client) -> None:
    ticket = _create_ticket(client)
    client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": True},
        headers=ADMIN_HEADERS,
    )

    _, auditor_key = create_tenant(client, role="auditor")

    masked = client.get(
        f"/api/hitl/tickets/{ticket['id']}", headers=auth(auditor_key)
    ).json()
    assert masked["result"]["api_key"] == "[encrypted: administrator approval required]"

    revealed = client.get(
        f"/api/hitl/tickets/{ticket['id']}", headers=ADMIN_HEADERS
    ).json()
    assert revealed["result"]["api_key"].startswith("sk-aegis-")


def test_ticket_listing_filters_and_rbac(client) -> None:
    ticket = _create_ticket(client)

    listed = client.get(
        "/api/hitl/tickets", params={"status": "pending"}, headers=ADMIN_HEADERS
    ).json()
    assert any(row["id"] == ticket["id"] for row in listed)

    _, viewer_key = create_tenant(client, role="viewer")
    _, auditor_key = create_tenant(client, role="auditor")

    assert client.get("/api/hitl/tickets", headers=auth(viewer_key)).status_code == 403
    assert client.get("/api/hitl/tickets", headers=auth(auditor_key)).status_code == 200

    missing = client.get("/api/hitl/tickets/unknown", headers=ADMIN_HEADERS)
    assert missing.status_code == 404

    # Only admins may decide.
    denied = client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": True},
        headers=auth(auditor_key),
    )
    assert denied.status_code == 403

    # ``confirm`` must be true.
    invalid = client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": False},
        headers=ADMIN_HEADERS,
    )
    assert invalid.status_code == 422


def test_expired_ticket_cannot_be_approved_and_can_be_purged(client) -> None:
    with patch("app.admin_agent.hitl.get_settings") as settings_mock:
        settings_mock.return_value = SimpleNamespace(hitl_ticket_ttl_minutes=-5)
        ticket = _create_ticket(client)

    expired = client.post(
        f"/api/hitl/tickets/{ticket['id']}/approve",
        json={"confirm": True},
        headers=ADMIN_HEADERS,
    )
    assert expired.status_code == 410

    row = client.get(f"/api/hitl/tickets/{ticket['id']}", headers=ADMIN_HEADERS).json()
    assert row["status"] == "expired"

    purge = client.post("/api/hitl/purge", headers=ADMIN_HEADERS)
    assert purge.status_code == 200
    assert "ticket" in purge.json()["message"]

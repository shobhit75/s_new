"""InsureCore rating, access control and claims lifecycle regression tests."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import make_rt, principal
from domains.insurecore.rating import RatingInputError, calculate_premium


def test_decimal_rating_is_deterministic_and_versioned():
    first = calculate_premium("HOME", 10_000_000, 100_000, 12, 20)
    second = calculate_premium("HOME", 10_000_000, 100_000, 12, 20)
    assert first == second
    assert first["premium_paise"] == 181_500
    assert first["rule_version"] == "insurecore-rating-2026.1"
    assert first["eligibility_signal"] == "quote_ready_for_human_review"


@pytest.mark.parametrize(
    "values",
    [
        ("UNKNOWN", 10_000, 0, 12, 10),
        ("HOME", 10_000, 10_000, 12, 10),
        ("HOME", 10_000, 0, 0, 10),
        ("HOME", 10_000, 0, 12, 101),
        ("HOME", True, 0, 12, 10),
    ],
)
def test_rating_rejects_invalid_inputs(values):
    with pytest.raises(RatingInputError):
        calculate_premium(*values)


def test_policyholder_record_ownership_is_enforced():
    rt = make_rt("insurecore")
    ctx = type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": "intruder", "role": "policyholder",
                           "idempotency_key": "ownership-check"})()
    with pytest.raises(Exception) as exc:
        rt.pack.tool_impls["get_policy"](ctx, {"policy_id": "POL-1001"})
    assert getattr(exc.value, "code", None) == "not_found"


def test_assessment_requires_evidence_and_settlement_is_at_most_once():
    rt = make_rt("insurecore")
    proposer = principal(rt, "claims_officer", user="claims-reviewer")
    approver = principal(rt, "underwriter", user="underwriter-1")
    finance = principal(rt, "finance_officer", user="finance-maker")
    finance_approver = principal(rt, "administrator", user="finance-approver")

    with pytest.raises(Exception) as exc:
        rt.pack.tool_impls["assess_claim"](
            type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": proposer.user_id,
                             "role": proposer.role, "idempotency_key": "no-evidence"})(),
            {"claim_id": "CLM-7002"},
        )
    assert getattr(exc.value, "code", None) == "evidence_required"

    evidence_ctx = type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": proposer.user_id,
                                    "role": proposer.role, "idempotency_key": "evidence"})()
    attached = rt.pack.tool_impls["attach_claim_evidence"](
        evidence_ctx,
        {"claim_id": "CLM-7002", "evidence_id": "EVD-9001", "doc_type": "photo",
         "storage_ref": "sandbox://insurecore/EVD-9001", "sha256": "a" * 64},
    )
    assert attached["status"] == "attached"

    assess_ctx = type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": proposer.user_id,
                                  "role": proposer.role, "idempotency_key": "assessment"})()
    assessed = rt.pack.tool_impls["assess_claim"](assess_ctx, {"claim_id": "CLM-7002"})
    assert assessed["status"] == "assessed" and assessed["recommended_settlement_paise"] > 0

    settlement_ctx = type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": finance_approver.user_id,
                                      "role": finance_approver.role, "idempotency_key": "settle-1"})()
    amount = assessed["recommended_settlement_paise"]
    first = rt.pack.tool_impls["approve_settlement"](
        settlement_ctx, {"claim_id": "CLM-7002", "amount_paise": amount}
    )
    assert first["status"] == "sandbox_approved"
    with pytest.raises(Exception) as duplicate:
        rt.pack.tool_impls["approve_settlement"](
            type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": "admin-2", "role": "administrator",
                             "idempotency_key": "settle-2"})(),
            {"claim_id": "CLM-7002", "amount_paise": amount},
        )
    assert getattr(duplicate.value, "code", None) == "already_settled"
    assert rt.store.entity_get("acme", "settlement", "STL-CLM-7002")["status"] == "sandbox_approved"



def test_expired_policy_renewal_does_not_backdate_coverage():
    rt = make_rt("insurecore")
    old_expiry = date.today() - timedelta(days=10)
    policy = rt.store.entity_get("acme", "policy", "POL-1001")
    policy["status"] = "expired"
    policy["expiry_date"] = old_expiry.isoformat()
    rt.store.entity_put("acme", "policy", "POL-1001", policy)

    ctx = type("Ctx", (), {
        "store": rt.store,
        "tenant_id": "acme",
        "user_id": "agent-1",
        "role": "insurance_agent",
        "idempotency_key": "renew-expired-policy",
    })()
    renewed = rt.pack.tool_impls["renew_policy"](
        ctx, {"policy_id": "POL-1001", "renewal_term_months": 12}
    )
    updated = rt.store.entity_get("acme", "policy", "POL-1001")
    assert renewed["status"] == "active"
    assert updated["effective_date"] == date.today().isoformat()
    assert updated["expiry_date"] > updated["effective_date"]

    claim_ctx = type("Ctx", (), {
        "store": rt.store,
        "tenant_id": "acme",
        "user_id": "policyholder-demo",
        "role": "policyholder",
        "idempotency_key": "claim-during-lapse",
    })()
    with pytest.raises(Exception) as exc:
        rt.pack.tool_impls["submit_claim"](
            claim_ctx,
            {"claim_id": "CLM-9010", "policy_id": "POL-1001",
             "incident_date": (date.today() - timedelta(days=5)).isoformat(),
             "claimed_paise": 150000, "loss_type": "fire"},
        )
    assert getattr(exc.value, "code", None) == "policy_not_eligible"

def test_claim_submission_checks_policy_dates_and_cover():
    rt = make_rt("insurecore")
    ctx = type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": "policyholder-demo",
                           "role": "policyholder", "idempotency_key": "claim-submit"})()
    good = rt.pack.tool_impls["submit_claim"](
        ctx,
        {"claim_id": "CLM-9001", "policy_id": "POL-1001", "incident_date": "2026-12-10",
         "claimed_paise": 150000, "loss_type": "fire"},
    )
    assert good["status"] == "submitted"
    with pytest.raises(Exception) as exc:
        rt.pack.tool_impls["submit_claim"](
            type("Ctx", (), {"store": rt.store, "tenant_id": "acme", "user_id": "policyholder-demo",
                             "role": "policyholder", "idempotency_key": "claim-submit-2"})(),
            {"claim_id": "CLM-9002", "policy_id": "POL-1001", "incident_date": "2025-12-10",
             "claimed_paise": 150000, "loss_type": "fire"},
        )
    assert getattr(exc.value, "code", None) == "policy_not_eligible"


def test_claims_analytics_flags_data_and_workflow_anomalies(monkeypatch):
    from fastapi.testclient import TestClient
    from domains.insurecore.analytics_api import create_app

    monkeypatch.setenv("APP_INSURECORE_ANALYTICS_TOKEN", "test-secret")
    client = TestClient(create_app())
    batch = {
        "claims": [
            {"claim_id": "CLM-8101", "status": "assessed", "claimed_paise": 10000,
             "recommended_settlement_paise": 8000, "settled_paise": 9000,
             "evidence_count": 1, "submitted_at": "2026-12-01T09:00:00Z",
             "assessed_at": "2026-12-01T21:00:00Z"},
            {"claim_id": "CLM-8101", "status": "under_review", "claimed_paise": 4000,
             "evidence_count": 0},
        ]
    }
    response = client.post("/v1/analytics/claims", json=batch, headers={"X-Analytics-Token": "test-secret"})
    assert response.status_code == 200
    body = response.json()
    assert body["claim_volume"] == 2
    assert body["average_submission_to_assessment_hours"] == 12.0
    codes = {item["code"] for item in body["risk_indicators"]}
    assert {"duplicate_claim_id", "evidence_missing_after_submission",
            "settlement_above_claim_or_assessment"} <= codes
    assert "no coverage" in body["decision_boundary"].lower()


def test_claims_analytics_requires_internal_token(monkeypatch):
    from fastapi.testclient import TestClient
    from domains.insurecore.analytics_api import create_app

    monkeypatch.setenv("APP_INSURECORE_ANALYTICS_TOKEN", "test-secret")
    client = TestClient(create_app())
    response = client.post("/v1/analytics/claims", json={"claims": []})
    assert response.status_code == 401


def test_claims_analytics_fails_closed_without_token(monkeypatch):
    from fastapi.testclient import TestClient
    from domains.insurecore.analytics_api import create_app

    monkeypatch.delenv("APP_INSURECORE_ANALYTICS_TOKEN", raising=False)
    client = TestClient(create_app())
    response = client.post("/v1/analytics/claims", json={"claims": []},
                           headers={"X-Analytics-Token": "anything"})
    assert response.status_code == 503


def test_nine_application_registry_order():
    from engine.domain import list_domains

    assert list_domains() == [
        "agentsphere", "logistics", "enterprisex", "tripsphere", "insurecore",
        "ecommerce", "hr", "healthcare", "legal",
    ]

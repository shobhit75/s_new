"""InsureCore policy and claims workflows on the shared approval/audit store.

Every write is called only after the shared human-approval gateway approves it.
All customer and financial records are synthetic. Settlement is a sandbox state transition,
not a real funds transfer.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from engine.store import new_id, utcnow
from engine.tools import ToolError

from domains.insurecore.rating import RatingInputError, calculate_premium

TENANTS = ["acme", "globex"]
SEED_POLICIES = {
    "POL-1001": {
        "policyholder_id": "policyholder-demo",
        "product_code": "HOME",
        "status": "active",
        "sum_insured_paise": 25000000,
        "deductible_paise": 100000,
        "premium_paise": 425000,
        "effective_date": "2026-01-01",
        "expiry_date": "2027-01-01",
        "coverage_types": ["fire", "burglary", "storm"],
        "exclusions": ["wear_and_tear", "intentional_loss"],
        "rule_version": "legacy-seed-v1",
        "risk_score": 20,
        "endorsements": [],
        "renewal_count": 0,
    },
    "POL-1002": {
        "policyholder_id": "policyholder-two",
        "product_code": "MOTOR",
        "status": "active",
        "sum_insured_paise": 12000000,
        "deductible_paise": 75000,
        "premium_paise": 270000,
        "effective_date": "2026-01-01",
        "expiry_date": "2027-01-01",
        "coverage_types": ["collision", "burglary"],
        "exclusions": ["wear_and_tear", "intentional_loss"],
        "rule_version": "legacy-seed-v1",
        "risk_score": 15,
        "endorsements": [],
        "renewal_count": 0,
    },
}
SEED_CLAIMS = {
    "CLM-7001": {
        "policy_id": "POL-1001",
        "policyholder_id": "policyholder-demo",
        "status": "assessed",
        "incident_date": "2026-10-25",
        "loss_type": "fire",
        "claimed_paise": 300000,
        "evidence": [{"evidence_id": "EVD-7001", "doc_type": "photo", "storage_ref": "sandbox://insurecore/EVD-7001"}],
        "recommended_settlement_paise": 200000,
        "appeal_id": None,
        "assessment_note": "Synthetic sample assessment; finance approval required.",
    },
    "CLM-7002": {
        "policy_id": "POL-1001",
        "policyholder_id": "policyholder-demo",
        "status": "submitted",
        "incident_date": "2026-11-14",
        "loss_type": "storm",
        "claimed_paise": 125000,
        "evidence": [],
        "recommended_settlement_paise": 0,
        "appeal_id": None,
        "assessment_note": "",
    },
}


def setup(store) -> None:
    store.entity_seed(TENANTS, "policy", SEED_POLICIES)
    store.entity_seed(TENANTS, "claim", SEED_CLAIMS)


def _error(code: str, message: str) -> None:
    raise ToolError(code, message)


def _date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        _error("invalid_date", f"{field} must be an ISO date")
    raise AssertionError("unreachable")


def _policy(ctx, policy_id: str) -> dict:
    record = ctx.store.entity_get(ctx.tenant_id, "policy", policy_id)
    if not record:
        _error("not_found", "policy not found")
    if ctx.role == "policyholder" and record["policyholder_id"] != ctx.user_id:
        _error("not_found", "policy not found")
    return record


def _claim(ctx, claim_id: str) -> dict:
    record = ctx.store.entity_get(ctx.tenant_id, "claim", claim_id)
    if not record:
        _error("not_found", "claim not found")
    if ctx.role == "policyholder" and record["policyholder_id"] != ctx.user_id:
        _error("not_found", "claim not found")
    return record


def _action(ctx, tool: str, args: dict, result: dict) -> str:
    action_id = "act-" + (ctx.idempotency_key or new_id())
    return ctx.store.record_action(ctx.tenant_id, tool, args, result, ctx.user_id, action_id=action_id)


def _public_policy(policy_id: str, p: dict) -> dict:
    return {
        "policy_id": policy_id,
        "policyholder_id": p["policyholder_id"],
        "product_code": p["product_code"],
        "status": p["status"],
        "sum_insured_paise": p["sum_insured_paise"],
        "deductible_paise": p["deductible_paise"],
        "premium_paise": p["premium_paise"],
        "effective_date": p["effective_date"],
        "expiry_date": p["expiry_date"],
    }


def calculate_premium_tool(ctx, args: dict) -> dict:
    try:
        result = calculate_premium(
            args["product_code"], args["sum_insured_paise"], args["deductible_paise"],
            args["term_months"], args["risk_score"]
        )
        # The domain tool contract intentionally exposes only its declared fields.
        return {key: result[key] for key in (
            "product_code", "sum_insured_paise", "deductible_paise", "term_months",
            "premium_paise", "rule_version", "eligibility_signal", "note"
        )}
    except RatingInputError as exc:
        _error("invalid_rating_input", str(exc))
    raise AssertionError("unreachable")


def get_policy(ctx, args: dict) -> dict:
    return _public_policy(args["policy_id"], _policy(ctx, args["policy_id"]))


def get_claim_status(ctx, args: dict) -> dict:
    c = _claim(ctx, args["claim_id"])
    return {
        "claim_id": args["claim_id"],
        "policy_id": c["policy_id"],
        "status": c["status"],
        "claimed_paise": c["claimed_paise"],
        "recommended_settlement_paise": c["recommended_settlement_paise"],
        "evidence_count": len(c.get("evidence", [])),
        "incident_date": c["incident_date"],
    }


def list_claims(ctx, args: dict) -> dict:
    rows = ctx.store.query(
        "SELECT id, data FROM domain_entities WHERE tenant_id=? AND etype='claim' ORDER BY id LIMIT 100",
        (ctx.tenant_id,),
    )
    claims = []
    for row in rows:
        c = __import__("json").loads(row["data"])
        claims.append({
            "claim_id": row["id"],
            "policy_id": c["policy_id"],
            "status": c["status"],
            "claimed_paise": c["claimed_paise"],
            "evidence_count": len(c.get("evidence", [])),
        })
    return {"claims": claims}


def issue_policy(ctx, args: dict) -> dict:
    effective = _date(args["effective_date"], "effective_date")
    expiry = _date(args["expiry_date"], "expiry_date")
    if expiry <= effective:
        _error("invalid_policy_period", "expiry_date must be after effective_date")
    risk_score = args.get("risk_score", 20)
    try:
        rating = calculate_premium(
            args["product_code"], args["sum_insured_paise"], args["deductible_paise"], 12, risk_score
        )
    except RatingInputError as exc:
        _error("invalid_rating_input", str(exc))
    if rating["eligibility_signal"] == "refer_for_underwriter_review" and ctx.role not in {"underwriter", "administrator"}:
        _error("underwriter_review_required", "a high-risk quote requires an underwriter approver")
    policy_id = args["policy_id"]
    with ctx.store.tx():
        if ctx.store.entity_get(ctx.tenant_id, "policy", policy_id):
            _error("duplicate_policy", "policy id already exists")
        policy = {
            "policyholder_id": args["policyholder_id"],
            "product_code": args["product_code"],
            "status": "active",
            "sum_insured_paise": args["sum_insured_paise"],
            "deductible_paise": args["deductible_paise"],
            "premium_paise": rating["premium_paise"],
            "effective_date": args["effective_date"],
            "expiry_date": args["expiry_date"],
            "coverage_types": {
                "HOME": ["fire", "burglary", "storm"],
                "MOTOR": ["collision", "burglary"],
                "HEALTH": ["medical"],
                "TRAVEL": ["travel"],
                "CYBER": ["cyber"],
            }[args["product_code"]],
            "exclusions": ["wear_and_tear", "intentional_loss"],
            "rule_version": rating["rule_version"],
            "risk_score": risk_score,
            "endorsements": [],
            "renewal_count": 0,
        }
        ctx.store.entity_put(ctx.tenant_id, "policy", policy_id, policy)
        result = {"policy_id": policy_id, "status": "active", "premium_paise": rating["premium_paise"]}
        action_id = _action(ctx, "issue_policy", args, result)
    return {**result, "action_id": action_id}


def renew_policy(ctx, args: dict) -> dict:
    months = args["renewal_term_months"]
    if not 1 <= months <= 36:
        _error("invalid_renewal_term", "renewal term must be 1 to 36 months")
    with ctx.store.tx():
        policy = _policy(ctx, args["policy_id"])
        if policy["status"] not in {"active", "expired"}:
            _error("policy_not_renewable", "policy is not in a renewable state")
        old_end = _date(policy["expiry_date"], "expiry_date")
        renewal_start = max(date.today(), old_end)
        # An expired policy must not remain eligible during the lapse between
        # its original expiry and a later renewal. Start the renewed period
        # today when the old term has already ended.
        if renewal_start > old_end:
            policy["effective_date"] = renewal_start.isoformat()
        month0 = renewal_start.month - 1 + months
        year = renewal_start.year + month0 // 12
        month = month0 % 12 + 1
        import calendar
        day = min(renewal_start.day, calendar.monthrange(year, month)[1])
        new_end = date(year, month, day)
        policy["status"] = "active"
        policy["expiry_date"] = new_end.isoformat()
        policy["renewal_count"] = int(policy.get("renewal_count", 0)) + 1
        ctx.store.entity_put(ctx.tenant_id, "policy", args["policy_id"], policy)
        result = {"policy_id": args["policy_id"], "status": "active", "expiry_date": policy["expiry_date"]}
        action_id = _action(ctx, "renew_policy", args, result)
    return {**result, "action_id": action_id}


def endorse_policy(ctx, args: dict) -> dict:
    note = args["change_note"].strip()
    if len(note) < 8:
        _error("invalid_endorsement", "change note must contain at least 8 characters")
    with ctx.store.tx():
        policy = _policy(ctx, args["policy_id"])
        if policy["status"] != "active":
            _error("policy_not_active", "only active policies can be endorsed")
        endorsements = policy.setdefault("endorsements", [])
        if any(x["endorsement_id"] == args["endorsement_id"] for x in endorsements):
            _error("duplicate_endorsement", "endorsement id already exists")
        endorsements.append({
            "endorsement_id": args["endorsement_id"],
            "status": "recorded",
            "change_note": note,
            "recorded_at": utcnow(),
        })
        ctx.store.entity_put(ctx.tenant_id, "policy", args["policy_id"], policy)
        result = {"policy_id": args["policy_id"], "endorsement_id": args["endorsement_id"], "status": "recorded"}
        action_id = _action(ctx, "endorse_policy", args, result)
    return {**result, "action_id": action_id}


def submit_claim(ctx, args: dict) -> dict:
    with ctx.store.tx():
        if ctx.store.entity_get(ctx.tenant_id, "claim", args["claim_id"]):
            _error("duplicate_claim", "claim id already exists")
        policy = _policy(ctx, args["policy_id"])
        incident = _date(args["incident_date"], "incident_date")
        start, end = _date(policy["effective_date"], "effective_date"), _date(policy["expiry_date"], "expiry_date")
        if not (start <= incident <= end) or policy["status"] != "active":
            _error("policy_not_eligible", "incident date is outside the active policy period")
        if args["loss_type"] in policy.get("exclusions", []):
            _error("excluded_loss", "loss type is excluded by the policy")
        if args["loss_type"] not in policy.get("coverage_types", []):
            _error("coverage_not_found", "loss type is not listed in this policy's coverage")
        if args["claimed_paise"] > policy["sum_insured_paise"]:
            _error("claim_exceeds_coverage", "claim amount exceeds the policy sum insured")
        if ctx.role == "policyholder" and ctx.user_id != policy["policyholder_id"]:
            _error("not_found", "policy not found")
        claim = {
            "policy_id": args["policy_id"],
            "policyholder_id": policy["policyholder_id"],
            "status": "submitted",
            "incident_date": args["incident_date"],
            "loss_type": args["loss_type"],
            "claimed_paise": args["claimed_paise"],
            "evidence": [],
            "recommended_settlement_paise": 0,
            "appeal_id": None,
            "assessment_note": "",
        }
        ctx.store.entity_put(ctx.tenant_id, "claim", args["claim_id"], claim)
        result = {"claim_id": args["claim_id"], "policy_id": args["policy_id"], "status": "submitted"}
        action_id = _action(ctx, "submit_claim", args, result)
    return {**result, "action_id": action_id}


def attach_claim_evidence(ctx, args: dict) -> dict:
    if not args["storage_ref"].startswith("sandbox://"):
        _error("sandbox_storage_only", "only synthetic sandbox storage references are accepted")
    if len(args["sha256"]) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in args["sha256"]):
        _error("invalid_checksum", "sha256 must be a 64-character hex digest")
    with ctx.store.tx():
        claim = _claim(ctx, args["claim_id"])
        if claim["status"] not in {"submitted", "under_review"}:
            _error("claim_evidence_closed", "evidence can only be attached before assessment")
        if any(e["evidence_id"] == args["evidence_id"] for e in claim.get("evidence", [])):
            _error("duplicate_evidence", "evidence id already exists")
        evidence = {
            "evidence_id": args["evidence_id"],
            "doc_type": args["doc_type"],
            "storage_ref": args["storage_ref"],
            "sha256": args["sha256"].lower(),
            "uploaded_by": ctx.user_id,
            "created_at": utcnow(),
        }
        claim.setdefault("evidence", []).append(evidence)
        ctx.store.entity_put(ctx.tenant_id, "claim", args["claim_id"], claim)
        ctx.store.entity_put(ctx.tenant_id, "evidence", args["evidence_id"], {
            "claim_id": args["claim_id"], **evidence
        })
        result = {"evidence_id": args["evidence_id"], "claim_id": args["claim_id"], "status": "attached"}
        action_id = _action(ctx, "attach_claim_evidence", args, result)
    return {**result, "action_id": action_id}


def assess_claim(ctx, args: dict) -> dict:
    with ctx.store.tx():
        claim = _claim(ctx, args["claim_id"])
        if claim["status"] not in {"submitted", "under_review"}:
            _error("claim_not_assessable", "claim must be submitted and unpaid before assessment")
        if not claim.get("evidence"):
            _error("evidence_required", "at least one evidence record is required before assessment")
        policy = _policy(ctx, claim["policy_id"])
        net_limit = max(0, policy["sum_insured_paise"] - policy["deductible_paise"])
        recommendation = min(claim["claimed_paise"], net_limit)
        claim["status"] = "assessed"
        claim["recommended_settlement_paise"] = recommendation
        claim["assessment_note"] = "Calculated recommendation; subject to finance approval."
        ctx.store.entity_put(ctx.tenant_id, "claim", args["claim_id"], claim)
        result = {
            "claim_id": args["claim_id"],
            "status": "assessed",
            "recommended_settlement_paise": recommendation,
        }
        action_id = _action(ctx, "assess_claim", args, result)
    return {**result, "action_id": action_id}


def appeal_claim(ctx, args: dict) -> dict:
    with ctx.store.tx():
        claim = _claim(ctx, args["claim_id"])
        if claim["status"] not in {"assessed", "rejected"}:
            _error("claim_not_appealable", "only assessed or rejected claims can be appealed")
        if claim.get("appeal_id"):
            _error("duplicate_appeal", "an appeal has already been filed for this claim")
        if ctx.store.entity_get(ctx.tenant_id, "appeal", args["appeal_id"]):
            _error("duplicate_appeal", "appeal id already exists")
        appeal = {
            "claim_id": args["claim_id"],
            "policyholder_id": claim["policyholder_id"],
            "status": "submitted",
            "reason": args["reason"].strip(),
            "created_at": utcnow(),
        }
        ctx.store.entity_put(ctx.tenant_id, "appeal", args["appeal_id"], appeal)
        claim["appeal_id"] = args["appeal_id"]
        ctx.store.entity_put(ctx.tenant_id, "claim", args["claim_id"], claim)
        result = {"appeal_id": args["appeal_id"], "claim_id": args["claim_id"], "status": "submitted"}
        action_id = _action(ctx, "appeal_claim", args, result)
    return {**result, "action_id": action_id}


def approve_settlement(ctx, args: dict) -> dict:
    if ctx.role not in {"finance_officer", "administrator"}:
        _error("finance_approval_required", "only finance officers or administrators can authorize settlement")
    settlement_id = "STL-" + args["claim_id"]
    with ctx.store.tx():
        existing = ctx.store.entity_get(ctx.tenant_id, "settlement", settlement_id)
        if existing:
            _error("already_settled", "a settlement record already exists; duplicate payment is blocked")
        claim = _claim(ctx, args["claim_id"])
        if claim["status"] != "assessed":
            _error("claim_not_settleable", "only assessed claims can be settled")
        amount = args["amount_paise"]
        if amount > claim["recommended_settlement_paise"] or amount > claim["claimed_paise"]:
            _error("settlement_exceeds_assessment", "settlement exceeds the assessed or claimed amount")
        if amount <= 0:
            _error("invalid_settlement_amount", "settlement must be positive")
        settlement = {
            "claim_id": args["claim_id"],
            "amount_paise": amount,
            "status": "sandbox_approved",
            "created_at": utcnow(),
            "provider_reference": "SANDBOX-" + args["claim_id"],
        }
        ctx.store.entity_put(ctx.tenant_id, "settlement", settlement_id, settlement)
        claim["status"] = "settled"
        ctx.store.entity_put(ctx.tenant_id, "claim", args["claim_id"], claim)
        result = {
            "settlement_id": settlement_id,
            "claim_id": args["claim_id"],
            "amount_paise": amount,
            "status": "sandbox_approved",
        }
        action_id = _action(ctx, "approve_settlement", args, result)
    return {**result, "action_id": action_id}


def get_settlement(ctx, args: dict) -> dict:
    row = ctx.store.entity_get(ctx.tenant_id, "settlement", args["settlement_id"])
    if not row:
        _error("not_found", "settlement not found")
    return {
        "settlement_id": args["settlement_id"],
        "claim_id": row["claim_id"],
        "amount_paise": row["amount_paise"],
        "status": row["status"],
    }


def void_issued_policy(ctx, args: dict, result: dict) -> dict:
    with ctx.store.tx():
        policy = ctx.store.entity_get(ctx.tenant_id, "policy", result["policy_id"])
        if policy and policy.get("status") == "active" and ctx.store.cancel_action(ctx.tenant_id, result["action_id"]):
            policy["status"] = "cancelled"
            ctx.store.entity_put(ctx.tenant_id, "policy", result["policy_id"], policy)
            return {"cancelled": True}
    return {"cancelled": False}


def reverse_sandbox_settlement(ctx, args: dict, result: dict) -> dict:
    with ctx.store.tx():
        settlement = ctx.store.entity_get(ctx.tenant_id, "settlement", result["settlement_id"])
        claim = ctx.store.entity_get(ctx.tenant_id, "claim", result["claim_id"])
        if not settlement or settlement["status"] != "sandbox_approved":
            return {"reversed": False}
        settlement["status"] = "sandbox_reversed"
        settlement["reversed_at"] = utcnow()
        ctx.store.entity_put(ctx.tenant_id, "settlement", result["settlement_id"], settlement)
        if claim and claim["status"] == "settled":
            claim["status"] = "settlement_reversed"
            ctx.store.entity_put(ctx.tenant_id, "claim", result["claim_id"], claim)
        ctx.store.cancel_action(ctx.tenant_id, result["action_id"])
        return {"reversed": True, "settlement_id": result["settlement_id"]}


TOOLS = {
    "calculate_premium": calculate_premium_tool,
    "get_policy": get_policy,
    "get_claim_status": get_claim_status,
    "list_claims": list_claims,
    "issue_policy": issue_policy,
    "renew_policy": renew_policy,
    "endorse_policy": endorse_policy,
    "submit_claim": submit_claim,
    "attach_claim_evidence": attach_claim_evidence,
    "assess_claim": assess_claim,
    "appeal_claim": appeal_claim,
    "approve_settlement": approve_settlement,
    "get_settlement": get_settlement,
}
COMPENSATORS = {
    "issue_policy": void_issued_policy,
    "approve_settlement": reverse_sandbox_settlement,
}


def ai_logic(question: str, evidence: list[dict]) -> dict:
    """Keep computed facts separate from generated explanations."""
    deductible = [e["attrs"] for e in evidence if e.get("attrs", {}).get("metric") == "standard deductible"]
    limits = [e["attrs"] for e in evidence if e.get("attrs", {}).get("metric") == "coverage limit"]
    verified = []
    for d in deductible:
        for lim in limits:
            if d["subject"] == lim["subject"]:
                verified.append(
                    f"{d['subject']}: indicative net limit after deductible = {max(0, lim['n'] - d['n'])} INR"
                )
    return {"verified": verified}

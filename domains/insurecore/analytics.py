"""Pure claim analytics. Indicators support investigation; they do not decide coverage or underwriting."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from statistics import mean


def analyze_claims(claims: list[dict]) -> dict:
    """Summarize bounded synthetic claim events and flag data/workflow anomalies."""
    by_status = Counter()
    claimed_total = 0
    settled_total = 0
    cycle_hours: list[float] = []
    findings: dict[str, set[str]] = defaultdict(set)
    seen: set[str] = set()

    for claim in claims:
        claim_id = claim["claim_id"]
        if claim_id in seen:
            findings["duplicate_claim_id"].add(claim_id)
        seen.add(claim_id)
        status = claim["status"]
        by_status[status] += 1
        claimed = claim["claimed_paise"]
        settled = claim.get("settled_paise", 0)
        recommended = claim.get("recommended_settlement_paise", 0)
        claimed_total += claimed
        settled_total += settled

        if status in {"under_review", "assessed", "settled"} and claim.get("evidence_count", 0) == 0:
            findings["evidence_missing_after_submission"].add(claim_id)
        if settled > claimed or settled > recommended:
            findings["settlement_above_claim_or_assessment"].add(claim_id)

        submitted = claim.get("submitted_at")
        assessed = claim.get("assessed_at")
        if submitted and assessed:
            delta = (assessed - submitted).total_seconds() / 3600
            if delta < 0:
                findings["invalid_event_chronology"].add(claim_id)
            else:
                cycle_hours.append(delta)

    indicators = [
        {"code": code, "count": len(ids), "claim_ids": sorted(ids)}
        for code, ids in sorted(findings.items())
    ]
    return {
        "claim_volume": len(claims),
        "by_status": dict(sorted(by_status.items())),
        "total_claimed_paise": claimed_total,
        "total_settled_paise": settled_total,
        "average_submission_to_assessment_hours": round(mean(cycle_hours), 2) if cycle_hours else None,
        "risk_indicators": indicators,
        "decision_boundary": "Indicators are for human review only; no coverage, fraud, underwriting or payment decision is made.",
    }

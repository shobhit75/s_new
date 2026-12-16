"""Versioned indicative premium calculation using Decimal and integer paise.

The result is a quote estimate only. It never makes or records an underwriting decision.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

RULE_VERSION = "insurecore-rating-2026.1"
BASE_RATE_BPS = {
    "HOME": 165,
    "MOTOR": 225,
    "HEALTH": 310,
    "TRAVEL": 90,
    "CYBER": 275,
}


class RatingInputError(ValueError):
    pass


def calculate_premium(
    product_code: str,
    sum_insured_paise: int,
    deductible_paise: int,
    term_months: int,
    risk_score: int,
) -> dict:
    """Return a reproducible estimate; all money values are integer paise."""
    if product_code not in BASE_RATE_BPS:
        raise RatingInputError("unsupported_product")
    for name, value in (
        ("sum_insured_paise", sum_insured_paise),
        ("deductible_paise", deductible_paise),
        ("term_months", term_months),
        ("risk_score", risk_score),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise RatingInputError(f"{name}_must_be_integer")
    if sum_insured_paise <= 0:
        raise RatingInputError("sum_insured_must_be_positive")
    if deductible_paise < 0 or deductible_paise >= sum_insured_paise:
        raise RatingInputError("deductible_out_of_range")
    if not 1 <= term_months <= 36:
        raise RatingInputError("term_out_of_range")
    if not 0 <= risk_score <= 100:
        raise RatingInputError("risk_score_out_of_range")

    rate = Decimal(BASE_RATE_BPS[product_code]) / Decimal(10000)
    risk_multiplier = Decimal(1) + (Decimal(risk_score) / Decimal(200))
    term_fraction = Decimal(term_months) / Decimal(12)
    raw = Decimal(sum_insured_paise) * rate * risk_multiplier * term_fraction
    premium = int(raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "product_code": product_code,
        "sum_insured_paise": sum_insured_paise,
        "deductible_paise": deductible_paise,
        "term_months": term_months,
        "premium_paise": premium,
        "rate_bps": BASE_RATE_BPS[product_code],
        "rule_version": RULE_VERSION,
        "risk_score": risk_score,
        "eligibility_signal": "refer_for_underwriter_review" if risk_score >= 70 else "quote_ready_for_human_review",
        "note": "Indicative estimate only; subject to policy wording and human underwriting review.",
    }

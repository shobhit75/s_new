"""Internal FastAPI claims analytics service for synthetic InsureCore data."""
from __future__ import annotations

import os
import secrets
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .analytics import analyze_claims


class ClaimEvent(BaseModel):
    claim_id: str = Field(min_length=5, max_length=32, pattern=r"^CLM-[A-Za-z0-9-]{1,27}$")
    status: Literal["submitted", "under_review", "assessed", "settled", "rejected"]
    claimed_paise: int = Field(ge=0, le=100_000_000_000)
    evidence_count: int = Field(default=0, ge=0, le=1000)
    recommended_settlement_paise: int = Field(default=0, ge=0, le=100_000_000_000)
    settled_paise: int = Field(default=0, ge=0, le=100_000_000_000)
    submitted_at: datetime | None = None
    assessed_at: datetime | None = None


class ClaimsBatch(BaseModel):
    claims: list[ClaimEvent] = Field(default_factory=list, max_length=5000)


def create_app() -> FastAPI:
    app = FastAPI(title="InsureCore Claims Analytics", version="1.0.0")

    @app.get("/healthz", tags=["health"])
    def health():
        return {"status": "ok"}

    @app.get("/readyz", tags=["health"])
    def ready():
        return {"status": "ready", "auth_configured": bool(os.getenv("APP_INSURECORE_ANALYTICS_TOKEN", ""))}

    @app.post("/v1/analytics/claims", tags=["claims analytics"])
    def claims_analytics(batch: ClaimsBatch, x_analytics_token: str | None = Header(default=None)):
        expected = os.getenv("APP_INSURECORE_ANALYTICS_TOKEN", "")
        if not expected:
            raise HTTPException(503, "analytics_auth_not_configured")
        if not x_analytics_token or not secrets.compare_digest(x_analytics_token, expected):
            raise HTTPException(401, "invalid_analytics_token")
        return analyze_claims([claim.model_dump() for claim in batch.claims])

    return app


app = create_app()

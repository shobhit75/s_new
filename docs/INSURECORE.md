# InsureCore — Project 12

InsureCore is application 5 in the nine-app shell. It upgrades the former `domains/insurance` claims demo into a policy, underwriting and claims-management domain pack. The scope follows the supplied Project 12 handbook and uses synthetic records only.

## Roles

| Role | Intended responsibility |
|---|---|
| `policyholder` | Request indicative quotes, read owned policies and claims, submit claims and appeals |
| `insurance_agent` | Prepare indicative quotes and propose policy issue or renewal |
| `underwriter` | Review risk referrals, endorsements and policy eligibility |
| `claims_officer` | Review claims, evidence and non-binding assessments |
| `finance_officer` | Propose and authorize sandbox settlement under the approval gateway |
| `administrator` | Administrative, audit and approval oversight |

Role scopes are declared in `domains/insurecore/domain.yaml`. In addition to the six Project 12 business roles, the pack defines a supplemental `compliance_auditor` persona with read-only document, audit and operations access for least-privilege review in the shared engine. Policyholder reads are record-owner checked in the domain logic. Write operations use the shared human-approval gateway and audit trail.

## Business workflow

1. Calculate an indicative premium with the versioned Decimal rule in `rating.py`. Money is represented in integer paise; the result is an estimate, not an underwriting decision.
2. Issue, renew or endorse a policy through approval-gated actions.
3. Submit a claim only when its incident date falls inside an active policy period, the loss type is covered and not excluded, and the amount does not exceed the sum insured.
4. Attach evidence metadata using a synthetic `sandbox://` reference. Real document upload is not enabled.
5. Assess only claims with evidence. The calculation produces a recommendation, not an approval.
6. Record an appeal for an assessed or rejected claim.
7. Permit at most one sandbox settlement per claim. The deterministic settlement key and transactional state check prevent duplicate settlement in the shared store.

## Analytics service

`domains/insurecore/analytics.py` calculates claim volume, status distribution, aggregate claimed/settled amounts, mean submission-to-assessment time and data-quality/workflow indicators (duplicate IDs, missing evidence after review begins, settlement above the claim/assessment, and invalid event chronology).

Run the internal FastAPI service:

```bash
APP_INSURECORE_ANALYTICS_TOKEN=<secret> uvicorn domains.insurecore.analytics_api:app --host 0.0.0.0 --port 8001
```

- `GET /healthz` — liveness
- `GET /readyz` — readiness and whether the access token is configured
- `POST /v1/analytics/claims` — bounded batch (maximum 5,000 events); requires `X-Analytics-Token`

Analytics provides investigation indicators only. It does not determine coverage, fraud, underwriting or payment.

## Engineering layout

- `domain.yaml` — roles, entities, tool schemas, authorization, synthetic-data specification
- `logic.py` — policy and claims state transitions, owner checks, idempotent settlement key and compensators
- `rating.py` — versioned Decimal rating calculation
- `analytics.py` / `analytics_api.py` — bounded claims analytics and internal FastAPI service
- `data/` — generated synthetic records, security canaries, golden evaluation cases and manifest
- `tests/test_insurecore.py` — rating, invalid-input, access-boundary, claims lifecycle and analytics tests

Quick validation:

```bash
make test-domain DOMAIN=insurecore
make eval DOMAIN=insurecore
make demo-ui DOMAIN=insurecore
python scripts/export_contracts.py insurecore
```

## Handbook assessment status

| # | Assessment | Status in this branch |
|---:|---|---|
| 01 | Insurance frontend | Shared Streamlit shell; dedicated Next.js portals for each business role remain pending. |
| 02 | Insurance backend APIs | Shared FastAPI tool API provides the implemented policy and claim operations. A distinct Express REST business API remains pending. |
| 03 | Insurance database | Shared tenant-scoped SQLite store and transactions; PostgreSQL system-of-record adapter and insurer migrations remain pending. |
| 04 | Insurance access security | Server-side scopes, policyholder record ownership and approval-gated writes are implemented; production identity, refresh/revocation and real document permissions remain pending. |
| 05 | Python premium and eligibility engine | Decimal-based, versioned indicative premium and server-side policy period/coverage/exclusion checks implemented. |
| 06 | FastAPI claims analytics | Separate token-protected FastAPI analytics service implemented; deployment as its own container and operational dashboards remain pending. |
| 07 | Claims workflow engine | Submission, evidence, assessment, appeal, settlement and compensation path implemented. |
| 08 | Insurance integrations | Synthetic evidence references only; real object storage, identity verification, payment and email/SMS sandbox adapters remain pending. |
| 09 | Docker insurance stack | Shared Docker baseline exists; dedicated InsureCore PostgreSQL/Redis/worker topology remains pending. |
| 10 | Git change governance | Feature branch and PR workflow used; protected branch/rating-rule approval policies need repository configuration. |
| 11 | Insurance CI/CD | InsureCore added to the shared tests/evaluation and deck matrices; run evidence is pending. |
| 12 | Claims and policy testing | Domain tests cover pricing, validation, ownership, policy eligibility, evidence requirement, at-most-once settlement and analytics indicators. Concurrency stress tests remain pending. |
| 13 | Insurance API documentation | Shared contract export can generate OpenAPI and MCP tool schemas; Postman collection and committed generated snapshots remain pending. |
| 14 | Insurance deployment | InsureCore is not deployed; HTTPS, secure document storage, encrypted backups and restore drills remain pending. |
| 15 | Insurance incident simulation | Regression coverage for duplicate settlement and failed evidence/eligibility paths; a full RCA incident exercise remains pending. |

## Data and safety boundary

All policyholders, products, policies, claims and evidence are synthetic. A settlement is a sandbox state transition; it does not transfer money. Premium rates are illustrative engineering fixtures, not actuarial or legal guidance. The project is an educational assessment baseline, not a certification of insurance, privacy or regulatory compliance.

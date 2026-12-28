# Live RCA Benchmark Report

> **PILOT -- NOT RELEASE ELIGIBLE**  
> n=20 -- release gate requires n>=50

| Field | Value |
|:---|:---|
| Run ID | `89df4fa4` |
| Timestamp (UTC) | 2026-12-19T14:23:40.469284+00:00 |
| Provider | gemini |
| Model | gemini-2.5-flash |
| Temperature | 0.0 |
| LLM judge | disabled |
| Git SHA | `1af956f` |
| Dataset hash | `5830153d49534b2a` |
| Live | Yes |
| Tokens (in/out) | 22093 / 6833 |
| Est. cost (USD) | $0.000000 |
| Peer-reviewed scenarios | 0/20 |
| Release eligible | **No** -- pilot only |

## Results

**Strict mechanism accuracy: 35.0%** (7/20 passed)  
95% CI (Wilson): 18.1% -- 56.7%  
Hallucination rate: 0.0%  
Mean evidence grounding: 0.99

| ID | Title | Cause Summary | Components | Mechanisms | Halluc. | Ground | Judge | Result |
|:--|:--|:--|:--|:--|:--|:--|:--|:--|
| 1 | payment-service high error rate -- 503... | Database connection pool exhaustion caused by an unopti... | connection pool, database | exhaustion | None | 1.00 | - | PASS |
| 2 | payment-service memory leak causing OO... | Memory leak caused by an event listener leak introduced... | listener, EventEmitter | leak, accumulation | None | 1.00 | - | PASS |
| 3 | auth-service JWT validation latency sp... | Simultaneous expiration of JWKS cache keys caused a cac... | JWKS, cache | stampede, simultaneous expiration, concurrent refresh | None | 1.00 | - | PASS |
| 4 | auth-service complete outage -- miscon... | The automated certificate rotation job issued a certifi... | certificate, SAN | NONE | None | 1.00 | - | FAIL |
| 5 | notification-service queue backlog -- ... | The Helm chart upgrade deployed at 2026-08-20T08:00:00Z... | worker, worker count | misconfigured | None | 1.00 | - | PASS |
| 6 | notification-service Slack webhook rat... | The notification-service is missing exponential backoff... | Slack, rate limit | 429 | None | 1.00 | - | PASS |
| 7 | api-gateway 502 cascade -- upstream co... | The payment-service rollout v2.5.0 introduced a misconf... | readiness probe, probe | 404 | None | 0.95 | - | PASS |
| 8 | api-gateway TLS 1.0 deprecation breaki... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 9 | payment-service duplicate charge bug a... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 10 | auth-service token refresh race condit... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 11 | search-service latency spike -- single... | Catastrophic backtracking caused by a regular expressio... | regex | backtracking | None | 1.00 | - | PASS |
| 12 | inventory-service order failures durin... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 13 | billing-service checkout latency and t... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 14 | order-service event processing stalled... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 15 | recommendation-service cache writes fa... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 16 | user-service intermittent internal loo... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 17 | metrics-service ingestion stopped acce... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 18 | content-service serving stale pages af... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 19 | ingress rejecting file uploads... |  | NONE | NONE | None | 0.00 | - | ERROR |
| 20 | analytics-service query timeouts durin... |  | NONE | NONE | None | 0.00 | - | ERROR |

## Scoring Methodology

Scoring uses a **deterministic mechanism rubric** per scenario as the
primary metric. **Keyword/substring overlap alone is NOT sufficient** for a PASS.
A case PASSES only when ALL of the following hold:

1. At least one `primary_component` appears in `cause_summary` or `confidence_rationale`.
2. At least one `causal_mechanism` appears in `cause_summary` or `confidence_rationale`.
3. No `hallucination_check` term dominates the first 120 chars of `cause_summary`.

Distinct secondary metrics reported (docs/evaluation-methodology.md §2):

- **Evidence grounding score** — deterministic: mean fraction of each cited
  `EvidenceItem` excerpt's tokens that actually appear in `raw_evidence`.
  An uncited or fabricated excerpt lowers this score; the answer key is never
  part of the grounding corpus.
- **Hallucination rate** — fraction of scored cases whose lead sentence names a
  known-wrong component.
- **95% confidence interval** — Wilson score interval on strict mechanism accuracy
  (appropriate for small n and extreme proportions).
- **Secondary LLM judge** — advisory only, NON-GATING. Returns a structured
  verdict with citations that must be copied verbatim from `raw_evidence`; we
  record whether those citations were grounded. It never changes PASS/FAIL.

## Release Gate Status

> WARNING: NOT RELEASE ELIGIBLE -- pilot run (n=20).
> Release gate requires ALL of: n>=50 independently authored & stratified cases, strict mechanism accuracy >= 80%, and every scenario human peer-reviewed (docs/evaluation-methodology.md S2).

Unmet release-gate conditions:
- n=20 < release gate n>=50
- strict mechanism accuracy 35.0% < 80% floor
- only 0/20 scenarios human peer-reviewed (machine-authored != peer-reviewed)

This number MUST NOT be reported as the same metric as Orchestration Certification
(which uses mocked LLM boundaries and validates state-machine wiring,
not LLM diagnostic accuracy).
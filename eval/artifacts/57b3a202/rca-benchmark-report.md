# Live RCA Benchmark Report

> **PILOT -- NOT RELEASE ELIGIBLE -- SUBSET RERUN (not a full benchmark)**  
> n=12 -- release gate requires n>=50

| Field | Value |
|:---|:---|
| Run ID | `57b3a202` |
| Timestamp (UTC) | 2026-12-22T17:04:37.867595+00:00 |
| Provider | gemini |
| Model | gemini-2.5-flash |
| Temperature | 0.0 |
| LLM judge | disabled |
| Git SHA | `1af956f` |
| Dataset hash | `b5493dff5e19d805` |
| Live | Yes |
| Tokens (in/out) | 40310 / 12161 |
| Est. cost (USD) | $0.000000 |
| Peer-reviewed scenarios | 0/12 |
| Release eligible | **No** -- pilot only |

## Results

**Strict mechanism accuracy: 83.3%** (10/12 passed)  
95% CI (Wilson): 55.2% -- 95.3%  
Hallucination rate: 0.0%  
Mean evidence grounding: 0.98  
Rate-limited scenarios: 0/12  
Retries: 0

| ID | Title | Cause Summary | Components | Mechanisms | Halluc. | Ground | Judge | Retries | Result |
|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|
| 8 | api-gateway TLS 1.0 deprecation breaki... | Enterprise B2B clients are experiencing complete API fa... | TLS, TLS 1.0 | disabled | None | 1.00 | - | 0 | PASS |
| 9 | payment-service duplicate charge bug a... | Upstream payment processor latency caused timeouts and ... | idempotency key, idempotency | TTL, short TTL | None | 1.00 | - | 0 | PASS |
| 10 | auth-service token refresh race condit... | Concurrent token refresh requests introduced in mobile ... | token refresh, refresh token | race condition, race, concurrent | None | 0.93 | - | 0 | PASS |
| 12 | inventory-service order failures durin... | Database deadlocks occurring during multi-SKU cart rese... | NONE | deadlock | None | 0.88 | - | 0 | FAIL |
| 13 | billing-service checkout latency and t... | Payment provider (Stripe API) slowness is causing outbo... | payment provider | NONE | None | 0.98 | - | 0 | FAIL |
| 14 | order-service event processing stalled... | The checkout-service deployed a new schema version (ord... | offset | retry loop | None | 0.97 | - | 0 | PASS |
| 15 | recommendation-service cache writes fa... | Redis cache has reached its maximum memory limit with a... | redis, cache | noeviction | None | 1.00 | - | 0 | PASS |
| 16 | user-service intermittent internal loo... | CoreDNS pod eviction due to node MemoryPressure reduced... | coredns | pod eviction, resolution failure | None | 1.00 | - | 0 | PASS |
| 17 | metrics-service ingestion stopped acce... | Prometheus storage exhaustion caused by a high-cardinal... | prometheus | no space left | None | 1.00 | - | 0 | PASS |
| 18 | content-service serving stale pages af... | A security permissions change applied to the production... | cloudfront, origin access | 403 | None | 1.00 | - | 0 | PASS |
| 19 | ingress rejecting file uploads... | The newly shipped document-upload feature with an avera... | nginx ingress, client_max_body_size | 413 | None | 1.00 | - | 0 | PASS |
| 20 | analytics-service query timeouts durin... | An ALTER TABLE migration executed during peak hours acq... | alter table, events_fact | lock wait | None | 0.97 | - | 0 | PASS |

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

> WARNING: NOT RELEASE ELIGIBLE -- pilot run (n=12).
> Release gate requires ALL of: n>=50 independently authored & stratified cases, strict mechanism accuracy >= 80%, and every scenario human peer-reviewed (docs/evaluation-methodology.md S2).

Unmet release-gate conditions:
- n=12 < release gate n>=50
- only 0/12 scenarios human peer-reviewed (machine-authored != peer-reviewed)
- subset rerun — not a full benchmark; full n>=50 required

This number MUST NOT be reported as the same metric as Orchestration Certification
(which uses mocked LLM boundaries and validates state-machine wiring,
not LLM diagnostic accuracy).
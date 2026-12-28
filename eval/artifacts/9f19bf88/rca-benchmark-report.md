# Live RCA Benchmark Report

> **PILOT -- NOT RELEASE ELIGIBLE**  
> n=20 -- release gate requires n>=50

| Field | Value |
|:---|:---|
| Run ID | `9f19bf88` |
| Timestamp (UTC) | 2026-12-22T17:11:21.326001+00:00 |
| Provider | gemini |
| Model | gemini-2.5-flash |
| Temperature | 0.0 |
| LLM judge | disabled |
| Git SHA | `1af956f` |
| Dataset hash | `92570fe08ac4b24d` |
| Live | Yes |
| Tokens (in/out) | 58262 / 17771 |
| Est. cost (USD) | $0.000000 |
| Peer-reviewed scenarios | 0/20 |
| Release eligible | **No** -- pilot only |

## Results

**Strict mechanism accuracy: 80.0%** (16/20 passed)  
95% CI (Wilson): 58.4% -- 91.9%  
Hallucination rate: 0.0%  
Mean evidence grounding: 0.98  
Rate-limited scenarios: 0/20  
Retries: 0

| ID | Title | Cause Summary | Components | Mechanisms | Halluc. | Ground | Judge | Retries | Result |
|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|
| 1 | payment-service high error rate -- 503... | The deployment of version v2.4.1 introduced an unindexe... | connection pool, database | exhaustion | None | 1.00 | - | 0 | PASS |
| 2 | payment-service memory leak causing OO... | Memory leak caused by an event emitter listener memory ... | listener | leak | None | 1.00 | - | 0 | PASS |
| 3 | auth-service JWT validation latency sp... | Simultaneous expiration of JWKS cache keys led to a cac... | JWKS, cache | stampede, simultaneous expiration | None | 1.00 | - | 0 | PASS |
| 4 | auth-service complete outage -- miscon... | The automated certificate rotation job issued a certifi... | certificate, SAN | incorrect | None | 0.98 | - | 0 | PASS |
| 5 | notification-service queue backlog -- ... | The Helm chart upgrade deployed at 08:00:00Z misconfigu... | worker, worker count | misconfigured | None | 1.00 | - | 0 | PASS |
| 6 | notification-service Slack webhook rat... | The notification service triggered a massive alert stor... | Slack, webhook, rate limit | 429 | None | 1.00 | - | 0 | PASS |
| 7 | api-gateway 502 cascade -- upstream co... | The recent deployment of payment-service v2.5.0 introdu... | readiness probe, probe | NONE | None | 0.90 | - | 0 | FAIL |
| 8 | api-gateway TLS 1.0 deprecation breaki... | Enterprise B2B clients are experiencing complete API fa... | TLS, TLS 1.0 | disabled | None | 0.90 | - | 0 | PASS |
| 9 | payment-service duplicate charge bug a... | Idempotency keys are expiring prematurely due to an exc... | idempotency key, idempotency | TTL | None | 1.00 | - | 0 | PASS |
| 10 | auth-service token refresh race condit... | Mobile app v4.2.0 introduced parallel API requests that... | token refresh | concurrent | None | 1.00 | - | 0 | PASS |
| 11 | search-service latency spike -- single... | Catastrophic backtracking caused by a regular expressio... | regex | backtracking | None | 0.96 | - | 0 | PASS |
| 12 | inventory-service order failures durin... | Database deadlocks occurring due to multi-SKU cart rese... | postgres, row, transaction, locking order | deadlock, circular wait, locking order | None | 1.00 | - | 0 | PASS |
| 13 | billing-service checkout latency and t... | Payment provider (Stripe) latency spike is causing sync... | payment provider | NONE | None | 1.00 | - | 0 | FAIL |
| 14 | order-service event processing stalled... | The checkout-service deployed a new schema version (ord... | offset | deserialization failure, retry loop | None | 1.00 | - | 0 | PASS |
| 15 | recommendation-service cache writes fa... | Redis cache has reached its maximum memory limit with a... | redis, cache | noeviction | None | 1.00 | - | 0 | PASS |
| 16 | user-service intermittent internal loo... | CoreDNS replica eviction due to node MemoryPressure led... | coredns | resolution failure | None | 1.00 | - | 0 | PASS |
| 17 | metrics-service ingestion stopped acce... | Prometheus storage exhaustion caused by a new high-card... | prometheus, tsdb | NONE | None | 1.00 | - | 0 | FAIL |
| 18 | content-service serving stale pages af... | A security change applied to the production storage buc... | cloudfront, origin access | 403 | None | 1.00 | - | 0 | PASS |
| 19 | ingress rejecting file uploads... | The nginx ingress controller is rejecting file uploads ... | nginx ingress, client_max_body_size | 413 | None | 0.94 | - | 0 | PASS |
| 20 | analytics-service query timeouts durin... | An ALTER TABLE statement executed during peak reporting... | schema migration, alter table, events_fact | NONE | None | 0.98 | - | 0 | FAIL |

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
- only 0/20 scenarios human peer-reviewed (machine-authored != peer-reviewed)

This number MUST NOT be reported as the same metric as Orchestration Certification
(which uses mocked LLM boundaries and validates state-machine wiring,
not LLM diagnostic accuracy).
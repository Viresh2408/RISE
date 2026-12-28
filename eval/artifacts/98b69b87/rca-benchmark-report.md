# Live RCA Benchmark Report

> **PILOT -- NOT RELEASE ELIGIBLE**  
> n=60 -- release gate requires n>=50

| Field | Value |
|:---|:---|
| Run ID | `98b69b87` |
| Timestamp (UTC) | 2026-12-28T05:27:30.699656+00:00 |
| Provider | gemini |
| Model | gemini-2.5-flash |
| Temperature | 0.0 |
| LLM judge | disabled |
| Git SHA | `1af956f` |
| Dataset hash | `51d8a7ec8fb0b412` |
| Live | Yes |
| Tokens (in/out) | 156771 / 46981 |
| Est. cost (USD) | $0.000000 |
| Peer-reviewed scenarios | 0/60 |
| Release eligible | **No** -- pilot only |

## Results

**Strict mechanism accuracy: 63.3%** (38/60 passed)  
95% CI (Wilson): 50.7% -- 74.4%  
Hallucination rate: 0.0%  
Mean evidence grounding: 0.99  
Rate-limited scenarios: 0/60  
Retries: 0

| ID | Title | Cause Summary | Components | Mechanisms | Halluc. | Ground | Judge | Retries | Result |
|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|
| 1 | payment-service high error rate -- 503... | The newly deployed version v2.4.1 introduced a slow dat... | connection pool, database | exhaustion | None | 1.00 | - | 0 | PASS |
| 2 | payment-service memory leak causing OO... | Memory leak caused by an event listener memory leak in ... | listener, EventEmitter | leak | None | 0.99 | - | 0 | PASS |
| 3 | auth-service JWT validation latency sp... | Simultaneous expiration of JWKS cache keys caused a sud... | JWKS, cache | thundering herd, simultaneous expiration | None | 1.00 | - | 0 | PASS |
| 4 | auth-service complete outage -- miscon... | The automated certificate rotation job issued a certifi... | certificate, SAN | missing, incorrect, mismatch | None | 0.98 | - | 0 | PASS |
| 5 | notification-service queue backlog -- ... | The recent Helm chart upgrade (v3.2.0) misconfigured th... | worker | misconfigured | None | 1.00 | - | 0 | PASS |
| 6 | notification-service Slack webhook rat... | An alert storm triggered an excessive volume of webhook... | Slack, webhook, rate limit | 429 | None | 1.00 | - | 0 | PASS |
| 7 | api-gateway 502 cascade -- upstream co... | The recent deployment of payment-service v2.5.0 introdu... | readiness probe, probe | NONE | None | 0.97 | - | 0 | FAIL |
| 8 | api-gateway TLS 1.0 deprecation breaki... | Enterprise B2B clients using older legacy runtimes (Jav... | TLS, TLS 1.0 | deprecation, disabled | None | 1.00 | - | 0 | PASS |
| 9 | payment-service duplicate charge bug a... | Upstream payment processor latency caused timeouts and ... | idempotency key, idempotency | expired, TTL | None | 1.00 | - | 0 | PASS |
| 10 | auth-service token refresh race condit... | Mobile app v4.2.0 introduced parallel API requests that... | refresh token | concurrent | None | 0.96 | - | 0 | PASS |
| 11 | search-service latency spike -- single... | ReDoS (Regular Expression Denial of Service) vulnerabil... | regex | backtracking | None | 1.00 | - | 0 | PASS |
| 12 | inventory-service order failures durin... | Database deadlocks occurring during flash sale concurre... | row lock, postgres, row | deadlock | None | 1.00 | - | 0 | PASS |
| 13 | billing-service checkout latency and t... | Payment provider (Stripe) latency spike is causing sync... | payment provider, http client | threads blocked | None | 1.00 | - | 0 | PASS |
| 14 | order-service event processing stalled... | The checkout-service deployed a new schema version (ord... | offset | retry loop | None | 0.97 | - | 0 | PASS |
| 15 | recommendation-service cache writes fa... | Redis cache has exhausted its maximum memory limit with... | redis, cache | noeviction | None | 1.00 | - | 0 | PASS |
| 16 | user-service intermittent internal loo... | CoreDNS replica eviction due to node MemoryPressure led... | coredns | NONE | None | 1.00 | - | 0 | FAIL |
| 17 | metrics-service ingestion stopped acce... | Prometheus storage disk is exhausted due to a significa... | prometheus | no space left | None | 1.00 | - | 0 | PASS |
| 18 | content-service serving stale pages af... | The security change to storage bucket permissions incor... | cloudfront, cdn, origin access | 403 | None | 1.00 | - | 0 | PASS |
| 19 | ingress rejecting file uploads... | The newly shipped document-upload feature is sending fi... | nginx ingress, client_max_body_size | 413 | None | 1.00 | - | 0 | PASS |
| 20 | analytics-service query timeouts durin... | An ALTER TABLE migration executed during peak hours acq... | schema migration, alter table, events_fact | NONE | None | 1.00 | - | 0 | FAIL |
| 21 | checkout-service latency climb as orde... | A recent deployment introduced reporting queries filter... | index, orders table, postgres | sequential scan | None | 1.00 | - | 0 | PASS |
| 22 | payment-service DB handles never retur... | Database connection pool exhaustion caused by a connect... | connection pool, database | connection leak, leak | None | 1.00 | - | 0 | PASS |
| 23 | catalog-service indexing failures afte... | Partner feed introduced arbitrary attribute keys per SK... | mapping, index fields, opensearch, dynamic mapping | NONE | None | 1.00 | - | 0 | FAIL |
| 24 | session-service mass logouts after Red... | Redis primary crashed and sentinel promoted a replica w... | redis, replication | replication backlog | None | 1.00 | - | 0 | PASS |
| 25 | scheduler-service duplicate batch jobs... | Billing batch duration exceeding the lock lease TTL cau... | lease, scheduler, TTL | NONE | None | 0.98 | - | 0 | FAIL |
| 26 | webhook-service delivery failures afte... | Outbound webhook delivery failures were caused by DNS c... | DNS, load balancer | NONE | None | 1.00 | - | 0 | FAIL |
| 27 | catalog-service search rejections afte... | The newly enabled faceted tag filter feature introduced... | circuit breaker, fielddata, opensearch, aggregation | NONE | None | 1.00 | - | 0 | FAIL |
| 28 | image-service thumbnail jobs failing o... | Disk exhaustion on the image service storage partition ... | temp files, disk, filesystem | no space left | None | 1.00 | - | 0 | PASS |
| 29 | billing-service duplicate invoice runs... | The host timezone change caused the cron scheduler to r... | cron, timezone, scheduler, billing run | NONE | None | 1.00 | - | 0 | FAIL |
| 30 | report-service intermittent DB errors ... | NAT gateway or firewall drops idle TCP connections afte... | NAT gateway | connection reset | None | 1.00 | - | 0 | PASS |
| 31 | event-service consumer group rebalanci... | A data backfill operation doubled batch processing time... | consumer group, max.poll.interval.ms, kafka consumer, rebalance | rebalance storm | None | 0.85 | - | 0 | PASS |
| 32 | order-service producer timeouts as bro... | Kafka Broker-2 ran out of disk space due to high flash ... | kafka broker, retention, disk | NONE | None | 1.00 | - | 0 | FAIL |
| 33 | auth-service intermittent 401s on a si... | Clock drift caused by stopped NTP daemon on auth-node-3... | NTP | time offset | None | 1.00 | - | 0 | PASS |
| 34 | api-gateway 404 spike after route conf... | The newly introduced route config version v91 contained... | NONE | NONE | None | 1.00 | - | 0 | FAIL |
| 35 | user-service signup failures after ID ... | The PostgreSQL integer sequence for user IDs (user_id_s... | sequence, postgres | out of range | None | 1.00 | - | 0 | PASS |
| 36 | media-service serving wrong-locale ass... | The CDN cache key update removing 'Vary: Accept-Languag... | CDN, cache key, Accept-Language | NONE | None | 1.00 | - | 0 | FAIL |
| 37 | mail-service transactional emails boun... | The newly provisioned outbound SMTP IP pool was launche... | SMTP, blacklist | 554 rejection | None | 1.00 | - | 0 | PASS |
| 38 | config-service auth failures after sec... | The Vault secret rotation for app_svc at 02:00 updated ... | vault, lease | NONE | None | 1.00 | - | 0 | FAIL |
| 39 | api-service 431 errors after large ses... | The auth cookie size increased significantly to 9216 by... | request header, cookie, proxy | 431 | None | 1.00 | - | 0 | PASS |
| 40 | ledger-service write latency climbing ... | An unclosed read transaction from an analytics export h... | autovacuum, dead tuples, long-running transaction, postgres | NONE | None | 0.85 | - | 0 | FAIL |
| 41 | notification-service duplicate SMS aft... | SMS carrier latency exceeded the queue visibility timeo... | visibility timeout, queue, worker | NONE | None | 1.00 | - | 0 | FAIL |
| 42 | ingress TLS handshake failures at midn... | The Leaf TLS certificate expired, causing all HTTPS han... | TLS certificate, ingress | certificate expired | None | 1.00 | - | 0 | PASS |
| 43 | user-service profile updates not visib... | Read-after-write consistency failures experienced by us... | read replica, replication lag, postgres, WAL | stale reads, replication lag | None | 1.00 | - | 0 | PASS |
| 44 | checkout-service price cache showing o... | A race condition during concurrent cache reads and inva... | cache, invalidation, price, read | race condition | None | 1.00 | - | 0 | PASS |
| 45 | api-gateway throttling unrelated tenan... | The rate limiter configuration change to a static share... | rate limiter, bucket key, tenant | shared bucket | None | 1.00 | - | 0 | PASS |
| 46 | worker-service OOMKilled during nightl... | The worker service experiences an OutOfMemoryError beca... | heap, worker | NONE | None | 1.00 | - | 0 | FAIL |
| 47 | billing-service write latency spike du... | The synchronous standby host lost network connectivity,... | standby, postgres, commit | NONE | None | 1.00 | - | 0 | FAIL |
| 48 | catalog-service search failing after s... | The OpenSearch cluster entered a read-only state and fa... | opensearch, shard allocation, disk watermark, cluster | flood-stage watermark, read-only block | None | 1.00 | - | 0 | PASS |
| 49 | identity-service unexpected user logou... | Peak user traffic exhausted the Redis memory limit (rea... | redis, eviction policy | NONE | None | 1.00 | - | 0 | FAIL |
| 50 | telemetry-service spans dropped during... | A sudden 4x traffic burst overwhelmed the OpenTelemetry... | collector, telemetry | NONE | None | 1.00 | - | 0 | FAIL |
| 51 | checkout-service retry storm amplifyin... | Cascading retry storm caused by third-party payment pro... | retry, gateway, provider | retry storm | None | 1.00 | - | 0 | PASS |
| 52 | checkout-service experimental pricing ... | The feature flag config file reload caused unspecified ... | feature flag | NONE | None | 1.00 | - | 0 | FAIL |
| 53 | storage-service large uploads failing ... | The newly configured bucket lifecycle rule automaticall... | lifecycle rule, multipart upload, bucket | NoSuchUpload | None | 1.00 | - | 0 | PASS |
| 54 | chat-service connections dropped every... | The load balancer idle timeout reduction to 60 seconds ... | websocket, idle timeout, load balancer, heartbeat | NONE | None | 1.00 | - | 0 | FAIL |
| 55 | tax-service invoice failures after ven... | Tax quotes are failing deserialization because vendor A... | deserialization | NONE | None | 1.00 | - | 0 | FAIL |
| 56 | file-service checksum mismatches after... | Split-brain or race condition in the task queue leading... | task claim, storage | concurrent writes, race condition | None | 1.00 | - | 0 | PASS |
| 57 | session-service MOVED errors after Red... | Legacy Redis client library (redis-py 3.4) fails to aut... | redis cluster, MOVED redirect, client | MOVED errors | None | 1.00 | - | 0 | PASS |
| 58 | order-service connection rejections af... | Database connection exhaustion caused by order pods att... | max_connections | too many clients | None | 0.94 | - | 0 | PASS |
| 59 | identity-service SSO failures after do... | The public app domain migration to a new TLD caused OAu... | OAuth, redirect URI, allowlist | redirect URI mismatch, domain migration | None | 1.00 | - | 0 | PASS |
| 60 | monitoring-service notification storm ... | The addition of the pod_instance_id label to alert rule... | alertmanager, fingerprint | NONE | None | 1.00 | - | 0 | FAIL |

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

> WARNING: NOT RELEASE ELIGIBLE -- pilot run (n=60).
> Release gate requires ALL of: n>=50 independently authored & stratified cases, strict mechanism accuracy >= 80%, and every scenario human peer-reviewed (docs/evaluation-methodology.md S2).

Unmet release-gate conditions:
- strict mechanism accuracy 63.3% < 80% floor
- only 0/60 scenarios human peer-reviewed (machine-authored != peer-reviewed)

This number MUST NOT be reported as the same metric as Orchestration Certification
(which uses mocked LLM boundaries and validates state-machine wiring,
not LLM diagnostic accuracy).
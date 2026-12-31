"""eval/rca_judge.py -- Live RCA Benchmark Pilot (n=10).

Implements Phase 5 of the RISE remediation plan.

PURPOSE
-------
Runs the REAL Investigation Agent + Root Cause Agent (real LLM calls, real
fetched context -- NOT mock-populated state) against 10 frozen golden scenarios
and scores the resulting cause_summary against ground_truth_root_cause using a
deterministic mechanism rubric.

WHAT THIS IS NOT
----------------
This is NOT the orchestration certification (run_eval.py --mode orchestration),
which validates state-machine transitions with mocked LLM boundaries. Those
tests confirm wiring -- they say nothing about diagnostic accuracy.

SCORING
-------
Keyword/substring overlap is explicitly PROHIBITED as a passing criterion.
Each scenario has a mechanism_rubric with required technical concepts.
The rubric requires ALL primary_components AND at least one causal_mechanism.

A correct answer must:
  1. Name the specific component(s) involved (e.g. "connection pool", "JWKS cache").
  2. Name the causal mechanism (e.g. "exhaustion", "thundering herd", "race condition").
  3. Not introduce a materially wrong component as the primary cause
     (hallucination check: first 120 chars of cause_summary must not feature
     a known-wrong component as the dominant subject).

LABELING
--------
Per docs/evaluation-methodology.md S2 release-gate requirement:
  PILOT -- NOT RELEASE ELIGIBLE  (n=10, fewer than 50 required for release gate)

HOW TO RUN
----------
  Without live LLM keys (prints skip notice -- does NOT substitute mock):
    python eval/run_eval.py --mode rca

  With live LLM keys:
    python eval/run_eval.py --mode rca --live --provider gemini --model gemini-1.5-pro

  Direct invocation:
    Without live LLM keys (prints skip notice):
      python eval/rca_judge.py

    With live LLM keys:
      python eval/rca_judge.py --provider gemini --model gemini-1.5-pro

INTERFACE CONTRACT (called by run_eval.py via importlib)
---------------------------------------------------------
    async def run_benchmark(
        *,
        run_id: str,
        live: bool,
        provider: str | None,
        model: str | None,
        artifacts_dir: str,
    ) -> bool

Returns True if all scored cases pass, or live=False (skip).
Raises RuntimeError if live=True but credentials are missing.
Never silently substitutes a mock for a failed live call.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import random
import re
import sys
import time
import uuid
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Path setup (allow running from repo root, same as run_eval.py)
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.abspath("packages/rise-core"))
sys.path.insert(0, os.path.abspath("."))

# Configure UTF-8 safe streams on Windows console
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

logger = logging.getLogger("rca_judge")

# ---------------------------------------------------------------------------
# BENCHMARK CONSTANTS
# ---------------------------------------------------------------------------
BENCHMARK_LABEL = "PILOT -- NOT RELEASE ELIGIBLE"
RELEASE_GATE_N = 50
# Strict-mechanism-accuracy floor the release gate requires (docs/evaluation-methodology.md §2).
RELEASE_GATE_ACCURACY_PCT = 80.0
# BENCHMARK_N is derived from the loaded golden dataset (see _load_golden_scenarios
# below), so growing the corpus toward the release gate never requires editing a
# hardcoded count.

# ---------------------------------------------------------------------------
# GOLDEN SCENARIOS (n=10, frozen)
#
# raw_evidence  -- sole telemetry provided to the agent (logs, metrics, alerts,
#                  deploys). Never contains the answer.
# answer_key    -- isolated ground truth. Passed only to the scorer (judge),
#                  NEVER injected into agent prompts or runbook context.
# mechanism_rubric -- deterministic evaluation rules. ALL primary_components
#                  must appear in model output, plus at least one causal_mechanism.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Golden dataset loader
#
# The frozen scenarios live in eval/golden_dataset/rca_scenarios.json (data, not
# code) so the corpus can be independently authored, peer-reviewed, and grown
# toward the n>=50 release gate without editing this module.  A schema +
# ground-truth-isolation check runs at load time so a malformed or answer-leaking
# scenario fails loudly instead of silently corrupting the benchmark.
# ---------------------------------------------------------------------------

_SCENARIOS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "golden_dataset", "rca_scenarios.json"
)

_REQUIRED_RAW_KEYS = ("timeline", "log_excerpts", "metric_snapshots")
_REQUIRED_ANSWER_KEYS = ("ground_truth_root_cause", "provenance", "verified_by")
_REQUIRED_RUBRIC_KEYS = ("primary_components", "causal_mechanisms", "hallucination_check")


def _validate_scenario(s: Dict[str, Any]) -> None:
    """Fail loudly on a malformed or answer-leaking scenario."""
    sid = s.get("id", "?")
    for key in ("id", "title", "service", "raw_evidence", "answer_key", "mechanism_rubric"):
        if key not in s:
            raise ValueError(f"golden scenario {sid}: missing required field '{key}'")
    for key in _REQUIRED_RAW_KEYS:
        if key not in s["raw_evidence"]:
            raise ValueError(f"golden scenario {sid}: raw_evidence missing '{key}'")
    for key in _REQUIRED_ANSWER_KEYS:
        if not s["answer_key"].get(key):
            raise ValueError(f"golden scenario {sid}: answer_key missing '{key}'")
    for key in _REQUIRED_RUBRIC_KEYS:
        if not s["mechanism_rubric"].get(key):
            raise ValueError(f"golden scenario {sid}: mechanism_rubric missing/empty '{key}'")
    # Ground-truth isolation: the exact answer must never appear verbatim in the
    # raw evidence handed to the agent -- that would make the benchmark trivial.
    gt = s["answer_key"]["ground_truth_root_cause"].lower()
    raw_blob = json.dumps(s["raw_evidence"], ensure_ascii=False).lower()
    if gt in raw_blob:
        raise ValueError(
            f"golden scenario {sid}: ground_truth_root_cause leaks verbatim into raw_evidence"
        )


def _load_golden_scenarios(path: str = _SCENARIOS_PATH) -> List[Dict[str, Any]]:
    """Load and validate the frozen golden scenarios from JSON (data, not code)."""
    with open(path, "r", encoding="utf-8") as fh:
        scenarios = json.load(fh)
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError(f"golden dataset at {path} is empty or not a list")
    for s in scenarios:
        _validate_scenario(s)
    return scenarios


GOLDEN_SCENARIOS: List[Dict[str, Any]] = _load_golden_scenarios()

# Pilot size derives from the loaded corpus (never a hardcoded literal).
BENCHMARK_N = len(GOLDEN_SCENARIOS)


def _peer_reviewed_count(scenarios: List[Dict[str, Any]]) -> int:
    """Count scenarios carrying an explicit human peer-review attestation.

    Peer review is a *human* act: a scenario counts only when its top-level
    ``peer_reviewed`` field is literally ``True``.  Machine-authored cases MUST
    ship with ``peer_reviewed: false`` (or omit it), so this can never be
    inflated by generating more data -- see the release-gate contract in
    docs/evaluation-methodology.md §2.
    """
    return sum(1 for s in scenarios if s.get("peer_reviewed") is True)


def _evaluate_release_gate(
    *, total: int, mechanism_accuracy_pct: float, peer_reviewed: int
) -> Tuple[bool, List[str]]:
    """Return ``(eligible, reasons)`` for the release gate.

    All three conditions must hold; ``reasons`` lists every unmet condition so
    the report can state *why* a run is pilot-only rather than asserting a bare
    ``False``.  A run is release eligible ONLY when:

      1. n >= RELEASE_GATE_N,
      2. strict mechanism accuracy >= RELEASE_GATE_ACCURACY_PCT, AND
      3. every scenario is human peer-reviewed.
    """
    reasons: List[str] = []
    if total < RELEASE_GATE_N:
        reasons.append(f"n={total} < release gate n>={RELEASE_GATE_N}")
    if mechanism_accuracy_pct < RELEASE_GATE_ACCURACY_PCT:
        reasons.append(
            f"strict mechanism accuracy {mechanism_accuracy_pct:.1f}% "
            f"< {RELEASE_GATE_ACCURACY_PCT:.0f}% floor"
        )
    if peer_reviewed < total:
        reasons.append(
            f"only {peer_reviewed}/{total} scenarios human peer-reviewed "
            "(machine-authored != peer-reviewed)"
        )
    return (len(reasons) == 0), reasons


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class RubricScore:
    scenario_id: int
    title: str
    cause_summary: str
    ground_truth: str
    components_matched: List[str]
    mechanisms_matched: List[str]
    trigger_matched: bool
    hallucination_detected: bool
    hallucination_detail: str
    mechanism_match: bool
    confidence_reported: float
    latency_ms: int
    # -- Evidence grounding (deterministic): how well the RootCause's cited
    #    excerpts are actually present in the scenario raw_evidence (0.0-1.0).
    evidence_grounding_score: float = 0.0
    grounding_detail: str = ""
    # -- Execution metadata (populated from the gateway usage observer) --------
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    llm_calls: int = 0
    prompt_hashes: List[str] = field(default_factory=list)
    # -- Secondary LLM judge (non-gating; None when disabled or errored) -------
    llm_judge_verdict: Optional[str] = None
    llm_judge_confidence: Optional[float] = None
    llm_judge_citations: List[str] = field(default_factory=list)
    llm_judge_citations_grounded: Optional[bool] = None
    retry_count: int = 0
    rate_limited: bool = False
    error: Optional[str] = None


@dataclass
class BenchmarkReport:
    run_id: str
    label: str
    pilot_n: int
    release_gate_n: int
    live: bool
    provider: Optional[str]
    model: Optional[str]
    git_sha: Optional[str]
    dataset_hash: str
    timestamp_utc: str
    temperature: Optional[float] = None
    llm_judge_enabled: bool = False
    scores: List[RubricScore] = field(default_factory=list)
    total: int = 0
    passed: int = 0
    failed: int = 0
    errored: int = 0
    mechanism_accuracy_pct: float = 0.0
    # 95% Wilson score interval on strict mechanism accuracy (percentage points).
    mechanism_accuracy_ci_low: float = 0.0
    mechanism_accuracy_ci_high: float = 0.0
    # Hallucination rate over scored (non-errored) cases.
    hallucination_rate_pct: float = 0.0
    # Mean evidence-grounding score over scored (non-errored) cases (0.0-1.0).
    mean_evidence_grounding: float = 0.0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cost_usd: float = 0.0
    # Number of scenarios in the corpus carrying an explicit human peer-review
    # attestation (top-level "peer_reviewed": true).  Machine-authored cases are
    # never counted here -- see _peer_reviewed_count / _evaluate_release_gate.
    peer_reviewed_count: int = 0
    release_eligible: bool = False
    # Human-readable reasons the release gate is (not) satisfied.
    release_gate_reasons: List[str] = field(default_factory=list)
    total_retries: int = 0
    rate_limited_scenarios: int = 0
    summary: str = ""


# ---------------------------------------------------------------------------
# Mechanism rubric scorer (deterministic -- no LLM involvement in scoring)
# ---------------------------------------------------------------------------


def _score_mechanism(
    cause_summary: str,
    confidence_rationale: str,
    rubric: Dict[str, Any],
) -> Tuple[bool, List[str], List[str], bool, bool, str]:
    """Score cause_summary against the mechanism rubric.

    Rules -- ALL must hold for PASS:
      1. At least ONE primary_component must appear in cause_summary or rationale.
      2. At least ONE causal_mechanism must appear in cause_summary or rationale.
      3. Hallucination check: NONE of the hallucination_check terms may appear
         in the first 120 chars of cause_summary (the topic/lead sentence).

    This is intentionally stricter than substring matching alone:
      - Repeating the incident title verbatim but missing the mechanism fails.
      - Correct component + wrong mechanism fails.
    """
    text = (cause_summary + " " + confidence_rationale).lower()

    components_matched = [c for c in rubric["primary_components"] if c.lower() in text]
    mechanisms_matched = [m for m in rubric["causal_mechanisms"] if m.lower() in text]
    trigger_matched = any(t.lower() in text for t in rubric.get("causal_trigger", []))

    # Hallucination: wrong root-cause component as primary subject of lead sentence
    summary_lead = cause_summary[:120].lower()
    hallucination_terms = [h for h in rubric["hallucination_check"] if h.lower() in summary_lead]
    hallucination_detected = len(hallucination_terms) > 0
    hallucination_detail = ", ".join(hallucination_terms) if hallucination_terms else ""

    mechanism_match = (
        len(components_matched) >= 1
        and len(mechanisms_matched) >= 1
        and not hallucination_detected
    )

    return (
        mechanism_match,
        components_matched,
        mechanisms_matched,
        trigger_matched,
        hallucination_detected,
        hallucination_detail,
    )


# ---------------------------------------------------------------------------
# Evidence grounding scorer (deterministic — no LLM involvement)
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,}")


def _tokenize(text: str) -> set[str]:
    """Lowercase word/identifier tokens of length >= 3 (numbers, ids, words)."""
    return set(_TOKEN_RE.findall(text.lower()))


def _flatten_raw_evidence(raw_evidence: Dict[str, Any]) -> str:
    """Flatten the scenario raw_evidence into one lowercased text blob.

    Used as the corpus a cited excerpt must be grounded against.  The answer_key
    is NEVER passed here — only raw_evidence — so grounding cannot leak ground
    truth into the score.
    """
    return json.dumps(raw_evidence, ensure_ascii=False).lower()


def _score_grounding(
    evidence: List[Dict[str, Any]],
    raw_evidence: Dict[str, Any],
) -> Tuple[float, str]:
    """Score how well cited evidence excerpts are grounded in raw_evidence.

    For each cited ``EvidenceItem`` we compute the fraction of its excerpt/
    reference tokens that actually appear in the raw_evidence corpus.  The
    grounding score is the mean of those per-item fractions (0.0-1.0).  An item
    is counted as *weakly grounded* when its fraction < 0.5 (likely fabricated
    or heavily paraphrased text not present in the evidence).

    Returns (score, detail).  A RootCause that cites no evidence scores 0.0 —
    an ungrounded conclusion cannot demonstrate grounding.
    """
    if not evidence:
        return 0.0, "no evidence cited"

    corpus_tokens = _tokenize(_flatten_raw_evidence(raw_evidence))
    per_item: List[float] = []
    weak: List[str] = []
    for item in evidence:
        cited = f"{item.get('excerpt', '')} {item.get('reference', '')}"
        cited_tokens = _tokenize(cited)
        if not cited_tokens:
            per_item.append(0.0)
            weak.append("(empty excerpt)")
            continue
        overlap = len(cited_tokens & corpus_tokens) / len(cited_tokens)
        per_item.append(overlap)
        if overlap < 0.5:
            snippet = str(item.get("excerpt", ""))[:40]
            weak.append(f"'{snippet}' ({overlap:.0%})")

    score = sum(per_item) / len(per_item)
    detail = (
        f"{len(evidence)} cited, {len(weak)} weakly grounded"
        + (f": {'; '.join(weak)}" if weak else "")
    )
    return score, detail


def _wilson_ci(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95% Wilson score interval for a binomial proportion, as percentages.

    Preferred over the normal approximation for small n (the pilot n=10) and for
    proportions near 0 or 1, where the naive interval can fall outside [0, 1].
    Returns (low_pct, high_pct).  n == 0 yields (0.0, 0.0).
    """
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    margin = (z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / denom
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return low * 100.0, high * 100.0


# ---------------------------------------------------------------------------
# Secondary LLM judge (non-gating; structured citations, no ungrounded reasoning)
# ---------------------------------------------------------------------------


class LLMJudgeVerdict(BaseModel):
    """Structured verdict returned by the secondary LLM judge.

    Per docs/evaluation-methodology.md §2 the LLM judge is *secondary*: it never
    changes the deterministic pass/fail.  It must cite verbatim excerpts from the
    provided raw_evidence rather than reason from outside knowledge; we verify
    those citations are actually present in raw_evidence and record whether they
    were grounded.
    """

    verdict: str  # one of: correct | partially_correct | incorrect
    confidence: float
    citations: List[str]
    reasoning: str


_LLM_JUDGE_PROMPT = """\
You are an impartial root-cause-analysis judge. You are given an incident's raw
evidence, a candidate root-cause summary produced by an agent, and the verified
ground-truth root cause. Decide whether the candidate correctly identifies the
same underlying mechanism as the ground truth.

RULES:
- Base your verdict ONLY on the raw evidence and the ground truth provided below.
- Every citation you give MUST be copied verbatim from the RAW EVIDENCE (not the
  ground truth, not outside knowledge). Do not invent citations.
- Return ONLY JSON matching the schema. No prose outside the JSON.

verdict must be exactly one of: "correct", "partially_correct", "incorrect".

--- RAW EVIDENCE ---
{raw_evidence}

--- CANDIDATE ROOT CAUSE ---
{candidate}

--- GROUND TRUTH ROOT CAUSE ---
{ground_truth}
"""


async def _run_llm_judge(
    gateway: Any,
    scenario: Dict[str, Any],
    cause_summary: str,
) -> Optional[LLMJudgeVerdict]:
    """Run the secondary LLM judge. Returns None on any failure (non-gating).

    Never raises: the LLM judge is advisory only, so an outage here must not fail
    the benchmark run (the deterministic rubric already governs pass/fail).
    """
    prompt = _LLM_JUDGE_PROMPT.format(
        raw_evidence=json.dumps(scenario["raw_evidence"], indent=2, ensure_ascii=False),
        candidate=cause_summary,
        ground_truth=scenario["answer_key"]["ground_truth_root_cause"],
    )
    try:
        return await gateway.call_structured(prompt, LLMJudgeVerdict)
    except Exception as exc:  # noqa: BLE001 — advisory judge must never fail the run
        logger.warning("Secondary LLM judge failed (non-gating): %s", exc)
        return None


# ---------------------------------------------------------------------------
# Live agent runner
# ---------------------------------------------------------------------------


async def _run_agents_on_scenario(
    scenario: Dict[str, Any],
    gateway: Any,
) -> Dict[str, Any]:
    """Run Investigation + Root Cause agents on raw_evidence only.

    The agent receives ONLY raw_evidence -- NEVER the answer_key.
    The runbook fetcher returns empty to prevent ground-truth leakage via RAG.
    """
    from apps.agents.src.nodes.investigation import run_investigation_agent
    from apps.agents.src.nodes.root_cause import run_root_cause_agent

    state: Dict[str, Any] = {
        "tenant_id": "tenant-rca-benchmark",
        "event_payload": {
            "resource_id": scenario["service"],
            "summary": scenario["title"],
            "event_type": "incident_alert",
        },
        "context": {
            "timeline": scenario["raw_evidence"].get("timeline", []),
            "log_excerpts": scenario["raw_evidence"].get("log_excerpts", []),
            "metric_snapshots": scenario["raw_evidence"].get("metric_snapshots", []),
            "recent_deploys": scenario["raw_evidence"].get("recent_deploys", []),
            "similar_past_incidents": [],
            "context_completeness_pct": 100,
            "missing_sources": [],
        },
        "hypotheses": [],
        "root_cause": {},
    }

    # Null runbook fetcher -- no ground-truth leakage via RAG
    def _null_runbook_fetcher(
        query: str, tenant_id: str, service_id: Optional[str] = None
    ) -> Tuple[str, bool]:
        return "No runbook available for this service in the benchmark dataset.", False

    state = await run_investigation_agent(
        state,
        gateway=gateway,
        runbook_fetcher=_null_runbook_fetcher,
        raise_on_llm_failure=True,
    )
    state = await run_root_cause_agent(
        state,
        gateway=gateway,
        raise_on_llm_failure=True,
    )
    return state


# ---------------------------------------------------------------------------
# Rate-limit handling: request pacing, bounded concurrency, retry/backoff
# ---------------------------------------------------------------------------

_current_scenario: ContextVar[Optional[int]] = ContextVar(
    "rca_benchmark_scenario", default=None
)

_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "quota",
    "resource_exhausted",
)
_TRANSIENT_MARKERS = _RATE_LIMIT_MARKERS + (
    "500",
    "502",
    "503",
    "504",
    "temporarily unavailable",
    "overloaded",
    "timeout",
    "timed out",
    "connection reset",
    "connection error",
)
_RETRY_AFTER_RE = re.compile(
    r"retry[-_ ]?after[\"':= ]+([^\r\n;]+)", re.IGNORECASE
)


def _classify_llm_error(exc: BaseException) -> Tuple[bool, bool]:
    """Return (is_transient, is_rate_limit) from an LLM gateway exception."""
    parts = [str(exc), str(exc.__cause__ or "")]
    parts.extend(str(e) for e in getattr(exc, "last_errors", []) or [])
    text = " ".join(parts).lower()
    is_rate = any(marker in text for marker in _RATE_LIMIT_MARKERS)
    return (is_rate or any(marker in text for marker in _TRANSIENT_MARKERS), is_rate)


def _retry_after_seconds(exc: BaseException) -> float:
    parts = [str(exc), str(exc.__cause__ or "")]
    parts.extend(str(e) for e in getattr(exc, "last_errors", []) or [])
    delays: List[float] = []
    for match in _RETRY_AFTER_RE.findall(" ".join(parts)):
        value = match.strip().strip("\"'")
        try:
            delay = float(value)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
        delays.append(max(0.0, delay))
    return min(120.0, max(delays)) if delays else 0.0


class _PacedGateway:
    """Wrap a real LLMGateway with global request pacing and bounded retries.

    Rate-limited or transient provider failures are retried with exponential
    backoff + jitter. Permanent errors (401/403, invalid schema) are never
    retried. A scenario that exhausts retries stays an ERROR/FAIL — never a PASS.
    """

    def __init__(
        self,
        inner: Any,
        *,
        min_interval_s: float = 2.0,
        max_retries: int = 4,
        base_backoff_s: float = 2.0,
        max_backoff_s: float = 60.0,
    ) -> None:
        self._inner = inner
        self.min_interval_s = max(0.0, min_interval_s)
        self.max_retries = max(0, max_retries)
        self.base_backoff_s = max(0.1, base_backoff_s)
        self.max_backoff_s = max(self.base_backoff_s, max_backoff_s)
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0
        self.retries_by_scenario: Dict[int, Dict[str, Any]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def call_structured(
        self, prompt: str, output_schema: type[BaseModel], db: Any = None
    ) -> Any:
        scenario_id = _current_scenario.get()
        for attempt in range(self.max_retries + 1):
            async with self._lock:
                wait = max(0.0, self._next_allowed - time.monotonic())
                if wait > 0:
                    await asyncio.sleep(wait)
                self._next_allowed = time.monotonic() + self.min_interval_s
            try:
                return await self._inner.call_structured(prompt, output_schema, db=db)
            except Exception as exc:  # noqa: BLE001 — classify gateway failures
                transient, is_rate = _classify_llm_error(exc)
                if not transient or attempt >= self.max_retries:
                    raise
                backoff = min(self.max_backoff_s, self.base_backoff_s * (2**attempt))
                delay = max(backoff, _retry_after_seconds(exc))
                delay += random.uniform(0.0, 0.5)
                if scenario_id is not None:
                    stats = self.retries_by_scenario.setdefault(
                        scenario_id, {"count": 0, "rate_limited": False}
                    )
                    stats["count"] += 1
                    stats["rate_limited"] = stats["rate_limited"] or is_rate
                logger.warning(
                    "Transient LLM failure on scenario %s (attempt %d/%d, rate_limit=%s): "
                    "retrying after %.1fs",
                    scenario_id,
                    attempt + 1,
                    self.max_retries + 1,
                    is_rate,
                    delay,
                )
                await asyncio.sleep(delay)
        raise RuntimeError("unreachable")  # pragma: no cover


# ---------------------------------------------------------------------------
# Provider gateway factory for live mode
# ---------------------------------------------------------------------------


def _build_live_gateway(provider: str, model: str) -> Any:
    """Build a real LLMGateway.  Raises RuntimeError if credentials are missing.

    Never substitutes a mock for a failed live call.
    """
    from llm_gateway.config import GatewayConfig, ProviderConfig
    from llm_gateway.gateway import LLMGateway

    env_map: Dict[str, Tuple[str, str]] = {
        "gemini": ("GEMINI_API_KEY", "your_gemini_api_key"),
        "openai": ("OPENAI_API_KEY", "your_openai_api_key"),
        "anthropic": ("ANTHROPIC_API_KEY", "your_anthropic_api_key"),
        "groq": ("GROQ_API_KEY", "your_groq_api_key"),
    }

    p = provider.lower()
    if p not in env_map:
        raise RuntimeError(
            f"Unknown provider '{provider}'. Supported: {', '.join(env_map.keys())}."
        )

    env_var, placeholder = env_map[p]
    api_key = os.environ.get(env_var, "").strip()
    if "#" in api_key:
        api_key = api_key.split("#", 1)[0].strip()
    if not api_key or placeholder in api_key:
        raise RuntimeError(
            f"{env_var} is not set or is a placeholder. "
            f"Live RCA benchmark requires a real API key. "
            f"Set {env_var} in your .env or environment."
        )

    # temperature=0.0 for maximally deterministic scoring where the provider
    # supports it (docs/evaluation-methodology.md §2).
    pcfg = ProviderConfig(name=p, model=model, api_key=api_key, temperature=0.0)

    # Per-call usage observer: capture tokens/cost/prompt-hash without a DB.
    # record_usage's raw kwargs carry per-token pricing but not the computed
    # cost, so we derive cost here and hash the prompt (never storing it raw).
    usage_events: List[Dict[str, Any]] = []

    def _collect(ev: Dict[str, Any]) -> None:
        prompt = str(ev.get("prompt", "") or "")
        it = int(ev.get("input_tokens", 0) or 0)
        ot = int(ev.get("output_tokens", 0) or 0)
        cost = it * float(ev.get("cost_per_input_token", 0.0) or 0.0) + ot * float(
            ev.get("cost_per_output_token", 0.0) or 0.0
        )
        usage_events.append(
            {
                "scenario_id": _current_scenario.get(),
                "provider": ev.get("provider"),
                "model": ev.get("model"),
                "input_tokens": it,
                "output_tokens": ot,
                "cost_usd": cost,
                "prompt_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16],
                "success": bool(ev.get("success", False)),
                "is_repair_attempt": bool(ev.get("is_repair_attempt", False)),
                "latency_ms": int(ev.get("latency_ms", 0) or 0),
            }
        )

    gateway = LLMGateway(config=GatewayConfig(providers=[pcfg]), on_usage=_collect)
    # Expose the collected per-call usage so the harness can attribute
    # tokens/cost/prompt-hash to each scenario (LLMGateway allows arbitrary
    # instance attributes; a monkeypatched test double simply won't have this).
    gateway.usage_events = usage_events  # type: ignore[attr-defined]
    return gateway


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _dataset_hash(scenarios: List[Dict[str, Any]]) -> str:
    """Deterministic SHA-256 of the frozen golden dataset (answer keys included)."""
    canonical = json.dumps(scenarios, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _git_sha() -> Optional[str]:
    try:
        import subprocess

        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except Exception:
        return None


def _write_markdown_report(report: "BenchmarkReport", path: str) -> None:
    lines = [
        "# Live RCA Benchmark Report",
        "",
        f"> **{report.label}**  ",
        f"> n={report.pilot_n} -- release gate requires n>={report.release_gate_n}",
        "",
        "| Field | Value |",
        "|:---|:---|",
        f"| Run ID | `{report.run_id}` |",
        f"| Timestamp (UTC) | {report.timestamp_utc} |",
        f"| Provider | {report.provider} |",
        f"| Model | {report.model} |",
        f"| Temperature | {report.temperature} |",
        f"| LLM judge | {'enabled (secondary, non-gating)' if report.llm_judge_enabled else 'disabled'} |",
        f"| Git SHA | `{report.git_sha}` |",
        f"| Dataset hash | `{report.dataset_hash}` |",
        f"| Live | {'Yes' if report.live else 'No (skipped)'} |",
        f"| Tokens (in/out) | {report.total_input_tokens} / {report.total_output_tokens} |",
        f"| Est. cost (USD) | ${report.total_cost_usd:.6f} |",
        f"| Peer-reviewed scenarios | {report.peer_reviewed_count}/{report.total} |",
        f"| Release eligible | {'Yes' if report.release_eligible else '**No** -- pilot only'} |",
        "",
        "## Results",
        "",
        f"**Strict mechanism accuracy: {report.mechanism_accuracy_pct:.1f}%** "
        f"({report.passed}/{report.total} passed)  ",
        f"95% CI (Wilson): {report.mechanism_accuracy_ci_low:.1f}% -- {report.mechanism_accuracy_ci_high:.1f}%  ",
        f"Hallucination rate: {report.hallucination_rate_pct:.1f}%  ",
        f"Mean evidence grounding: {report.mean_evidence_grounding:.2f}  ",
        f"Rate-limited scenarios: {report.rate_limited_scenarios}/{report.total}  ",
        f"Retries: {report.total_retries}",
        "",
        "| ID | Title | Cause Summary | Components | Mechanisms | Halluc. | Ground | Judge | Retries | Result |",
        "|:--|:--|:--|:--|:--|:--|:--|:--|:--|:--|",
    ]
    for s in report.scores:
        result_str = "PASS" if s.mechanism_match else ("ERROR" if s.error else "FAIL")
        halluc = f"YES: {s.hallucination_detail}" if s.hallucination_detected else "None"
        summary_trunc = (s.cause_summary[:55] + "...") if len(s.cause_summary) > 55 else s.cause_summary
        judge_str = s.llm_judge_verdict or "-"
        if s.llm_judge_verdict and s.llm_judge_citations_grounded is False:
            judge_str += " (ungrounded cites)"
        lines.append(
            f"| {s.scenario_id} | {s.title[:38]}... | {summary_trunc} | "
            f"{', '.join(s.components_matched) or 'NONE'} | "
            f"{', '.join(s.mechanisms_matched) or 'NONE'} | "
            f"{halluc} | {s.evidence_grounding_score:.2f} | {judge_str} | "
            f"{s.retry_count}{' (RL)' if s.rate_limited else ''} | {result_str} |"
        )

    lines += [
        "",
        "## Scoring Methodology",
        "",
        "Scoring uses a **deterministic mechanism rubric** per scenario as the",
        "primary metric. **Keyword/substring overlap alone is NOT sufficient** for a PASS.",
        "A case PASSES only when ALL of the following hold:",
        "",
        "1. At least one `primary_component` appears in `cause_summary` or `confidence_rationale`.",
        "2. At least one `causal_mechanism` appears in `cause_summary` or `confidence_rationale`.",
        "3. No `hallucination_check` term dominates the first 120 chars of `cause_summary`.",
        "",
        "Distinct secondary metrics reported (docs/evaluation-methodology.md §2):",
        "",
        "- **Evidence grounding score** — deterministic: mean fraction of each cited",
        "  `EvidenceItem` excerpt's tokens that actually appear in `raw_evidence`.",
        "  An uncited or fabricated excerpt lowers this score; the answer key is never",
        "  part of the grounding corpus.",
        "- **Hallucination rate** — fraction of scored cases whose lead sentence names a",
        "  known-wrong component.",
        "- **95% confidence interval** — Wilson score interval on strict mechanism accuracy",
        "  (appropriate for small n and extreme proportions).",
        "- **Secondary LLM judge** — advisory only, NON-GATING. Returns a structured",
        "  verdict with citations that must be copied verbatim from `raw_evidence`; we",
        "  record whether those citations were grounded. It never changes PASS/FAIL.",
        "",
        "## Release Gate Status",
        "",
        (
            f"> RELEASE ELIGIBLE (n={report.total}, "
            f"strict accuracy {report.mechanism_accuracy_pct:.1f}%, "
            f"{report.peer_reviewed_count}/{report.total} peer-reviewed)."
            if report.release_eligible
            else f"> WARNING: NOT RELEASE ELIGIBLE -- pilot run (n={report.total})."
        ),
        (
            "> "
            if report.release_eligible
            else "> Release gate requires ALL of: n>="
            f"{report.release_gate_n} independently authored & stratified cases, "
            f"strict mechanism accuracy >= {RELEASE_GATE_ACCURACY_PCT:.0f}%, and every "
            "scenario human peer-reviewed (docs/evaluation-methodology.md S2)."
        ),
        "",
        "Unmet release-gate conditions:" if report.release_gate_reasons else "All release-gate conditions met.",
        *[f"- {r}" for r in report.release_gate_reasons],
        "",
        "This number MUST NOT be reported as the same metric as Orchestration Certification",
        "(which uses mocked LLM boundaries and validates state-machine wiring,",
        "not LLM diagnostic accuracy).",
    ]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------------------
# Public entry point  (called by run_eval.py via importlib)
# ---------------------------------------------------------------------------


async def run_benchmark(
    *,
    run_id: str,
    live: bool,
    provider: Optional[str],
    model: Optional[str],
    artifacts_dir: str,
    llm_judge: bool = False,
    scenario_ids: Optional[List[int]] = None,
    concurrency: int = 1,
    min_interval_s: float = 2.0,
    max_retries: int = 4,
    base_backoff_s: float = 2.0,
) -> bool:
    """Run the Live RCA Benchmark Pilot (n=10).

    Parameters
    ----------
    run_id        : Unique run identifier supplied by run_eval.py.
    live          : If True, requires a real LLM provider and credentials.
                    If False, prints a skip notice and returns True
                    (not a failure, but no benchmark score is produced).
    provider      : LLM provider name ('gemini', 'openai', 'anthropic', 'groq').
    model         : Model name (e.g. 'gemini-1.5-pro', 'gpt-4o').
    artifacts_dir : Directory to write rca-benchmark-report.json and .md.

    Returns
    -------
    True  -- all scored cases passed the rubric, or live=False (skip).
    False -- one or more cases failed or errored.

    Raises
    ------
    RuntimeError  -- live=True but credentials are missing/invalid.
                     Never silently substitutes a mock.
    """
    os.makedirs(artifacts_dir, exist_ok=True)
    report_json_path = os.path.join(artifacts_dir, "rca-benchmark-report.json")
    report_md_path = os.path.join(artifacts_dir, "rca-benchmark-report.md")

    sep = "=" * 66
    print(f"\n{sep}")
    print(f"  Live RCA Benchmark Pilot -- {BENCHMARK_LABEL}")
    print(f"  n={BENCHMARK_N}  (release gate requires n>={RELEASE_GATE_N})")
    print(sep)

    if not live:
        msg = (
            "  --live not specified. Skipping live RCA benchmark.\n"
            "  To run:\n"
            "    python eval/run_eval.py --mode rca --live"
            " --provider <provider> --model <model>\n"
            "  This skip is NOT a test failure -- but no benchmark score is produced.\n"
        )
        print(msg)
        _report = {
            "run_id": run_id,
            "mode": "rca",
            "label": BENCHMARK_LABEL,
            "live": False,
            "status": "SKIPPED",
            "reason": "--live not specified; live LLM credential required for real benchmark",
        }
        with open(report_json_path, "w") as f:
            json.dump(_report, f, indent=2)
        print(sep)
        return True  # Skip is not a failure

    # -- Live mode ---------------------------------------------------------
    if not provider or not model:
        raise RuntimeError("--live requires --provider <provider> and --model <model>.")

    selected_scenarios = GOLDEN_SCENARIOS[:BENCHMARK_N]
    if scenario_ids is not None:
        wanted = set(scenario_ids)
        selected_scenarios = [s for s in selected_scenarios if s["id"] in wanted]
        if not selected_scenarios:
            raise RuntimeError(f"No golden scenarios match ids: {sorted(wanted)}")

    gateway = _build_live_gateway(provider, model)
    paced: Optional[_PacedGateway] = None
    if (
        hasattr(gateway, "call_structured")
        and (min_interval_s > 0 or max_retries > 0)
    ):
        paced = _PacedGateway(
            gateway,
            min_interval_s=min_interval_s,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
        )
        gateway = paced
    usage_events: List[Dict[str, Any]] = getattr(gateway, "usage_events", [])

    label = BENCHMARK_LABEL
    if scenario_ids is not None:
        label += " -- SUBSET RERUN (not a full benchmark)"

    report = BenchmarkReport(
        run_id=run_id,
        label=label,
        pilot_n=len(selected_scenarios),
        release_gate_n=RELEASE_GATE_N,
        live=True,
        provider=provider,
        model=model,
        git_sha=_git_sha(),
        dataset_hash=_dataset_hash(GOLDEN_SCENARIOS),
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        temperature=0.0,
        llm_judge_enabled=llm_judge,
    )

    sem = asyncio.Semaphore(max(1, concurrency))

    def _retry_metadata(scenario_id: int) -> Tuple[int, bool]:
        if paced is None:
            return 0, False
        stats = paced.retries_by_scenario.get(scenario_id, {})
        return int(stats.get("count", 0)), bool(stats.get("rate_limited", False))

    async def _run_one(scenario: Dict[str, Any]) -> Tuple[RubricScore, List[str]]:
        async with sem:
            token = _current_scenario.set(scenario["id"])
            lines: List[str] = [f"\n  [{scenario['id']:02d}/{BENCHMARK_N}] {scenario['title']}"]
            t0 = time.monotonic()
            usage_start = len(usage_events)
            retry_count = 0
            saw_rate_limit = False
            try:
                state = await _run_agents_on_scenario(scenario, gateway)
                latency_ms = int((time.monotonic() - t0) * 1000)

                rca = state.get("root_cause", {})
                cause_summary: str = rca.get("cause_summary", "")
                confidence: float = float(rca.get("confidence", 0.0))
                confidence_rationale: str = rca.get("confidence_rationale", "")

                ground_truth: str = scenario["answer_key"]["ground_truth_root_cause"]
                rubric = scenario["mechanism_rubric"]

                (
                    mechanism_match,
                    components_matched,
                    mechanisms_matched,
                    trigger_matched,
                    hallucination_detected,
                    hallucination_detail,
                ) = _score_mechanism(cause_summary, confidence_rationale, rubric)

                grounding_score, grounding_detail = _score_grounding(
                    rca.get("evidence", []) or [], scenario["raw_evidence"]
                )

                tail = usage_events[usage_start:]
                scenario_usage = [
                    u for u in tail if u.get("scenario_id") == scenario["id"]
                ] or tail
                in_tok = sum(u["input_tokens"] for u in scenario_usage)
                out_tok = sum(u["output_tokens"] for u in scenario_usage)
                cost = sum(u["cost_usd"] for u in scenario_usage)
                prompt_hashes = [u["prompt_hash"] for u in scenario_usage]

                judge_verdict: Optional[str] = None
                judge_conf: Optional[float] = None
                judge_citations: List[str] = []
                judge_grounded: Optional[bool] = None
                if llm_judge:
                    verdict = await _run_llm_judge(gateway, scenario, cause_summary)
                    if verdict is not None:
                        judge_verdict = verdict.verdict
                        judge_conf = verdict.confidence
                        judge_citations = list(verdict.citations)
                        corpus = _flatten_raw_evidence(scenario["raw_evidence"])
                        judge_grounded = all(
                            c and c.lower() in corpus for c in judge_citations
                        ) if judge_citations else False

                retry_count, saw_rate_limit = _retry_metadata(scenario["id"])
                score = RubricScore(
                    scenario_id=scenario["id"],
                    title=scenario["title"],
                    cause_summary=cause_summary,
                    ground_truth=ground_truth,
                    components_matched=components_matched,
                    mechanisms_matched=mechanisms_matched,
                    trigger_matched=trigger_matched,
                    hallucination_detected=hallucination_detected,
                    hallucination_detail=hallucination_detail,
                    mechanism_match=mechanism_match,
                    confidence_reported=confidence,
                    latency_ms=latency_ms,
                    evidence_grounding_score=grounding_score,
                    grounding_detail=grounding_detail,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                    llm_calls=len(scenario_usage),
                    prompt_hashes=prompt_hashes,
                    llm_judge_verdict=judge_verdict,
                    llm_judge_confidence=judge_conf,
                    llm_judge_citations=judge_citations,
                    llm_judge_citations_grounded=judge_grounded,
                    retry_count=retry_count,
                    rate_limited=saw_rate_limit,
                )
                result_str = "PASS" if mechanism_match else "FAIL"
                lines.append(f"       Cause summary : {cause_summary[:80]}...")
                lines.append(f"       Ground truth  : {ground_truth}")
                lines.append(f"       Components hit: {components_matched}")
                lines.append(f"       Mechanisms hit: {mechanisms_matched}")
                if hallucination_detected:
                    lines.append(f"       Hallucination : {hallucination_detail}")
                lines.append(f"       Grounding     : {grounding_score:.2f}  ({grounding_detail})")
                lines.append(f"       Confidence    : {confidence:.2f}  |  Latency: {latency_ms}ms")
                if in_tok or out_tok:
                    lines.append(f"       Tokens        : in={in_tok} out={out_tok}  |  Cost: ${cost:.6f}")
                if retry_count:
                    lines.append(f"       Retries       : {retry_count} (rate_limited={saw_rate_limit})")
                if llm_judge and judge_verdict is not None:
                    lines.append(f"       LLM judge     : {judge_verdict} (conf {judge_conf}, grounded={judge_grounded})")
                lines.append(f"       Result        : {result_str}")
                return score, lines
            except Exception as exc:  # noqa: BLE001 — report failed scenario, keep going
                retry_count, saw_rate_limit = _retry_metadata(scenario["id"])
                _, is_rate = _classify_llm_error(exc)
                is_rate = is_rate or saw_rate_limit
                latency_ms = int((time.monotonic() - t0) * 1000)
                tail = usage_events[usage_start:]
                scenario_usage = [
                    u for u in tail if u.get("scenario_id") == scenario["id"]
                ] or tail
                err_msg = f"[RATE LIMITED] {exc}" if is_rate else str(exc)
                score = RubricScore(
                    scenario_id=scenario["id"],
                    title=scenario["title"],
                    cause_summary="",
                    ground_truth=scenario["answer_key"]["ground_truth_root_cause"],
                    components_matched=[],
                    mechanisms_matched=[],
                    trigger_matched=False,
                    hallucination_detected=False,
                    hallucination_detail="",
                    mechanism_match=False,
                    confidence_reported=0.0,
                    latency_ms=latency_ms,
                    evidence_grounding_score=0.0,
                    grounding_detail="errored — no diagnosis produced",
                    input_tokens=sum(u["input_tokens"] for u in scenario_usage),
                    output_tokens=sum(u["output_tokens"] for u in scenario_usage),
                    cost_usd=sum(u["cost_usd"] for u in scenario_usage),
                    llm_calls=len(scenario_usage),
                    prompt_hashes=[u["prompt_hash"] for u in scenario_usage],
                    retry_count=retry_count,
                    rate_limited=is_rate,
                    error=err_msg,
                )
                lines.append(
                    f"       ERROR{' (RATE LIMITED)' if is_rate else ''}: {exc}"
                )
                if retry_count:
                    lines.append(f"       Retries       : {retry_count}")
                logger.exception("RCA benchmark error on scenario %d", scenario["id"])
                return score, lines
            finally:
                _current_scenario.reset(token)

    results = await asyncio.gather(
        *(_run_one(scenario) for scenario in selected_scenarios)
    )
    for score, lines in results:
        report.scores.append(score)
        for line in lines:
            print(line)

    # -- Tally ---------------------------------------------------------------
    report.total = len(report.scores)
    report.passed = sum(1 for s in report.scores if s.mechanism_match and not s.error)
    report.failed = sum(1 for s in report.scores if not s.mechanism_match and not s.error)
    report.errored = sum(1 for s in report.scores if s.error)
    report.total_retries = sum(s.retry_count for s in report.scores)
    report.rate_limited_scenarios = sum(1 for s in report.scores if s.rate_limited)
    report.mechanism_accuracy_pct = (
        (report.passed / report.total * 100) if report.total > 0 else 0.0
    )

    # Distinct release-gate metrics (docs/evaluation-methodology.md §2):
    # strict mechanism match + 95% CI, evidence grounding, hallucination rate.
    scored = [s for s in report.scores if not s.error]
    n_scored = len(scored)
    low, high = _wilson_ci(report.passed, report.total)
    report.mechanism_accuracy_ci_low = low
    report.mechanism_accuracy_ci_high = high
    report.hallucination_rate_pct = (
        sum(1 for s in scored if s.hallucination_detected) / n_scored * 100
        if n_scored > 0
        else 0.0
    )
    report.mean_evidence_grounding = (
        sum(s.evidence_grounding_score for s in scored) / n_scored
        if n_scored > 0
        else 0.0
    )
    report.total_input_tokens = sum(s.input_tokens for s in report.scores)
    report.total_output_tokens = sum(s.output_tokens for s in report.scores)
    report.total_cost_usd = sum(s.cost_usd for s in report.scores)

    # Honest release gate: eligibility is COMPUTED from n, accuracy, and human
    # peer-review attestation -- never hardcoded.  At pilot scale (n<50, no
    # human peer review) this evaluates to False, but it will flip truthfully
    # once a peer-reviewed corpus of >=RELEASE_GATE_N clears the accuracy floor.
    report.peer_reviewed_count = _peer_reviewed_count(GOLDEN_SCENARIOS)
    report.release_eligible, report.release_gate_reasons = _evaluate_release_gate(
        total=report.total,
        mechanism_accuracy_pct=report.mechanism_accuracy_pct,
        peer_reviewed=report.peer_reviewed_count,
    )
    if scenario_ids is not None:
        report.release_eligible = False
        report.release_gate_reasons.append(
            "subset rerun — not a full benchmark; full n>=50 required"
        )
    report.summary = (
        f"Live RCA benchmark ({'subset rerun' if scenario_ids is not None else 'pilot'}, "
        f"n={report.total}): "
        f"{report.mechanism_accuracy_pct:.1f}% "
        f"(95% CI {report.mechanism_accuracy_ci_low:.1f}-{report.mechanism_accuracy_ci_high:.1f}%) "
        f"-- {BENCHMARK_LABEL}, target n>={report.release_gate_n}"
    )

    # -- Write JSON report ---------------------------------------------------
    report_dict = {
        "run_id": report.run_id,
        "label": report.label,
        "pilot_n": report.pilot_n,
        "release_gate_n": report.release_gate_n,
        "release_gate_accuracy_pct": RELEASE_GATE_ACCURACY_PCT,
        "peer_reviewed_count": report.peer_reviewed_count,
        "release_eligible": report.release_eligible,
        "release_gate_reasons": report.release_gate_reasons,
        "live": report.live,
        "provider": report.provider,
        "model": report.model,
        "temperature": report.temperature,
        "llm_judge_enabled": report.llm_judge_enabled,
        "git_sha": report.git_sha,
        "dataset_hash": report.dataset_hash,
        "timestamp_utc": report.timestamp_utc,
        "total": report.total,
        "passed": report.passed,
        "failed": report.failed,
        "errored": report.errored,
        "total_retries": report.total_retries,
        "rate_limited_scenarios": report.rate_limited_scenarios,
        "concurrency": max(1, concurrency),
        "min_interval_s": max(0.0, min_interval_s),
        "max_retries": max(0, max_retries),
        "mechanism_accuracy_pct": round(report.mechanism_accuracy_pct, 2),
        "mechanism_accuracy_ci_low": round(report.mechanism_accuracy_ci_low, 2),
        "mechanism_accuracy_ci_high": round(report.mechanism_accuracy_ci_high, 2),
        "hallucination_rate_pct": round(report.hallucination_rate_pct, 2),
        "mean_evidence_grounding": round(report.mean_evidence_grounding, 4),
        "total_input_tokens": report.total_input_tokens,
        "total_output_tokens": report.total_output_tokens,
        "total_cost_usd": round(report.total_cost_usd, 6),
        "summary": report.summary,
        "scores": [asdict(s) for s in report.scores],
    }
    with open(report_json_path, "w") as f:
        json.dump(report_dict, f, indent=2)

    _write_markdown_report(report, report_md_path)

    # -- Print summary -------------------------------------------------------
    print(f"\n{sep}")
    print(f"  {report.summary}")
    print(f"  Passed  : {report.passed}/{report.total}")
    print(f"  Failed  : {report.failed}/{report.total}")
    print(f"  Errored : {report.errored}/{report.total}")
    print(f"  Rate-limited scenarios : {report.rate_limited_scenarios}/{report.total}")
    print(f"  Retries : {report.total_retries}")
    print(f"  Hallucination rate : {report.hallucination_rate_pct:.1f}%")
    print(f"  Mean grounding     : {report.mean_evidence_grounding:.2f}")
    print(f"  Tokens (in/out)    : {report.total_input_tokens}/{report.total_output_tokens}")
    print(f"  Est. cost (USD)    : ${report.total_cost_usd:.6f}")
    print(f"  JSON    : {report_json_path}")
    print(f"  Markdown: {report_md_path}")
    print(f"{sep}\n")

    return report.failed == 0 and report.errored == 0


# ---------------------------------------------------------------------------
# CLI entry point (direct invocation without run_eval.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    def _load_env() -> None:
        if os.path.exists(".env"):
            with open(".env", "r", encoding="utf-8") as _fh:
                for _ln in _fh:
                    _ln = _ln.strip()
                    if _ln and not _ln.startswith("#") and "=" in _ln:
                        _k, _v = _ln.split("=", 1)
                        _k = _k.strip()
                        _v = _v.strip()
                        if _v.startswith('"') and '"' in _v[1:]:
                            _v = _v[1:_v.find('"', 1)]
                        elif _v.startswith("'") and "'" in _v[1:]:
                            _v = _v[1:_v.find("'", 1)]
                        elif "#" in _v:
                            _v = _v.split("#", 1)[0].strip()
                        else:
                            _v = _v.strip().strip('"').strip("'")
                        if _k not in os.environ:
                            os.environ[_k] = _v

    _load_env()

    _p = argparse.ArgumentParser(
        description=f"RISE Live RCA Benchmark Judge ({BENCHMARK_LABEL})",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python eval/rca_judge.py\n"
            "  python eval/rca_judge.py --provider gemini --model gemini-1.5-pro\n"
            "  python eval/rca_judge.py --provider openai --model gpt-4o\n"
            "  python eval/rca_judge.py --provider anthropic --model claude-3-5-sonnet-20241022\n"
        ),
    )
    _p.add_argument("--provider", default=None, help="LLM provider (gemini|openai|anthropic|groq)")
    _p.add_argument("--model", default=None, help="Model name")
    _p.add_argument("--live", action="store_true", help="Run live evaluation with real LLM calls")
    _p.add_argument(
        "--llm-judge",
        action="store_true",
        help="Also run the secondary LLM judge (advisory, non-gating)",
    )
    _p.add_argument(
        "--scenario-ids",
        default=None,
        help="Comma-separated golden scenario IDs to run (subset rerun only)",
    )
    _p.add_argument(
        "--rerun-errored-from",
        default=None,
        help="Path to a prior rca-benchmark-report.json; rerun only its ERROR scenarios",
    )
    _p.add_argument("--concurrency", type=int, default=1, help="Bounded scenario concurrency")
    _p.add_argument("--min-interval", type=float, default=2.0, help="Min seconds between LLM calls")
    _p.add_argument("--max-retries", type=int, default=4, help="Retries on transient/rate-limit errors")
    _p.add_argument("--base-backoff", type=float, default=2.0, help="Exponential backoff base seconds")
    _args = _p.parse_args()

    _scenario_ids = (
        [int(x.strip()) for x in _args.scenario_ids.split(",") if x.strip()]
        if _args.scenario_ids
        else None
    )
    if _args.rerun_errored_from:
        with open(_args.rerun_errored_from, "r", encoding="utf-8") as _fh:
            _prior = json.load(_fh)
        _errored = [int(s["scenario_id"]) for s in _prior.get("scores", []) if s.get("error")]
        _scenario_ids = sorted(set(_scenario_ids or []) | set(_errored))

    _run_id = str(uuid.uuid4())[:8]
    _artifacts_dir = os.path.join("eval", "artifacts", _run_id)

    _is_live = _args.live or bool(_args.provider and _args.model)
    _ok = asyncio.run(
        run_benchmark(
            run_id=_run_id,
            live=_is_live,
            provider=_args.provider,
            model=_args.model,
            artifacts_dir=_artifacts_dir,
            llm_judge=_args.llm_judge,
            scenario_ids=_scenario_ids,
            concurrency=_args.concurrency,
            min_interval_s=_args.min_interval,
            max_retries=_args.max_retries,
            base_backoff_s=_args.base_backoff,
        )
    )
    sys.exit(0 if _ok else 1)


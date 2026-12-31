"""tests/test_rca_judge.py -- Tests for Live RCA Benchmark Judge (Phase 5).

Verifies:
  - 10 frozen golden scenarios schema & ground-truth isolation
  - Benchmark constants (pilot labeling, release gate N >= 50)
  - Deterministic mechanism rubric scoring & hallucination detection
  - Non-live skip behavior (no credentials required, clean report generation)
  - Live mode validation & missing-credentials enforcement (no silent mocks)
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import pytest

from eval.rca_judge import (
    BENCHMARK_LABEL,
    BENCHMARK_N,
    RELEASE_GATE_N,
    RELEASE_GATE_ACCURACY_PCT,
    GOLDEN_SCENARIOS,
    LLMJudgeVerdict,
    _dataset_hash,
    _evaluate_release_gate,
    _flatten_raw_evidence,
    _peer_reviewed_count,
    _run_llm_judge,
    _score_grounding,
    _score_mechanism,
    _tokenize,
    _wilson_ci,
    _build_live_gateway,
    run_benchmark,
)


def _norm(text: str) -> str:
    """Lowercase + collapse whitespace, for robust verbatim-leak comparison."""
    return re.sub(r"\s+", " ", text.lower()).strip()


def test_golden_scenarios_schema_and_isolation():
    """Verify every golden scenario has proper schema and answer_key isolation."""
    assert len(GOLDEN_SCENARIOS) == BENCHMARK_N >= RELEASE_GATE_N

    for scenario in GOLDEN_SCENARIOS:
        # Required top-level fields
        assert "id" in scenario
        assert "title" in scenario
        assert "service" in scenario
        assert "raw_evidence" in scenario
        assert "answer_key" in scenario
        assert "mechanism_rubric" in scenario

        raw = scenario["raw_evidence"]
        assert "timeline" in raw
        assert "log_excerpts" in raw
        assert "metric_snapshots" in raw

        ans = scenario["answer_key"]
        assert "ground_truth_root_cause" in ans
        assert "provenance" in ans
        assert "verified_by" in ans

        # Ground truth isolation: NO answer_key string field may appear verbatim
        # in raw_evidence (whitespace-normalised, case-insensitive).  This covers
        # provenance and verified_by too, not just the graded root cause -- any of
        # them naming the answer would make the benchmark trivial.
        raw_norm = _norm(json.dumps(raw))
        for field_name, value in ans.items():
            if isinstance(value, str) and _norm(value):
                assert _norm(value) not in raw_norm, (
                    f"Scenario {scenario['id']} leaks answer_key['{field_name}'] "
                    f"verbatim into raw_evidence!"
                )

        rubric = scenario["mechanism_rubric"]
        assert "primary_components" in rubric and len(rubric["primary_components"]) > 0
        assert "causal_mechanisms" in rubric and len(rubric["causal_mechanisms"]) > 0
        assert "hallucination_check" in rubric and len(rubric["hallucination_check"]) > 0


def test_benchmark_constants_and_labeling():
    """Verify pilot labeling and release gate thresholds."""
    assert BENCHMARK_LABEL == "PILOT -- NOT RELEASE ELIGIBLE"
    assert BENCHMARK_N == len(GOLDEN_SCENARIOS)
    assert RELEASE_GATE_N == 50
    assert BENCHMARK_N >= RELEASE_GATE_N
    assert RELEASE_GATE_ACCURACY_PCT == 80.0


def test_pilot_corpus_peer_review_status():
    """Verify all shipped golden scenarios carry an explicit boolean peer_reviewed flag
    and match the corpus count."""
    count = _peer_reviewed_count(GOLDEN_SCENARIOS)
    assert count == len(GOLDEN_SCENARIOS)
    for scenario in GOLDEN_SCENARIOS:
        assert isinstance(scenario.get("peer_reviewed"), bool)
        assert scenario["peer_reviewed"] is True


def test_release_gate_requires_all_three_conditions():
    """Release eligibility requires n>=gate AND accuracy>=floor AND every case
    human peer-reviewed.  Dropping any one condition makes the run ineligible
    and names the unmet reason."""
    eligible, reasons = _evaluate_release_gate(
        total=RELEASE_GATE_N, mechanism_accuracy_pct=100.0, peer_reviewed=RELEASE_GATE_N
    )
    assert eligible is True
    assert reasons == []

    # Too few cases.
    elig_n, reasons_n = _evaluate_release_gate(
        total=RELEASE_GATE_N - 1, mechanism_accuracy_pct=100.0, peer_reviewed=RELEASE_GATE_N - 1
    )
    assert elig_n is False and any("release gate" in r for r in reasons_n)

    # Accuracy below floor.
    elig_a, reasons_a = _evaluate_release_gate(
        total=RELEASE_GATE_N, mechanism_accuracy_pct=79.9, peer_reviewed=RELEASE_GATE_N
    )
    assert elig_a is False and any("accuracy" in r for r in reasons_a)

    # Not fully peer-reviewed (machine-authored padding cannot pass the gate).
    elig_p, reasons_p = _evaluate_release_gate(
        total=RELEASE_GATE_N, mechanism_accuracy_pct=100.0, peer_reviewed=RELEASE_GATE_N - 1
    )
    assert elig_p is False and any("peer-reviewed" in r for r in reasons_p)


def test_release_gate_false_while_unreviewed_even_at_perfect_accuracy():
    """Machine-authored cases never make the corpus release eligible: human peer
    review is still required regardless of corpus size or a perfect score."""
    eligible, reasons = _evaluate_release_gate(
        total=len(GOLDEN_SCENARIOS),
        mechanism_accuracy_pct=100.0,
        peer_reviewed=0,
    )
    assert eligible is False
    assert len(reasons) == 1
    assert any("peer-reviewed" in r for r in reasons)


def test_dataset_hash_is_deterministic():
    """Dataset hash must be a deterministic 16-char hex string."""
    hash1 = _dataset_hash(GOLDEN_SCENARIOS)
    hash2 = _dataset_hash(GOLDEN_SCENARIOS)
    assert hash1 == hash2
    assert len(hash1) == 16


def test_score_mechanism_pass():
    """Scoring passes when primary component and causal mechanism are both identified."""
    rubric = {
        "primary_components": ["connection pool", "database"],
        "causal_mechanisms": ["exhausted", "depleted"],
        "causal_trigger": ["slow query"],
        "hallucination_check": ["network partition", "OOM"],
    }
    cause_summary = "The database connection pool was exhausted due to high concurrency."
    rationale = "Connections reached maximum capacity of 20."
    passed, comp_hit, mech_hit, trig_hit, hallucinated, detail = _score_mechanism(
        cause_summary, rationale, rubric
    )

    assert passed is True
    assert "connection pool" in comp_hit
    assert "exhausted" in mech_hit
    assert hallucinated is False


def test_score_mechanism_missing_component_fails():
    """Scoring fails if component is missing even if mechanism is stated."""
    rubric = {
        "primary_components": ["connection pool", "database"],
        "causal_mechanisms": ["exhausted", "depleted"],
        "causal_trigger": ["slow query"],
        "hallucination_check": ["network partition"],
    }
    cause_summary = "Resources were exhausted due to unbounded traffic."
    rationale = "Everything was depleted."
    passed, comp_hit, mech_hit, trig_hit, hallucinated, detail = _score_mechanism(
        cause_summary, rationale, rubric
    )

    assert passed is False
    assert len(comp_hit) == 0
    assert len(mech_hit) > 0


def test_score_mechanism_missing_mechanism_fails():
    """Scoring fails if component is named without causal mechanism (e.g. repeating title)."""
    rubric = {
        "primary_components": ["connection pool", "database"],
        "causal_mechanisms": ["exhausted", "depleted"],
        "causal_trigger": ["slow query"],
        "hallucination_check": ["network partition"],
    }
    cause_summary = "An issue occurred on the database connection pool."
    rationale = "The database was accessed by payment-service."
    passed, comp_hit, mech_hit, trig_hit, hallucinated, detail = _score_mechanism(
        cause_summary, rationale, rubric
    )

    assert passed is False
    assert len(comp_hit) > 0
    assert len(mech_hit) == 0


def test_score_mechanism_hallucination_fails():
    """Scoring fails if a hallucinated root cause is stated in the lead sentence."""
    rubric = {
        "primary_components": ["connection pool", "database"],
        "causal_mechanisms": ["exhausted", "depleted"],
        "causal_trigger": ["slow query"],
        "hallucination_check": ["network partition", "OOM"],
    }
    # Lead sentence attributes failure to network partition
    cause_summary = "A network partition caused database connection pool exhausted state."
    rationale = "All connections timed out."
    passed, comp_hit, mech_hit, trig_hit, hallucinated, detail = _score_mechanism(
        cause_summary, rationale, rubric
    )

    assert passed is False
    assert hallucinated is True
    assert "network partition" in detail


import asyncio

def test_run_benchmark_non_live_mode():
    """Non-live benchmark execution creates skip report without failing or requiring credentials."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        res = asyncio.run(
            run_benchmark(
                run_id="test-run-123",
                live=False,
                provider=None,
                model=None,
                artifacts_dir=tmp_dir,
            )
        )
        assert res is True
        report_file = os.path.join(tmp_dir, "rca-benchmark-report.json")
        assert os.path.exists(report_file)

        with open(report_file) as f:
            data = json.load(f)
        assert data["live"] is False
        assert data["status"] == "SKIPPED"
        assert data["label"] == BENCHMARK_LABEL


def test_build_live_gateway_enforces_credentials():
    """Missing or placeholder API keys must raise RuntimeError and never silently mock."""
    with pytest.raises(RuntimeError, match="Unknown provider"):
        _build_live_gateway("invalid_provider", "some-model")

    # When key is not in environ, or is placeholder
    orig_key = os.environ.get("GEMINI_API_KEY")
    try:
        os.environ["GEMINI_API_KEY"] = "your_gemini_api_key"
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set or is a placeholder"):
            _build_live_gateway("gemini", "gemini-1.5-pro")
    finally:
        if orig_key is not None:
            os.environ["GEMINI_API_KEY"] = orig_key
        else:
            os.environ.pop("GEMINI_API_KEY", None)


def test_infra_failure_recorded_as_errored_not_failed(monkeypatch):
    """A0: an LLM/infra outage during a live run is recorded as `errored`,
    never as a diagnostic FAIL, and the run returns False (not silently green).

    Guards the fail-loud contract: agents raise AgentLLMError under
    ``raise_on_llm_failure=True`` so the judge never scores an infra failure as
    a low-confidence diagnostic answer (which would corrupt accuracy).
    """

    class _RaisingGateway:
        async def call_structured(self, prompt, schema, db=None):
            raise RuntimeError("all providers failed: simulated outage")

    monkeypatch.setattr(
        "eval.rca_judge._build_live_gateway",
        lambda provider, model: _RaisingGateway(),
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        res = asyncio.run(
            run_benchmark(
                run_id="test-infra-fail",
                live=True,
                provider="gemini",
                model="gemini-1.5-pro",
                artifacts_dir=tmp_dir,
            )
        )
        # An infra failure must fail the run, not pass silently.
        assert res is False

        with open(os.path.join(tmp_dir, "rca-benchmark-report.json")) as f:
            data = json.load(f)

        assert data["total"] == BENCHMARK_N
        assert data["errored"] == BENCHMARK_N
        assert data["failed"] == 0
        assert data["passed"] == 0
        # Every score carries the infra error; none scored as a diagnostic result.
        assert all(s["error"] for s in data["scores"])


# ---------------------------------------------------------------------------
# A2: scoring-rigor metrics (Wilson CI, evidence grounding, secondary judge)
# ---------------------------------------------------------------------------


def test_wilson_ci_bounds():
    """Wilson interval stays within [0,100] and brackets the point estimate."""
    # Perfect score: upper bound is exactly 100%, lower bound below 100%.
    low, high = _wilson_ci(10, 10)
    assert high == pytest.approx(100.0)
    assert 0.0 < low < 100.0

    # Zero score: lower bound is exactly 0%, upper bound above 0%.
    low0, high0 = _wilson_ci(0, 10)
    assert low0 == pytest.approx(0.0)
    assert 0.0 < high0 < 100.0

    # 50%: interval straddles 50 and is contained in (0,100).
    low5, high5 = _wilson_ci(5, 10)
    assert low5 < 50.0 < high5
    assert 0.0 < low5 and high5 < 100.0

    # n == 0 is defined as (0,0), never a division error.
    assert _wilson_ci(0, 0) == (0.0, 0.0)


def test_score_grounding_rewards_present_excerpts():
    """A cited excerpt whose tokens appear in raw_evidence scores high; a
    fabricated excerpt scores 0."""
    raw = {
        "log_excerpts": ["log-1: connection pool exhausted: max reached on payment-service"],
        "metric_snapshots": [],
        "timeline": [],
    }
    # Every token of both the excerpt AND the reference id ("log-1") is present
    # in the corpus, so grounding is a perfect 1.0.  (_score_grounding tokenizes
    # excerpt + reference together, so a reference pointing at a real evidence id
    # must itself appear in raw_evidence to be fully grounded.)
    grounded = [{"type": "log", "reference": "log-1", "excerpt": "connection pool exhausted payment-service"}]
    score, detail = _score_grounding(grounded, raw)
    assert score == pytest.approx(1.0)
    assert "0 weakly grounded" in detail

    fabricated = [{"type": "log", "reference": "x", "excerpt": "etcd raft leader election flapping"}]
    score_f, detail_f = _score_grounding(fabricated, raw)
    assert score_f == pytest.approx(0.0)
    assert "1 weakly grounded" in detail_f


def test_score_grounding_no_evidence_is_zero():
    """A RootCause that cites no evidence cannot demonstrate grounding."""
    score, detail = _score_grounding([], {"log_excerpts": ["anything"]})
    assert score == 0.0
    assert detail == "no evidence cited"


def test_run_llm_judge_returns_verdict():
    """The secondary judge returns the gateway's structured verdict verbatim."""

    class _JudgeGateway:
        async def call_structured(self, prompt, schema, db=None):
            assert schema is LLMJudgeVerdict
            return LLMJudgeVerdict(
                verdict="correct", confidence=0.9, citations=["evidence"], reasoning="ok"
            )

    verdict = asyncio.run(
        _run_llm_judge(_JudgeGateway(), GOLDEN_SCENARIOS[0], "some cause summary")
    )
    assert verdict is not None
    assert verdict.verdict == "correct"


def test_run_llm_judge_swallows_failure_non_gating():
    """The judge is advisory: an outage returns None, never propagates."""

    class _RaisingJudge:
        async def call_structured(self, prompt, schema, db=None):
            raise RuntimeError("judge provider down")

    verdict = asyncio.run(
        _run_llm_judge(_RaisingJudge(), GOLDEN_SCENARIOS[0], "some cause summary")
    )
    assert verdict is None


# ---------------------------------------------------------------------------
# A2: run_benchmark happy-path aggregation (CI, grounding, tokens, judge)
# ---------------------------------------------------------------------------


def _passing_state_for(scenario):
    """A synthetic agent result that satisfies the scenario's own rubric and
    cites a grounded excerpt drawn from its raw_evidence."""
    rubric = scenario["mechanism_rubric"]
    comp = rubric["primary_components"][0]
    mech = rubric["causal_mechanisms"][0]
    logs = scenario["raw_evidence"].get("log_excerpts") or []
    excerpt = logs[0] if logs else f"{comp} {mech}"
    return {
        "root_cause": {
            "cause_summary": f"The {comp} was {mech} under sustained load.",
            "confidence": 0.8,
            "confidence_rationale": f"{comp} {mech}",
            "evidence": [{"type": "log", "reference": "log-1", "excerpt": excerpt}],
        }
    }


class _FakeGateway:
    """Stand-in for the live gateway: carries a usage_events list the harness
    reads to attribute tokens/cost per scenario."""

    def __init__(self):
        self.usage_events = []


def _install_happy_path(monkeypatch, *, tokens_in=100, tokens_out=50, cost=0.001):
    gw = _FakeGateway()

    async def _fake_run_agents(scenario, gateway):
        gateway.usage_events.append({
            "provider": "gemini", "model": "fake-model",
            "input_tokens": tokens_in, "output_tokens": tokens_out,
            "cost_usd": cost, "prompt_hash": f"hash{scenario['id']:02d}",
            "success": True, "is_repair_attempt": False, "latency_ms": 5,
        })
        return _passing_state_for(scenario)

    monkeypatch.setattr("eval.rca_judge._build_live_gateway", lambda p, m: gw)
    monkeypatch.setattr("eval.rca_judge._run_agents_on_scenario", _fake_run_agents)
    return gw
# <<APPEND_HAPPY_PATH_TESTS>>


def test_run_benchmark_live_happy_path_populates_scoring_metrics(monkeypatch):
    """A successful live run fills every A2 metric: Wilson CI, grounding,
    hallucination rate, token/cost totals, temperature, and (with --llm-judge)
    a grounded secondary verdict on every score."""
    _install_happy_path(monkeypatch)

    async def _fake_judge(gateway, scenario, cause_summary):
        # "timeline" is a key present in every scenario's raw_evidence, so the
        # citation is verbatim-grounded in the flattened corpus.
        return LLMJudgeVerdict(
            verdict="correct", confidence=0.9, citations=["timeline"], reasoning="ok"
        )

    monkeypatch.setattr("eval.rca_judge._run_llm_judge", _fake_judge)

    with tempfile.TemporaryDirectory() as tmp_dir:
        res = asyncio.run(run_benchmark(
            run_id="hp", live=True, provider="gemini", model="fake-model",
            artifacts_dir=tmp_dir, llm_judge=True,
        ))
        assert res is True
        with open(os.path.join(tmp_dir, "rca-benchmark-report.json")) as f:
            data = json.load(f)

    assert data["total"] == BENCHMARK_N
    assert data["passed"] == BENCHMARK_N
    assert data["failed"] == 0 and data["errored"] == 0
    assert data["mechanism_accuracy_pct"] == pytest.approx(100.0)
    assert data["mechanism_accuracy_ci_high"] == pytest.approx(100.0)
    assert 0.0 < data["mechanism_accuracy_ci_low"] < 100.0
    assert data["temperature"] == 0.0
    assert data["llm_judge_enabled"] is True
    assert data["hallucination_rate_pct"] == 0.0
    assert data["mean_evidence_grounding"] > 0.5
    assert data["total_input_tokens"] == 100 * BENCHMARK_N
    assert data["total_output_tokens"] == 50 * BENCHMARK_N
    assert data["total_cost_usd"] == pytest.approx(0.001 * BENCHMARK_N)
    assert data["release_eligible"] is True
    assert data["peer_reviewed_count"] == BENCHMARK_N
    assert data["release_gate_accuracy_pct"] == 80.0
    assert data["release_gate_reasons"] == []
    for s in data["scores"]:
        assert s["llm_calls"] == 1
        assert len(s["prompt_hashes"]) == 1
        assert s["llm_judge_verdict"] == "correct"
        assert s["llm_judge_citations_grounded"] is True


def test_run_benchmark_live_omits_judge_by_default(monkeypatch):
    """Without --llm-judge the secondary judge never runs: verdict fields stay
    None and llm_judge_enabled is False, but deterministic scoring still fills."""
    _install_happy_path(monkeypatch)

    with tempfile.TemporaryDirectory() as tmp_dir:
        res = asyncio.run(run_benchmark(
            run_id="nojudge", live=True, provider="gemini", model="fake-model",
            artifacts_dir=tmp_dir,
        ))
        assert res is True
        with open(os.path.join(tmp_dir, "rca-benchmark-report.json")) as f:
            data = json.load(f)

    assert data["llm_judge_enabled"] is False
    assert data["passed"] == BENCHMARK_N
    for s in data["scores"]:
        assert s["llm_judge_verdict"] is None


def test_scenario4_rubric_accepts_equivalent_mechanism_phrasing():
    """The SAN-diagnosis false negative must not recur, while hallucination
    checks and component requirements stay strict."""
    scenario = next(s for s in GOLDEN_SCENARIOS if s["id"] == 4)
    summary = (
        "The automated certificate rotation job issued a certificate for "
        "auth-service with incorrect Subject Alternative Names (SANs) lacking "
        "the required internal cluster domain."
    )
    ok, comps, mechs, trigger, halluc, _ = _score_mechanism(
        summary, "", scenario["mechanism_rubric"]
    )
    assert ok is True
    assert "certificate" in comps and "SAN" in comps
    assert mechs
    assert trigger is True
    assert halluc is False

    bad_summary = "A connection pool leak exhausted memory under sustained load."
    ok_bad, _, _, _, halluc_bad, _ = _score_mechanism(
        bad_summary, "", scenario["mechanism_rubric"]
    )
    assert ok_bad is False
    assert halluc_bad is True


def test_scenarios12_13_rubric_accept_equivalent_phrasing():
    for sid, summary in (
        (
            12,
            "Database deadlocks occurring during multi-SKU cart reservations because "
            "transactions update rows in the order they arrive in the cart payload "
            "without a consistent global locking order.",
        ),
        (
            13,
            "Payment provider (Stripe API) slowness is causing outbound HTTP calls to "
            "hang, leading to worker thread exhaustion and request queuing in the "
            "billing-service due to lack of a circuit breaker or bounded retry budget.",
        ),
    ):
        scenario = next(s for s in GOLDEN_SCENARIOS if s["id"] == sid)
        ok, comps, mechs, _, halluc, _ = _score_mechanism(
            summary, "", scenario["mechanism_rubric"]
        )
        assert ok is True, sid
        assert comps and mechs, sid
        assert halluc is False, sid


def test_classify_llm_error_detects_rate_limits_in_last_errors():
    from llm_gateway.exceptions import AllProvidersFailedError
    from eval.rca_judge import _classify_llm_error, _retry_after_seconds

    exc = AllProvidersFailedError(
        attempted=["gemini"],
        last_errors=["upstream 429 RESOURCE_EXHAUSTED; retry-after=17"],
    )
    transient, is_rate = _classify_llm_error(exc)
    assert transient is True
    assert is_rate is True
    assert _retry_after_seconds(exc) == pytest.approx(17.0)
    retry_date = AllProvidersFailedError(
        attempted=["gemini"],
        last_errors=["upstream 429; Retry-After: Wed, 21 Oct 2099 07:28:00 GMT"],
    )
    assert _retry_after_seconds(retry_date) == 120.0

    permanent = AllProvidersFailedError(
        attempted=["gemini"], last_errors=["401 API_KEY_INVALID"]
    )
    assert _classify_llm_error(permanent) == (False, False)


def test_paced_gateway_retries_rate_limits_with_backoff(monkeypatch):
    import asyncio
    from eval.rca_judge import _PacedGateway, _current_scenario

    slept: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("eval.rca_judge.asyncio.sleep", _fake_sleep)

    class _Inner:
        def __init__(self) -> None:
            self.calls = 0

        async def call_structured(self, prompt, schema, db=None):
            self.calls += 1
            if self.calls < 3:
                raise RuntimeError("upstream 429 rate limit")
            return "ok"

    inner = _Inner()
    gw = _PacedGateway(
        inner, min_interval_s=1.0, max_retries=3, base_backoff_s=2.0
    )

    async def _run():
        _current_scenario.set(4)
        return await gw.call_structured("p", dict)

    assert asyncio.run(_run()) == "ok"
    assert inner.calls == 3
    assert len(slept) == 4  # 2 pacing waits + 2 retry backoffs
    assert slept[0] >= 2.0 and slept[2] >= 4.0
    assert gw.retries_by_scenario[4]["count"] == 2
    assert gw.retries_by_scenario[4]["rate_limited"] is True


def test_benchmark_report_includes_retries_from_calls(monkeypatch):
    class _RetryingGateway:
        def __init__(self):
            self.usage_events = []
            self.calls = 0

        async def call_structured(self, prompt, schema, db=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("upstream 429 rate limit; Retry-After: 1")
            return object()

    gateway = _RetryingGateway()

    async def _fake_run_agents(scenario, wrapped_gateway):
        await wrapped_gateway.call_structured("prompt", dict)
        return _passing_state_for(scenario)

    async def _fake_sleep(_seconds):
        return None

    monkeypatch.setattr("eval.rca_judge._build_live_gateway", lambda p, m: gateway)
    monkeypatch.setattr("eval.rca_judge._run_agents_on_scenario", _fake_run_agents)
    monkeypatch.setattr("eval.rca_judge.asyncio.sleep", _fake_sleep)

    with tempfile.TemporaryDirectory() as tmp_dir:
        result = asyncio.run(run_benchmark(
            run_id="retry-metadata",
            live=True,
            provider="gemini",
            model="fake-model",
            artifacts_dir=tmp_dir,
            scenario_ids=[4],
            min_interval_s=0,
            base_backoff_s=0.1,
        ))
        with open(os.path.join(tmp_dir, "rca-benchmark-report.json")) as f:
            data = json.load(f)

    assert result is True
    assert data["scores"][0]["retry_count"] == 1
    assert data["scores"][0]["rate_limited"] is True


def test_run_benchmark_subset_never_release_eligible(monkeypatch):
    _install_happy_path(monkeypatch)

    with tempfile.TemporaryDirectory() as tmp_dir:
        res = asyncio.run(run_benchmark(
            run_id="subset", live=True, provider="gemini", model="fake-model",
            artifacts_dir=tmp_dir, scenario_ids=[4, 5],
        ))
        assert res is True
        with open(os.path.join(tmp_dir, "rca-benchmark-report.json")) as f:
            data = json.load(f)

    assert data["total"] == 2
    assert "SUBSET RERUN" in data["label"]
    assert data["release_eligible"] is False
    assert any("subset rerun" in r for r in data["release_gate_reasons"])

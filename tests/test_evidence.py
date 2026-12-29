"""La puntuación de fusión no se confunde con evidencia calibrada."""

from kronrag.evaluation.calibration import calibration
from kronrag.providers import Target
from kronrag.retrieval.config import EvidencePolicy, RetrievalConfig
from kronrag.retrieval.evidence import decide, profile


def test_evidence_uses_exact_profile_and_signal():
    config = RetrievalConfig(rerank=10)
    target = Target("http://localhost", "modelo")
    fingerprint = profile("index-1", "model-1", target, config)
    policy = EvidencePolicy(signal="rerank", minimum=0.5, profile=fingerprint)
    data = {"rank": 1, "score": 0.7}
    found = [{"fusion": {"rank": 1, "score": 0.9}, "rerank": data}]
    assert (
        decide(signals=found, warnings=[], signal="rerank", fingerprint=fingerprint).status
        == "unknown"
    )
    assert (
        decide(
            signals=found, warnings=[], signal="rerank", fingerprint=fingerprint, policy=policy
        ).status
        == "sufficient"
    )
    low = [{"rerank": {"score": 0.2, "rank": 1}}]
    assert (
        decide(
            signals=low, warnings=[], signal="rerank", fingerprint=fingerprint, policy=policy
        ).status
        == "insufficient"
    )
    assert (
        decide(
            signals=[*low, {}], warnings=[], signal="rerank", fingerprint=fingerprint, policy=policy
        ).status
        == "unknown"
    )
    assert decide(signals=[], warnings=[]).status == "insufficient"
    assert decide(signals=[], warnings=["falló"]).status == "unknown"
    assert profile("index-2", "model-1", target, config) != fingerprint
    assert profile("index-1", "model-1", target, RetrievalConfig(rerank=2)) != fingerprint
    assert profile("index-1", "model-2", target, config) != fingerprint
    assert (
        profile("index-1", "model-1", target, config.model_copy(update={"evidence": policy}))
        == fingerprint
    )


def test_calibration_does_not_fit_on_held_out_questions():
    def row(split, answerable, score):
        return {
            "split": split,
            "answerable": answerable,
            "evidence": {"score": score, "reason": "uncalibrated"},
        }

    adjustment = [row("ajuste", True, 0.9), row("ajuste", False, 0.2)]
    good = [row("prueba", True, 0.9), row("prueba", False, 0.1)]
    bad = [row("prueba", True, 0.1), row("prueba", False, 0.9)]
    first = calibration(adjustment + good)
    second = calibration(adjustment + bad)
    assert first["threshold"] == second["threshold"]
    assert first["meets_r7"] is True
    assert second["meets_r7"] is False
    assert second["prueba"]["false_rejection_rate"] == 1


def test_search_context_evidence_is_fail_safe(api, provider, work):
    provider.score = lambda *_: 0.8
    connection = api(
        "POST",
        "/connections",
        201,
        json={
            "name": "orden",
            "kind": "rerank",
            "base_url": provider.url,
            "model": "falso",
            "boundary": "local",
        },
    )["id"]
    base = api.base(rerank_id=connection, retrieval={"mode": "lexical", "rerank": 10})
    api.text(base, "Contrato de arriendo: plazo de 30 días.")
    work()
    body = {"query": "plazo", "knowledge_base_ids": [base]}
    initial = api("POST", "/search", json=body)["evidence"]
    assert initial["status"] == "unknown"
    assert initial["signal"] == "rerank"
    assert initial["score"] == 0.8
    assert initial["profile"]
    conf = api("GET", f"/knowledge-bases/{base}")["retrieval"]
    conf["evidence"] = {"signal": "rerank", "minimum": 0.7, "profile": initial["profile"]}
    api("PATCH", f"/knowledge-bases/{base}", json={"retrieval": conf})
    for endpoint in ("/search", "/context"):
        assert api("POST", endpoint, json=body)["evidence"]["status"] == "sufficient"
    conf["evidence"]["minimum"] = 0.9
    api("PATCH", f"/knowledge-bases/{base}", json={"retrieval": conf})
    assert api("POST", "/search", json=body)["evidence"]["status"] == "insufficient"
    overridden = {**body, "retrieval": {"top_k": 1}}
    assert api("POST", "/search", json=overridden)["evidence"]["status"] == "unknown"
    assert (
        api("POST", "/search", json={**body, "query": "ornitorrinco"})["evidence"]["status"]
        == "insufficient"
    )
    assert (
        api("POST", "/search", json={**body, "retrieval": {"rerank": 0}})["evidence"]["status"]
        == "unknown"
    )

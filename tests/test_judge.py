import json
import pytest
from friction_miner.judge import judge_episodes, cache_key, select_episodes, validate_verdict, configured_model, JudgeError


def test_bounded_context_preserves_final_requests_and_outcomes_without_growing_budget():
    from friction_miner.judge import excerpt
    ep = episode()
    ep["context"] = {
        "user": "How do I resume?\n<pasted_content>" + "background " * 400 + "</pasted_content>\nContinue making the game now.",
        "previous_user": "Earlier request. " + "context " * 300 + "Final correction: keep both projects active.",
        "before": ["I started investigating. " + "details " * 300 + "The repair is complete; checks passed."],
        "after": "Update. " + "details " * 300 + "No external action was taken.",
    }
    cut = excerpt(ep)["context"]
    for key, limit in (("user", 2600), ("previous_user", 1800), ("after", 1800)):
        assert len(cut[key]) == limit
        assert cut[key].startswith(ep["context"][key][:20])
        assert cut[key].endswith(ep["context"][key][-45:])
        assert "middle omitted; context incomplete" in cut[key]
        assert f"source={len(ep['context'][key])} chars" in cut[key]
    assert len(cut["before"][0]) == 1600
    assert cut["before"][0].endswith("The repair is complete; checks passed.")
    v = verdict(ep)
    v["evidence_quote"] = "Continue making the game now."
    validate_verdict(v, ep)
    v["evidence_quote"] = "middle omitted; context incomplete"
    with pytest.raises(JudgeError):
        validate_verdict(v, ep)


def test_short_context_is_unchanged():
    from friction_miner.judge import bounded_excerpt
    assert bounded_excerpt("A complete request.", 1800) == "A complete request."


def episode(n=0, source="codex"):
    return {"id": f"ep-{n}", "source": source, "session_id": str(n // 2), "rule_hits": ["correction"],
            "context": {"user": "No, I asked you to fix it.", "before": ["You could fix it."], "after": "I will fix it."}, "judge": None}


def verdict(ep):
    return {"id": ep["id"], "is_friction": True, "severity": 2, "agent_cause": "recommended_instead_of_doing",
            "user_cause": "none", "why": "Agent offered advice for an action request.", "evidence_quote": "No, I asked you to fix it.", "better_user_message": ""}


def test_cache_hit_and_cap(tmp_path):
    eps = [episode(i) for i in range(8)]
    calls = []
    def runner(batch):
        calls.extend(e["id"] for e in batch)
        return [verdict(e) for e in batch]
    stats = judge_episodes(eps, "codex", 3, tmp_path, runner=runner)
    assert len(calls) == 3 and stats["judged_new"] == 3
    assert sum(e["judge"] is not None for e in eps) == 3
    fresh = [episode(i) for i in range(8)]
    stats = judge_episodes(fresh, "codex", 3, tmp_path, runner=lambda b: pytest.fail("cache miss"))
    assert stats["cache_hits"] == 3
    assert all(e["judge"]["cached"] for e in fresh if e["judge"])


def test_cache_invalidates_with_context_backend_model():
    ep = episode()
    initial = cache_key(ep, "codex", "a")
    assert initial != cache_key(ep, "claude", "a")
    assert initial != cache_key(ep, "codex", "b")
    ep["context"]["after"] = "Different response"
    assert initial != cache_key(ep, "codex", "a")


def test_partial_batch_resumes_without_rejudging_successes(tmp_path):
    eps = [episode(i) for i in range(3)]
    calls = []
    def runner(batch):
        calls.append([e["id"] for e in batch])
        return [verdict(batch[0])] if len(calls) == 1 else [verdict(e) for e in batch]
    stats = judge_episodes(eps, "codex", 3, tmp_path, runner=runner)
    assert stats["failed"] == 0 and stats["judged_new"] == 3
    assert calls[0][0] not in calls[1]


def test_quote_validation_and_types():
    ep = episode()
    v = verdict(ep)
    v["evidence_quote"] = "An invented quote"
    with pytest.raises(JudgeError):
        validate_verdict(v, ep)
    v = verdict(ep)
    v["is_friction"] = "true"
    with pytest.raises(JudgeError):
        validate_verdict(v, ep)


def test_selection_deterministic_and_both_sources():
    eps = [episode(i) for i in range(40)] + [episode(50, "claude")]
    chosen = select_episodes(eps, 4)
    assert chosen == select_episodes(list(reversed(eps)), 4)
    assert {e["source"] for e in chosen} == {"claude", "codex"}


def test_none_never_calls_judge(tmp_path):
    assert judge_episodes([episode()], "none", 100, tmp_path, runner=lambda b: pytest.fail())["calls"] == 0


def test_default_model_tracks_codex_config_but_explicit_override_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.delenv("FRICTION_MINER_CODEX_MODEL", raising=False)
    (tmp_path / "config.toml").write_text('model = "synthetic-model"\ndeveloper_instructions = "ignored"', encoding="utf-8")
    assert configured_model("codex") == "synthetic-model"
    monkeypatch.setenv("FRICTION_MINER_CODEX_MODEL", "override-model")
    assert configured_model("codex") == "override-model"


def test_old_attribution_cache_is_not_reused_and_new_provenance_survives(tmp_path, monkeypatch):
    import friction_miner.judge as judge
    current_version = judge.PROMPT_VERSION
    monkeypatch.setattr(judge, "PROMPT_VERSION", "v2.0")
    old = verdict(episode())
    old["user_cause"] = "vague_ask"
    judge_episodes([episode()], "codex", 1, tmp_path, runner=lambda batch: [old])
    monkeypatch.setattr(judge, "PROMPT_VERSION", current_version)
    calls = []
    def runner(batch):
        calls.append(True)
        result = verdict(batch[0])
        result["better_user_message"] = "Please complete the repair and show the check."
        return [result]
    fresh = [episode()]
    judge_episodes(fresh, "codex", 1, tmp_path, runner=runner)
    assert calls == [True]
    assert fresh[0]["judge"]["user_cause"] == "none"
    assert fresh[0]["judge"]["better_user_message"]
    assert fresh[0]["judge"]["prompt_version"] == current_version
    resumed = [episode()]
    judge_episodes(resumed, "codex", 1, tmp_path, runner=lambda batch: pytest.fail("unexpected rejudge"))
    assert resumed[0]["judge"]["prompt_version"] == current_version
    assert resumed[0]["judge"]["user_cause"] == "none"

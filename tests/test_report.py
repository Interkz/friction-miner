"""Synthetic evidence only: report safety and citation integrity."""
import json
import re

from friction_miner.report import _bar_chart, _project_labels, _timeline, write_report


def test_rerender_reconciles_stale_totals_and_marks_legacy_attribution(tmp_path):
    data = {"episodes": [episode(1), episode(2, positive=False)],
            "summary": {"candidates": 999, "judged": 998, "confirmed_friction": 997}}
    original_verdict = dict(data["episodes"][0]["judge"])
    write_report(data, tmp_path)
    saved = json.loads((tmp_path / "findings.json").read_text("utf-8"))
    assert saved["summary"]["candidates"] == 2
    assert saved["summary"]["judged"] == 2
    assert saved["summary"]["confirmed_friction"] == 1
    assert saved["episodes"][0]["judge"] == original_verdict
    for name in ("index.html", "fixes.md"):
        rendered = (tmp_path / name).read_text("utf-8")
        assert "not experimentally established causes" in rendered
        assert "2 stored judgments" in rendered
        assert "have not been rejudged" in rendered
    from friction_miner.judge import PROMPT_VERSION
    for e in data["episodes"]:
        e["judge"]["prompt_version"] = PROMPT_VERSION
    write_report(data, tmp_path)
    assert "stored judgments" not in (tmp_path / "fixes.md").read_text("utf-8")


def episode(i, agent="stopped_early", user="no_finish_line", positive=True):
    return {"id": f"synthetic-{i}", "source": "codex", "session_id": "fake-session",
            "timestamp": "2026-09-04T12:00:00Z", "project": "synthetic-project", "model": "fake-model",
            "rule_hits": ["nudge"], "context": {"user": "Continue the example.", "before": ["One example."], "after": "Another example."},
            "judge": {"is_friction": positive, "severity": 2, "agent_cause": agent, "user_cause": user,
                      "why": "The synthetic task was unfinished.", "evidence_quote": "Continue the example."}}


def test_report_fix_citations_are_real_and_match_cause(tmp_path):
    episodes = [episode(i) for i in range(4)] + [episode(5, "overbuilt", "vague_ask"), episode(6, positive=False)]
    data = {"episodes": episodes, "summary": {"sessions": 1, "human_turns": 12, "continue_count": 6}}
    write_report(data, tmp_path)
    assert data["metrics"]["judged_friction"] == 5
    assert data["metrics"]["agent_causes"]["stopped_early"] == 4
    assert len(data["fixes"]) == 2
    by_id = {e["id"]: e for e in episodes}
    for fix in data["fixes"]:
        assert len(set(fix["episode_ids"])) >= 3
        for eid in fix["episode_ids"]:
            assert by_id[eid]["judge"]["is_friction"] is True
            assert by_id[eid]["judge"][fix["side"] + "_cause"] == fix["cause"]
    assert (tmp_path / "fixes.md").exists()
    assert json.loads((tmp_path / "findings.json").read_text("utf-8"))["fixes"] == data["fixes"]


def test_report_escapes_transcript_html_and_script_data(tmp_path):
    injection = '</script><script>alert("owned")</script><img src=x onerror=alert(1)>'
    e = episode(1)
    e["project"] = injection
    e["context"]["user"] = injection
    e["judge"]["evidence_quote"] = injection
    write_report({"episodes": [e], "summary": {}}, tmp_path)
    html = (tmp_path / "index.html").read_text("utf-8")
    assert injection not in html
    assert "\\u003c/script\\u003e" in html
    assert "&lt;/script&gt;" in html
    assert "connect-src 'none'" in html
    assert "innerHTML" not in html
    assert json.loads((tmp_path / "findings.json").read_text("utf-8"))["episodes"][0]["project"] == injection


def test_unjudged_candidates_never_claim_confirmed_causes(tmp_path):
    episodes = [episode(i) for i in range(3)]
    for e in episodes:
        e["judge"] = None
    data = {"episodes": episodes, "summary": {}}
    write_report(data, tmp_path)
    assert data["metrics"]["judged_friction"] == 0
    assert data["metrics"]["agent_causes"] == {}
    assert data["fixes"]
    assert all(f["provisional"] for f in data["fixes"])
    assert all(len(f["episode_ids"]) >= 3 for f in data["fixes"])


def test_no_manufactured_fixes_below_evidence_threshold(tmp_path):
    data = {"episodes": [episode(1), episode(2)], "summary": {}}
    write_report(data, tmp_path)
    assert data["fixes"] == []
    assert "Evidence threshold not met" in (tmp_path / "index.html").read_text("utf-8")


def test_empty_report_is_valid(tmp_path):
    data = {"episodes": [], "summary": {"sessions": 0, "human_turns": 0}, "metadata": {"redacted": True}}
    write_report(data, tmp_path)
    assert data["metrics"]["candidate_episodes"] == 0
    assert "REDACTED COPY" in (tmp_path / "index.html").read_text("utf-8")


def test_project_labels_are_short_distinct_and_keep_full_tooltips():
    projects = [r"C:\Users\person\work\alpha", r"C:\Users\person\work\beta",
                r"C:\Users\person\other\alpha", r"D:\elsewhere\work\alpha"]
    names = _project_labels(projects)
    assert names[projects[1]] == "beta"
    assert len(set(names.values())) == len(projects)
    assert names[projects[2]] == "other / alpha"
    assert "Users" not in " ".join(names.values())
    html = _bar_chart(dict.fromkeys(projects, 2), projects=True)
    for project in projects:
        assert f'title="{project}"' in html


def test_timeline_uses_elapsed_days_not_observation_indices():
    episodes = [episode(i) for i in range(3)]
    for e, day in zip(episodes, ("01", "02", "11")):
        e["timestamp"] = f"2026-09-{day}T12:00:00Z"
    html = _timeline(episodes)
    positions = [float(x) for x in re.findall(r'<circle cx="([\d.]+)"', html)]
    assert len(positions) == 3
    assert round((positions[2] - positions[1]) / (positions[1] - positions[0])) == 9
    assert "elapsed calendar days" in html


def test_previous_human_request_in_evidence_and_search(tmp_path):
    e = episode(1)
    e["context"]["previous_user"] = "Build the synthetic sample first."
    write_report({"episodes": [e], "summary": {}}, tmp_path)
    html = (tmp_path / "index.html").read_text("utf-8")
    assert "Previous human request" in html
    assert html.index("Previous human request") < html.index("Previous agent turn")
    assert "e.context?.previous_user" in html
    assert "Build the synthetic sample first." in html


def test_grouped_user_template_matches_three_related_causes(tmp_path):
    causes = ["vague_ask", "question_meant_action", "no_finish_line"]
    episodes = [episode(i, agent="none", user=cause) for i, cause in enumerate(causes)]
    episodes += [episode(7, agent="none", user="none"), episode(8, agent="none", user="other:unrelated")]
    data = {"episodes": episodes, "summary": {}}
    write_report(data, tmp_path)
    assert len(data["fixes"]) == 1
    fix = data["fixes"][0]
    assert fix["cause"] == "prompt_contract"
    assert fix["evidence_side"] == "user"
    assert set(fix["causes"]) == set(causes)
    assert len(set(fix["episode_ids"])) == 3
    by_id = {e["id"]: e for e in episodes}
    for eid in fix["episode_ids"]:
        assert by_id[eid]["judge"]["is_friction"] is True
        assert by_id[eid]["judge"]["user_cause"] in fix["causes"]
    assert "not three episodes per cause" in (tmp_path / "fixes.md").read_text("utf-8")
    assert set(data["metrics"]["user_causes"]) == set(causes) | {"other:unrelated"}


def test_two_related_user_episodes_never_create_grouped_template(tmp_path):
    data = {"episodes": [episode(1, "none", "vague_ask"), episode(2, "none", "no_finish_line")], "summary": {}}
    write_report(data, tmp_path)
    assert data["fixes"] == []


def test_user_workaround_cites_agent_failures_without_inventing_user_fault(tmp_path):
    episodes = [episode(1, user="none"), episode(2, user="none"), episode(3, "recommended_instead_of_doing", "none"), episode(4, "regression", "none")]
    data = {"episodes": episodes, "summary": {}}
    write_report(data, tmp_path)
    user_fixes = [f for f in data["fixes"] if f["side"] == "user"]
    assert len(user_fixes) == 1
    fix = user_fixes[0]
    assert fix["cause"] == "execution_request_workaround"
    assert fix["evidence_side"] == "agent"
    assert len(set(fix["episode_ids"])) == 3
    by_id = {e["id"]: e for e in episodes}
    for eid in fix["episode_ids"]:
        assert by_id[eid]["judge"]["is_friction"] is True
        assert by_id[eid]["judge"]["agent_cause"] in fix["causes"]
    assert data["metrics"]["user_causes"] == {}
    assert "these citations do not establish user fault" in (tmp_path / "index.html").read_text("utf-8")


def test_two_agent_failures_never_create_user_workaround(tmp_path):
    data = {"episodes": [episode(1, user="none"), episode(2, user="none")], "summary": {}}
    write_report(data, tmp_path)
    assert data["fixes"] == []


def test_worst_session_is_readable_and_searchable(tmp_path):
    e = episode(1)
    e["project"] = r"C:\Users\person\Documents\example-project"
    data = {"episodes": [e], "summary": {}}
    write_report(data, tmp_path)
    html = (tmp_path / "index.html").read_text("utf-8")
    worst = data["metrics"]["worst_session"]
    assert worst["session_id"] == "fake-session"
    assert worst["project"] == e["project"]
    assert worst["date"] == "2026-09-04"
    assert worst["source"] == "codex"
    assert "example-project · 2026-09-04" in html
    assert 'data-session="fake-session"' in html
    assert 'title="fake-session"' in html

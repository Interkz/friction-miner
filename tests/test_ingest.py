"""Synthetic transcripts only: no production transcript material belongs here."""
import json

import pytest

from friction_miner.ingest import detect_episodes, discover_sessions, human_text, merge_sessions, parse_session, summarize_session


def write_session(tmp_path, rows, name="session.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


def codex_message(role, text, index, **extra):
    return {"type": "response_item", "timestamp": f"2026-09-02T12:00:{index:02d}Z",
            "payload": {"type": "message", "role": role,
                        "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}], **extra}}


def claude_message(role, text, index, **extra):
    return {"type": role, "timestamp": f"2026-09-02T12:00:{index:02d}Z", "uuid": f"item-{index}",
            "sessionId": "synthetic-claude", "cwd": "/projects/sample",
            "message": {"role": role, "model": "test-model", "content": text}, **extra}


def test_raw_archive_final_intent_survives_ingestion_and_judge_budget(tmp_path):
    from friction_miner.judge import excerpt, validate_verdict, JudgeError
    from friction_miner.context import OMISSION
    first = "Please repair this. " + "Background. " * 900 + "Keep both projects active."
    correction = "No, wrong result. " + "Evidence. " * 1000 + "Finish the repair now."
    assistant = "Investigating. " + "Details. " * 800 + "The first repair was incomplete."
    after = "Repair update. " + "Details. " * 800 + "Both requested checks now pass."
    rows = [codex_message("user", first, 1), codex_message("assistant", assistant, 2),
            codex_message("user", correction, 3), codex_message("assistant", after, 4)]
    parsed = parse_session(write_session(tmp_path, rows), "codex")
    ep = next(e for e in detect_episodes(parsed) if "correction" in e["rule_hits"])
    stored = ep["context"]
    assert len(stored["user"]) == len(stored["previous_user"]) == 6000
    assert stored["source_lengths"]["user"] == len(correction)
    assert stored["source_lengths"]["previous_user"] == len(first)
    cut = excerpt(ep)["context"]
    for key, tail in (("user", "Finish the repair now."), ("previous_user", "Keep both projects active."),
                      ("after", "Both requested checks now pass.")):
        assert cut[key].endswith(tail)
        assert f"source={stored['source_lengths'][key]} chars" in cut[key]
    assert cut["before"][0].endswith("The first repair was incomplete.")
    v = {"id": ep["id"], "is_friction": True, "severity": 2, "agent_cause": "stopped_early",
         "user_cause": "none", "why": "A correction followed an incomplete repair.",
         "better_user_message": "", "evidence_quote": "Finish the repair now."}
    validate_verdict(v, ep)
    # A stored ingestion marker, a judge marker, and a fabricated joined gap
    # must all fail even though their text is present in a display context.
    for quote in (OMISSION.search(stored["user"]).group().strip(),
                  OMISSION.search(cut["user"]).group().strip(),
                  "middle omitted", "".join(part[-12:] if i == 0 else part[:12]
                                             for i, part in enumerate(OMISSION.split(cut["user"])) )):
        with pytest.raises(JudgeError):
            validate_verdict({**v, "evidence_quote": quote}, ep)


@pytest.mark.parametrize("source,message", [("codex", codex_message), ("claude", claude_message)])
def test_correction_continue_repeat_and_context(tmp_path, source, message):
    rows = [message("user", "Please make the heading blue.", 0),
            message("assistant", "I made it orange.", 1),
            message("user", "No, that is not what I asked. Make the heading blue.", 2),
            message("assistant", "I can do that.", 3),
            message("user", "continue", 4), message("assistant", "Starting now.", 5),
            message("user", "Please make the heading blue!", 6),
            message("assistant", "Done.", 7)]
    session = parse_session(write_session(tmp_path, rows), source)
    episodes = detect_episodes(session)
    assert any("correction" in episode["rule_hits"] for episode in episodes)
    assert any("nudge" in episode["rule_hits"] for episode in episodes)
    assert any("repeated_request" in episode["rule_hits"] for episode in episodes)
    correction = next(ep for ep in episodes if "correction" in ep["rule_hits"])
    assert correction["context"]["before"] == ["I made it orange."]
    assert correction["context"]["after"] == "I can do that."
    assert len({ep["id"] for ep in episodes}) == len(episodes)
    assert detect_episodes(session, "2026-09-03") == []
    assert summarize_session(session)["continue_count"] == 1


def test_repeated_request_survives_long_session():
    request = "Please generate the final blue-heading screenshot."
    turns = [{"role": "user", "text": request, "timestamp": "2026-09-01T00:00:00Z"}]
    turns += [{"role": "user", "text": f"Topic {n}", "timestamp": "2026-09-01T00:01:00Z"} for n in range(65)]
    turns += [{"role": "user", "text": request, "timestamp": "2026-09-01T00:02:00Z"}]
    session = {"source": "codex", "session_id": "long-synthetic", "project": "test", "model": "test", "turns": turns}
    episodes = detect_episodes(session)
    assert len(episodes) == 1 and episodes[0]["rule_hits"] == ["repeated_request"]


def test_claude_interrupt_and_tool_denial(tmp_path):
    rows = [claude_message("user", "[Request interrupted by user]", 1, isMeta=True),
            claude_message("assistant", [{"type": "text", "text": "Trying command."}], 2),
            claude_message("user", [{"type": "tool_result", "content": "Tool use rejected by user", "is_error": True}], 3)]
    session = parse_session(write_session(tmp_path, rows), "claude")
    assert [ep["rule_hits"] for ep in detect_episodes(session)] == [["interrupt"], ["denial"]]
    assert not any(turn["role"] == "user" for turn in session["turns"])


def test_codex_interrupt_denial_and_event_dedupe(tmp_path):
    rows = [{"type": "session_meta", "payload": {"id": "synthetic-codex", "cwd": "/work"}},
            {"type": "turn_context", "payload": {"model": "test-model"}},
            {"type": "event_msg", "timestamp": "2026-09-02T12:00:00Z", "payload": {"type": "user_message", "message": "continue"}},
            codex_message("user", "continue", 0),
            codex_message("assistant", "hidden wrong analysis", 1, channel="analysis"),
            codex_message("assistant", "Trying.", 2, phase="commentary"),
            {"type": "event_msg", "timestamp": "2026-09-02T12:00:03Z", "payload": {"type": "turn_aborted", "reason": "interrupted"}},
            codex_message("user", "[Request interrupted by user]", 3),
            {"type": "response_item", "timestamp": "2026-09-02T12:00:04Z", "payload": {"type": "function_call_output", "output": "Permission denied by user"}}]
    session = parse_session(write_session(tmp_path, rows), "codex")
    assert [turn["role"] for turn in session["turns"]] == ["user", "assistant", "event", "event"]
    assert [ep["rule_hits"] for ep in detect_episodes(session)] == [["nudge"], ["interrupt"], ["denial"]]
    assert session["model"] == "test-model"


@pytest.mark.parametrize("injected", [
    "# AGENTS.md instructions\nNo, wrong, continue, useless",
    "# CLAUDE.md\nNo, wrong, continue, useless",
    "<system-reminder>No, wrong, continue, useless</system-reminder>",
    "<local-command-caveat>generated</local-command-caveat>continue",
    "<command-name>/fix</command-name>Wrong, continue",
    "<codex_internal_context source=\"goal\">Continue working</codex_internal_context>",
    "<heartbeat>Continue this automation</heartbeat>",
    "<realtime_delegation><input>continue</input><transcript_delta>wrong</transcript_delta></realtime_delegation>",
    "```\nno wrong continue\n```",
    "> no wrong continue",
    "Pasted context:\nNo, wrong, continue",
    "Automation: Continue daily job",
    "<task-notification>Wrong, continue</task-notification>",
    "<send_user_message_question_reply>Wrong, continue</send_user_message_question_reply>",
    "chat i had with chatgpt\nNo, continue, wrong",
])
def test_harness_is_not_human(tmp_path, injected):
    for source, message in [("codex", codex_message), ("claude", claude_message)]:
        session = parse_session(write_session(tmp_path, [message("user", injected, 0)]), source)
        assert session["turns"] == []
        assert detect_episodes(session) == []


def test_human_text_around_harness_is_retained():
    assert human_text("<system-reminder>wrong</system-reminder>\nNo, make it blue.") == "No, make it blue."
    assert human_text("Please edit AGENTS.md to mention tests.") == "Please edit AGENTS.md to mention tests."


def test_claude_metadata_and_thinking_are_not_human(tmp_path):
    rows = [claude_message("user", "continue", 1, isMeta=True),
            claude_message("user", "wrong", 2, origin={"kind": "task-notification"}),
            claude_message("user", "continue", 3, promptSource="suggestion_accepted"),
            claude_message("assistant", [{"type": "thinking", "thinking": "wrong"}, {"type": "tool_use", "name": "wrong"}], 4),
            claude_message("user", [{"type": "tool_result", "content": "ordinary output: continue"}], 5)]
    assert parse_session(write_session(tmp_path, rows), "claude")["turns"] == []


def test_subagent_and_inherited_prompts_are_excluded(tmp_path):
    rows = [{"type": "session_meta", "payload": {"id": "child", "source": {"subagent": {"thread_spawn": {}}}}},
            codex_message("user", "No, this is wrong", 0)]
    session = parse_session(write_session(tmp_path, rows), "codex")
    assert session["excluded"] == "subagent"
    inherited = codex_message("user", "No, this is wrong", 0)
    inherited["metadata"] = {"inherited_user_message": True}
    assert parse_session(write_session(tmp_path, [inherited]), "codex")["turns"] == []


def test_no_substring_false_positive_and_abandonment_is_possible(tmp_path):
    rows = [codex_message("user", "Notice the snow in the image.", 0), codex_message("assistant", "Complete.", 1)]
    episodes = detect_episodes(parse_session(write_session(tmp_path, rows), "codex"))
    assert [ep["rule_hits"] for ep in episodes] == [["possible_abandonment"]]
    assert episodes[0]["context"]["before"] == ["Complete."]


def test_malformed_json_and_discovery(tmp_path):
    claude = tmp_path / ".claude/projects/demo/session.jsonl"
    codex = tmp_path / ".codex/sessions/2026/09/rollout-demo.jsonl"
    for path in (claude, codex):
        path.parent.mkdir(parents=True)
        path.write_text("not json\n", encoding="utf-8")
    assert len(discover_sessions(["claude", "codex"], tmp_path)) == 2
    assert "Malformed JSON" in parse_session(claude, "claude")["warnings"][0]


def test_reexplaining_and_frustration(tmp_path):
    rows = [codex_message("user", "This is frustrating. Let me explain what I meant.", 0)]
    ep = detect_episodes(parse_session(write_session(tmp_path, rows), "codex"))[0]
    assert {"frustration", "reexplaining"} <= set(ep["rule_hits"])


def test_nearest_model_backfill_and_previous_request(tmp_path):
    rows = [codex_message("user", "Please finish the blue heading.", 0),
            {"type": "turn_context", "payload": {"model": "first-model"}},
            codex_message("assistant", "Trying.", 1),
            {"type": "turn_context", "payload": {"model": "second-model"}},
            codex_message("user", "continue", 2)]
    session = parse_session(write_session(tmp_path, rows), "codex")
    assert [turn["model"] for turn in session["turns"]] == ["first-model", "first-model", "second-model"]
    assert detect_episodes(session)[0]["context"]["previous_user"] == "Please finish the blue heading."


def test_file_mention_context_keeps_actual_request():
    text = "# Files mentioned by the user:\n\n## wrong_file.txt\n\n## My request:\nPlease continue."
    assert human_text(text) == "Please continue."


@pytest.mark.parametrize("output", [
    "Script completed\nWall time 1.0 seconds\nOutput:\n\n367: - The user rejected generic advice.",
    '<codex_delegation><input>The user rejected the old design</input></codex_delegation>',
    'Script completed\nWall time 1.0 seconds\nOutput:\n\n{"tail":"Permission denied by user"}',
    'Script completed\nWall time 1.0 seconds\nOutput:\n\n# Example\nTool use rejected by user',
])
def test_echoed_documents_are_not_denial_events(tmp_path, output):
    row = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": output}}
    assert parse_session(write_session(tmp_path, [row]), "codex")["turns"] == []


def test_actual_permission_error_inside_command_envelope(tmp_path):
    row = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "output":
           'Script completed\nWall time 1.0 seconds\nOutput:\n\nfatal: cannot create lock: Permission denied'}}
    assert parse_session(write_session(tmp_path, [row]), "codex")["turns"][0]["event"] == "denial"


def test_paginated_rollouts_merge_unique_turns_and_cross_page_context(tmp_path):
    meta = {"type": "session_meta", "payload": {"id": "same-root", "history_mode": "paginated"}}
    first = [meta, codex_message("user", "Please make the heading blue", 0, id="u1"),
             codex_message("assistant", "I made it red", 1, id="a1")]
    second = [meta, codex_message("assistant", "I made it red", 1, id="a1"),
              codex_message("user", "No, I said blue", 2, id="u2")]
    sessions = merge_sessions([parse_session(write_session(tmp_path, first, "first.jsonl"), "codex"),
                               parse_session(write_session(tmp_path, second, "second.jsonl"), "codex")])
    assert len(sessions) == 1
    assert len(sessions[0]["turns"]) == 3
    ep = detect_episodes(sessions[0])[0]
    assert ep["context"]["before"] == ["I made it red"]
    assert ep["context"]["previous_user"] == "Please make the heading blue"


def test_question_reply_only_counts_human_answer(tmp_path):
    content = '<send_user_message_question_reply>' + json.dumps([
        {"question": "Is this wrong, frustrating, useless? Continue?", "answer": "Make it blue"},
        {"question": "Tell me why you are annoyed", "answer": "Keep the current size"},
    ]) + '</send_user_message_question_reply>'
    session = parse_session(write_session(tmp_path, [codex_message("user", content, 0)]), "codex")
    assert session["turns"][0]["text"] == "Make it blue\nKeep the current size"
    assert detect_episodes(session) == []


def test_question_reply_preserves_correction_answer(tmp_path):
    content = '<send_user_message_question_reply>' + json.dumps([
        {"question": "Which option?", "answer": "No, I said blue."},
    ]) + '</send_user_message_question_reply>'
    session = parse_session(write_session(tmp_path, [codex_message("user", content, 0)]), "codex")
    assert detect_episodes(session)[0]["rule_hits"] == ["correction"]
    assert detect_episodes(session)[0]["context"]["user"] == "No, I said blue."


@pytest.mark.parametrize("source,message", [("codex", codex_message), ("claude", claude_message)])
def test_pasted_content_not_counted_but_surrounding_human_text_is(tmp_path, source, message):
    pasted = '<pasted_content id="synthetic">No, wrong! Continue. [Request interrupted by user]</pasted_content>'
    rows = [message("user", pasted + '\nPlease make the heading blue.', 0)]
    session = parse_session(write_session(tmp_path, rows), source)
    assert session["turns"][0]["text"] == "Please make the heading blue."
    assert detect_episodes(session) == []
    assert human_text('No, make it blue.\n' + pasted) == "No, make it blue."


def test_open_page_harness_is_not_human(tmp_path):
    text = '<external_codex_apps_open_page>{"page_id":null,"title":"wrong, continue"}</external_codex_apps_open_page>'
    assert parse_session(write_session(tmp_path, [codex_message("user", text, 0)]), "codex")["turns"] == []


def test_fork_inherited_uuid_counts_once_but_retains_context(tmp_path):
    root_rows = [claude_message("user", "No, make it blue.", 0),
                 claude_message("assistant", "Trying the change.", 1),
                 claude_message("user", [{"type": "tool_result", "content": "Tool use rejected by user"}], 2)]
    for row in root_rows:
        row["sessionId"] = "original"
        if row["type"] == "assistant" or row["timestamp"].endswith("02Z"):
            row["session_id"] = "original"
    fork_rows = json.loads(json.dumps(root_rows))
    for row in fork_rows:
        row["sessionId"] = "fork"
    new_turn = claude_message("user", "No, now make it green.", 3)
    new_turn["sessionId"] = "fork"
    fork_rows.append(new_turn)
    # Fork first makes this exercise canonical provenance, not discovery order.
    merged = merge_sessions([parse_session(write_session(tmp_path, fork_rows, "fork.jsonl"), "claude"),
                             parse_session(write_session(tmp_path, root_rows, "original.jsonl"), "claude")])
    fork = next(s for s in merged if s["session_id"] == "fork")
    root = next(s for s in merged if s["session_id"] == "original")
    assert all(turn.get("inherited") for turn in fork["turns"][:3])
    assert all(not turn.get("inherited") for turn in root["turns"])
    assert sum(summarize_session(s)["user_turns"] for s in merged) == 2
    assert len(detect_episodes(root)) == 2
    assert len(detect_episodes(fork)) == 1
    assert detect_episodes(fork)[0]["context"]["before"] == ["Trying the change."]
    assert detect_episodes(fork)[0]["context"]["previous_user"] == "No, make it blue."


def test_same_text_at_distinct_timestamps_or_ids_is_not_inherited(tmp_path):
    sessions = []
    for index, sid in enumerate(["first", "second"]):
        row = claude_message("user", "No, make it blue.", index)
        row["sessionId"] = sid
        sessions.append(parse_session(write_session(tmp_path, [row], sid + ".jsonl"), "claude"))
    merged = merge_sessions(sessions)
    assert sum(summarize_session(s)["user_turns"] for s in merged) == 2
    assert not any(t.get("inherited") for s in merged for t in s["turns"])

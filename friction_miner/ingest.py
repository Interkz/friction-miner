"""Read local transcript formats without importing or executing their contents.

Rules produce *candidates*, not diagnoses. In particular a final assistant
message is only a possible abandonment: normal completion looks identical.
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
from .context import bounded_excerpt


def discover_sessions(sources: list[str], home: Path | None = None) -> list[tuple[str, Path]]:
    home = Path(home) if home is not None else Path.home()
    result = []
    for source in dict.fromkeys(sources):
        if source == "claude":
            paths = (home / ".claude" / "projects").glob("*/*.jsonl")
        elif source == "codex":
            paths = (home / ".codex" / "sessions").glob("**/rollout-*.jsonl")
        else:
            raise ValueError(f"Unknown source: {source}")
        result.extend((source, path) for path in sorted(paths) if path.is_file())
    return result


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content
                         if isinstance(part, dict) and part.get("type") in {"text", "input_text", "output_text"})
    return ""


_HARNESS_TAGS = (
    "system-reminder", "local-command-caveat", "local-command-stdout", "local-command-stderr",
    "command-message", "command-name", "command-args", "bash-input", "bash-stdout", "bash-stderr",
    "environment_context", "INSTRUCTIONS", "skills_instructions", "recommended_plugins",
    "codex_internal_context", "heartbeat", "task-notification", "realtime_delegation",
    "codex_delegation", "in-app-browser-context", "untrusted_text", "pasted_context", "pasted_content",
    "context", "skill", "user_instructions", "turn_aborted", "image", "file",
    "send_user_message_question_reply", "external_codex_apps_writing_block_edits", "external_codex_apps_open_page",
)
_HARNESS_START = re.compile(
    r"^\s*(?:#\s*(?:AGENTS|CLAUDE)\.md\b|Automation:\s|Message Type:\s*(?:NEW_TASK|MESSAGE|FINAL_ANSWER)|"
    r"This session is being continued from a previous conversation|"
    r"The user requests that you|You are (?:an? |the )?(?:AI |coding )?(?:assistant|agent)|"
    r"Base directory for this skill:|## Referenced (?:chats with Codex|ChatGPT conversation):)", re.I)


def human_text(text: str) -> str:
    """Remove identifiable machine/pasted blocks; never guess from role alone.

    Unmarked pasted prose cannot be distinguished reliably from typed prose.
    This deliberately leaves ordinary human requests containing filenames intact.
    """
    if _HARNESS_START.search(text):
        return ""
    def extract_reply(match):
        try:
            replies = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            return ""
        if not isinstance(replies, list):
            return ""
        # The question is assistant-authored; only the submitted answer is the
        # human's input (including choices selected by the human).
        return "\n".join(reply["answer"] for reply in replies
                         if isinstance(reply, dict) and isinstance(reply.get("answer"), str))

    text = re.sub(r"<send_user_message_question_reply\b[^>]*>(.*?)</send_user_message_question_reply\s*>",
                  extract_reply, text, flags=re.I | re.S)
    if re.match(r"\s*# Files mentioned by the user:", text, re.I):
        text = re.split(r"(?im)^## My request:\s*", text, maxsplit=1)[-1] if re.search(r"(?im)^## My request:", text) else ""
    # A slash command's expanded prompt is generated, including text outside tags.
    if re.search(r"<(?:command-name|local-command-caveat)\b", text, re.I):
        return ""
    for tag in _HARNESS_TAGS:
        text = re.sub(rf"<{re.escape(tag)}\b[^>]*>.*?</{re.escape(tag)}\s*>", "", text, flags=re.I | re.S)
    text = re.sub(r"```.*?(?:```|\Z)", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*>.*$", "", text)
    # Explicitly pasted/referenced material is evidence, not the author's words.
    text = re.sub(r"(?ims)^\s*(?:pasted (?:context|transcript|output)|(?:begin|start) pasted (?:context|text))\s*:.*\Z", "", text)
    text = re.sub(r"(?ims)^\s*(?:chat|conversation) i had with (?:chatgpt|claude|codex)\b.*\Z", "", text)
    return text.strip()


_INTERRUPT = re.compile(r"\[Request interrupted by user(?: for tool use)?\]", re.I)
_DENIAL = re.compile(
    r"(?:tool (?:use|call|execution) (?:was )?(?:rejected|denied)|"
    r"(?:user (?:rejected|denied|declined)|(?:rejected|denied|declined) by (?:the )?user)|"
    r"permission (?:request )?(?:was )?denied|approval (?:request )?(?:was )?(?:denied|rejected)|"
    r"automatic approval review rejected)", re.I)


def _tool_event(text: str) -> str | None:
    # Unwrap the standard command envelope, but never mine document text for
    # ordinary prose such as "the user rejected a proposal".
    beginning = re.sub(r"^Script completed\s*\nWall time[^\n]*\nOutput:\s*", "", text.strip(), flags=re.I)
    if beginning.startswith(("<", "#", "---", "[{'")):
        return None
    if beginning.startswith("{"):
        try:
            envelope = json.loads(beginning)
        except json.JSONDecodeError:
            return None
        if not isinstance(envelope, dict) or "output" not in envelope or envelope.get("exit_code") in (None, 0):
            return None
        beginning = str(envelope["output"])
    beginning = beginning[:1200]
    if _INTERRUPT.match(beginning):
        return "interrupt"
    if re.match(r"(?:The user doesn['’]t want to proceed|(?:Error(?::| executing tool:|\s)|"
                r"Tool (?:use|call|execution)\s|User\s|Permission\s|Approval\s|Automatic approval\s))", beginning, re.I) and _DENIAL.search(beginning):
        return "denial"
    if any(re.match(r"\s*(?:fatal:|error:|PermissionError:|OSError:|bash:|sh:)", line, re.I)
           and _DENIAL.search(line) for line in beginning.splitlines()[:8]):
        return "denial"
    return None


def parse_session(path: Path, source: str) -> dict:
    path = Path(path)
    session = {"source": source, "session_id": path.stem, "project": "unknown", "model": None,
               "turns": [], "warnings": []}
    rows = []
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        rows.append(row)
                except json.JSONDecodeError:
                    session["warnings"].append(f"Malformed JSON at line {number}; skipped")
    except OSError as exc:
        session["warnings"].append(f"Cannot read session: {exc.strerror}")
        return session
    seen_ids = set()
    # Prefer canonical response items where both old event stream and response
    # stream carry the same user/assistant message. Count repetitions only once.
    canonical = Counter()
    if source == "codex":
        for row in rows:
            payload = row.get("payload", {})
            if row.get("type") == "session_meta":
                session["session_id"] = payload.get("id") or payload.get("session_id") or path.stem
                session["project"] = payload.get("cwd") or session["project"]
                origin = payload.get("source") or payload.get("thread_source")
                if isinstance(origin, dict) and "subagent" in origin:
                    session["warnings"].append("Subagent session excluded: inherited prompts are not new human input")
                    session["excluded"] = "subagent"
                    return session
            if row.get("type") == "response_item" and payload.get("type") == "message":
                canonical[(payload.get("role"), _text(payload.get("content")))] += 1

    def add(role, text, timestamp, event=None, identity=None):
        if not text.strip():
            return
        if identity:
            if identity in seen_ids:
                return
            seen_ids.add(identity)
        turn = {"role": role, "text": text.strip(), "timestamp": timestamp or "", "model": session["model"]}
        if identity:
            turn["message_id"] = identity
        if source == "claude":
            # Fork copies rewrite sessionId but often retain session_id, allowing
            # merge_sessions to attribute shared UUIDs to the original session.
            turn["origin_session_id"] = row.get("session_id") or row.get("sessionId") or session["session_id"]
        if event:
            turn["event"] = event
            # Same interrupt can occur both as turn_aborted and a message marker.
            if session["turns"] and session["turns"][-1].get("event") == event:
                return
        session["turns"].append(turn)

    def update_model(model):
        if model:
            session["model"] = model
            # A prompt commonly precedes its first turn_context. Fill only the
            # still-unknown prefix, never rewrite history after a model switch.
            for prior in reversed(session["turns"]):
                if prior["model"]:
                    break
                prior["model"] = model

    for row in rows:
        timestamp = row.get("timestamp", "")
        kind = row.get("type")
        if source == "claude":
            session["session_id"] = row.get("sessionId") or session["session_id"]
            session["project"] = row.get("cwd") or session["project"]
            message = row.get("message") or {}
            if not isinstance(message, dict):
                continue
            update_model(message.get("model"))
            if row.get("isSidechain"):
                continue
            content = message.get("content")
            if kind == "assistant":
                add("assistant", _text(content), timestamp, identity=row.get("uuid"))
            elif kind == "user":
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "tool_result":
                            tool_text = _text(part.get("content"))
                            event = _tool_event(tool_text)
                            if event:
                                add("event", tool_text[:2000], timestamp, event, row.get("uuid"))
                text = human_text(_text(content))
                if _INTERRUPT.search(text):
                    add("event", _INTERRUPT.search(text).group(), timestamp, "interrupt", row.get("uuid"))
                    continue
                origin = row.get("origin") or {}
                origin = origin.get("kind") if isinstance(origin, dict) else origin
                if (row.get("isMeta") or origin not in (None, "human")
                        or row.get("turnOrigin") not in (None, "human")
                        or row.get("promptSource") in {"system", "suggestion_accepted"}):
                    continue
                add("user", text, timestamp, identity=row.get("uuid"))
        elif source == "codex":
            payload = row.get("payload") or {}
            if kind == "turn_context":
                update_model(payload.get("model"))
                session["project"] = payload.get("cwd") or session["project"]
            elif kind == "response_item":
                itemtype = payload.get("type")
                if itemtype == "message":
                    role = payload.get("role")
                    text = _text(payload.get("content"))
                    if role == "user":
                        if (row.get("metadata") or {}).get("inherited_user_message"):
                            continue
                        text = human_text(text)
                        if _INTERRUPT.search(text):
                            add("event", _INTERRUPT.search(text).group(), timestamp, "interrupt", payload.get("id"))
                        else:
                            add("user", text, timestamp, identity=payload.get("id"))
                    elif role == "assistant" and (payload.get("channel") or payload.get("phase")) not in {"analysis", "summary"}:
                        add("assistant", text, timestamp, identity=payload.get("id"))
                elif itemtype in {"function_call_output", "custom_tool_call_output"}:
                    text = _text(payload.get("output"))
                    event = _tool_event(text)
                    if event:
                        add("event", text[:2000], timestamp, event, payload.get("id") or payload.get("call_id"))
            elif kind == "event_msg":
                eventtype = payload.get("type")
                if eventtype in {"user_message", "agent_message"}:
                    role = "user" if eventtype == "user_message" else "assistant"
                    text = payload.get("message") or ""
                    if not isinstance(text, str):
                        continue
                    if canonical[(role, text)]:
                        canonical[(role, text)] -= 1
                        continue
                    if role == "user":
                        text = human_text(text)
                    add(role, text, timestamp)
                elif eventtype == "turn_aborted" and payload.get("reason") in {"interrupted", "user", "user_interrupted"}:
                    add("event", "[Request interrupted by user]", timestamp, "interrupt")
                elif eventtype in {"tool_denied", "permission_denied", "approval_denied"}:
                    add("event", str(payload.get("message") or eventtype), timestamp, "denial")
        else:
            raise ValueError(f"Unknown source: {source}")
    return session


def merge_sessions(sessions: list[dict]) -> list[dict]:
    """Join paginated Codex rollouts; a repeated session id is not a duplicate.

    Current Codex can persist successive pages as separate files, with the root
    session id unchanged and history_base referring to the preceding page. Keep
    every distinct turn, deduplicate snapshots by item id or exact timestamp/text,
    and restore chronological order before detecting cross-page episodes.
    """
    grouped = {}
    for session in sessions:
        key = (session["source"], session["session_id"])
        if key not in grouped:
            grouped[key] = {**session, "turns": [], "warnings": [], "_seen_ids": set(), "_seen_turns": set()}
        target = grouped[key]
        if session.get("model"):
            target["model"] = session["model"]
        if session.get("project") not in (None, "unknown"):
            target["project"] = session["project"]
        target["warnings"].extend(w for w in session["warnings"] if w not in target["warnings"])
        for turn in session["turns"]:
            message_id = turn.get("message_id")
            signature = (turn["timestamp"], turn["role"], turn["text"], turn.get("event"))
            if (message_id and message_id in target["_seen_ids"]) or signature in target["_seen_turns"]:
                continue
            if message_id:
                target["_seen_ids"].add(message_id)
            target["_seen_turns"].add(signature)
            target["turns"].append(dict(turn))
    for target in grouped.values():
        target["turns"].sort(key=lambda turn: turn["timestamp"])
        del target["_seen_ids"], target["_seen_turns"]
    # A fork can persist the same human message or denial under a new session id.
    # Keep copied history for context; count each identified physical message
    # once. Identical text with a different id or timestamp remains independent.
    origins = {}
    copies = {}
    for key, target in grouped.items():
        foreign = Counter(turn["origin_session_id"] for turn in target["turns"]
                          if turn.get("origin_session_id") and turn["origin_session_id"] != target["session_id"])
        origins[key] = foreign.most_common(1)[0][0] if foreign else target["session_id"]
        for turn in target["turns"]:
            turn.pop("inherited", None)
            turn.pop("inherited_from", None)
            if turn.get("message_id"):
                signature = (target["source"], turn["message_id"], turn["timestamp"], turn["role"], turn["text"], turn.get("event"))
                copies.setdefault(signature, []).append((key, turn))
    for occurrences in copies.values():
        if len(occurrences) < 2:
            continue
        hints = Counter(turn["origin_session_id"] for _, turn in occurrences if turn.get("origin_session_id"))
        canonical_key, _ = min(occurrences, key=lambda item: (
            -hints[item[0][1]], origins[item[0]] != item[0][1], item[0]))
        for key, turn in occurrences:
            if key != canonical_key:
                turn["inherited"] = True
                turn["inherited_from"] = canonical_key[1]
    return list(grouped.values())


_CORRECTION = re.compile(r"(?:^\s*no(?:[,.!?\s]|$)|\b(?:that(?:'s| is) not|i said|i asked (?:you )?to|"
                         r"you misunderstood|you misread|you(?:'re| are) wrong|wrong|not what i (?:asked|meant|wanted))\b)", re.I)
_NUDGE = re.compile(r"(?:^\s*(?:please\s+)?(?:continue|keep going|go on|carry on|proceed)(?:[.!?,\s]|$)|"
                    r"\b(?:did you (?:fix|finish|do|complete) it|are you (?:done|finished)|finish (?:it|the (?:job|task|work)))\b)", re.I)
_FRUSTRATION = re.compile(r"\b(?:frustrat\w*|annoy\w*|ridiculous|useless|wtf|fuck\w*|bullshit|"
                          r"stop asking|why (?:do|are) you (?:keep|still)|this (?:does nothing|isn'?t working)|"
                          r"you (?:keep|always) (?:stop|ask|ignore|forget))\b", re.I)
_REEXPLAIN = re.compile(r"\b(?:what i (?:meant|mean|want|wanted)|let me (?:explain|clarify)|"
                       r"to (?:be clear|clarify)|again[, :]?\s+i|as i (?:said|explained)|"
                       r"i(?:'m| am) asking|the (?:point|goal|request) (?:is|was))\b", re.I)


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _in_range(timestamp: str, since: str | None) -> bool:
    return since is None or bool(timestamp and timestamp[:10] >= since[:10])


def detect_episodes(session: dict, since: str | None = None) -> list[dict]:
    turns = session["turns"]
    episodes = []
    previous_users = []
    for index, turn in enumerate(turns):
        hits = []
        text = turn["text"]
        if turn["role"] == "event":
            hits.append(turn["event"])
        elif turn["role"] == "user":
            for name, pattern in (("correction", _CORRECTION), ("nudge", _NUDGE),
                                  ("frustration", _FRUSTRATION), ("reexplaining", _REEXPLAIN)):
                if pattern.search(text):
                    hits.append(name)
            normalized = _normalized(text)
            # Short assent/acknowledgement repeats are not repeated requests.
            if len(normalized) >= 12 or _NUDGE.search(text):
                if any(normalized == prior or
                       (min(len(normalized), len(prior)) >= 25
                        and abs(len(normalized) - len(prior)) / max(len(normalized), len(prior)) < .3
                        and SequenceMatcher(None, normalized, prior, autojunk=False).ratio() >= .88)
                       for prior in previous_users):
                    hits.append("repeated_request")
            previous_users.append(normalized)
        elif turn["role"] == "assistant" and index == len(turns) - 1 and previous_users:
            hits.append("possible_abandonment")
        if turn.get("inherited") or not hits or not _in_range(turn["timestamp"], since):
            continue
        before = [item["text"] for item in turns[:index] if item["role"] == "assistant"][-3:]
        after = next((item["text"] for item in turns[index + 1:] if item["role"] == "assistant"), "")
        user = text
        if "possible_abandonment" in hits:
            user = next((item["text"] for item in reversed(turns[:index]) if item["role"] == "user"), "")
            before = (before + [text])[-3:]
        fingerprint = json.dumps([session["source"], session["session_id"], turn["timestamp"],
                                  turn.get("message_id"), turn.get("event"), text], ensure_ascii=False)
        previous_user = next((item["text"] for item in reversed(turns[:index]) if item["role"] == "user"), "")
        episodes.append({
            "id": "ep-" + hashlib.sha256(fingerprint.encode()).hexdigest()[:16],
            "source": session["source"], "session_id": session["session_id"],
            "timestamp": turn["timestamp"], "project": session["project"],
            "model": turn.get("model") or session["model"], "rule_hits": hits,
            "context": {"user": bounded_excerpt(user, 6000), "before": [bounded_excerpt(value, 4000) for value in before],
                        "after": bounded_excerpt(after, 4000), "previous_user": bounded_excerpt(previous_user, 6000),
                        "source_lengths": {"user": len(user), "before": [len(value) for value in before],
                                           "after": len(after), "previous_user": len(previous_user)}},
            "judge": None,
        })
    return episodes


def summarize_session(session: dict, since: str | None = None) -> dict:
    turns = [turn for turn in session["turns"] if _in_range(turn["timestamp"], since)]
    users = [turn for turn in turns if turn["role"] == "user" and not turn.get("inherited")]
    episodes = detect_episodes(session, since)
    return {"source": session["source"], "session_id": session["session_id"],
            "project": session["project"], "model": session["model"],
            "timestamp": turns[0]["timestamp"] if turns else "",
            "user_turns": len(users), "assistant_turns": sum(turn["role"] == "assistant" and not turn.get("inherited") for turn in turns),
            "continue_count": sum(bool(re.fullmatch(r"(?:please\s+)?continue[.!?\s]*", turn["text"], re.I)) for turn in users),
            "candidate_count": len(episodes), "warnings": session["warnings"]}

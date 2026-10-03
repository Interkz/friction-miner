"""A private, self-contained HTML report and evidence-backed proposed fixes."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from html import escape
import json
from pathlib import Path
import re
from .judge import PROMPT_VERSION

EVIDENCE_NOTE = ("Rule hits and quoted exchanges are observations. Friction labels and cause "
                 "assignments are model interpretations, not experimentally established causes. "
                 "Suggested user workarounds do not establish user fault.")


def _legacy_judge_note(data: dict) -> str:
    legacy = sum(isinstance(e.get("judge"), dict)
                 and e["judge"].get("prompt_version") != PROMPT_VERSION
                 for e in data.get("episodes", []))
    if not legacy:
        return ""
    return (f"{legacy} stored judgments predate the current evidence policy or have no prompt "
            "version recorded. The earlier v2.0 policy inferred user causes from rewritten "
            "prompts; versions before v2.3 could lose final requests during archive ingestion "
            "or judge excerpting. These historical labels "
            "have not been rejudged and should not be used to establish user responsibility.")


AGENT_FIXES = {
    "recommended_instead_of_doing": ("Turn recommendations into completed work", "When the user asks for an action, perform all authorized, reversible work before replying. Return the result and its verification; do not substitute a recommendation or an offer to continue."),
    "stopped_early": ("Close the loop before returning", "Keep working until the user's stated finish line passes. If an attempt fails, record what failed and try a materially different approach. Stop only for a specific external blocker, after completing independent work around it."),
    "hedged": ("Separate uncertainty from the next action", "State the supported conclusion directly. Name an uncertainty once, explain its consequence, and continue the work that does not depend on resolving it. Do not let qualifications replace a useful answer or an authorized test."),
    "unnecessary_question": ("Ask only at consequential forks", "Use the request and settled context to resolve routine implementation choices. Ask a question only when its answer materially changes the outcome or an action requires new authorization. Complete reversible preparation first."),
    "misread_request": ("Keep the requested outcome in view", "Before acting, identify the user's requested deliverable, constraints, and finish line from the actual conversation. Treat examples as examples. On a correction, reconcile your interpretation with the user's words and repair the active work."),
    "ignored_instruction": ("Apply standing instructions to the actual result", "Read applicable project instructions before changing work. Keep explicit constraints visible while executing and check the finished result against them. Do not reopen a settled decision without explaining the new evidence."),
    "overbuilt": ("Build the smallest complete result", "Stay within the requested outcome. Finish and verify the smallest implementation that meets it before adding abstractions, reports, workflows, or adjacent features. Ask before expanding the agreed scope."),
    "regression": ("Reproduce, repair, and verify the affected flow", "Reproduce the reported failure before editing. Change one relevant variable at a time, preserve unrelated behavior, and test the actual affected interaction. If an experiment breaks the baseline, restore it before trying another approach."),
    "wrong_tone": ("Lead with the useful answer", "Answer the live question in ordinary language first. Match the requested level of detail and tone. Explain only the reasoning needed to use or assess the answer; avoid repeated status narration and unsolicited process."),
    "unverified_completion": ("Make completion an evidence claim", "Before saying work is done, run the agreed check and inspect the resulting artifact or interaction. State what was actually verified and distinguish a technical pass from real-world or user validation."),
}

USER_FIXES = {
    "no_finish_line": ("Give the agent a checkable finish line", "Deliver [artifact or behavior]. Done means [command, output, or visible condition]. Keep working until that passes; stop only for [specific external blockers].", "A concrete result and an observable completion check."),
    "vague_ask": ("Replace the vague ask with an example", "I want [specific result] for [intended use]. Here is one example of what works: [example]. Preserve [constraint]. The important difference from the current result is [difference].", "An intended use, a concrete example, and the constraint that matters."),
    "redirected_mid_task": ("Say what happens to the previous goal", "Change of direction: [new request]. The previous goal is [still active / paused / cancelled]. Keep [work to preserve] and stop [work to abandon].", "An explicit status for the old goal and a priority for the new one."),
    "contradicted_decision": ("Name the decision being replaced", "Replace our earlier decision [old decision] with [new decision] because [new information or preference]. This applies to [scope]; preserve [unaffected decisions].", "A clear supersession, its scope, and the reason for the change."),
    "assumed_context": ("Point to the missing context", "Use [file, session, or pasted excerpt] as the source of truth. The relevant settled decision is [decision]. If that source is unavailable, retrieve it or name the missing context before proceeding.", "Access to the referenced facts rather than an unexplained reference to past work."),
    "garbled_input": ("Repair the meaning-changing phrase", "Correction to my previous message: '[ambiguous or garbled phrase]' should be '[intended phrase]'. The action I want is [action].", "The intended names, terms, and action where dictation or a typo changed meaning."),
    "bundled_asks": ("Give bundled work an order and an end", "Do these in order: 1. [deliverable] 2. [deliverable] 3. [deliverable]. The shared finish line is [check]. Complete all three unless [blocker]; report each outcome once.", "Explicit priorities, distinct deliverables, and a shared stopping condition."),
    "question_meant_action": ("Use an action verb when you want execution", "Please [build / find / fix / run] [specific thing] now. You may complete [authorized scope]. Return [artifact or checked outcome], with [verification].", "A direct action request and its authorized scope."),
    "rubber_stamped": ("Approve a concrete change after checking it", "Before I approve, show the exact [diff / message / submission], its destination, and the material consequence. My approval applies only to [specific action].", "A reviewed, specific approval tied to the actual proposed action."),
}


def _label(value: str) -> str:
    return str(value).removeprefix("other:").replace("_", " ")


def _positive(episode: dict) -> bool:
    judge = episode.get("judge")
    return isinstance(judge, dict) and judge.get("is_friction") is True


def _counts(episodes: list[dict], key: str) -> Counter:
    return Counter(str(e.get(key) or "Unknown") for e in episodes)


def _cause_counts(episodes: list[dict], side: str) -> Counter:
    return Counter(str(e["judge"].get(side, "none")) for e in episodes if e["judge"].get(side) not in (None, "none", ""))


def _quote(episode: dict) -> str:
    judge = episode.get("judge") or {}
    return str(judge.get("evidence_quote") or episode.get("context", {}).get("user") or "")


def _metrics(data: dict) -> dict:
    episodes = data.get("episodes", [])
    judged = [e for e in episodes if isinstance(e.get("judge"), dict)]
    positive = [e for e in episodes if _positive(e)]
    summary = data.get("summary", {})
    by_session = _counts(positive, "session_id")
    correction_texts = Counter(
        re.sub(r"\s+", " ", str(e.get("context", {}).get("user", ""))).strip()
        for e in episodes if any("correction" in h for h in e.get("rule_hits", []))
        and e.get("context", {}).get("user")
    )
    most_repeated = correction_texts.most_common(1)
    worst = None
    if by_session:
        session_id, count = by_session.most_common(1)[0]
        session_episodes = [e for e in positive if str(e.get("session_id") or "Unknown") == session_id]
        first = min(session_episodes, key=lambda e: e.get("timestamp") or "")
        worst = {"session_id": session_id, "count": count, "project": first.get("project") or "Unknown",
                 "date": str(first.get("timestamp") or "Unknown")[:10], "source": first.get("source") or "Unknown"}
    return {
        "sessions": int(summary.get("sessions", len({e.get("session_id") for e in episodes}))),
        "human_turns": int(summary.get("human_turns", 0)),
        "continue_count": int(summary.get("continue_count", 0)),
        "candidate_episodes": len(episodes),
        "judged_episodes": len(judged),
        "judged_friction": len(positive),
        "judged_not_friction": len(judged) - len(positive),
        "unjudged_episodes": len(episodes) - len(judged),
        "agent_causes": dict(_cause_counts(positive, "agent_cause").most_common()),
        "user_causes": dict(_cause_counts(positive, "user_cause").most_common()),
        "severity": dict(sorted(Counter(str(e["judge"].get("severity", 1)) for e in positive).items())),
        "by_source": dict(_counts(positive, "source").most_common()),
        "by_model": dict(_counts(positive, "model").most_common()),
        "by_project": dict(_counts(positive, "project").most_common()),
        "worst_session": worst,
        "most_repeated_correction": {"quote": most_repeated[0][0], "count": most_repeated[0][1]} if most_repeated else None,
        "rules": dict(Counter(h for e in episodes for h in e.get("rule_hits", [])).most_common()),
    }


def _fixes(episodes: list[dict]) -> list[dict]:
    positives = [e for e in episodes if _positive(e)]
    fixes = []
    for side, templates in (("agent", AGENT_FIXES), ("user", USER_FIXES)):
        groups = defaultdict(list)
        for episode in positives:
            cause = episode["judge"].get(side + "_cause", "none")
            if cause in templates:
                groups[cause].append(episode)
        for cause, evidence in sorted(groups.items(), key=lambda pair: -len(pair[1])):
            # Distinct episodes, rather than repeated references to one incident.
            unique = {e["id"]: e for e in evidence}
            if len(unique) < 3:
                continue
            template = templates[cause]
            fixes.append({
                "id": f"fix-{side}-{cause}", "side": side, "evidence_side": side, "cause": cause,
                "title": template[0], "text": template[1],
                "prediction": f"Should reduce {_label(cause)}; this is a proposed intervention, not a measured improvement.",
                "episode_ids": list(unique)[:6], "support_count": len(unique), "provisional": False,
            })
    # Three related prompt defects can justify one explicit action/deliverable/check
    # template without pretending that any individual cause has three examples.
    user_counts = _cause_counts(positives, "user_cause")
    if user_counts and max(user_counts.values()) < 3:
        related = ("vague_ask", "question_meant_action", "no_finish_line")
        evidence = {e["id"]: e for e in positives if e["judge"].get("user_cause") in related}
        if len(evidence) >= 3:
            causes = [cause for cause in related if any(e["judge"]["user_cause"] == cause for e in evidence.values())]
            category_text = ", ".join(_label(cause) for cause in causes)
            fixes.append({
                "id": "fix-user-prompt-contract", "side": "user", "evidence_side": "user", "cause": "prompt_contract", "causes": causes,
                "title": "Make the action and finish line explicit",
                "text": "Please [action] [specific deliverable] now. Done means [observable check or exact expected output]. Preserve [constraints]. You may complete [authorized scope]. Return the finished result and the check output; stop only for [specific external blockers].",
                "prediction": f"Should reduce {category_text}; this is a proposed intervention, not a measured improvement.",
                "evidence_note": f"Grouped evidence across {category_text}: {len(evidence)} distinct episodes in total, not three episodes per cause.",
                "episode_ids": list(evidence)[:6], "support_count": len(evidence), "provisional": False,
            })
    if not any(f["side"] == "user" for f in fixes):
        related = ("recommended_instead_of_doing", "stopped_early")
        evidence = {e["id"]: e for e in positives if e["judge"].get("agent_cause") in related}
        if len(evidence) >= 3:
            causes = [cause for cause in related if any(e["judge"]["agent_cause"] == cause for e in evidence.values())]
            category_text = ", ".join(_label(cause) for cause in causes)
            fixes.append({
                "id": "fix-user-execution-request-workaround", "side": "user", "evidence_side": "agent",
                "cause": "execution_request_workaround", "causes": causes,
                "title": "Make execution and completion explicit",
                "text": "Please [action] [specific deliverable] now. Done means [observable check or exact expected output]. You may complete [authorized, reversible scope] without asking again. Preserve [constraints]. Keep working through failed attempts; return the finished result and check output, or the specific external blocker after completing independent work around it.",
                "prediction": f"May reduce the observed agent-side patterns {category_text}; this workaround is proposed, not a measured improvement.",
                "evidence_note": "User workaround for observed agent-side failures; these citations do not establish user fault. " + f"Evidence spans {category_text}: {len(evidence)} distinct episodes in total.",
                "episode_ids": list(evidence)[:6], "support_count": len(evidence), "provisional": False,
            })
    # Rules-only operation can still offer explicitly provisional, attributable fixes.
    # Once a judge is used, weak candidates never masquerade as judged support.
    if not any(isinstance(e.get("judge"), dict) for e in episodes):
        rule_fixes = [
            (("nudge", "continue", "interruption", "interrupt"), "stopped_early"),
            (("correction", "reexplanation", "re_explanation"), "misread_request"),
            (("repeated_request", "repeat"), "unverified_completion"),
        ]
        for hits, cause in rule_fixes:
            evidence = {e["id"]: e for e in episodes if any(any(h == hit or h.startswith(hit + "_") for hit in hits) for h in e.get("rule_hits", []))}
            if len(evidence) >= 3:
                title, text = AGENT_FIXES[cause]
                fixes.append({"id": f"fix-provisional-{cause}", "side": "agent", "cause": cause,
                    "title": title, "text": text, "prediction": f"Hypothesis: may reduce {_label(cause)}. Rule hits alone do not establish this cause.",
                    "episode_ids": list(evidence)[:6], "support_count": len(evidence), "provisional": True})
    return fixes


def _project_labels(projects: list[str]) -> dict[str, str]:
    """Use recognizable leaf names while retaining distinct labels for collisions."""
    parts = {p: [s for s in re.split(r"[/\\]+", p) if s] or [p] for p in projects}
    leaves = Counter(p[-1].casefold() for p in parts.values())
    labels = {path: (" / ".join(p[-2:]) if leaves[p[-1].casefold()] > 1 else p[-1]) for path, p in parts.items()}
    collisions = Counter(label.casefold() for label in labels.values())
    seen = Counter()
    for path in sorted(labels):
        label = labels[path]
        if collisions[label.casefold()] > 1:
            seen[label.casefold()] += 1
            labels[path] = f"[{seen[label.casefold()]}] {label}"
    return labels


def _bar_chart(counts: dict, *, limit: int = 8, color: str = "purple", labels: bool = True, projects: bool = False) -> str:
    if not counts:
        return '<p class="empty">No judged friction in this view.</p>'
    items = list(counts.items())[:limit]
    maximum = max(int(v) for _, v in items) or 1
    project_names = _project_labels(list(counts)) if projects else {}
    rows = []
    for name, count in items:
        label = project_names[name] if projects else (_label(name) if labels else str(name))
        title = str(name) if projects else label
        rows.append(f'<div class="bar-row"><div class="bar-label" title="{escape(title, quote=True)}">{escape(label)}</div><div class="bar-track"><span class="bar-fill {color}" style="width:{max(1, int(count) / maximum * 100):.2f}%"></span></div><strong>{int(count):,}</strong></div>')
    extra = len(counts) - len(items)
    if extra > 0:
        rows.append(f'<p class="chart-note">Top {len(items)} of {len(counts)} groups. All episodes are searchable below.</p>')
    return "".join(rows)


def _timeline(episodes: list[dict]) -> str:
    groups = defaultdict(list)
    undated = 0
    for e in episodes:
        if _positive(e):
            try:
                day = date.fromisoformat((e.get("timestamp") or "")[:10])
            except ValueError:
                undated += 1
                continue
            groups[day, e.get("source", "unknown"), e.get("session_id", "unknown")].append(e)
    if not groups:
        return '<p class="empty">No dated, judged friction to plot. All candidates remain available in the evidence browser.</p>'
    dates = sorted({key[0] for key in groups})
    span = max(1, (dates[-1] - dates[0]).days)
    maximum = max(len(value) for value in groups.values())
    circles = []
    # One point per session/date; deterministic jitter separates sessions on the same day.
    day_seen = Counter()
    for (day, source, session), values in sorted(groups.items()):
        jitter = ((day_seen[day] % 7) - 3) * 2
        day_seen[day] += 1
        x = 65 + (day - dates[0]).days / span * 810 + jitter
        y = 190 - len(values) / maximum * 145
        color = "#8062d6" if source == "codex" else "#df713f"
        title = escape(f"{day} · {source} · {session} · {len(values)} judged friction episodes")
        circles.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{color}" fill-opacity=".72"><title>{title}</title></circle>')
    return f'''<svg class="timeline" viewBox="0 0 950 242" role="img" aria-label="Judged friction per session over time">
      <line x1="56" y1="190" x2="902" y2="190" stroke="#d7d1c8"/><line x1="56" y1="45" x2="902" y2="45" stroke="#e8e2d9" stroke-dasharray="4 5"/>
      <text x="35" y="195">0</text><text x="30" y="50">{maximum}</text>
      {''.join(circles)}<text x="56" y="220">{dates[0].isoformat()}</text><text x="902" y="220" text-anchor="end">{dates[-1].isoformat()}</text>
    </svg><p class="chart-note"><span class="dot purple"></span> Codex <span class="dot orange"></span> Claude &nbsp;·&nbsp; One dot per session per day. Horizontal distance represents elapsed calendar days; small offsets separate overlapping sessions. Hover for the session and count.{' ' + str(undated) + ' undated episodes omitted from this chart.' if undated else ''}</p>'''


def _fix_html(fix: dict) -> str:
    citations = " ".join(f'<a class="citation" href="#evidence" data-episode="{escape(str(eid), quote=True)}">{escape(str(eid))}</a>' for eid in fix["episode_ids"])
    status = "Provisional · rule evidence" if fix["provisional"] else f'{fix["support_count"]:,} supporting episodes'
    evidence_note = f'<p>{escape(fix["evidence_note"])}</p>' if fix.get("evidence_note") else ""
    return f'''<article class="fix-card" id="{escape(fix['id'], quote=True)}"><div class="eyebrow">{escape(fix['side'])} · {status}</div><h3>{escape(fix['title'])}</h3><pre>{escape(fix['text'])}</pre><p>{escape(fix['prediction'])}</p>{evidence_note}<div class="citations">{citations}</div></article>'''


def _user_patterns(episodes: list[dict], causes: dict) -> str:
    cards = []
    for cause, count in list(causes.items())[:5]:
        evidence = [e for e in episodes if _positive(e) and e["judge"].get("user_cause") == cause]
        quotes = ""
        for e in evidence[:2]:
            previous = e.get("context", {}).get("previous_user", "")
            if previous and previous != _quote(e):
                quotes += f'<blockquote><small class="muted">Earlier human request</small><br>{escape(previous[:520])}</blockquote>'
            quotes += f'<blockquote><small class="muted">Friction moment</small><br>{escape(_quote(e)[:520])}<a href="#evidence" data-episode="{escape(str(e["id"]), quote=True)}">{escape(str(e["id"]))} ↗</a></blockquote>'
        for e in evidence[:2]:
            better = e["judge"].get("better_user_message", "")
            if better:
                quotes += f'<blockquote class="better"><small class="muted">What you could have sent</small><br>{escape(better[:520])}</blockquote>'
        needed = USER_FIXES.get(cause, ("", "", "An explicit statement of the intended outcome and the missing constraint."))[2]
        cards.append(f'<article class="pattern-card"><div class="pattern-head"><span class="pattern-count">{count:,}</span><h3>{escape(_label(cause))}</h3></div>{quotes}<p class="needed"><strong>Possible workaround</strong>{escape(needed)}</p></article>')
    return "".join(cards) or '<div class="empty-panel"><h3>No supported user-side pattern yet.</h3><p>The judge has not identified a user-side cause in this sample. That is not evidence that all prompts were clear. Rules-only scans cannot reliably assign responsibility.</p></div>'


STYLE = r"""
:root{--paper:#f5f1e9;--ink:#292b2a;--muted:#66665f;--line:#ded9ce;--purple:#8062d6;--orange:#df713f;--lime:#d6f572;--dark:#222b29}*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:86px}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:inherit}button,input,select{font:inherit}button{cursor:pointer}nav{position:sticky;top:0;z-index:10;height:66px;background:rgba(245,241,233,.96);border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;padding:0 max(30px,calc((100vw - 1250px)/2));gap:24px;backdrop-filter:blur(12px)}.brand{font-weight:800;letter-spacing:-.6px;white-space:nowrap;font-size:18px}.brand span{color:var(--purple)}.navlinks{display:flex;gap:23px;font-size:13px;font-weight:600}.navlinks a{text-decoration:none}.navlinks a:hover{color:var(--purple)}main{max-width:1250px;margin:auto;padding:32px 0 64px}section{scroll-margin-top:88px}.eyebrow{font-size:11px;font-weight:800;letter-spacing:1.7px;text-transform:uppercase}.wrapped{background:var(--dark);color:#f8f5ec;border-radius:26px;padding:38px 44px 31px;position:relative;overflow:hidden}.wrapped:after{content:"";position:absolute;width:270px;height:270px;border:42px solid #d6f57215;border-radius:50%;right:-125px;top:-128px;pointer-events:none}.wrapped .eyebrow{color:var(--lime)}.hero-row{display:flex;justify-content:space-between;align-items:flex-start;gap:25px}.hero-row h1{font-size:62px;line-height:1.04;letter-spacing:-3px;margin:17px 0 17px;max-width:850px;font-weight:750}.hero-row p{max-width:540px;color:#c3c9bf;margin:0}.period{font:12px/1.6 ui-monospace,Consolas,monospace;text-align:right;color:#c3c9bf;min-width:130px;margin-top:15px}.hero-stats{display:grid;grid-template-columns:1.45fr 1fr 1fr;gap:14px;margin-top:30px}.hero-stat{background:#ffffff0a;border:1px solid #ffffff17;padding:22px 25px;border-radius:15px}.hero-stat.primary{background:var(--lime);color:#25302a;border-color:var(--lime)}.hero-stat strong{font-size:58px;font-weight:760;line-height:1;letter-spacing:-3px;display:block;margin:6px 0 12px}.hero-stat .stat-label{font-size:15px;font-weight:700}.hero-stat small{display:block;opacity:.73;font-size:12px;margin-top:5px}.wrapped-bottom{display:grid;grid-template-columns:repeat(3,1fr);margin:24px 0 0;gap:26px}.wrapped-bottom>div{border-top:1px solid #ffffff26;padding-top:16px;min-width:0}.wrapped-bottom small{color:#b6c0b7;text-transform:uppercase;letter-spacing:1px;font-size:10px;font-weight:700;display:block}.wrapped-bottom strong{display:block;font-size:18px;font-weight:600;margin:5px 0 2px;line-height:1.35}.wrapped-bottom p{font-size:12px;margin:0;color:#b6c0b7}.single-line{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.scope-strip{display:flex;gap:16px;align-items:flex-start;padding:18px 8px 14px;font-size:12px;color:var(--muted)}.scope-strip strong{color:var(--ink);white-space:nowrap}.scope-strip p{margin:0}.section-top{display:flex;justify-content:space-between;gap:25px;align-items:flex-end;margin:45px 0 20px}.section-top h2{font-size:36px;letter-spacing:-1.3px;line-height:1.12;margin:9px 0 0}.section-top .eyebrow{color:var(--purple)}.section-top>p{max-width:400px;font-size:13px;color:var(--muted);margin:0}.stats-strip{display:grid;grid-template-columns:repeat(4,1fr);gap:13px;margin-bottom:15px}.small-stat{background:#ffffff6b;border:1px solid var(--line);padding:14px 20px;border-radius:12px}.small-stat strong{display:block;font-size:30px;line-height:1.15;letter-spacing:-1px}.small-stat span{color:var(--muted);font-size:12px}.chart-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}.panel{padding:23px;background:#fcfaf5;border:1px solid var(--line);border-radius:15px;min-width:0}.panel h3{margin:0 0 15px;font-size:16px;letter-spacing:-.3px}.panel p.subtitle{margin:-9px 0 18px;color:var(--muted);font-size:11px}.panel.wide{grid-column:1 / -1}.bar-row{display:grid;grid-template-columns:minmax(105px,1.4fr) minmax(50px,1fr) 30px;align-items:center;gap:9px;margin:10px 0;font-size:11px}.bar-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.bar-track{height:7px;background:#ede8df;border-radius:5px;overflow:hidden}.bar-fill{display:block;height:100%;border-radius:5px}.bar-row strong{text-align:right;font-size:11px;font-variant-numeric:tabular-nums}.purple{background:var(--purple)}.orange{background:var(--orange)}.green{background:#598779}.chart-note{font-size:11px;color:var(--muted);margin:15px 0 0}.timeline{width:100%;max-height:205px;display:block}.timeline text{font-size:12px;fill:#77786f;font-family:inherit}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:3px}.act-you{margin-top:48px}.you-intro{background:#e9e2f4;border:1px solid #d9cdec;border-radius:19px;padding:26px 30px;display:grid;grid-template-columns:1fr 1fr;gap:35px}.you-intro h2{font-size:40px;line-height:1.1;letter-spacing:-1.6px;margin:10px 0}.you-intro p{margin:8px 0 0;font-size:14px;max-width:600px}.you-intro .eyebrow{color:#71509d}.you-intro .principle{font-size:13px;align-self:center;color:#615469;line-height:1.7}.pattern-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px;margin-top:18px}.pattern-card{background:#fcfaf5;border:1px solid var(--line);border-radius:15px;padding:23px;min-width:0}.pattern-head{display:flex;gap:14px;align-items:center;margin-bottom:17px}.pattern-count{font-size:39px;font-weight:700;line-height:1;color:var(--purple);letter-spacing:-1.7px}.pattern-head h3{font-size:16px;line-height:1.3;margin:0;text-transform:none}blockquote{margin:13px 0;padding:0 0 0 12px;border-left:2px solid #c6b4e2;font-size:12px;line-height:1.65;overflow-wrap:anywhere}blockquote.better{border-left-color:var(--orange)}blockquote a{display:block;font-size:10px;color:var(--purple);margin-top:5px;text-decoration:none}.needed{border-top:1px solid var(--line);padding-top:13px;color:var(--muted);font-size:12px;margin:19px 0 0}.needed strong{display:block;color:var(--ink);font-size:11px;text-transform:uppercase;letter-spacing:.6px;margin-bottom:5px}.fix-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:15px}.fix-card{border:1px solid var(--line);background:#fcfaf5;padding:24px;border-radius:15px;min-width:0}.fix-card .eyebrow{color:var(--purple);font-size:9px;letter-spacing:1.2px}.fix-card h3{font-size:21px;line-height:1.2;letter-spacing:-.5px;margin:11px 0 15px}.fix-card pre{font:12px/1.75 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;background:#eeeadf;padding:16px;border-radius:8px;margin:0}.fix-card p{font-size:12px;color:var(--muted);margin:12px 0}.citations{display:flex;gap:5px;flex-wrap:wrap}.citation{font:9px/1.3 ui-monospace,Consolas,monospace;padding:5px 7px;border:1px solid #d8d0e5;border-radius:4px;color:#765da2;text-decoration:none;max-width:100%;overflow-wrap:anywhere}.empty-panel,.empty{color:var(--muted);font-size:13px}.empty-panel{grid-column:1/-1;background:#fcfaf5;border:1px dashed var(--line);border-radius:13px;padding:22px}.empty-panel h3{color:var(--ink);margin:0 0 6px}.evidence-tools{display:flex;gap:10px;flex-wrap:wrap;margin:17px 0}.evidence-tools input,.evidence-tools select{border:1px solid #ccc6ba;border-radius:8px;padding:10px 12px;background:#fcfaf5;color:var(--ink);font-size:12px;min-width:135px}.evidence-tools input{flex:1;min-width:250px}.evidence-tools input:focus{outline:2px solid #ad96dc;outline-offset:1px}.result-meta{display:flex;justify-content:space-between;color:var(--muted);font-size:12px;margin-bottom:12px}.episode{background:#fcfaf5;border:1px solid var(--line);border-radius:10px;margin:8px 0;overflow:hidden}.episode summary{padding:16px 19px;cursor:pointer;display:grid;grid-template-columns:110px 120px minmax(0,1fr) auto;align-items:center;gap:13px;list-style:none}.episode summary::-webkit-details-marker{display:none}.episode summary:after{content:"+";font-size:20px;font-weight:300}.episode[open] summary:after{content:"−"}.episode-id{font:10px ui-monospace,Consolas,monospace;color:var(--muted);overflow:hidden;text-overflow:ellipsis}.episode-preview{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px}.badge{font-size:10px;font-weight:700;border-radius:6px;padding:4px 7px;display:inline-block;width:fit-content;background:#ede8dd;white-space:nowrap}.badge.positive{background:#eee3d5;color:#8b542e}.badge.negative{background:#e5eddd;color:#567144}.episode-body{border-top:1px solid var(--line);padding:20px;font-size:12px}.episode-meta{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);margin-bottom:15px;overflow-wrap:anywhere}.episode-body h4{font-size:11px;margin:18px 0 7px;text-transform:uppercase;letter-spacing:.8px}.episode-body pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.65 ui-monospace,Consolas,monospace;background:#f0ece4;padding:13px;border-radius:7px;max-height:350px;overflow:auto}.episode-body .verdict{background:#eee8f5;padding:13px 16px;border-radius:8px}.episode-body .verdict p{margin:5px 0}.load-more{background:var(--dark);border:0;color:#faf8f1;padding:12px 24px;border-radius:8px;display:block;margin:22px auto;font-size:12px}footer{border-top:1px solid var(--line);padding-top:22px;margin-top:40px;font-size:11px;color:var(--muted);display:flex;justify-content:space-between;gap:25px}.muted{color:var(--muted)}@media(max-width:1320px){main{margin:0 30px}nav{padding:0 30px}}@media(max-width:900px){.hero-row h1{font-size:45px}.wrapped{padding:30px}.hero-stats{grid-template-columns:1fr 1fr 1fr}.hero-stat{padding:20px 16px}.hero-stat strong{font-size:44px}.chart-grid,.pattern-grid{grid-template-columns:1fr 1fr}.you-intro{grid-template-columns:1fr;gap:10px}.wrapped-bottom strong{font-size:16px}.period{display:none}}@media(max-width:620px){nav{padding:0 16px}.navlinks{gap:11px;font-size:11px}.brand{font-size:14px}main{margin:0 15px;padding-top:18px}.wrapped{padding:25px 22px}.hero-row h1{font-size:40px;letter-spacing:-1.5px}.hero-stats,.wrapped-bottom,.chart-grid,.pattern-grid,.fix-grid{grid-template-columns:1fr}.hero-stat strong{font-size:47px}.hero-stats{gap:9px}.hero-stat{padding:17px}.wrapped-bottom{gap:14px}.stats-strip{grid-template-columns:1fr 1fr}.section-top{display:block}.section-top>p{margin-top:12px}.section-top h2{font-size:31px}.scope-strip{display:block}.scope-strip strong{display:block;margin-bottom:5px}.you-intro{padding:23px}.you-intro h2{font-size:33px}.episode summary{grid-template-columns:90px 1fr auto;gap:7px}.episode-preview{grid-column:1/3;grid-row:2}.episode summary:after{grid-column:3;grid-row:1}.episode-body{padding:15px}footer{display:block}}@media print{nav,.evidence-tools,.load-more{display:none}main{margin:0}body{font-size:12px}.wrapped{print-color-adjust:exact}.panel,.pattern-card,.fix-card{break-inside:avoid}.episode{break-inside:avoid}.section-top{margin-top:25px}}
"""


SCRIPT = r"""
const episodes=JSON.parse(document.getElementById('episode-data').textContent);
const list=document.getElementById('episode-list'),search=document.getElementById('search'),source=document.getElementById('source-filter'),status=document.getElementById('status-filter'),more=document.getElementById('more');
let shown=30,filtered=[];
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function label(v){return String(v||'none').replace(/^other:/,'').replaceAll('_',' ');}
function build(e){const j=e.judge,c=e.context||{},positive=j&&j.is_friction===true,details=el('details','episode');details.dataset.id=e.id;const sum=el('summary');sum.append(el('span','episode-id',e.id),el('span','badge '+(j?(positive?'positive':'negative'):''),j?(positive?'Friction · '+j.severity:'/ Not friction'):'Rule candidate'),el('span','episode-preview',c.user||j?.evidence_quote||label((e.rule_hits||[]).join(', '))));details.append(sum);let filled=false;details.addEventListener('toggle',()=>{if(!details.open||filled)return;filled=true;const body=el('div','episode-body'),meta=el('div','episode-meta');[e.source,e.timestamp,e.session_id,e.model||'Model unknown',e.project||'Project unknown'].forEach(t=>meta.append(el('span','',t)));body.append(meta);const verdict=el('div','verdict');if(j){verdict.append(el('p','',j.why||'No explanation supplied.'),el('p','',`Hypotheses — agent: ${label(j.agent_cause)} · user: ${label(j.user_cause)} · Severity: ${j.severity}`));if(j.evidence_quote)verdict.append(el('p','',`Evidence: “${j.evidence_quote}”`));if(j.better_user_message)verdict.append(el('p','',`What you could have sent: “${j.better_user_message}”`));}else verdict.append(el('p','','Not judged. A rule hit is a candidate, not a confirmed friction event.'));body.append(verdict,el('h4','','Rule hits'),el('p','',(e.rule_hits||[]).map(label).join(' · ')));if(c.previous_user)body.append(el('h4','','Previous human request'),el('pre','',typeof c.previous_user==='string'?c.previous_user:JSON.stringify(c.previous_user)));const before=Array.isArray(c.before)?c.before:[];before.forEach((t,i)=>body.append(el('h4','',`Previous agent turn ${i+1}`),el('pre','',typeof t==='string'?t:JSON.stringify(t))));body.append(el('h4','','Trigger / user context'),el('pre','',c.user||'No human text: event or possible abandonment signal.'));if(c.after)body.append(el('h4','','Next agent turn'),el('pre','',typeof c.after==='string'?c.after:JSON.stringify(c.after)));details.append(body);});return details;}
const indexed=episodes.map(e=>({e,text:[e.id,e.source,e.session_id,e.project,e.model,(e.rule_hits||[]).join(' '),e.context?.user,e.context?.previous_user,e.judge?.why,e.judge?.evidence_quote,e.judge?.agent_cause,e.judge?.user_cause].join(' ').toLowerCase()}));
function render(reset=true){if(reset)shown=30;const q=search.value.toLowerCase().trim();filtered=indexed.filter(({e,text})=>(!q||text.includes(q))&&(!source.value||e.source===source.value)&&(!status.value||(status.value==='positive'&&e.judge?.is_friction===true)||(status.value==='negative'&&e.judge?.is_friction===false)||(status.value==='unjudged'&&!e.judge))).map(x=>x.e);list.replaceChildren(...filtered.slice(0,shown).map(build));document.getElementById('result-count').textContent=`${Math.min(shown,filtered.length).toLocaleString()} of ${filtered.length.toLocaleString()} matching episodes`;more.hidden=shown>=filtered.length;}
let timer;search.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(()=>render(),130)});source.addEventListener('change',()=>render());status.addEventListener('change',()=>render());more.addEventListener('click',()=>{shown+=30;render(false)});
document.querySelectorAll('[data-episode],[data-session]').forEach(a=>a.addEventListener('click',()=>{search.value=a.dataset.episode||a.dataset.session;source.value='';status.value='';render();const d=list.querySelector('details');if(d)d.open=true;}));
render();
"""


def _html(data: dict) -> str:
    m = data["metrics"]
    episodes = data.get("episodes", [])
    fixes = data["fixes"]
    meta = data.get("metadata", {})
    first_agent = next(iter(m["agent_causes"].items()), ("Not judged yet", 0))
    first_user = next(iter(m["user_causes"].items()), ("No supported pattern", 0))
    worst = m["worst_session"]
    worst_name = f'{_project_labels([str(worst["project"])])[str(worst["project"])]} · {worst["date"]}' if worst else "No judged session"
    worst_id = str(worst["session_id"]) if worst else ""
    worst_html = f'<a href="#evidence" data-session="{escape(worst_id, quote=True)}">{escape(worst_name)}</a>' if worst else escape(worst_name)
    worst_count = f'{worst["count"]:,} judged friction episodes' if worst else "Optional AI judging adds interpretations, not proven causes."
    repeated = m["most_repeated_correction"]
    correction_title = "Most-repeated correction" if repeated and repeated["count"] > 1 else "Example correction"
    repeated_html = f'<strong class="single-line" title="{escape(repeated["quote"], quote=True)}">“{escape(repeated["quote"][:170])}”</strong><p>{repeated["count"]:,} exact match(es) among correction candidates</p>' if repeated else '<strong>No repeated correction found</strong><p>Exact text match among rule candidates</p>'
    dates = sorted(str(e.get("timestamp") or "")[:10] for e in episodes if e.get("timestamp"))
    period = f'{escape(dates[0])}<br>— {escape(dates[-1])}' if dates else "No episodes in range"
    redacted = bool(meta.get("redacted", meta.get("redact", False)))
    privacy = "REDACTED COPY · REVIEW BEFORE SHARING" if redacted else "PRIVATE · LOCAL REPORT"
    offline = meta.get("judge_backend") == "none"
    hero_title = "Find the moments<br>worth revisiting."
    mode_note = ("Offline / heuristic candidates / no model calls" if offline
                 else "Optional AI interpretations / inspect the excerpts")
    third_stat = (f'<span class="stat-label">Sessions scanned</span><strong>{m["sessions"]:,}</strong><small>No model verdicts in offline mode</small>' if offline
                  else f'<span class="stat-label">Friction in the judged sample</span><strong>{m["judged_friction"]:,}</strong><small>Of {m["judged_episodes"]:,} candidates reviewed by the judge</small>')
    offline_overview = (f'<div class="wrapped-bottom"><div><small>Rule matches</small><strong>{len(m["rules"])} signal types</strong><p>Corrections, nudges and possible endings</p></div><div><small>Start here</small><strong><a href="#evidence">Read the exchanges</a></strong><p>Search and expand the surrounding context</p></div><div><small>Evidence boundary</small><strong>Candidates, not conclusions</strong><p>A match does not establish fault or a cause</p></div></div>' if offline else "")
    # A data block is inert JSON, with every HTML-significant character escaped.
    episode_json = json.dumps(episodes, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    source_options = "".join(f'<option value="{escape(s, quote=True)}">{escape(s)}</option>' for s in sorted({str(e.get("source", "unknown")) for e in episodes}))
    agent_fixes = "".join(_fix_html(f) for f in fixes if f["side"] == "agent")
    user_fixes = "".join(_fix_html(f) for f in fixes if f["side"] == "user")
    insufficient = '<div class="empty-panel"><h3>Evidence threshold not met.</h3><p>A fix needs at least three distinct supporting episodes for a shared cause or an explicitly named group of related causes. No claim is fabricated to fill this space.</p></div>'
    judged_overview = f'''<div class="wrapped-bottom"><div><small>Most frequent agent-cause hypothesis</small><strong>{escape(_label(first_agent[0]))}</strong><p>{first_agent[1]:,} episodes in the judged friction sample</p></div><div><small>Most frequent user-cause hypothesis</small><strong>{escape(_label(first_user[0]))}</strong><p>{first_user[1]:,} episodes in the judged friction sample</p></div><div><small>Most friction in one session · judged sample</small><strong class="single-line" title="{escape(worst_id, quote=True)}">{worst_html}</strong><p>{worst_count}</p></div></div>'''
    dashboard = (f'<div class="chart-grid"><article class="panel"><h3>Candidate signals</h3><p class="subtitle">An episode can match more than one rule</p>{_bar_chart(m["rules"])}</article><article class="panel"><h3>Candidates by source</h3>{_bar_chart(dict(_counts(episodes, "source")), color="orange")}</article><article class="panel"><h3>Read before interpreting</h3><p>Offline mode leaves model verdicts empty. Expand the evidence to inspect the request, the response and any follow-up.</p><p><a href="#evidence">Browse all {len(episodes)} candidates</a></p></article></div>' if offline else f'''<div class="stats-strip"><div class="small-stat"><strong>{m['judged_episodes']:,}</strong><span>judged candidates</span></div><div class="small-stat"><strong>{m['judged_friction']:,}</strong><span>judged as friction</span></div><div class="small-stat"><strong>{m['judged_not_friction']:,}</strong><span>judged as not friction</span></div><div class="small-stat"><strong>{m['unjudged_episodes']:,}</strong><span>candidates not yet judged</span></div></div>
<div class="chart-grid"><article class="panel wide"><h3>Friction per session, over time</h3><p class="subtitle">Selected episodes with a positive judge verdict</p>{_timeline(episodes)}</article>
<article class="panel"><h3>Agent-side hypotheses</h3>{_bar_chart(m['agent_causes'])}</article><article class="panel"><h3>User-side hypotheses</h3>{_bar_chart(m['user_causes'], color='orange')}</article><article class="panel"><h3>Severity</h3><p class="subtitle">1 · minor &nbsp; 2 · disruptive &nbsp; 3 · major</p>{_bar_chart({f'Level {k}':v for k,v in m['severity'].items()}, color='green')}</article>
<article class="panel"><h3>By source</h3>{_bar_chart(m['by_source'])}</article><article class="panel"><h3>By model</h3>{_bar_chart(m['by_model'], labels=False)}</article><article class="panel"><h3>By project</h3>{_bar_chart(m['by_project'], labels=False, projects=True)}</article></div>''')
    evidence_note = escape(EVIDENCE_NOTE)
    legacy_note = escape(_legacy_judge_note(data))
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'"><title>Friction Miner · Your sessions, examined</title><style>{STYLE}</style></head>
<body><nav><div class="brand">friction<span> / </span>miner</div><div class="navlinks"><a href="#wrapped">01 Wrapped</a><a href="#dashboard">02 Dashboard</a><a href="#you">03 You</a><a href="#fixes">Fixes</a><a href="#evidence">Evidence</a></div></nav>
<main><section id="wrapped" class="wrapped"><div class="hero-row"><div><div class="eyebrow">{mode_note}</div><h1>{hero_title}</h1><p>Review corrections, repeated requests and nudges in context. Decide which exchanges deserve a closer look.</p></div><div class="period">{period}<br><br>{privacy}</div></div>
<div class="hero-stats"><div class="hero-stat primary"><span class="stat-label">You typed “continue”</span><strong>{m['continue_count']:,}<span style="font-size:23px;letter-spacing:0"> times</span></strong><small>Standalone human “continue” messages, across scanned sessions</small></div><div class="hero-stat"><span class="stat-label">Moments worth a closer look</span><strong>{m['candidate_episodes']:,}</strong><small>Rule-selected candidate episodes</small></div><div class="hero-stat">{third_stat}</div></div>
{offline_overview or judged_overview}
<div class="wrapped-bottom" style="grid-template-columns:1fr;margin-top:16px"><div><small>{correction_title}</small>{repeated_html}</div></div></section>
<div class="scope-strip"><strong>{m['sessions']:,} sessions · {m['human_turns']:,} human turns</strong><p>{evidence_note}</p><p>{legacy_note}</p><p>Cause counts describe the selected, judged sample, not all conversation turns. Rule selection and the judge cap bias this sample. An end-of-session signal is <em>possible abandonment</em>, not proof of frustration. Harness text is excluded from human-turn counts.</p></div>
<section id="dashboard"><div class="section-top"><div><div class="eyebrow">02 / The dashboard</div><h2>Find the recurring signals.</h2></div><p>{"Rule-selected candidates, not confirmed failures. Start with an excerpt and read the surrounding exchange." if offline else "Counts of judged friction episodes. Comparisons show volume, not normalized failure rates."}</p></div>
{dashboard}</section>
<section id="you" class="act-you"><div class="you-intro"><div><div class="eyebrow">03 / Your side of the conversation</div><h2>Interpretations need<br>the whole exchange.</h2><p>A rewritten prompt is not evidence of user fault. Check what was actually requested and how the agent responded.</p></div><p class="principle">These are the judge's interpretations of specific exchanges, not personality traits or proof of intent. Read the linked turns. A user-side label needs evidence of contributed rework; an agent failure does not establish it.</p></div><div class="pattern-grid">{_user_patterns(episodes,m['user_causes'])}</div></section>
<section id="fixes"><div class="section-top"><div><div class="eyebrow">Proposed fixes / Never auto-applied</div><h2>Change the next conversation.</h2></div><p>Every proposal cites at least three distinct supporting episodes; grouped causes are named explicitly. Paste-ready instructions and prompt templates; effects remain untested.</p></div><h3>For the agent · AGENTS.md / CLAUDE.md</h3><div class="fix-grid">{agent_fixes or insufficient}</div><h3 style="margin-top:27px">For you · habits and prompt templates</h3><div class="fix-grid">{user_fixes or insufficient}</div></section>
<section id="evidence"><div class="section-top"><div><div class="eyebrow">Evidence / Inspect the actual exchange</div><h2>Show your working.</h2></div><p>Search across quotes, projects, causes, and episode IDs. Expand an episode for the surrounding agent turns and judge rationale.</p></div><div class="evidence-tools"><input id="search" type="search" aria-label="Search episodes" placeholder="Search a quote, cause, project, or episode ID…"><select id="source-filter" aria-label="Filter source"><option value="">All sources</option>{source_options}</select><select id="status-filter" aria-label="Filter verdict"><option value="">All verdicts</option><option value="positive">Judged friction</option><option value="negative">Not friction</option><option value="unjudged">Not yet judged</option></select></div><div class="result-meta"><span id="result-count"></span><span>Context excerpts · full data in findings.json</span></div><div id="episode-list"></div><button id="more" class="load-more" type="button">Show 30 more episodes</button><noscript><p>The charts and analysis work without JavaScript. Enable JavaScript to browse episode context, or read findings.json.</p></noscript></section>
<footer><span>Friction Miner v1 · {privacy.lower()} · No external assets or requests.</span><span>Friction is data. Changes are proposals. Evidence comes first.</span></footer></main><script type="application/json" id="episode-data">{episode_json}</script><script>{SCRIPT}</script></body></html>'''


def _markdown(data: dict) -> str:
    lines = ["# Proposed fixes", "", "Nothing here has been applied. Each proposal cites at least three distinct episodes for a shared cause or an explicitly named group of related causes. Judge-backed proposals describe the judged sample; rule-only proposals are explicitly provisional. Predicted effects have not been tested.", ""]
    lines += [EVIDENCE_NOTE, ""]
    if _legacy_judge_note(data):
        lines += [_legacy_judge_note(data), ""]
    for side, heading in (("agent", "Agent instructions — ready for AGENTS.md / CLAUDE.md"), ("user", "User habits and prompt templates")):
        lines += [f"## {heading}", ""]
        fixes = [f for f in data["fixes"] if f["side"] == side]
        if not fixes:
            lines += ["No proposal meets the minimum of three supporting episodes for a shared cause or an explicitly named group of related causes.", ""]
        for fix in fixes:
            lines += [f"### {fix['title']}", "", "Categories to reduce: " + ", ".join(f"`{cause}`" for cause in fix.get("causes", [fix["cause"]])) + f". Support: {fix['support_count']} distinct episodes." + (" **Provisional: rules only; the cause is unconfirmed.**" if fix["provisional"] else ""), "", "> " + fix["text"].replace("\n", "\n> "), "", fix["prediction"], "", *([fix["evidence_note"], ""] if fix.get("evidence_note") else []), "Evidence: " + ", ".join(f"`{eid}`" for eid in fix["episode_ids"]) + ".", ""]
    return "\n".join(lines)


def write_report(data: dict, out: Path) -> None:
    """Write all report artifacts; enrich ``data`` with metrics and cited fixes."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    data["metrics"] = _metrics(data)
    # Re-rendering saved data must not keep stale denormalized judgment totals.
    data.setdefault("summary", {}).update({
        "candidates": data["metrics"]["candidate_episodes"],
        "judged": data["metrics"]["judged_episodes"],
        "confirmed_friction": data["metrics"]["judged_friction"],
    })
    data["fixes"] = _fixes(data.get("episodes", []))
    (out / "findings.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "fixes.md").write_text(_markdown(data), encoding="utf-8")
    (out / "index.html").write_text(_html(data), encoding="utf-8")

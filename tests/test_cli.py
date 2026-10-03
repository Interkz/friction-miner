import json
from friction_miner.cli import main


def test_default_sample_is_offline_even_with_credentials(tmp_path, monkeypatch):
    import socket
    import subprocess
    from pathlib import Path

    def forbidden(*args, **kwargs):
        raise AssertionError("Default scan attempted network or external CLI")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-not-a-real-key")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-real-key")
    examples = Path(__file__).resolve().parents[1] / "examples"
    out = tmp_path / "report"
    cache = tmp_path / "cache"
    assert main(["scan", "--home", str(examples), "--out", str(out), "--cache-dir", str(cache)]) == 0
    data = json.loads((out / "findings.json").read_text(encoding="utf-8"))
    assert data["summary"]["sessions"] == 6
    assert data["summary"]["source_sessions"] == {"claude": 3, "codex": 3}
    assert data["summary"]["candidates"] == 11
    assert data["summary"]["continue_count"] == 3
    assert data["metadata"]["judge_stats"]["calls"] == 0
    assert all(e.get("judge") is None for e in data["episodes"])
    assert not cache.exists()
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "Offline / heuristic candidates / no model calls" in html
    assert "Candidates, not conclusions" in html


def test_offline_scan_redacts_all_artifacts(tmp_path):
    path = tmp_path / ".claude/projects/synthetic/session.jsonl"
    path.parent.mkdir(parents=True)
    rows = []
    for n, (role, text) in enumerate([
        ("user", "Fix this please"), ("assistant", "Later."),
        ("user", "continue"), ("assistant", "Later."),
        ("user", "continue"), ("assistant", "Later."),
        ("user", "continue"), ("assistant", "Contact test@example.com token=secretvalue"),
    ]):
        rows.append({"type":role,"uuid":str(n),"sessionId":"synthetic","timestamp":f"2026-09-02T12:00:0{n}Z", "message":{"role":role,"content":text}})
    path.write_text("\n".join(json.dumps(x) for x in rows),encoding="utf-8")
    out=tmp_path / "output"
    assert main(["scan","--home",str(tmp_path),"--judge","none","--since","2026-09-01","--redact","--out",str(out)]) == 0
    result=json.loads((out/"findings.json").read_text(encoding="utf-8"))
    assert result["summary"]["human_turns"] == 4
    assert result["summary"]["continue_count"] == 3
    assert result["summary"]["judged"] == 0
    for name in ("findings.json","index.html","fixes.md"):
        content=(out/name).read_text(encoding="utf-8")
        assert "test@example.com" not in content and "secretvalue" not in content


def test_invalid_dates_and_sources(tmp_path):
    import pytest
    for extra in (["--since","2026-02-30"],["--sources","bad"],["--max-judge","-1"]):
        with pytest.raises(SystemExit) as exc:
            main(["scan","--out",str(tmp_path),*extra])
        assert exc.value.code == 2


def test_snapshot_excludes_future_turns(tmp_path):
    path=tmp_path / '.codex/sessions/rollout-synthetic.jsonl'
    path.parent.mkdir(parents=True)
    rows=[{'type':'response_item','timestamp':ts,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':'continue'}]}} for ts in ('2026-09-02T00:00:00Z','2026-09-03T00:00:00Z')]
    path.write_text('\n'.join(json.dumps(x) for x in rows),encoding='utf-8')
    out=tmp_path / 'out'
    assert main(['scan','--home',str(tmp_path),'--out',str(out),'--judge','none','--until','2026-09-02T12:00:00Z']) == 0
    d=json.loads((out/'findings.json').read_text(encoding='utf-8'))
    assert d['summary']['human_turns'] == 1 and len(d['episodes']) == 1

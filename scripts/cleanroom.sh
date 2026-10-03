#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/friction-cleanroom.XXXXXXXX")
# Remove only the exact temporary directory created above, using Python on
# Windows too; never pass a derived deletion target across Windows shells.
cleanup() { cd "$repo"; "$bootstrap" -c 'import os,shutil,sys; from pathlib import Path; p=Path(sys.argv[1]).resolve(); assert p.name.startswith("friction-cleanroom."); shutil.rmtree(p, onexc=lambda f,p,e: (os.chmod(p,0o700),f(p)))' "$work"; }
bootstrap=${PYTHON:-python}
command -v "$bootstrap" >/dev/null || bootstrap=python3
trap cleanup EXIT
checkout="$work/repo"
mkdir -p "$checkout"
# Clone only local source; remove the automatic origin before checking out.
git clone --quiet --bare --no-hardlinks "$repo" "$checkout/.git"
git --git-dir="$checkout/.git" remote remove origin
git -C "$checkout" config core.bare false
git -C "$checkout" checkout --quiet --force main
cd "$checkout"
"$bootstrap" -m venv .venv
venv_python=.venv/bin/python
if [ -f .venv/Scripts/python.exe ]; then venv_python=.venv/Scripts/python.exe; fi
"$venv_python" -m pip install .
# Any accidental network use during scanning must fail, even with credentials
# or an authenticated agent CLI inherited from the host.
mkdir network-guard
cat > network-guard/sitecustomize.py <<'PY'
import socket
import subprocess
def blocked(*args, **kwargs):
    raise RuntimeError("Offline quickstart attempted network or a subprocess")
socket.socket.connect = blocked
socket.socket.connect_ex = blocked
socket.create_connection = blocked
subprocess.Popen = blocked
PY
export PYTHONPATH="$checkout/network-guard"
export PYTHONNOUSERSITE=1
"$venv_python" -m friction_miner scan --home examples --out report
"$venv_python" - <<'PY'
import json
import socket
from pathlib import Path
assert socket.create_connection.__name__ == "blocked", "network guard did not load"
for name in ("index.html", "findings.json", "fixes.md"):
    assert (Path("report") / name).stat().st_size > 0, name
d = json.loads(Path("report/findings.json").read_text(encoding="utf-8"))
assert d["summary"]["sessions"] == 6
assert d["summary"]["human_turns"] == 17
assert d["summary"]["source_sessions"] == {"claude": 3, "codex": 3}
assert d["summary"]["candidates"] == 11
assert d["summary"]["continue_count"] == 3
assert d["metadata"]["judge_backend"] == "none"
assert d["metadata"]["judge_stats"]["calls"] == 0
assert not d["metadata"]["incomplete"]
assert all(e.get("judge") is None for e in d["episodes"])
assert not Path(".friction-cache").exists()
assert Path("docs/example-report.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
print("CLEANROOM PASSED: 6 synthetic sessions; 11 candidates; 3 artifacts; 0 judge calls")
PY
# Run outside the source directory as well, proving pip installed the package.
cd "$work"
installed_python="$checkout/$venv_python"
"$installed_python" -m friction_miner scan --home "$checkout/examples" --out "$work/installed-report"
test -s "$work/installed-report/index.html"
echo 'INSTALLED PACKAGE PASSED: report generated outside the checkout'

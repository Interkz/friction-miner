#!/usr/bin/env bash
# Prepare a local, cloneable release with no private development history.
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo"
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain)" || { echo 'Commit release files before packaging.'; exit 1; }
test -z "$(git remote)" || { echo 'Expected a local repository without remotes.'; exit 1; }
bootstrap=${PYTHON:-python}
command -v "$bootstrap" >/dev/null || bootstrap=python3
work=$(mktemp -d "${TMPDIR:-/tmp}/friction-release.XXXXXXXX")
cleanup() { "$bootstrap" -c 'import os,shutil,sys; from pathlib import Path; p=Path(sys.argv[1]).resolve(); assert p.name.startswith("friction-release."); shutil.rmtree(p, onexc=lambda f,p,e: (os.chmod(p,0o700),f(p)))' "$work"; }
trap cleanup EXIT
mkdir -p dist "$work/source"
git -c core.autocrlf=false -c core.eol=lf archive HEAD | tar -x -C "$work/source"
git -C "$work/source" init --quiet --initial-branch=main
# Deliberately blank email; neither a personal identity nor private metadata
# from development commits is part of the distributable snapshot.
git -C "$work/source" -c core.hooksPath=/dev/null add .
GIT_AUTHOR_NAME='Friction Miner contributors' GIT_AUTHOR_EMAIL='' \
GIT_COMMITTER_NAME='Friction Miner contributors' GIT_COMMITTER_EMAIL='' \
git -C "$work/source" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit --quiet -m 'Release source snapshot'
git -C "$work/source" bundle create "$repo/dist/friction-miner.bundle" main
git -C "$work/source" -c core.autocrlf=false -c core.eol=lf archive --format=zip --prefix=friction-miner/ --output="$repo/dist/friction-miner-source.zip" main
git -C "$work/source" bundle verify "$repo/dist/friction-miner.bundle"
echo 'SOURCE PACKAGE PASSED: dist/friction-miner.bundle and dist/friction-miner-source.zip'

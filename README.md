# Friction Miner

Find corrections, repeated requests and unfinished exchanges in Claude Code and Codex logs, then inspect them in a local HTML report.

![Offline example report from six entirely synthetic sessions](docs/example-report.png)

## Try it in five minutes

From the cloned or unpacked repository, with **Python 3.12+** installed:

```sh
python -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m friction_miner scan --home examples --out report
```

**Windows:** use `.venv/Scripts/python.exe` instead of `.venv/bin/python` in commands 2 and 3. On systems where Python is named `python3`, use that in command 1.

Open **`report/index.html`** in your browser. The six fake sessions produce **11 candidates across 17 human turns**, including three “continue” nudges. Click **Evidence**, search `heading`, and expand an exchange to read the request and response. The sample includes an ordinary successful exchange too; a rule match is not a verdict.

Scanning and viewing work **offline**, with no API key or agent installation. Installation may download the setuptools build dependency from your package index. The installed app has no runtime dependencies. Nothing in the demo comes from real conversations; see [the sample notes](examples/README.md).

## Use your own logs

Use the same venv Python as above:

```sh
.venv/bin/python -m friction_miner scan --out report-private
```

This reads `~/.claude/projects/*/*.jsonl` and `~/.codex/sessions/**/rollout-*.jsonl`. To scan an export, add `--home PATH`: that directory must contain `.claude/projects/` and/or `.codex/sessions/`, like `examples/`. Hidden directories must be included when copying logs.

Add `--sources claude` or `--sources codex` to select one source, `--since YYYY-MM-DD` to limit dates, or `--until ISO_TIMESTAMP` to freeze a cutoff. `--redact` masks common identifiers in output; it cannot recognize all private facts. Review every artifact before sharing.

Each run writes `index.html` (self-contained report), `findings.json` (candidates, excerpts and optional verdicts), and `fixes.md` (provisional suggestions with supporting episode links). No changes are applied to your projects or instructions.

## Optional LLM judge

The default is `--judge none`: heuristic rules flag candidates and leave model verdicts empty. An API key never silently turns judging on.

For AI interpretations, install and authenticate a supported Claude Code or Codex CLI, then opt in with `--judge claude` or `--judge codex`. For example:

```sh
.venv/bin/python -m friction_miner scan --home examples --judge claude --max-judge 20 --out report-judged
```

For key-based Claude judging, configure **`ANTHROPIC_API_KEY`** in your shell and complete any first-use approval in Claude Code, then use `--judge claude`. This uses API billing. See [Claude's key authentication instructions](https://support.claude.com/en/articles/12304248-manage-api-key-environment-variables-in-claude-code). Existing authenticated CLI sessions can also be used. Keys are never needed for the offline quickstart; never save them in this repository.

**Opting into the judge sends bounded transcript excerpts to the CLI/provider.** `--redact` only changes report output, not judge input or its private cache. The judge uses no transcript tools; quotes and verdict structure are validated. Set `FRICTION_MINER_CLAUDE_MODEL` or `FRICTION_MINER_CODEX_MODEL` to choose a model. Codex otherwise reads only the model name from its config.

Judgments resume from ignored `.friction-cache/`. Cache keys include excerpts, backend, explicit model and prompt version. `--max-judge` caps selected candidates, including cache hits. Failed judgments leave their verdicts empty, still produce a report, and exit **2**; rerun the same command to resume. Do not share the cache.

## What this cannot tell you

- Labels are **interpretations of excerpts, not causes**, fault scores, personality assessments or measured failure rates. A suggested rewrite does not prove the user caused a problem.
- A final assistant message may mean normal completion. “Possible abandonment” is only a candidate signal. Counts and model comparisons describe the selected sample.
- Long messages preserve their beginnings and endings, with omitted middles explicitly marked. Relevant context may still be absent. Unmarked pasted text cannot reliably be identified.
- An earlier version cut off message endings and inferred user fault from rewritten prompts. Those blame conclusions were withdrawn. The clipping and judge policy were repaired; that does not turn subsequent labels into causal evidence. Historical cached judgments are visibly flagged, not silently rejudged.
- Rules miss some friction and flag ordinary conversations. Proposed fixes are hypotheses, not demonstrated improvements.

## How it's built

About 1,200 lines of dependency-free Python, with 74 tests.

- **`ingest.py`** parses two different JSONL log formats (Claude Code and Codex) into one session model. It merges forked or duplicated sessions, separates human turns from tool events and injected context, and detects candidate episodes (corrections, repeats, "continue" nudges, possible abandonment).
- **`judge.py`** is the optional LLM step. It batches excerpts and calls the Claude Code or Codex CLI with a JSON schema. It then validates each verdict against the excerpt it was given, so quotes must actually appear in the source. Results are cached under content-addressed keys and written atomically, so an interrupted run resumes without paying for finished batches.
- **`redact.py`** masks common identifiers in report output.
- **`report.py`** renders a single self-contained HTML report plus `findings.json` and `fixes.md`.

## Development and distribution

```sh
python -m pip install -e ".[test]"
python -m pytest -q
bash scripts/cleanroom.sh
```

The clean-room script clones the committed source into a temporary directory, creates a fresh venv, installs it, runs the quickstart, and checks all three report artifacts. It also blocks network connections and subprocesses during scanning. It requires Git, Bash, Python 3.12+ and package-index access for installation.

[PRIVACY.md](PRIVACY.md) records the release review. This public repository is a fresh snapshot: the development history, which was built against real logs, is kept private.

MIT licensed; see [LICENSE](LICENSE).

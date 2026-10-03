# Release privacy review

Reviewed 2026-10-03. Scope: every file in the release Git tree, package contents, six sample sessions, README screenshot and unpublished launch drafts. This document describes categories checked without reproducing private identifiers.

## Checks and changes

- Inspected source, tests, configuration, documentation and run-log text for real transcript content, personal names, contact details, account paths, credentials, employer information and job/application details.
- The old run log included private corpus statistics and project references. Preserved that copy in ignored `output/private-backup/` and replaced the tracked version with release work notes. Historical blame findings are not repeated as current findings.
- Existing real reports, judgment caches, evaluation artifacts and captures were already untracked and ignored. None was copied into examples, documentation or launch material. Added ignore rules for environment files, private folders, report data files and key files.
- The six JSONL fixtures are newly written fiction in recognizable Claude Code and Codex layouts. They use synthetic identifiers and no real transcript excerpts. Test redaction cases use reserved example domains and synthetic account placeholders; token-shaped inputs are assembled in memory. These are test data, not actual credentials or contact details.
- The README PNG is a browser capture of the generated offline example report. It contains only synthetic excerpts and aggregate sample counts. The image was visually inspected, including text and visible context.
- Launch drafts paraphrase the authorized origin story without private quotations or identifiers. Earlier user-blame conclusions remain withdrawn. No post claims that repaired labels establish causes or measured behavior improvements.
- Source distributions contain only committed release files. Wheel contents are limited to the application, package metadata and license; neither ignored reports nor caches are included. No remote is configured, and nothing was uploaded.

## Release boundary: preserve private history locally

The existing development repository's older commits and Git identity metadata contain private information. Cleaning the current tree does **not** erase history. Its `.git` directory, historical run logs, reflogs and ignored outputs are outside the public release and must remain local. No destructive history rewrite was performed.

Run `bash scripts/package-source.sh` after committing. It exports the current tree into a fresh temporary repository using a project identity with no email, creates one clean snapshot commit, and writes:

- `dist/friction-miner.bundle`: cloneable Git source with only the reviewed snapshot.
- `dist/friction-miner-source.zip`: the same source without Git metadata.

These two artifacts are the prepared distribution, not the original development history. Packaging is entirely local and creates no remote. To test the bundle, clone it into a new directory and follow the README. The clean-room test also works from that clone.

## Privacy during use

Default scans read local logs and produce local reports without network access, subprocesses or model calls. The HTML has no external assets or requests. An API key does not change the default.

Only explicit `--judge claude` or `--judge codex` sends selected excerpts through an installed, authenticated provider CLI. Reports and judge caches can retain sensitive context. `--redact` masks common patterns in output only; it does not sanitize judge input or caches and cannot identify every sensitive fact.

Keep generated reports, caches and any custom output directory private until manually reviewed. The ignore rules cover the documented destinations; they are not a general-purpose data-loss prevention system.

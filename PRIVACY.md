# Privacy

- **Default scans are offline.** They read local logs and write local reports, with no network access, subprocesses or model calls. The HTML report loads no external assets, and having an API key set changes nothing.
- **The judge is opt-in.** Only an explicit `--judge claude` or `--judge codex` sends selected excerpts, through an installed and authenticated provider CLI.
- **Outputs can hold sensitive context.** Reports, `findings.json` and the judge cache may all contain it. `--redact` masks common patterns in report output only. It does not sanitize judge input or the cache, and it can't recognize every private fact.
- **Review before sharing.** Keep generated reports and caches private until you have read them. The ignore rules cover the default output locations; they are not a data-loss prevention system.
- **Everything in this repository is synthetic.** The example sessions are invented and contain no real transcript text, and the README screenshot is of the report generated from them.

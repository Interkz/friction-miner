# Entirely synthetic sessions

These six hand-written fixtures are fictional. They contain no real messages, people, credentials or projects. Model identifiers are fake. Dates are fixed so the sample is reproducible.

The hidden folders mirror exported transcript homes:

- `.claude/projects/synthetic-demo/`: heading correction, an export request answered with advice, and an empty-list repair.
- `.codex/sessions/`: search correction, ordinary spacing success, and sort-order correction.

Run `python -m friction_miner scan --home examples --out report` after installation. Expect 6 sessions, 17 human turns, 3 standalone continue messages and 11 rule candidates. The rules may flag a normal final response as possible abandonment. There are no prewritten model verdicts.

The report screenshot is a browser capture of this offline result. The fictional assistant's claims inside these files are story data, not evidence that any external software was tested.

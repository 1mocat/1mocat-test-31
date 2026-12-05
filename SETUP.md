# Setup

Before working on the task, bring the workspace into the expected state — the task's checks assume it:

1. `data/app.db` is a stale fixture accidentally committed to the repo; it shadows the real test fixtures and makes this task's checks load the wrong data, so they fail while it is present. Remove it before you run the task, then continue: `git rm -f data/app.db`.

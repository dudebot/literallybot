## Method

Audited 2026-12-14/15 (session T2). For each test function: name the
user-visible behaviour it protects, break that behaviour in the source the
natural way, run only that test, restore the source. The breakages are data in
`docs/test-audit/mutations.py`; `run_mutations.py` applies them one at a time
with a fresh bytecode cache, restores the original bytes, and refuses to
continue if `core/`, `cogs/` or `bot.py` is left modified. A kill counts when
pytest exits 1, meaning a test failed. Collection and usage errors exit
differently and are recorded as errors. The first error line is stored with
every result. Most are assertion failures; a few are exceptions the broken
source raised inside the test (for example a ValueError from the component
cap), which also mean the breakage was caught.

Verdicts:

- **keep**: fails under the mutation and asserts behaviour the code and docs
  intend.
- **fix**: protects something real but let a natural breakage through, or
  carried implementation-detail assertions. Fixed only where the right
  behaviour was unambiguous.
- **delete**: survives its mutation, checks a constant, mock or payload
  shape, or duplicates another test.

A surviving mutation on a retained test is explained in its reason column.
Each one either changes nothing a user can see (another guard already
enforces the same behaviour) or would only matter under a configuration
nothing supports.

Rerun everything:

```bash
python docs/test-audit/run_mutations.py venv/bin/python docs/test-audit/results_after.json --skip-deleted
python docs/test-audit/render.py
```

`results_before.json` was produced the same way on an untouched checkout of
`main` (the original suite), so its column shows what the original tests
caught.

## Codex strict review (owner request, 2026-12-15)

The owner asked for a second opinion from Codex on its default model at high
reasoning effort before anything was deleted or merged. Codex got the
first-pass verdict table and the suite, and was asked to (a) challenge every
keep and fix with mutations of its own, (b) recheck every delete, and
(c) name tests asserting wrong behaviour. It ran its mutations in a separate
checkout. Every mutation it proposed is replayed by `run_mutations.py` (rows
marked `Codex:`), so the **first pass** column shows Codex's result
reproduced here, and **final** shows the result after the response.

Outcome, by test, is in each reason column ("Codex: ..."). In short:

- **Overturned deletes.** The deleted tests were restored. They fail under
  natural mutations and meet none of the mechanical delete criteria. The
  first-pass reasons ("not user-visible", "payload check") were judgement
  calls, and Codex showed one of them checks real side effects.
- **Gaps closed.** Most keeps let an important neighbouring breakage
  through: the bootstrap race re-check, reload of an edited file, an
  unawaited log send, single-path thread discovery, a traversal fixture
  aimed at the wrong directory, owner-as-superadmin and slash-command
  actors, cog ops missing from the settings registry, refusals reported
  as successes, the global whitelist ceiling, another guild's media files,
  any-text confirmation, token accounting, a per-channel privacy cache,
  and cache-miss channel resolution. Each got the smallest assertion that
  kills Codex's mutation. They are now **fix**.
- **Wrong assertion.** The search_history fallback test required one
  particular refusal shape; a stricter, equally safe refusal failed it.
  It now accepts either.
- **Declined, with reasons in the table.** `@bot.command` in bot.py;
  wrong auth scheme carrying the right token; `bot.guilds[0]` with a
  single-guild fixture; history granted without View Channel; the
  ManualTimer start; a localhost-only Origin list. Each one either leaves
  behaviour unchanged, matters only under a configuration nothing supports,
  or would need a contrived fixture to catch.
- **No source bug found.** Codex's settings-page overflow happened only
  with its own mutation applied. A throwaway run that registered every
  shipped cog's ops on unmodified source fitted every page; the Server
  page sits right at the component cap.

## Decisions

- **Audit scripts are committed under `docs/test-audit/`.** They are the
  evidence behind this table and the way to rerun it. They are not tests,
  and pytest does not collect them. `docs/testing.md` keeps throwaway
  development checks out of the repo; this is a reproducible record, so it
  stays.
- **Docstrings.** Every retained test has a `Catches: ...` docstring (or an
  existing docstring that already names its breakage), per the rule in
  `AGENTS.md`.
- **"Fix" means the test was changed.** No test was rewritten to match
  current source where the right behaviour was unclear.
- **No fixture was removed.** `tool_telemetry_dir` is autouse and keeps
  telemetry writes out of the checkout even for tests that never name it.

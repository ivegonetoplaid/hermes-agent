# Test bed

Contract: `references/test-kit.md` in the agents repo. Extend this folder; never replace it.

This fork carries a few upstream pull requests on top of an upstream release (see
`PATCHES.md`). The bed covers only those carried patches. Upstream tests the rest of
Hermes; nothing here mutates code no carried patch changes.

## What these patches can hurt

- pr148419: a delegation receipt or notice shows a cut brief with no sign it was cut, so the parent re-dispatches a fragment.
- pr167819: a pin cached in Desktop's localStorage is written back over a newer unpin, so the chat stays pinned and never releases; or a fresh pin never reaches the server.
- pr169393: an unpin clears only the local cache, so the next page re-lists the chat as pinned; or it clears a same-id chat in another profile.
- pr151689: the title-first search reorder drops a matching chat, shows one twice, or shows a dead compression segment.

## Kit items in use

- Python: mutmut 3.8.0 with the checkout's pinned test interpreter, plus Hypothesis properties (`tests/test_*_property.py`).
- Desktop TypeScript: StrykerJS 10.2 with its vitest runner, against `apps/desktop`'s own vitest projects, plus a seeded model test of pin sync (`tests/session-pin-model.test.ts`).
- One `check-for` line: no app or SDK unpin bypasses `unpinSessionSynced`.

## Run it

- `test-bed/quick --base <ref>`: each change. Runs every carried patch's `Carried-tests`, the bed's own tests and each `check` line, and mutates nothing. A green quick says the tests pass, not that they would catch a bug. merge-gate and fleet-update pass `--base`; it does not narrow what runs. Exit 0 green, 1 failing test or check, 2 could not run.
- `test-bed/full`: on demand, and before a release. Runs the same checks, then mutates the functions every spot names, running only that spot's patch `Carried-tests` plus the bed tests its `Check:` names, and writes the result JSON the `release` gate reads. Only full shows that the tests catch planted bugs. It refuses (NOT RUN) when a spot names a patch the branch does not carry. mutmut runs with `process_isolation = "forkserver"`, because its default forks after the tests have started a SQLite thread pool and the child hangs.

Both need the checkout's dev environment (`scripts/run-in-hermes-env` must work). A checkout with `apps/desktop/node_modules` lends it to the scratch tree; one without (merge-gate's fresh worktree) gets config's `js-install` (`pnpm install --offline --frozen-lockfile --ignore-scripts --filter 'hermes...'`) run in the scratch tree, from the branch's own lockfile and the local pnpm store, never another checkout's node_modules. Never run `pnpm install` without `--ignore-scripts` in a worktree: its lifecycle scripts install git hooks into the shared `.git/hooks`.

## Install the tools

The mutation tools live outside the repo, in `$TEST_BED_TOOLS` (default `~/.local/share/test-bed/hermes-agent`), so the bed adds no dependency to Hermes:

```
npm i --prefix "$TEST_BED_TOOLS/js" --ignore-scripts @stryker-mutator/core@10.2.0 @stryker-mutator/vitest-runner@10.2.0 vitest@4.1.12 vite@8.3.7
python3 -m pip install --target "$TEST_BED_TOOLS/py" mutmut==3.8.0
```

Keep the vitest and vite versions equal to `apps/desktop`'s. mutmut runs under the checkout's own test interpreter, with the tools directory appended to `sys.path`, so Hermes' pinned pytest wins over the copy mutmut brings.

## How this bed differs from the template

- Two languages in one bed (`lang py`, `lang js`). Each `Where:` file is routed by its extension.
- No `src` lines. The tests come from `Carried-tests:` trailers between `PATCHES.md`'s `Base:` commit and HEAD, so the bed runs what the weekly re-apply runs. A patch is judged as it will land, one squash commit: its `Carried-patch:` commit plus every later commit on its own PR branch (a commit belongs to the newest patch commit it descends from, so a fix round merged up the stack stays with its patch). Its tests are the union of those commits' trailers; `quick --body-file <PR body>` adds the body's trailer block, which becomes the squash's message (without the flag, the squash message merge-gate writes to `$MERGE_GATE_MESSAGE_FILE`, when set, as `fleet-update carried-check` reads it). Mutation covers every line any of those commits last changed. A spot id starts with its patch (`pr<n>-`). A spot whose patch is not on the branch waits in `quick`.
- A `Check:` line may name only tests in its patch's `Carried-tests` or a bed `overlay`. `overlay <source> <dest>` copies a bed test into the scratch tree, so the bed's own tests never touch Hermes' tree. `overlay-for <patch> <source> <dest>` does the same for a test of one patch, and waits (prints `waiting:`, copies and runs nothing) while that patch is not on the branch, as its spot does.
- mutmut skips decorated functions, and FastAPI handlers are decorated. In the scratch copy only, the driver rewrites a named target's `@decorator def f` as `def f` followed by `f = decorator(f)`, so the route serves mutmut's trampoline.
- A named function that yields no mutant is NOT RUN, not green.
- `concurrency` sets the mutmut children and `js-concurrency` the StrykerJS runners. A StrykerJS runner is a vitest process with jsdom and the desktop store graph; 6 of them were OOM-killed under a 4 GiB cap, so the default is 2.

## Files

- `config`: `lang`, `test <lang> <command>` with `{tests}`, `env`, `python`, `js-root`, `js-install`, `concurrency`, `js-concurrency`, `overlay`, `overlay-for <patch> <source> <dest>`, `check` and `check-for <patch> <command>`.
- `cant-fail.md`: the spots. `quick` and `full` read each spot's `Where:` and `Check:` lines.
- `explained.md`: exact survivors approved by David or dismissed jointly by an independent non-builder and Daedalus. See the two formats in that file.
- `evidence/`: committed comparisons and harmful controls for joint dismissals. Both reviewers must reproduce them and check diagnostic delivery, meaning and recovery. Missing or wrong diagnostics block even if the return value is unchanged.
- `tests/`: the bed's own tests, copied in by `overlay` lines.
- `reviews/`: the test reviewer's reports.
- `testbed.py`: the driver behind `quick` and `full`. Fix it here when it breaks.
- `test_testbed.py`: the driver's own tests, run by a `check` line.

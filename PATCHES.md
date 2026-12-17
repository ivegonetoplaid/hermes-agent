# Carried patches

This branch is one upstream Hermes Agent release plus the patches below.
Each patch waits on an upstream pull request. Once upstream merges it, the
patch is dropped.

Base: v1.0.4 3158e0779add50282a6fa69e16e4eb2a26a9a623

| Patch | Fixes | Files | Upstream | Carried | Still needed when |
|---|---|---|---|---|---|
| pr148419 | Background delegation receipts and completion notices repeat the parent's whole brief; cap it at `delegation.max_task_echo_chars`. | `agent/completion_notices/rendering.py`, `agent/subagents/batch.py`, `agent/subagents/config.py`, `hermes_cli/config_defaults.py`, `cli-config.yaml.example`, two docs pages, `apps/desktop/src/lib/async-report.test.ts`, `tests/tools/test_delegate_task_echo.py` | PR #148419, issue #73678 | 2026-12-17 | PR #148419 is still open, and `git grep max_task_echo_chars <base>` finds nothing upstream. |

## How the branch is rebuilt

The branch is rebuilt, never merged, on each new upstream release:

1. Start a new branch at the release commit.
2. Cherry-pick each patch commit in the order above.
3. Drop a patch whose upstream pull request is merged into the release,
   or whose cherry-pick comes out empty. Remove its row here.
4. Stop on a conflict or a failing patch test. Install nothing.
5. Commit this file last, with `Base:` set to the release.

## Adding a patch

1. Cherry-pick or write the change as one commit on top of this branch.
   Keep upstream's code unchanged where an upstream commit exists.
2. Write the commit message as where, how and why, and name the upstream
   pull request it waits on. End it with these trailers:

   ```
   Carried-patch: <id, for example pr148419>
   Upstream-PR: NousResearch/hermes-agent#<number>
   Upstream-commit: <upstream sha, when the patch is a cherry-pick>
   Carried-tests: <test files that prove the patch, space separated>
   ```

3. Add one row to the table above with the same id.
4. Run the patch's tests on the branch. Then move this file's commit back
   to the top, so it stays the last commit.

Every patch commit needs a row, and every row needs a commit. A rebuild
refuses a branch where the two do not match, so no patch is lost silently.

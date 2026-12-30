# Carried patches

This branch is one upstream Hermes Agent release plus the patches below.
Each patch waits on an upstream pull request. Once upstream merges it, the
patch is dropped.

Base: v1.0.7 364f6582025d4c9c85690e1030924699f175b02d

| Patch | Fixes | Files | Upstream | Carried | Still needed when |
|---|---|---|---|---|---|
| pr148419 | Background delegation receipts and completion notices repeat the parent's whole brief; cap it at `delegation.max_task_echo_chars`. | `agent/completion_notices/rendering.py`, `agent/subagents/batch.py`, `agent/subagents/config.py`, `hermes_cli/config_defaults.py`, `cli-config.yaml.example`, two docs pages, `apps/desktop/src/lib/async-report.test.ts`, `tests/tools/test_delegate_task_echo.py` | PR #148419, issue #73678 | 2026-12-17 (ported to v1.0.6 the same day: one docs bullet; to v1.0.7 on 2026-12-18 unchanged) | PR #148419 is still open, and `git grep max_task_echo_chars <base>` finds nothing upstream. |
| pr167819 | At boot or after a gateway switch, Desktop sent pins cached in localStorage as pinned=true over a newer unpin from another client, so the chat never released its pin. Cached pins now wait for a server row to settle them and send no PATCH. Our fixes on top: a gateway switch forgets the old gateway's unsettled cached pins, and `getSession` turns the detail route's 0/1 `pinned` into a boolean. | `apps/desktop/src/store/session-pin-sync.ts`, `apps/desktop/src/store/session-pin-boot.test.ts`, `apps/desktop/src/api/sessions.ts`, `apps/desktop/src/api/sessions.test.ts` | PR #167819 | 2026-12-18 (upstream head 428e0a7e8ec, applies to v1.0.7 unchanged) | PR #167819 is still open, and `git grep settleCachedPin <base>` finds nothing upstream. |
| pr169393 | An unpin from the sidebar, tile, command center, drag or SDK cleared only the local cache, so the next page re-listed the chat as pinned. `unpinSessionSynced` writes pinned=false to the row's own profile and connection. | `apps/desktop/src/store/session-pin-sync.ts`, `apps/desktop/src/store/session-pin-sync.test.ts`, `apps/desktop/src/app/chat/` (session-drag, session-tile, sidebar), `apps/desktop/src/app/command-center/index.tsx`, `apps/desktop/src/app/contrib/wiring.tsx`, `apps/desktop/src/sdk/sessions.ts` | PR #169393 | 2026-12-18 (two upstream commits squashed; on v1.0.7 a test block and one wiring.tsx import keep both sides) | PR #169393 is still open, and `git grep unpinSessionSynced <base>` finds nothing upstream. |
| pr151689 | Session search ranked content-only hits ahead of a chat whose title starts with the search words, and at a small limit dropped it. Title hits now come before content hits, ordered exact, prefix, mid-title. | `hermes_cli/web_routers/sessions.py`, `tests/hermes_cli/test_web_server_session_search_titles.py` | PR #151689 | 2026-12-18 (four upstream commits squashed, unchanged) | PR #151689 is still open, and `git grep id_only_hits <base> -- hermes_cli/web_routers/sessions.py` finds nothing upstream. |
| pr167431 | When a helper's completion started a new turn, Desktop drew no row for its card, so the reply already on screen was folded under the next "Worked for" line until a reload. The card's prompt row is now drawn from `message.start`. | `apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts`, `gateway-event/message-stream.ts`, `apps/desktop/src/lib/chat-messages/types.ts`, `automation-prompt.test.tsx`, `helper-wake-fold.test.tsx` (ours) | PR #167431 | 2026-12-18 (upstream head 9f8480131ad; one message-stream.ts hunk keeps both sides on v1.0.7) | PR #167431 is still open, and `git grep automationPromptRows <base>` finds nothing upstream. |
| unread-heartbeat | A helper heartbeat moved a chat's activity past its read stamp, so a chat already read showed unread again (issue #168706); the chat on screen also let its server read stamp fall behind (issue #145449). The server counts unread from the newest message, skipping compaction summaries, on the list and the single-chat route alike; Desktop re-stamps read for the chat on screen (hand-ported from #161213). | `persistence/sqlite/conversation/_store/sessions.py`, `persistence/sqlite/conversation/sessions.py`, `apps/desktop/src/store/session-unread.ts`, `tests/persistence_sqlite/conversation/test_session_read_state.py`, `tests/hermes_cli/test_session_detail_summary.py`, `apps/desktop/src/store/session-unread-onscreen.test.ts` | none (our change; issues #168706, #145449; Desktop part from PR #161213) | 2026-12-18 | Issue #168706 is still open and `git grep 'AND _compressed_summary = 0 GROUP BY' <base>` finds nothing upstream. |
| web-search-backoff | A throttled web search provider was called again by the next search and by every other agent. A 429, a 503 or Exa's 200 rate-limit notice now starts a cooldown shared by all processes on one Hermes home; searches skip that provider without waiting and use the fallback the configuration allows. | `agent/web_search_backoff.py`, `plugins/web/_common.py`, `plugins/web/keyless_mcp.py`, `plugins/web/brave_free/provider.py`, `plugins/web/firecrawl/provider.py`, `tools/web_tools_rescue.py`, one docs page, `docs/spec/web-search-backoff.md`, `tests/tools/test_web_search_backoff.py`, `tests/tools/test_web_backoff_coordination.py` | none (our change; Exa notice narrowed from PR #147484; see #31620 and #80201) | 2026-12-27 | `git grep web_search_backoff <base>` finds nothing upstream and upstream has no shared web search cooldown. If PR #147484 merges, keep its Exa guard and the cooldown it starts. |
| chat-stream-commentary | GPT commentary written before a tool call never reached a streaming Chat Completions client. A request with `X-Hermes-Stream-Commentary: true` now gets it once as content, before the tool's progress event. Without the header nothing changes. | `gateway/platforms/api_server_openai_routes.py`, `gateway/platforms/api_server.py`, one docs page, `docs/spec/voice-commentary.md`, `tests/gateway/test_chat_completions_commentary.py`, `tests/gateway/test_chat_completions_commentary_providers.py` | none (our change; issue #67580 and PR #115903 cover the other routes) | 2026-12-29 | `git grep X-Hermes-Stream-Commentary <base>` finds nothing upstream and `_handle_chat_completions` passes no `interim_assistant_callback`. |

## Branches

Each release gets its own branch, `carried-<release tag>` (for example
`carried-v1.0.4`, `carried-v1.0.6`, `carried-v1.0.7`). A branch is pushed once as a new branch
and never rewritten or deleted, so every old branch stays as history and as a
rollback target. The fork's default branch is the newest one, and Hermes
installs it with `hermes update --branch carried-<tag>`.

## How a release's branch is built

A release's branch is built, never merged, from the previous release's branch:

1. If `carried-<tag>` already exists (re-ported by hand), use it as it is.
   It must log every patch of the previous branch that upstream has not
   merged, and its patch tests must pass.
2. Otherwise start a new branch at the release commit.
3. Cherry-pick each patch commit of the previous branch in the order above.
4. Drop a patch whose upstream pull request is merged into the release,
   or whose cherry-pick comes out empty. Remove its row here.
5. Stop on a conflict or a failing patch test. Push nothing, install nothing.
6. Commit this file last, with `Base:` set to the release, and push the
   branch once as `carried-<tag>`.

## Adding a patch

1. Cherry-pick or write the change as one commit on top of the newest
   `carried-<tag>` branch. Keep upstream's code unchanged where an upstream
   commit exists.
2. Write the commit message as where, how and why, and name the upstream
   pull request it waits on. End it with these trailers:

   ```
   Carried-patch: <id, for example pr148419>
   Upstream-PR: NousResearch/hermes-agent#<number>
   Upstream-commit: <upstream sha, when the patch is a cherry-pick>
   Carried-tests: <test files that prove the patch, space separated>
   ```

3. Add one row to the table above with the same id, as a second commit
   that changes only this file.
4. Run the patch's tests, then push both commits. That is a fast-forward
   of the branch, never a rewrite.

Every patch commit needs a row, and every row needs a commit. A build
refuses a branch where the two do not match, so no patch is lost silently.

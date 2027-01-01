# Can't-fail spots: hermes-agent fork (carried patches only)

One section per spot where a carried patch can fail silently. Upstream Hermes is
upstream's to test; nothing here covers code no carried patch changes. Each spot
id starts with the patch it guards (`pr<n>-`), as `PATCHES.md` and the patch
commit's `Carried-patch:` trailer name it. `quick` and `full` read the `Where:`
line (`path, function()`, several joined by `; `) and the test files named on the
`Check:` line. Each of those files is either in that patch's `Carried-tests:` or a
test-bed overlay (`test-bed/config`).

## pr148419-echo-cut-is-marked
Harm: a delegation receipt or completion notice shows a cut-down brief with no sign it was cut. The parent agent then treats the fragment as the whole goal and re-dispatches it, so a child does the wrong work silently. A cap of 0 must echo verbatim.
Where: agent/completion_notices/rendering.py, _task_echo(); agent/completion_notices/rendering.py, _echo_pointer(); agent/subagents/batch.py, _dispatched_payload()
Check: tests/tools/test_delegate_task_echo.py, plus a Hypothesis property over (text, limit) in tests/tools/test_testbed_task_echo_property.py. The output either equals the whitespace-collapsed text, or is its first `limit` chars + "...". The pointer line appears exactly when some text was longer than `limit` > 0. The delegated task_list goals are left unchanged. mutmut.
Approved-by: David 2026-12-18

## pr167819-cached-pin-no-replay
Harm: a pin read from Desktop's localStorage (at boot or after a gateway switch) is PATCHed pinned=true over a newer unpin from another client (Kyllene or a second Desktop). The unpin is silently undone. The reverse also counts: a pin David makes right after a boot or switch is taken for a cached pin and never reaches state.db, so the server's auto-archive sweep can later hide that chat.
Where: apps/desktop/src/store/session-pin-sync.ts, reconcileInner(); apps/desktop/src/store/session-pin-sync.ts, pullRemotePins(); apps/desktop/src/store/session-pin-sync.ts, settleCachedPin(); apps/desktop/src/store/session-pin-sync.ts, resetSessionPinMirror(); apps/desktop/src/store/session-pin-sync.ts, watchSessionPins(); apps/desktop/src/api/sessions.ts, getSession()
Check: apps/desktop/src/store/session-pin-boot.test.ts (from the PR), apps/desktop/src/store/session-pin-sync.test.ts and apps/desktop/src/api/sessions.test.ts (the detail row's 0/1 `pinned` read as a boolean), plus a model test in apps/desktop/src/store/session-pin-model.testbed.test.ts. Random sequences of {boot with cached set, server page with pinned true/false/absent, user pin, user unpin, rescope, PATCH reject, late stale page} must satisfy: (a) no PATCH pinned=true for an id the server row says false, unless David pinned it after the last boot or rescope, or the row has no `pinned` field (old backend); (b) every pin David makes reaches a PATCH pinned=true for that row's profile and connection; (c) every PATCH targets the loaded row's own profile and connection. StrykerJS.
Approved-by: David 2026-12-18

## pr169393-unpin-writes-durable
Harm: an unpin from any surface (sidebar, tile, command center, drag, SDK) clears only the local cache. state.db keeps pinned=1, so the next list page or Kyllene re-lists the chat as pinned. Or the pinned=false is written to a same-id chat in another profile or on another connection.
Where: apps/desktop/src/store/session-pin-sync.ts, unpinSessionSynced(); apps/desktop/src/store/session-pin-sync.ts, writePin()
Check: apps/desktop/src/store/session-pin-sync.test.ts `describe('unpinSessionSynced')` (from the PR), plus new cases in apps/desktop/src/store/session-pin-unpin.testbed.test.ts: a same-id twin in another profile keeps its flag; every lineage alias in the set is dropped. Also a check line (`check-for pr169393` in test-bed/config): `grep` finds no `unpinSession(` call under apps/desktop/src/app or apps/desktop/src/sdk, except the dead-session prune, which keeps it by design. StrykerJS.
Approved-by: David 2026-12-18

## pr151689-search-no-loss
Harm: the title-first reorder drops a matching chat from search results it should be in, or shows one conversation twice or under a dead compression segment. Opening that result opens the wrong session. It must also keep the source include/exclude filters.
Where: hermes_cli/web_routers/sessions.py, search_sessions()
Check: tests/hermes_cli/test_web_server_session_search_titles.py (from the PR) and tests/hermes_cli/test_web_server_session_search.py, plus a Hypothesis property on a throwaway store in tests/hermes_cli/test_testbed_session_search_property.py: random sessions (titles, message text, sources, compression lineages, one branch) and a needle drawn from them. Results hold one entry per lineage, under the live tip id. No excluded source appears. Every session whose title equals the needle appears when the matching lineages fit within `limit`. Title hits come before content-only hits. The result count is min(limit, matching lineages). mutmut.
Approved-by: David 2026-12-18

## pr167431-shown-reply-stays
Harm: a reply already shown on screen is hidden from the chat when a helper's completion starts a new turn, so David misses it. Desktop folds it under the next "Worked for" line until a reload.
Where: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts, automationPromptRows(); apps/desktop/src/app/session/hooks/use-message-stream/gateway-event/message-stream.ts, handleMessageStart()
Check: apps/desktop/src/app/session/hooks/use-message-stream/helper-wake-fold.test.tsx (the repro: a reply, then a helper-woken turn that calls a tool and answers; the first reply must stay visible) and apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.test.tsx (from the PR), and apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt-rows.testbed.test.ts (the bed's own, from test-bed/tests/). StrykerJS on the hand-off card code.
Approved-by: David 2026-12-19

## unread-means-unseen
Patch: unread-heartbeat
Harm: a chat David has fully read shows as unread on Desktop, web or a phone client, or a chat with a message he hasn't seen shows as read.
Where: persistence/sqlite/conversation/_store/sessions.py, session_unread(); persistence/sqlite/conversation/_store/sessions.py, annotate_last_message_at(); persistence/sqlite/conversation/sessions.py, SQLiteSessionRepository.summary(); apps/desktop/src/store/session-unread.ts, ackSessionRow(); apps/desktop/src/store/session-unread.ts, ingestRows()
Check: tests/persistence_sqlite/conversation/test_session_read_state.py (server: activity without a message keeps a read chat read; a new message makes it unread; a compaction summary is not new), tests/hermes_cli/test_session_detail_summary.py (the single-chat route `GET /api/sessions/{id}` keeps a read chat read after a heartbeat and flips on a new message), apps/desktop/src/store/session-unread-onscreen.test.ts (the chat on screen keeps the server read stamp current) and apps/desktop/src/store/session-unread.test.ts (Desktop unread bookkeeping: acking the seen count on open, clearing the lingering marker, seeding first sight, keeping the on-screen count current). mutmut on the three server functions, StrykerJS on the two Desktop functions.
Approved-by: David 2026-12-19

## web-search-backoff-throttled-provider-rests
Patch: web-search-backoff
Promise: Triggers, Deadline, Shared state and Expired state in docs/spec/web-search-backoff.md
Harm: a provider that asked for a pause keeps being called, so its throttle lasts longer or becomes a block. Or a cooldown starts, grows or lingers without a real throttle, so healthy searches silently lose their provider.
Where: agent/web_search_backoff.py, _wait_seconds(); agent/web_search_backoff.py, _read_deadline(); agent/web_search_backoff.py, retry_at(); agent/web_search_backoff.py, _deadlines(); agent/web_search_backoff.py, record_throttle(); agent/web_search_backoff.py, record_response(); plugins/web/keyless_mcp.py, _is_exa_throttle_notice()
Check: tests/tools/test_web_search_backoff.py (429 and 503 per provider, Retry-After forms, later deadline wins, Exa's 200 notice, failures that must not cool, corrupt or unwritable state) and tests/tools/test_web_backoff_coordination.py (separate processes on one home share the cooldown, another home does not, concurrent deadlines keep the later one, a throttle clears only its own expired records, nothing secret is stored). mutmut.
Approved-by: pending

## web-search-backoff-fallback-or-clear-failure
Patch: web-search-backoff
Promise: While cooling, Nothing available, Healthy path and Failover diagnostic in docs/spec/web-search-backoff.md
Harm: a cooling provider makes a search wait, skips an allowed fallback, uses a disabled or paid-pinned one, or fails without saying when to retry.
Where: plugins/web/keyless_mcp.py, search_with_failover(); tools/web_tools_rescue.py, _rescue_search(); agent/web_search_backoff.py, add_retry_time(); agent/web_search_backoff.py, format_retry()
Check: tests/tools/test_web_search_backoff.py (no sleep in any search, ring order, every route cooling, mixed failures, Brave with the rescue on and off) and tests/tools/test_web_keyless_rescue.py (the rescue's own annotations, the failover line names search or extraction). mutmut.
Approved-by: pending

## chat-stream-commentary-once-before-tool
Patch: chat-stream-commentary
Promise: vc-server-before-tool in docs/spec/voice-commentary.md
Harm: a voice client that asked for commentary hears a line twice, hears only the end of it, or hears nothing until the tool has finished. A repeat can come from a secret or phone number at the edge of a text block, and a cut line from a provider fallback after a tool.
Where: gateway/platforms/api_server_openai_routes.py, _streamed_readings(); gateway/platforms/api_server_openai_routes.py, _ChatCommentary.interim(); gateway/platforms/api_server_openai_routes.py, OpenAICompatRoutesMixin._write_sse_chat_completion()
Check: tests/gateway/test_chat_completions_commentary_providers.py (real agent and provider parsing: each provider with the tool held open, a fallback after a tool, text blocks with a secret at the edge compared with the header off and on, and stored history compared the same way) and tests/gateway/test_chat_completions_commentary.py (a continued session under the session authority, header on and off). mutmut.
Approved-by: pending

# Explained survivors

Use one unfenced section per exact survivor. Never mix routes or borrow fields from another section. For David's approval include:

- The heading `## <spot-id>: <mutant>`, with the spot and the mutant text copied exactly as the full-run JSON has them.
- A line with the why.
- A `Daedalus: <review>` line.
- `Approved-by: David YYYY-MM-DD`, on a real date.

The fenced block below is only a shape:

```
## <spot-id>: <mutant>
Why: <why this mutant cannot do harm>
Daedalus: <review; recommend skip>
Approved-by: David YYYY-MM-DD
```

Only for proven equivalence, use a unique heading and these five ordered lines instead:

```
## <spot-id>: <mutant>
Why: <why the behavior is unchanged>
Builder: forge
Reviewer: gauge dismiss
Daedalus: dismiss
Evidence: sample.txt sha256:<64 lowercase hex digits>
```

Replace the example IDs and filename. Commit a plain file in `test-bed/evidence/` with the same heading, `Observed: <comparison>` and `Control: <harm caught by the check>`. Hash its exact bytes. Never include private logs or run evidence. Check the real builder, independent reviewer, both votes and the comparison. Missing or wrong diagnostics block. Uncertainty, disagreement or a trade-off goes to David. See `references/test-kit.md` in agents.

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:430 ConditionalExpression: if (row.pinned) { => true
Why: the extra `mirrored.add` only happens for a row saying pinned=false. Every cached id is still in the pin set at pull time, because the unpinned pass earlier in the same reconcile drops the rest. So the pull's unpin branch runs next and deletes both pinId and row.id from `mirrored`, undoing the add before anything reads it.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:590 CallExpression: unverified.delete(id) => ;
Why: the id has just gone into `pending`, and the flush below moves it to `mirrored`. The new-pin pass checks `mirrored`/`pending` before `unverified`, the unpinned pass clears all three together, and settleCachedPin only re-adds to `mirrored` an id already there. The one place a leftover entry used to show was a gateway switch: `resetSessionPinMirror` cleared `mirrored`/`pending` but not `unverified`, so the reseed's unpinned pass PATCHed the leftover id false on the new gateway (checker probe P2). That was the real bug P1, fixed by clearing `unverified` in the reset (test: session-pin-boot.test.ts, "does not send the old gateway's unsettled cached pins to the new one as unpins"). With that fix a leftover entry changes no PATCH and no pin. Rerun after the fix: checker probes P1–P7, all session-pin*.test.ts, the bed's model and unpin overlays, and the model widened to seeds 1–560 give the same failures for the mutant as for the original.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:625 BooleanLiteral: if (!reseed) { => reseed
Why: this listener only matters for an id that is new to the set yet still in `unverified`. That cannot happen: every reconcile starts by dropping from `unverified` each id the set no longer holds, and this listener calls reconcile right after. During a reseed the reconcile re-adds the whole set to `unverified`, so deleting new ids first is undone. The bed's pin model, run over 482 more seeds, did not separate this mutant or the next six from the original.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:625 ConditionalExpression: if (!reseed) { => true
Why: same as the `=> reseed` mutant on this line. Outside a reseed it is the original; inside one, the reconcile that follows re-adds every id in the set to `unverified`.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:625 ConditionalExpression: if (!reseed) { => false
Why: skipping the listener's delete is harmless because no id new to the set is ever in `unverified`. Each reconcile's unpinned pass drops every `unverified` id the set no longer holds, and the only pin added inside a skipped re-entrant reconcile is one the pull adopted from a row it had just settled.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:625 BlockStatement: if (!reseed) { => {}
Why: same as `if (!reseed) { => false`: the block's delete never finds an id to remove.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:628 BlockStatement: for (const id of next) { => {}
Why: same as `if (!reseed) { => false`: the loop's delete never finds an id to remove.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:629 ConditionalExpression: if (!before.has(id)) { => false
Why: same as `if (!reseed) { => false`: the delete never finds an id to remove.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:629 BlockStatement: if (!before.has(id)) { => {}
Why: same as `if (!reseed) { => false`: the delete never finds an id to remove.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167819-cached-pin-no-replay: apps/desktop/src/store/session-pin-sync.ts:630 CallExpression: unverified.delete(id) => ;
Why: same as `if (!reseed) { => false`: the delete never finds an id to remove.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr151689-search-no-loss: hermes_cli.web_routers.sessions.x_search_sessions__mutmut_260: title = " ".join((entry.session.title or "").lower().split()) => title = " ".join((entry.session.title or "XXXX").lower().split())
Why: it only re-ranks an untitled row, and an untitled row is in the title lane only through its id. Both lanes call list_sessions_rich with the same filters and the same id-chain LIKE, so the id lane already added that lineage. Otherwise the id lane filled `limit` and the title lane never runs. This holds while the store returns one row per compression lineage, as the router's compression_root counts them.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr151689-search-no-loss: hermes_cli.web_routers.sessions.x_search_sessions__mutmut_262: return 3 => return 4
Why: rank 4 drops an untitled row from the id-only tail, and an untitled row is in the title lane only through its id. The id lane already added that lineage, or it filled `limit` and the title lane never runs (same reasoning as mutmut_260).
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr151689-search-no-loss: hermes_cli.web_routers.sessions.x_search_sessions__mutmut_303: if len(seen) >= safe_limit: => if len(seen) > safe_limit:
Why: add_lineage_result returns at once when `len(seen) >= safe_limit`, so this loop check only skips the remaining iterations early. The results are identical.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr151689-search-no-loss: hermes_cli.web_routers.sessions.x_search_sessions__mutmut_370: if len(seen) >= safe_limit: => if len(seen) > safe_limit:
Why: same as mutmut_303 for the id-only tail loop. add_lineage_result's own `limit` guard adds nothing past `limit`.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 ConditionalExpression: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => true
Why: the row goes through toChatMessages, which never reads `display_metadata.notification_category`. Whatever category this line adds or drops never reaches the drawn row. The bed's test that compares the row with its stored twin passes either way.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 ConditionalExpression: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => false
Why: same as `=> true` on this line: toChatMessages drops the category.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 EqualityOperator: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => start?.notification_category !== 'diagnostic'
Why: same as `=> true` on this line: toChatMessages drops the category.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 OptionalChaining: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => start.notification_category
Why: `start` is always defined here. The early return above needs a non-empty `display_kind`, which is read from `start`.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 ObjectLiteral: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => {}
Why: same as `=> true` on this line: toChatMessages drops the category.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:31 StringLiteral: const category = start?.notification_category === 'diagnostic' ? { notification_category: 'diagnostic' } : {} => ""
Why: StrykerJS reports two mutants with this exact text, one for each 'diagnostic' literal; this section covers both. Either way toChatMessages drops the category, as for `=> true` on this line.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr167431-shown-reply-stays: apps/desktop/src/app/session/hooks/use-message-stream/automation-prompt.ts:32 OptionalChaining: const content = typeof start?.text === 'string' && start.text.trim() ? start.text : displayText => start.text
Why: `start` is always defined here. The early return above needs a non-empty `display_kind`, which is read from `start`.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## unread-means-unseen: persistence.sqlite.conversation._store.sessions.x_annotate_last_message_at__mutmut_24: newest[row["session_id"]] = row["at"] => newest[row["SESSION_ID"]] = row["at"]
Why: `holder._read_all` returns `sqlite3.Row` objects, and their key lookup ignores case. `row["SESSION_ID"]` reads the same column as `row["session_id"]`.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## unread-means-unseen: persistence.sqlite.conversation._store.sessions.x_annotate_last_message_at__mutmut_26: newest[row["session_id"]] = row["at"] => newest[row["session_id"]] = row["AT"]
Why: same as mutmut_24: `sqlite3.Row` key lookup ignores case, so `row["AT"]` reads the `at` column.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## pr169393-unpin-writes-durable: apps/desktop/src/store/session-pin-sync.ts:787 ConditionalExpression: .filter(candidate => (target ? sessionMatchesStoredId(target, candidate) : candidate === id)) => false
Why: the mutant replaces only the no-row branch, `candidate === id`. That branch can only pick `id` itself out of the set. The next line, `new Set([...held, id])`, adds `id` anyway, so `aliases` comes out the same. StrykerJS confirms the `target ?` branch is killed by the new test for a row passed from an unloaded slice.
Daedalus: checked the why against the code; recommend skip.
Approved-by: David 2026-12-19

## web-search-backoff-fallback-or-clear-failure: plugins.web.keyless_mcp.x_search_with_failover__mutmut_40: order, vendor, result, exhausted = _walk_ring(name, "search", _call, _throttled) => order, vendor, result, exhausted = _walk_ring(name, "SEARCH", _call, _throttled)
Why: Only the case of the operation name in one diagnostic line changes.
Builder: sound27webbuild
Reviewer: sound27casereview dismiss
Daedalus: dismiss
Evidence: search-uppercase-label.txt sha256:d6ade8dbc6bfa088cd929ff972f32b9de43fece520b1d1030acc6fd66a06388c

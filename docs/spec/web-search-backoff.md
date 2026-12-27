# Web search backoff

Baseline: `104485997dfd6ad2608963613922f73b9085e2e8` (carried-v1.0.7). This is required behavior, not a description of the baseline.

## Goal

When a search provider says to slow down, every Hermes process using the same Hermes home stops calling that provider until the stated time. Nothing is paced until then.

## Scope

Covered: `web_search` calls to Brave Search (Free), and to the anonymous Exa, Parallel, Firecrawl and Keenable search ring, including the existing one-shot keyless rescue.

Not covered: web extraction, keyed or managed-gateway routes for the ring vendors, other search backends, provider configuration, browser tools and `curl`. Extraction neither records nor obeys a cooldown.

## Behavior

**Triggers.** Only the provider's own response to a covered search starts a cooldown:

- HTTP 429 or 503.
- Exa keyless only: an HTTP 200 response to a search whose text is a standalone throttle notice (the case in upstream PR #147484): Exa's own message, shorter than 800 characters, containing `free MCP rate limit`, with no parsed search result. This holds whether or not the tool result is marked `isError`. It is a failed, rate-limited search, not an empty success. Not triggers: a valid parsed result (a result block with a URL) that quotes the notice or the phrase, however short; text that only echoes the submitted query, with or without `isError`; any HTTP 202.

A status reported for a target page is not a provider throttle. Error text that merely mentions a rate limit or a status code, such as an echoed query, starts no cooldown. HTTP 402 alone and all other failures behave as before.

**Deadline.** Use `Retry-After` as seconds or an HTTP date, parsed by `agent.retry_utils.parse_retry_after_seconds`. If it is absent, unparseable or not finite, use 30 seconds (the parser accepts `inf` and `nan`, so the caller must reject them). A zero or past value adds no wait. A later deadline replaces an earlier one; an earlier deadline or a success never shortens it.

**Shared state.** One cooldown per provider and access class (Brave free key; keyless for each ring vendor), per Hermes home, visible to all its processes. Concurrent updates keep the latest deadline. The state holds no query, API key, key hash or response body. Unreadable or unwritable state never fails or delays a search.

**While cooling.** Send no request to that provider and do not sleep. Go at once to the fallback that existing configuration already allows: the next ring vendor, or the keyless rescue for Brave. Pins, paid-tier exclusions and disabled fallback or rescue still apply. A cached result may still be served.

**Nothing available.** If every allowed route is cooling, fail immediately and report the earliest retry time among them. If some routes are cooling and the rest fail for other reasons, keep those errors and also report the earliest retry time.

**Healthy path.** No added delay, pacing or change to provider order. A cooldown expires by itself.

No retry loop is added. The research method's single retry per investigation is separate and unchanged.

## Observable checks

All checks use synthetic responses, a temporary Hermes home and a controlled clock or a local stub. They call no real provider. "Calls" means requests received by the stub.

| # | Setup | Expected |
|---|---|---|
| 1 | Each covered provider returns 429, then 503, with `Retry-After: 120` | Cooldown of 120 s; no calls to it before then; calls resume afterwards |
| 2 | `Retry-After` as a future HTTP date; then absent, garbage, `inf`, `nan`; then a past date | Date honored; 30 s for the next four; no wait for the past date |
| 3 | Record 120 s then 10 s, and in the reverse order | 120 s wins both times |
| 4 | Exa keyless 200 standalone notice, without and with `isError`. Controls: a short (under 800) and a long valid parsed result, each quoting the whole notice or the phrase; a non-notice reply echoing a query that contains the phrase, without and with `isError`; the notice with status 202; a standalone message of 800 characters or more; the same notice from another vendor | Only the two standalone notices cool; valid parsed results are returned as results |
| 5 | 402; 400 whose text echoes "429 slow down"; extraction of a page reporting origin 429 | No cooldown; existing result unchanged |
| 6 | **Multi-process:** process A receives 429; separately started process B, same home, searches | B makes no call to that provider and uses the allowed fallback without sleeping |
| 7 | Two processes record different deadlines concurrently | The later deadline survives |
| 8 | Same as 6 with a different Hermes home | B calls the provider |
| 9 | One provider cooling; search through another | **Healthy control:** the healthy stub is called immediately, with no sleep and unchanged results |
| 10 | No cooldowns recorded | Same calls, order and results as the baseline |
| 11 | All allowed routes cooling, with different deadlines | No calls; immediate failure naming the earliest retry time |
| 12 | Brave cooling, rescue enabled, then disabled | Enabled: ring serves. Disabled: failure with Brave's retry time, no ring call |
| 13 | Inspect stored state after using marker queries and keys; then corrupt it | No marker, key or hash stored; search still proceeds |

Checks 6 to 9 prove local coordination only. They do not show that any live provider is healthy or how it throttles.

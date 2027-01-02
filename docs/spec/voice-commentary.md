# Commentary on the streaming chat route

A streaming chat client that asks for commentary receives the words the model says before a tool runs, whichever provider answers.

- **In scope:** streaming Chat Completions requests sent with `X-Hermes-Stream-Commentary: 1`: Anthropic message text, OpenAI Responses `commentary` messages, and a fallback from one to the other.
- **Out of scope:** other API routes, non-streaming requests, how a client speaks the text, gating tool calls, and taking back words already streamed by a model attempt that then failed.
- **Linked specs:** `docs/spec/voice-commentary.md` in the voice client (sends the header, speaks the text) and in the speak-first gate (decides whether a tool may run).
- **Provider formats:** [OpenAI `phase`](https://developers.openai.com/api/docs/guides/deployment-checklist#set-up-the-assistant-phase-parameter), [Anthropic tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls).

| ID | When | What happens | Checked by | Runs at |
|---|---|---|---|---|
| vc-server-before-tool | A model call says something and calls a tool, with the header on: Anthropic text, or OpenAI `commentary` | The words arrive once, as ordinary `content`, before that tool's progress event and while the tool has not finished. Text that already streamed is not sent again | Test: each provider shape with a tool held open; compare the event order and the joined content | build |
| vc-server-fallback | The first provider fails and the other answers the same turn, in either direction | The same holds for the provider that answered | Test: Anthropic fails after a tool and OpenAI answers. The other direction has no test | build |
| vc-server-public-only | A response also holds `analysis`, reasoning, thinking, inline think blocks, recalled memory, secrets or the `(empty)` placeholder, or commentary display is turned off | None of it arrives as `content` through this feature. Secrets are redacted as in other commentary delivery | Test: analysis, an inline think block, recalled memory and a secret beside one public OpenAI line. The placeholder and the display settings have no test | build |
| vc-server-final | The turn ends, with the final answer streamed or delivered only at the end | The final answer arrives once, separated from commentary by a paragraph break. A final that only repeats the latest commentary is not sent again | Test: streamed and unstreamed finals. A repeated final has no test | build |
| vc-server-opt-in | The header is absent or false | The stream is what it was before this feature | Test: the same run without the header | build |
| vc-server-history | The same turn runs with and without the header | The stored conversation and what is replayed to the model, including each OpenAI message's `phase`, are the same | Test: a tool turn and the turn after it, once per provider; compare the stored messages and the requests | build |
| vc-server-browser | A browser client preflights a request with the header | The header is allowed | No test. Send a preflight request by hand when this changes | review |

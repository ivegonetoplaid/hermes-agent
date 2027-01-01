# Reading the rest of a long line in Hermes

We asked an agent to verify a saved message about not losing information, and the check failed. The file held the whole message on one line, but `read_file` showed only the first 2,000 characters.

We looked at three ways around this:

- **A reading copy with wrapped lines.** It helps with dictated prose, but shell commands have to stay on one line to be copied intact.
- **[helix4u's approach in PR #171618](https://github.com/NousResearch/hermes-agent/pull/171618).** It redacts the whole file before splitting it, then gives the agent a `next_read` instruction for the next piece.
- **Our own experiment: redacting one piece at a time.** This can be faster on very large files, but it exposed parts of synthetic secrets.

**The PR looks like it might be one of the better solutions.** The main tradeoff is that it continues long lines only in files up to 1 MiB. The limit applies to the whole file, so a growing transcript can eventually leave an older message impossible to finish reading. Past that point, it would still help to know which lines were shortened and how long they are.

## Where to look

| Question | Page |
|---|---|
| What did we learn overall? | [Findings](findings.md) |
| How far does the PR's continuation go, and what does it cost in tokens? | [Read counts](results/reads.md) |
| Why did we drop piece-by-piece redaction? | [Redaction](results/boundaries.md) |
| How much time and memory would it have saved? | [Timing and memory](results/cost.md) |
| Can I try it myself? | [Test scripts](tests/README.md) |

## Tested revisions

- Upstream: [Hermes `dbf11c33`](https://github.com/NousResearch/hermes-agent/commit/dbf11c3312ff8a9a6b5a75e68b7ba3757a04e175)
- PR #171618: [`3b70e92a`](https://github.com/NousResearch/hermes-agent/commit/3b70e92a5f5be83c8cbc0af2e56d2093d1f54a64)

The results apply to these revisions. Later commits are untested.

The test scripts are free to copy under the [MIT license](../../LICENSE). They need a Hermes checkout, but it doesn't have to be ours.

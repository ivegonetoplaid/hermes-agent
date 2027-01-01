# Reading the rest of a long line in Hermes

We asked an agent to verify a saved message about not losing information. Verification failed. The file held the whole message on one line, but `read_file` showed only the first 2,000 characters.

Wrapping long paragraphs in a separate reading copy worked for ordinary dictated prose. That doesn't help when a line has to stay intact, as with a shell command.

**[helix4u's approach in #171618](https://github.com/NousResearch/hermes-agent/pull/171618) looks like it might be one of the better solutions.** The PR redacts the document before splitting it and gives the agent a `next_read` instruction to fetch the next piece. It offers this only for files up to 1 MiB. The limit applies to the whole file, not just the line being read.

Our own attempt to redact smaller pieces with Hermes's streaming filter and `seal` exposed parts of secrets, sometimes large parts, in 27 of 584 synthetic cases. All 27 involved unusually long bearer values or very long simulated private keys. This was a failure of our experiment, not the PR.

| First line | File | What the PR returned |
|---|---|---|
| 2,000 characters | One line | Complete in one read |
| 2,001 characters | One line | Complete in two reads |
| 2,957 characters | One line | Complete in two reads |
| 2,957 `a` characters | First line plus a newline | Preview with `next_read` |
| Same 2,957 `a` characters | Unrelated lines added below it, bringing the file above 1 MiB | Preview only, no `next_read` |

As a transcript grows past 1 MiB, the agent can lose the ability to finish reading an older message. Even when continuation isn't available, we'd find it useful to know which lines were shortened and how long they were.

We tested [Hermes `dbf11c33`](https://github.com/NousResearch/hermes-agent/commit/dbf11c3312ff8a9a6b5a75e68b7ba3757a04e175) and [PR #171618 at `3b70e92a`](https://github.com/NousResearch/hermes-agent/commit/3b70e92a5f5be83c8cbc0af2e56d2093d1f54a64). We didn't rerun the tests on the newer commits.

[Findings and test instructions](findings.md) · [Python probes](tests/) · [Recorded results](results/)

Feel free to copy the probes under the [MIT license](../../LICENSE). They need a Hermes checkout, but it doesn't have to be ours.

# What we learned

**Our way of redacting in pieces wasn't safe.** We ran the 584 redaction cases on our experiment with upstream Hermes, not on [PR #171618](https://github.com/NousResearch/hermes-agent/pull/171618).

| Question | What we saw |
|---|---|
| [Can the PR finish a long line?](results/reads.md) | Yes, in our examples up to 1 MiB. Add one byte to the file and we got only a preview. |
| [Which protection worked?](results/boundaries.md) | The streaming filter matched whole-file redaction in all 106 registered-secret cases. Applying pattern rules in pieces exposed parts of synthetic secrets in 27 other cases. |
| [Was our method faster?](results/cost.md) | On a 16 MiB line, yes. Median follow-up time was 43 ms versus 335 ms for whole-file redaction. Smaller inputs showed no clear advantage. Neither timing is for the PR. |

We tested the [two revisions listed here](README.md) without a model. On the PR at `3b70e92a`, all 57 tests in `test_read.py` and `test_column_redaction.py` under `tests/tools/builtin/files/` passed.

## Could we just wrap the conversation?

We exported 48 synthetic messages, including prose and commands. We counted a match only when the read-back text, rejoined if needed, matched the original message exactly.

| Reading copy | Messages recovered exactly |
|---|---:|
| Original export | 14 of 48 |
| Wrapped prose, then rejoined | 24 of 48 |
| Split long lines and recorded how to rejoin them | 48 of 48 |

Even when we could reconstruct the text, none of the eight long commands could be copied intact from either modified view.

[How to run the file probes](tests/README.md) · [Back to the original problem](README.md)

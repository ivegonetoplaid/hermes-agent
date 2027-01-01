# Findings

The problem: `read_file` shows the first 2,000 characters of a long line, and an agent may need the rest. We used synthetic data and called the tools directly, with no model involved.

## Can the PR finish a long line?

Yes, in files up to 1 MiB. We followed each `next_read` on single-line files: a 1 MiB line came back complete in 525 calls. With one more byte, we got only a preview. [Read counts](results/reads.md)

The PR's `test_read.py` and `test_column_redaction.py` (under `tests/tools/builtin/files/`) passed all 57 tests at `3b70e92a`.

## Could a reading copy solve it instead?

A reading copy needs no change to `read_file`, so we tried it on an export of 48 synthetic messages containing prose and commands. A message counted as recovered only if the text read back, rejoined where needed, matched the original exactly.

| Reading copy | Messages recovered exactly |
|---|---:|
| Original export | 14 of 48 |
| Wrapped prose, then rejoined | 24 of 48 |
| All long lines split, with a record of how to rejoin them | 48 of 48 |

The last method recovers everything, but the file on screen is no longer the original text. None of the eight long commands could be copied intact from any of these views.

## Is it safe to redact one piece at a time?

Redacting only the piece being read would avoid processing the whole file. We tried this on upstream, using Hermes's existing streaming filter and edge-trimming function, and compared the output with whole-file redaction in 584 cases.

The streaming filter handled registered secrets correctly. The pattern rules did not hold up when applied piece by piece: 27 cases showed parts of synthetic secrets, sometimes large parts. All 27 used extreme inputs, either a 90,000-character bearer token or a 1,400-line private key. That was enough for us to rule the method out. [Redaction results](results/boundaries.md)

## Would it have been faster?

On a 16 MiB line, yes: the median follow-up took 43 ms, against 335 ms with whole-file redaction. Smaller inputs showed no clear advantage. These timings compare our two experiments on upstream and say nothing about the PR's speed. [Timing and memory](results/cost.md)

[Back to the overview](README.md)

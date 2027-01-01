# What we measured

## Reading a line through the file tool

We called `read_file` directly with `HERMES_NATIVE_FILE_READ=1` and followed each `next_read` until it stopped. No model chose the next call, so this doesn't show whether an agent would know when to use `next_read`. We compared the joined text with the synthetic input on five runs per revision. Here, upstream means `dbf11c33` and the PR means `3b70e92a`.

On the PR, a 95,000-character ASCII line took 48 calls. At exactly 1 MiB, the tool returned the full line in 525 calls. One byte more and we got only the preview. We also ran the PR's `test_read.py` and `test_column_redaction.py` under `tests/tools/builtin/files/`. All 57 tests passed.

For the separate [transcript example](README.md), we read line 1 with `limit=1` in two files. Both started with 2,957 `a` characters and a newline. The second also had 65,536 copies of `other line here` followed by a newline. Only the smaller file returned `next_read`.

[Read results](results/reads.txt): `b` is upstream and `f` is the PR. Columns are input characters, calls, exact recovery, first response tokens, first follow-up response tokens and total follow-up time in milliseconds. Triples give the median, minimum and maximum. Token counts use `o200k_base` on the returned JSON, excluding tool definitions and requests. The returned JSON for the short reads cost the same on both revisions. This leaves out the PR's permanent tool-description cost. The PR's 2,957-character preview took 605 tokens at the median, up from 514.

In a separate conversation export trial, wrapping prose in a reading copy raised exact recovery after rejoining from 14 to 24 of 48 synthetic messages. None of the eight long commands could be copied intact from that view. A second method also split the other long lines and used a separate record to rejoin them. It recovered all 48 messages, but the long commands still couldn't be copied intact from its view. The scripts here cover the file reader, not that export trial or the two-file example above.

## Why we stopped trying to redact separate pieces

On upstream, we passed synthetic text through Hermes's streaming filter for registered values, then used `seal` to trim the edges of each 2,000-character piece before redacting it. We compared the joined output with a single call to `redact_sensitive_text` on the whole input. This tests our alternative, not the PR. The streaming filter matched one-pass removal of registered values in every case, and all 106 registered-secret cases matched whole-file redaction. The failures came from applying pattern-based redaction to separate pieces.

[Boundary results](results/boundaries.txt): 173 of 584 cases matched exactly. Some differences were just different masks. Others lost ordinary words. In 27 cases the output included at least six consecutive characters from a synthetic secret that the reference hid. Those cases used deliberately long bearer values or very long simulated private keys. Some exposed large parts of the secret. These exposures rule out our method, however fast it is. The check can miss shorter fragments. The cases stress boundaries and don't estimate how often this happens in real files.

We checked the stock preview separately. It refused all 90 `.env` reads. None of the 494 available previews triggered the six-character check. Three used a different mask, so appending text to an existing preview can give a different result from redacting the file in one pass.

In the table, `marker_fail`, `naive_fail` and preview `marker` count cases that triggered the six-character check for our method, independent pieces without edge trimming, and the stock preview respectively. `untrimmed_fail` counts failures where no piece was trimmed. `max_grams` is the largest number of distinct exposed six-character strings in one case. `first_piece_same` counts shortened previews matching our first piece. `mask_only` means a mismatch without a detected exposure or missing numbered word.

## Cost of the first follow-up

[Timing results](results/cost.txt) compare two experiments on upstream, not PR performance. Both checked the whole file for changes. `whole` decoded and redacted all of it. `stream` processed only the beginning for the first follow-up. On a 16 MiB ASCII line, median follow-up times were 335 ms and 43 ms respectively. Median peak memory was 173 MiB and 126 MiB. On the smaller inputs, the differences were within the timing variation, and for short prose `whole` had the lower median. `stream` uses the piecewise method that failed the boundary tests, so its speed doesn't make it usable.

These were five alternating trials per method on Linux with memory-backed files. These results don't predict speed on a laptop or a remote filesystem. Times exclude model calls. Peak memory includes the Python process. The last column counts just the extra text, not JSON. `talk` is short prose, `mixed` includes Unicode, `one` and `large` are single lines of 1 and 16 MiB, and `many` has a long first line followed by short lines.

## Using the probes

Copy [tests/](tests/) outside the checkout. Use a disposable Linux environment with no credentials or personal files, Python 3.14 and the dependencies for the Hermes checkout you're testing. From that checkout's root, set `PROBES` to the absolute path of the copied directory. Run the first command on each [tested revision](README.md). Run the remaining three on upstream only.

```sh
PYTHONPATH=. python "$PROBES/read_line.py"
PYTHONPATH=. python "$PROBES/boundaries.py"
PYTHONPATH=. python "$PROBES/cost.py" large whole
PYTHONPATH=. python "$PROBES/cost.py" large stream
```

Each invocation prints one run. The original bench calculated token counts and summary statistics separately. Those calculations aren't in these scripts. We changed the scripts to use fresh temporary directories and cleaned up formatting for sharing. We haven't run these copies. For timings closer to ours, point `TMPDIR` at memory-backed storage. Paths can affect token counts.

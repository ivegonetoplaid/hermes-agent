# Test scripts

These are quick test scripts, shared so you can try your own examples. They aren't proposed as code to merge.

| Script | What it checks | Run on | Results |
|---|---|---|---|
| [`read_line.py`](read_line.py) | Reading single long lines to the end | Both [tested revisions](../README.md#tested-revisions) | [Read counts](../results/reads.md) |
| [`boundaries.py`](boundaries.py) | Piece-by-piece against whole-file redaction | Upstream `dbf11c33` | [Redaction](../results/boundaries.md) |
| [`cost.py`](cost.py) | Follow-up time and peak memory | Upstream `dbf11c33` | [Timing and memory](../results/cost.md) |

The reading-copy export and the two-file size check have no script here.

## Running them

Use a disposable Linux environment with no credentials or personal files, Python 3.14 and your Hermes checkout's dependencies. Copy this directory outside the checkout, set `PROBES` to its absolute path, and run from the checkout root:

```sh
PYTHONPATH=. python "$PROBES/read_line.py"
PYTHONPATH=. python "$PROBES/boundaries.py"
PYTHONPATH=. python "$PROBES/cost.py" large whole
PYTHONPATH=. python "$PROBES/cost.py" large stream
```

For other timing inputs, replace `large` with `talk`, `mixed`, `one` or `many`.

Each command does one run. Token counts and summary statistics were calculated separately and aren't part of the scripts. For sharing, we switched the scripts to fresh temporary directories and tidied the formatting; these copies haven't been run. For timings closer to ours, point `TMPDIR` at memory-backed storage.

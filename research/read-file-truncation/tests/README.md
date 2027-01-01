# Running the file probes

We wrote these quick test scripts to compare single-line reads, redaction and follow-up cost. We're sharing them so you can try your own examples. They don't include the export trial or the [two-file check](../results/reads.md).

Copy this directory outside the checkout. Use a disposable Linux environment with no credentials or personal files, Python 3.14 and the dependencies for the Hermes checkout you're testing. From that checkout's root, set `PROBES` to the absolute path of the copied directory. Run the first command on each [tested revision](../README.md). Run the remaining three on upstream `dbf11c33` only.

```sh
PYTHONPATH=. python "$PROBES/read_line.py"
PYTHONPATH=. python "$PROBES/boundaries.py"
PYTHONPATH=. python "$PROBES/cost.py" large whole
PYTHONPATH=. python "$PROBES/cost.py" large stream
```

`read_line.py` sets `HERMES_NATIVE_FILE_READ=1`. For the other timing inputs, replace `large` in both commands with `talk`, `mixed`, `one` or `many`.

Each command prints one run. We calculated token counts and summary statistics separately. Those calculations aren't included. We changed the scripts to use fresh temporary directories and cleaned up formatting for sharing. We haven't run these copies. For timings closer to ours, point `TMPDIR` at memory-backed storage.

# Cost of fetching the next piece

**Our piecewise method failed the [redaction check](boundaries.md).** These are two experiments on upstream `dbf11c33`, not timings for PR #171618.

Both methods checked the whole file for changes. `whole` decoded and redacted it all. `stream` decoded only the beginning needed for this follow-up and applied the pattern checks in pieces.

## Follow-up time (ms)

| Input | Whole | Stream |
| --- | ---: | ---: |
| Short prose | 0.12 | 0.29 |
| Unicode | 6.01 | 3.18 |
| 1 MiB line | 20.00 | 15.90 |
| 16 MiB line | 334.61 | 42.84 |
| Many lines | 317.56 | 54.47 |

## Peak process memory (MiB)

| Input | Whole | Stream |
| --- | ---: | ---: |
| Short prose | 120.67 | 120.60 |
| Unicode | 120.34 | 120.65 |
| 1 MiB line | 122.02 | 120.71 |
| 16 MiB line | 172.73 | 126.16 |
| Many lines | 173.02 | 126.12 |

Five alternating runs per method on Linux with memory-backed files. Tables show medians. Timing ranges overlapped for the three smaller inputs. Whole-file redaction had the lower median for short prose. Memory includes Python. No model calls. These results don't predict speed on a laptop or a remote filesystem.

<details>
<summary>Initial preview time (ms) · median (min–max)</summary>

The first call includes the file tool's first-use work and parsing its reply. It excludes Python startup, imports and file creation.

| Input | Whole | Stream |
| --- | ---: | ---: |
| Short prose | 552.43 (549.90–575.29) | 556.37 (551.74–563.91) |
| Unicode | 561.29 (546.22–573.81) | 557.69 (552.05–571.74) |
| 1 MiB line | 555.23 (544.00–565.51) | 556.91 (550.10–569.57) |
| 16 MiB line | 631.90 (615.75–656.24) | 639.70 (620.17–663.69) |
| Many lines | 674.49 (619.30–679.67) | 637.43 (623.42–655.67) |

</details>

<details>
<summary>Follow-up time (ms) · median (min–max)</summary>

| Input | Whole | Stream |
| --- | ---: | ---: |
| Short prose | 0.12 (0.07–1.83) | 0.29 (0.26–0.85) |
| Unicode | 6.01 (4.15–14.13) | 3.18 (1.48–8.90) |
| 1 MiB line | 20.00 (18.20–20.63) | 15.90 (10.63–29.46) |
| 16 MiB line | 334.61 (291.41–341.79) | 42.84 (16.73–58.94) |
| Many lines | 317.56 (292.51–357.98) | 54.47 (19.32–73.87) |

</details>

<details>
<summary>Peak memory (MiB) · median (min–max)</summary>

| Input | Whole | Stream |
| --- | ---: | ---: |
| Short prose | 120.67 (120.25–121.02) | 120.60 (120.31–120.96) |
| Unicode | 120.34 (119.67–120.81) | 120.65 (120.37–121.05) |
| 1 MiB line | 122.02 (121.29–122.50) | 120.71 (119.19–121.57) |
| 16 MiB line | 172.73 (170.64–174.18) | 126.16 (124.86–127.10) |
| Many lines | 173.02 (172.17–175.99) | 126.12 (124.57–127.02) |

</details>

<details>
<summary>Inputs and tokens in the first follow-up text</summary>

| Input | Script name | Bytes | Tokens |
| --- | ---: | ---: | ---: |
| Short prose | `talk` | 2,957 | 226 |
| Unicode | `mixed` | 108,101 | 554 |
| 1 MiB line | `one` | 1,048,576 | 472 |
| 16 MiB line | `large` | 16,777,216 | 472 |
| Many lines | `many` | 16,782,472 | 472 |

Both methods returned the same text. We counted tokens with `o200k_base`, without JSON. The many-line file starts with a long line followed by short ones.

</details>

[Findings](../findings.md) · [Timing script](../tests/cost.py)

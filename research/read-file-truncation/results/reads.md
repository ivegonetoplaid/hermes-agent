# How many reads did it take?

**At 1 MiB the PR returned the entire line in 525 calls. One byte more and it returned only a preview.** Each file contained one ASCII line. We followed every `next_read` instruction and compared the joined text with the input.

| Characters | Upstream | PR #171618 |
| --- | ---: | ---: |
| 250 | 1 read | 1 read |
| 2,000 | 1 read | 1 read |
| 2,001 | Preview only | 2 reads |
| 2,957 | Preview only | 2 reads |
| 95,000 | Preview only | 48 reads |
| 1,048,576 | Preview only | 525 reads |
| 1,048,577 | Preview only | Preview only |

We called `read_file` directly with `HERMES_NATIVE_FILE_READ=1` in five runs per case on each [revision](../README.md). We didn't test whether a model would follow the instructions.

## Response size in tokens

Medians, with ranges where they vary. A dash means there was no follow-up. We counted the returned JSON with `o200k_base`, excluding requests and tool definitions. That leaves out the extra tokens the PR adds to the tool definition in every session.

| Characters | Upstream first | PR first | PR second |
| --- | ---: | ---: | ---: |
| 250 | 102 | 102 | — |
| 2,000 | 503 | 503 | — |
| 2,001 | 514 | 607 (603–611) | 65 (61–69) |
| 2,957 | 514 | 605 (602–608) | 281 (278–284) |
| 95,000 | 514 | 608 (604–611) | 598 (590–604) |
| 1,048,576 | 515 | 609 (605–610) | 598 (590–600) |
| 1,048,577 | 515 | 515 | — |

<details>
<summary>Total time for all follow-up calls on the PR</summary>

| Characters | Median (ms) | Range (ms) |
| --- | ---: | ---: |
| 2,001 | 9.45 | 2.43–17.73 |
| 2,957 | 7.62 | 2.3–21.86 |
| 95,000 | 83.31 | 38.52–113.86 |
| 1,048,576 | 1704.09 | 1483.51–1759.3 |

</details>

## Same line, larger file

In a separate check we requested line 1 with `limit=1`. Both files started with 2,957 `a` characters and a newline. Only the smaller file offered `next_read`. The larger file differed only by 65,536 copies of `other line here` followed by a newline.

[Findings](../findings.md) · [Single-line script](../tests/read_line.py)

# Read counts

We wanted to know how long a line the PR can return in full, and what that costs in calls and tokens. Each file held one ASCII line. We called `read_file` with `HERMES_NATIVE_FILE_READ=1`, followed every `next_read`, and compared the joined text with the input. There were five runs per case on each [revision](../README.md#tested-revisions). No model was involved, so this doesn't show whether an agent would know to follow `next_read`.

| Characters | Upstream | PR #171618 |
|---:|---|---|
| 250 | 1 read, complete | 1 read, complete |
| 2,000 | 1 read, complete | 1 read, complete |
| 2,001 | Preview only | 2 reads, complete |
| 2,957 | Preview only | 2 reads, complete |
| 95,000 | Preview only | 48 reads, complete |
| 1,048,576 | Preview only | 525 reads, complete |
| 1,048,577 | Preview only | Preview only |

## The limit counts the whole file

A short line in a large file is the more likely case for a transcript, so we made two files with the same first line of 2,957 `a` characters. One had nothing else. The other also had 65,536 lines reading `other line here`, which put it over 1 MiB. Asking for line 1 (`limit=1`), only the smaller file offered `next_read`.

## Tokens per response

Counts are for the returned JSON (`o200k_base`), as medians with ranges where they varied. They exclude requests and tool definitions, including the tokens the PR adds to the tool definition in every session.

| Characters | Upstream first read | PR first read | PR second read |
|---:|---:|---:|---:|
| 250 | 102 | 102 | none |
| 2,000 | 503 | 503 | none |
| 2,001 | 514 | 607 (603–611) | 65 (61–69) |
| 2,957 | 514 | 605 (602–608) | 281 (278–284) |
| 95,000 | 514 | 608 (604–611) | 598 (590–604) |
| 1,048,576 | 515 | 609 (605–610) | 598 (590–600) |
| 1,048,577 | 515 | 515 | none |

<details>
<summary>Total time for all follow-up calls on the PR</summary>

| Characters | Median (ms) | Range (ms) |
|---:|---:|---:|
| 2,001 | 9.45 | 2.43–17.73 |
| 2,957 | 7.62 | 2.30–21.86 |
| 95,000 | 83.31 | 38.52–113.86 |
| 1,048,576 | 1704.09 | 1483.51–1759.30 |

</details>

[Findings](../findings.md) · [Single-line script](../tests/read_line.py)

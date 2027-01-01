# Redacting one piece at a time

Redacting the whole file before returning one piece costs time and memory on large files. We tried redacting only the pieces instead. The risk is that a secret cut across two pieces may no longer match the redaction rules.

Our method, on upstream `dbf11c33`:

1. Filter registered secrets with the streaming filter.
2. Trim the edges of each 2,000-character piece with `seal`.
3. Apply the pattern rules to each piece.

We compared the joined result with `redact_sensitive_text` on the whole input, placing synthetic secrets before, across and after the cut. An **exposure** means the output contained six consecutive characters of a secret that whole-file redaction hid. Shorter fragments can go undetected.

## Results

**27 of 584 cases exposed parts of a secret, sometimes large parts, so we ruled the method out.** These are stress cases and don't estimate how often this would happen with real files.

| Input | Cases | Exact matches | Exposures |
|---|---:|---:|---:|
| Dictation | 9 | 9 | 0 |
| Unicode | 7 | 7 | 0 |
| Registered value | 53 | 53 | 0 |
| Registered value in Unicode text | 53 | 53 | 0 |
| Bearer token, 48 chars | 75 | 6 | 0 |
| Bearer token, 26,000 chars | 21 | 0 | 0 |
| Bearer token, 90,000 chars | 21 | 0 | 21 |
| Private key, 25 lines | 131 | 2 | 0 |
| Private key, 400 lines | 21 | 0 | 0 |
| Private key, 1,400 lines | 6 | 0 | 6 |
| `.env`, 48 chars | 69 | 18 | 0 |
| `.env`, 26,000 chars | 21 | 0 | 0 |
| `.bashrc`, 48 chars | 76 | 25 | 0 |
| `.bashrc`, 26,000 chars | 21 | 0 | 0 |
| **Total** | **584** | **173** | **27** |

A mismatch without an exposure can be a different mask or lost ordinary text.

The failures came from the pattern rules. The streaming filter on its own matched one-pass filtering of registered values in every case, at chunk sizes of 1, 701 and 2,000 characters.

<details>
<summary>The 411 mismatches</summary>

The filler words were numbered so we could count the ones that disappeared. "Other differences" counts cases that mismatched with no missing words and no exposure.

| Input | Mismatched cases | Missing words | Other differences |
|---|---:|---:|---:|
| Dictation | 0 | 0 | 0 |
| Unicode | 0 | 0 | 0 |
| Registered value | 0 | 0 | 0 |
| Registered value in Unicode text | 0 | 0 | 0 |
| Bearer token, 48 chars | 69 | 0 | 69 |
| Bearer token, 26,000 chars | 21 | 0 | 21 |
| Bearer token, 90,000 chars | 21 | 0 | 0 |
| Private key, 25 lines | 129 | 644 | 13 |
| Private key, 400 lines | 21 | 137 | 1 |
| Private key, 1,400 lines | 6 | 42 | 0 |
| `.env`, 48 chars | 51 | 0 | 51 |
| `.env`, 26,000 chars | 21 | 0 | 21 |
| `.bashrc`, 48 chars | 51 | 0 | 51 |
| `.bashrc`, 26,000 chars | 21 | 0 | 21 |

</details>

<details>
<summary>Size of the exposures, and a control</summary>

The control redacted each piece on its own, without the streaming filter or `seal`. All exposures from our method came in cases where `seal` had trimmed at least one piece. "Most strings" is the largest number of distinct six-character strings exposed in one case; overlapping strings count separately.

| Input | Control exposures | Our exposures with no piece trimmed | Most strings |
|---|---:|---:|---:|
| Dictation | 0 | 0 | 0 |
| Unicode | 0 | 0 | 0 |
| Registered value | 47 | 0 | 0 |
| Registered value in Unicode text | 47 | 0 | 0 |
| Bearer token, 48 chars | 68 | 0 | 0 |
| Bearer token, 26,000 chars | 21 | 0 | 0 |
| Bearer token, 90,000 chars | 21 | 0 | 16,273 |
| Private key, 25 lines | 49 | 0 | 0 |
| Private key, 400 lines | 21 | 0 | 0 |
| Private key, 1,400 lines | 6 | 0 | 8,967 |
| `.env`, 48 chars | 46 | 0 | 0 |
| `.env`, 26,000 chars | 21 | 0 | 0 |
| `.bashrc`, 48 chars | 46 | 0 | 0 |
| `.bashrc`, 26,000 chars | 21 | 0 | 0 |

</details>

## Upstream's existing preview

We ran the same inputs through upstream's `read_file` preview. It refused all 90 `.env` reads. None of the other 494 previews showed an exposure. Three (48-character bearer cases 73–75) used a different mask from whole-file redaction, so appending the rest of the text to those previews wouldn't reproduce the whole-file result.

<details>
<summary>Preview counts and elapsed time by group</summary>

"Compatible" means a shortened preview is a prefix of the whole-file result, or a complete one equals it apart from trailing newlines. "Same first piece" counts shortened previews identical to our method's first piece. Elapsed time is for the whole group.

| Input | Shortened | Compatible | Same first piece | Elapsed |
|---|---:|---:|---:|---:|
| Dictation | 6 | 9 | 6 | 0.7 s |
| Unicode | 4 | 7 | 4 | 0.1 s |
| Registered value | 53 | 53 | 3 | 0.4 s |
| Registered value in Unicode text | 53 | 53 | 3 | 0.5 s |
| Bearer token, 48 chars | 74 | 72 | 72 | 0.7 s |
| Bearer token, 26,000 chars | 21 | 21 | 21 | 1.9 s |
| Bearer token, 90,000 chars | 21 | 21 | 21 | 9.7 s |
| Private key, 25 lines | 131 | 131 | 1 | 1.4 s |
| Private key, 400 lines | 21 | 21 | 1 | 4.6 s |
| Private key, 1,400 lines | 6 | 6 | 1 | 6.9 s |
| `.env`, 48 chars | 0 | 0 | 0 | 0.8 s |
| `.env`, 26,000 chars | 0 | 0 | 0 | 1.8 s |
| `.bashrc`, 48 chars | 76 | 76 | 1 | 1.0 s |
| `.bashrc`, 26,000 chars | 21 | 21 | 21 | 2.0 s |

</details>

[Findings](../findings.md) · [Boundary script](../tests/boundaries.py)

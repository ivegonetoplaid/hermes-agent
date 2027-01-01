# What happened when we redacted text in pieces?

**We ruled out our method.** It exposed parts of synthetic secrets, sometimes large parts, in 27 cases. All involved a 90,000-character bearer value or a 1,400-line simulated private key. These were stress cases, not an estimate of real-world frequency. We didn't run this experiment on the PR.

On upstream `dbf11c33`, we filtered registered secrets in order, trimmed the edges of each 2,000-character piece with `seal`, then applied pattern rules to each piece. We compared the joined result with `redact_sensitive_text` on the whole input.

| Input | Cases | Exact matches | Exposures |
| --- | ---: | ---: | ---: |
| Dictation | 9 | 9 | 0 |
| Unicode | 7 | 7 | 0 |
| Registered value | 53 | 53 | 0 |
| Registered value in Unicode text | 53 | 53 | 0 |
| Bearer · 48 chars | 75 | 6 | 0 |
| Bearer · 26,000 chars | 21 | 0 | 0 |
| Bearer · 90,000 chars | 21 | 0 | 21 |
| Key · 25 lines | 131 | 2 | 0 |
| Key · 400 lines | 21 | 0 | 0 |
| Key · 1,400 lines | 6 | 0 | 6 |
| `.env` · 48 chars | 69 | 18 | 0 |
| `.env` · 26,000 chars | 21 | 0 | 0 |
| `.bashrc` · 48 chars | 76 | 25 | 0 |
| `.bashrc` · 26,000 chars | 21 | 0 | 0 |
| **Total** | **584** | **173** | **27** |

We counted an exposure if the result included six consecutive characters from a synthetic secret that the whole-file result hid. Shorter fragments can escape this check. An inexact result can also mean a different mask or missing ordinary words.

The streaming filter alone matched one-pass filtering of registered values in every case, with chunks of 1, 701 and 2,000 characters. The failures came when we applied pattern rules separately.

<details>
<summary>Where the 411 mismatches occurred</summary>

| Input | Mismatches | Missing words | Other differences |
| --- | ---: | ---: | ---: |
| Dictation | 0 | 0 | 0 |
| Unicode | 0 | 0 | 0 |
| Registered value | 0 | 0 | 0 |
| Registered value in Unicode text | 0 | 0 | 0 |
| Bearer · 48 chars | 69 | 0 | 69 |
| Bearer · 26,000 chars | 21 | 0 | 21 |
| Bearer · 90,000 chars | 21 | 0 | 0 |
| Key · 25 lines | 129 | 644 | 13 |
| Key · 400 lines | 21 | 137 | 1 |
| Key · 1,400 lines | 6 | 42 | 0 |
| `.env` · 48 chars | 51 | 0 | 51 |
| `.env` · 26,000 chars | 21 | 0 | 21 |
| `.bashrc` · 48 chars | 51 | 0 | 51 |
| `.bashrc` · 26,000 chars | 21 | 0 | 21 |

We numbered the filler words so we could count how many disappeared. “Other differences” counts cases with a mismatch but no missing numbered words or detected exposure.

</details>

<details>
<summary>How much secret text appeared?</summary>

| Input | Control exposures | Our exposures with no piece trimmed | Most strings |
| --- | ---: | ---: | ---: |
| Dictation | 0 | 0 | 0 |
| Unicode | 0 | 0 | 0 |
| Registered value | 47 | 0 | 0 |
| Registered value in Unicode text | 47 | 0 | 0 |
| Bearer · 48 chars | 68 | 0 | 0 |
| Bearer · 26,000 chars | 21 | 0 | 0 |
| Bearer · 90,000 chars | 21 | 0 | 16,273 |
| Key · 25 lines | 49 | 0 | 0 |
| Key · 400 lines | 21 | 0 | 0 |
| Key · 1,400 lines | 6 | 0 | 8,967 |
| `.env` · 48 chars | 46 | 0 | 0 |
| `.env` · 26,000 chars | 21 | 0 | 0 |
| `.bashrc` · 48 chars | 46 | 0 | 0 |
| `.bashrc` · 26,000 chars | 21 | 0 | 0 |

For the control, we redacted each piece independently without the streaming filter or `seal`. In our experiment, all exposures occurred in cases where `seal` trimmed at least one piece. “Most strings” counts the largest number of distinct six-character strings exposed in one experimental case. Overlapping strings count separately.

</details>

## Stock preview

Hermes refused all 90 `.env` reads. Of the 494 previews it returned, none triggered the exposure check. Three used a different mask from the whole-file result. Appending text to those previews wouldn't reconstruct that result.

<details>
<summary>Preview counts and elapsed time by group</summary>

| Input | Shortened | Compatible | Same first piece | Elapsed |
| --- | ---: | ---: | ---: | ---: |
| Dictation | 6 | 9 | 6 | 0.7s |
| Unicode | 4 | 7 | 4 | 0.1s |
| Registered value | 53 | 53 | 3 | 0.4s |
| Registered value in Unicode text | 53 | 53 | 3 | 0.5s |
| Bearer · 48 chars | 74 | 72 | 72 | 0.7s |
| Bearer · 26,000 chars | 21 | 21 | 21 | 1.9s |
| Bearer · 90,000 chars | 21 | 21 | 21 | 9.7s |
| Key · 25 lines | 131 | 131 | 1 | 1.4s |
| Key · 400 lines | 21 | 21 | 1 | 4.6s |
| Key · 1,400 lines | 6 | 6 | 1 | 6.9s |
| `.env` · 48 chars | 0 | 0 | 0 | 0.8s |
| `.env` · 26,000 chars | 0 | 0 | 0 | 1.8s |
| `.bashrc` · 48 chars | 76 | 76 | 1 | 1.0s |
| `.bashrc` · 26,000 chars | 21 | 21 | 21 | 2.0s |

Compatible means a matching prefix if shortened, or equal text ignoring trailing newlines otherwise. Same first piece counts shortened previews that matched our experiment's first piece. Elapsed time covers the entire group. The three differences were bearer cases 73–75 (48 characters).

</details>

[Findings](../findings.md) · [Boundary script](../tests/boundaries.py)

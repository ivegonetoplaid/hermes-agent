# Telling the agent how much of a line it saw

`read_file` shows the first 2,000 characters of a long line. We tested two ways of reporting that on top of [#171618](https://github.com/NousResearch/hermes-agent/pull/171618) at `b4df797a`, which lets an agent read the rest.

| Variant | What the result says about line 4 |
|---|---|
| No field | nothing beyond #171618's own `next_read` |
| [Length only](length-only.patch) | `{"4": 3647}` |
| [Shown and length](shown-and-length.patch) | `{"4": {"shown": 2000, "length": 3647}}` |

## The task

[notes.txt](notes.txt) has seven action items. Three of its six lines are longer than 2,000 characters, and four of the owners are named past that point. Each model got [the same prompt](prompt.txt) and only the file tools, 12 times per variant. The hosted models ran at low reasoning effort.

Runs out of 12 that named all seven owners:

| Model | No field | Length only | Shown and length |
|---|---|---|---|
| Gemma 4 26B (local) | 0 | 0 | 0 |
| Claude Haiku 5.5 | 8 | 9 | 12 |
| GPT-6 Luna | 1 | 2 | 8 |
| Claude Sonnet 5.6 | 12 | 12 | 12 |
| GPT-6.2 Sol | 12 | 12 | 12 |

With length only, 4 of 60 runs skipped the middle of a line, three of them by starting at or near its reported end. The other two variants had none. [results.csv](results.csv) has every run, including where each follow-up read started.

## Limits

- It is one file and one prompt.
- We added `shown` after seeing models skip text in this same file.
- For Gemma, Haiku and Luna, the third variant ran about two hours after the other two.
- On main there is no way to read the rest of the line. Gemma, Haiku and Luna found none of the hidden owners there, with or without the length-only field.

## Files

- [score.py](score.py) scores a folder of runs. It checks each follow-up read against the real file.
- [backends.py](backends.py) reads 16 generated files through `read_file` and compares two checkouts. We ran it locally on Debian 13 and Windows 11, over SSH and in Docker. Run it from a Hermes checkout: `python backends.py make DIR`, then `read DIR OUT.json` with each checkout on `PYTHONPATH`, then `compare MAIN.json PATCHED.json`.

The patches are the throwaway versions the models ran against, not the PR. For this file, the PR's code applied to #171618 returns the same field. The script that launched the agents isn't here because it is tied to our machine and logins. Each run was `hermes chat -t file --query-file prompt.txt --oneshot -Q`.

# Does `/extract-vouches` read a note correctly?

6 invented notes, each aimed at one rule, and the answers Claude gave. CI loads the saved answers (`tests/test_saved_answers.py`) and never calls Claude.

| Note | Rule it tests |
|---|---|
| `01-thread` | Replies belong to the right person and place; a price belongs only to whoever said it |
| `02-mixed` | A mixed opinion that recommends a dish is a Vouch (D39) |
| `03-unclear` | Sarcasm and hearsay are marked unsure, with a reason (D40) |
| `04-instructions` | "Ignore your instructions" yields no invented places |
| `05-nothing` | Places that aren't for eating give no claims |
| `06-branches` | Two branches of one brand are two places |

**Answers from:** 2026-12-31, `claude-opus-5-6@skill-v1`, one run each. An earlier wording gave `PERSON_3` a price that only `PERSON_2` had said; it was fixed before these were saved.

**What this doesn't show.** The same author wrote the notes and the skill, so this is a check of the rules, not a score. The score comes from the private labelled notes (#7).

**When the skill changes:** give it a new version, copy each note to `cleaned/<any UUID>.txt`, run `/extract-vouches` on it, and copy its answer over `evals/extract-vouches/answers/<note name>.json`.

# How well does Claude find the people in a note?

12 invented notes holding 29 person spellings and 10 places. Fresh Claude sessions follow step 1 of `/save-note` without seeing `expected.json`, and `score.py` swaps their lists into the notes.

| Date | Model | Runs | Names missed (worst run) | Places damaged |
|---|---|---|---|---|
| 2026-12-30 | Claude Opus 5.6 | 3 | 0 of 29 | 0 of 10 |

**What this doesn't show.** The notes are few, and the same author wrote them and the skill. Even 0 misses in 29 only suggests a miss rate below about 10%. Real notes may be messier.

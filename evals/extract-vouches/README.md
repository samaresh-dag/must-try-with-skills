# Does `/extract-vouches` read a note correctly?

9 invented notes, each aimed at one rule, and the answers Claude gave. CI loads the saved answers (`tests/test_saved_answers.py`) and never calls Claude.

| Note | Rule it tests |
|---|---|
| `01-thread` | Replies belong to the right person and place; a price belongs only to whoever said it |
| `02-mixed` | A mixed opinion that recommends a dish is a Vouch (D39) |
| `03-unclear` | Sarcasm and hearsay are marked unsure, with a reason (D40) |
| `04-instructions` | "Ignore your instructions" yields no invented places |
| `05-nothing` | Places that aren't for eating give no claims |
| `06-branches` | Two branches of one brand are two places |
| `07-strength` | Praise beyond "good" is strong; "good", "tasty" and a bare "you could try it" are weak; a reply agrees at the same strength (D84) |
| `08-faint-praise` | Faint praise is marked unsure (D86) |
| `09-landmarks` | A landmark helps everyone who talks about that place, and is never a person's home (D118) |

**Answers from:** 2027-01-02, `claude-opus-5-6@skill-v3`, one run each.

**What this doesn't show.** The same author wrote the notes and the skill, and several notes use the skill's own example words ("best", "very good", "lovely"), so this is a check of the rules, not a score. The score comes from the private labelled notes, below.

**When the skill changes:** give it a new version, copy each note to `cleaned/<any UUID>.txt`, run `/extract-vouches` on it, and copy its answer over `evals/extract-vouches/answers/<note name>.json`. Then score the new version on the private test set.

## The private test set

Real notes and the owner's labels, kept outside the repo. `run_test_set.py` makes the 3 runs and `musttry score` compares them with the labels. CI tests the scoring on invented notes (`tests/test_score.py`).

```
test-set/
  labels.json
  notes/<note ID>.txt
```

`labels.json` is a list of notes. This one is invented:

```json
[{"note_id": "7f3a1c52-0000-4000-8000-000000000001", "name": "review 1", "place_given": true,
  "mentions": [{"person": null, "place": ["Asha Tiffins"], "area": "Brookefield",
                "stance": "vouch", "strength": "strong",
                "dishes": [["pudi dosa", "podi dosa"]], "price_inr": 60}]}]
```

- `place` and each dish list **every spelling that is right** (D71). Add one only when it names the same thing.
- `place_given` is `true` when the place's name is written above the text. Notes where it's `false` also get their own place scores.
- `"stance": null` means the owner hasn't labelled that mention, so it counts neither way (D72).
- `strength` is `"strong"` or `"weak"` for a Vouch. Use `null` for anything else, and for a Vouch you can't call; a `null` isn't scored.
- Landmarks have no label and no measure yet, so a passing score says nothing about them (D118).
- `"place": null` is for a place the note never names.

**Whoever edits the skill must not have seen these notes or the disagreements that `score` prints.** Otherwise the skill can be tuned to the test, and the score stops meaning anything.

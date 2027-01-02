# Quality Bar

What "done" means for each module. A module is finished only when **every** box is ticked, with proof (a command and its output).

Terms are in the [glossary](../GLOSSARY.md). `D24` and similar point to the [decision log](decisions.md).

## Every module

- [ ] All tests pass on the laptop and in CI, from an empty database.
- [ ] Running each new command twice gives the same row counts as running it once.
- [ ] A failure is loud: non-zero exit, a clear message and a `failed` run row.
- [ ] Nothing half-done is left behind when a command is stopped midway.
- [ ] No secrets, real notes or real names in the repo.
- [ ] Every non-obvious choice has a decision row.
- [ ] A second AI has graded it against this page, and its findings are fixed or answered in writing.
- [ ] **The owner has explained it back and answered 3 interviewer-style questions (D9).** Weak answers go on the revision sheet.

## Stage 1: thin slice

### 1. Save the note
- [ ] The same text pasted twice gives 1 raw note; an edited version gives 2.
- [ ] Two people get two stand-ins, and the same person gets the same one throughout the note.
- [ ] On the test notes, 0 listed names remain in the saved text, the note file or the logs.
- [ ] A place name that contains a person's name survives ("Ravi's Dosa").
- [ ] Nothing is saved until the owner confirms the cleaned text.
- [ ] The database refuses an update or delete on `raw_notes`.

### 2. LLM extract
- [ ] `/extract-vouches` turns a cleaned note into an answer file with no copy-paste.
- [ ] `load` refuses a broken file, a wrong note ID and a missing version, saving no row.
- [ ] A note containing "ignore your instructions…" yields no invented places.
- [ ] Scores on the test set (D41), as the **worst of 3 runs**:

| Measure | Pass mark |
|---|---|
| Of the places it found, how many are right (precision) | ≥ 0.90 |
| Of the real places, how many it found (recall) | ≥ 0.80 |
| Vouch, Criticism or neutral is right | ≥ 0.85 |
| Of the strong Vouches, how many weren't lost as weak (D87) | ≥ 0.90 |
| Strong or weak is right (D87) | ≥ 0.80 |
| Of the dishes it listed, how many are right | ≥ 0.80 |
| Evidence is word for word in the note | 100% |
| Invented prices | 0 |

- [ ] Measured on all 21 labelled place mentions: 15 reviews and 5 older notes.
- [ ] Place scores for the 5 older notes are also reported on their own, because the reviews have the place name written above them.
- [ ] A mixed opinion that recommends a dish is read as a Vouch (D39), and an unclear one is marked unsure with a reason (D40).
- [ ] The error range is reported with each score. Even 19 right out of 21 only means "somewhere between 71% and 97%".

### 3. Quality gate
- [ ] Every row check has one test that passes and one that fails.
- [ ] 100% of rejected rows have a reason, enforced by the database.
- [ ] Every item ends as exactly one Candidate: items in = Candidates out.
- [ ] A Vouch with no dish waits as `needs_dish` and can't be approved.
- [ ] A Vouch with only weak praise is rejected as `praise_too_weak` (D84).
- [ ] A claim marked unsure is never rejected as `not_a_vouch` or `praise_too_weak`; it waits for the owner with its reason (D40).
- [ ] The owner can reject a Candidate, and a reason is required (D42).
- [ ] Replay test: a new version supersedes undecided Candidates and changes **0** the owner decided.

### 4. Locate and approve
- [ ] A Spot can't exist without a pin inside the region and at least one dish.
- [ ] Approving the same Candidate twice gives 1 Spot and 1 Vouch.
- [ ] If any part of an Approval fails, nothing is saved.
- [ ] Two branches of one brand stay two Spots.
- [ ] One person vouching twice for a Spot counts as 1 Voucher.
- [ ] Three unnamed claims in one source count as 1 Voucher; unnamed claims in two sources count as 2 (D35).
- [ ] Every change to a Spot has a `spot_events` row with before and after.
- [ ] Repeating a location search sends 0 new requests to Nominatim.
- [ ] The owner is warned when a pin is far from the note's area, or when the area's name fits several places (D122).
- [ ] A Spot can't have two opposite Labels, and one that was never set stays unknown.
- [ ] Criticism of a live Spot is kept privately; Criticism of an unknown place is rejected.
- [ ] A closed Spot leaves the live list, keeps its history and can't change.
- [ ] Any live Spot can be traced to its original note with one query.
- [ ] A replay leaves approved Candidates and their Spots untouched.

### 5a. Map on the phone
- [ ] It works on the owner's phone over mobile data, outdoors.
- [ ] The 5 nearest are in the right order, checked against distances worked out separately.
- [ ] Refusing location access still gives a usable map.
- [ ] An anonymous visitor can read live Spots and **nothing else**: a test tries every table and function.
- [ ] Unknown price, Label and date show as unknown, never as 0 or today.
- [ ] OpenStreetMap and OpenMapTiles credit is visible, and Criticism never appears.
- [ ] Usable within 3 seconds on a simulated 4G phone: the nearest list is readable and tappable.
- [ ] With the tile server blocked, the nearest list still works.

### Stage 1 closes when
- [ ] One real note has gone from paste to phone.
- [ ] The extractor version in use has passed its test-set score (D41).

## Any time after 5a

### 5b. Visual design
- [ ] Three directions were compared on a real phone, and the owner chose one.
- [ ] Every 5a box still passes, including the 3-second limit.
- [ ] Text contrast meets WCAG AA, and motion stops for people who turn on "reduce motion".
- [ ] A Spot without a photo still looks finished.
- [ ] A photo can't be saved without a record of who took it and their agreement.
- [ ] An uploaded test photo has no location data left in it.

## Stage 2: finish v1

*Details are sharpened just before each module starts.*

### 6. Phone Book with change history
- [ ] Loading the same snapshot twice changes nothing.
- [ ] A cut-off snapshot is blocked, and the last good one stays in use.
- [ ] A renamed, moved or vanished place keeps its old version with dates.
- [ ] A vanished place linked to a Spot asks for a re-check and never closes the Spot.
- [ ] Peak memory is measured and stays under a limit set at the start of the module.

### 7. Friend form
- [ ] Place, area and dish are required, in the page **and** in the database.
- [ ] A Suggested Label never appears publicly until the owner accepts it.
- [ ] Rapid repeat submissions are blocked.
- [ ] A submission becomes a Candidate with no action from the owner.

### 8. Approval page
- [ ] Only the owner can open it or call its functions; tested as an anonymous visitor.
- [ ] It uses the same database functions as the command line.
- [ ] Text, evidence, pin choices, similar Spots and Suggested Labels are on one screen.

### 9. Alerts and backups
- [ ] The owner gets an email when a job fails **and** when one never starts; both are tested for real.
- [ ] A backup is restored into an empty database and the row counts match.
- [ ] Backups are encrypted, and the key is also kept outside GitHub.
- [ ] The database stays awake through 2 quiet weeks.

## v1 is done when (D7)

- [ ] 20 real Spots are live.
- [ ] The owner and 2 friends have each used it once to choose where to eat.
- [ ] The owner can explain every architecture decision and the full implementation.

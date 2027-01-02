# MustTry: Design Doc (v1)

> **Status:** agreed by the owner · 2026-12-30
> **See also:** [glossary](../GLOSSARY.md) · [decisions](decisions.md) · [quality bar](quality-bar.md) · [milestones](milestones.md)
>
> `D21` and similar point to a row in the decision log.

## 1. In one line

MustTry is a trusted local friend in an app: open it anywhere in Bengaluru and it shows the places worth trying near you, and what to order there.

**The problem.** Map apps rank by stars. They don't say which branch is the good one, which dish to order, or whether it's worth the price.

| In v1 | Not in v1 (D8) |
|---|---|
| "What's near me?" for Bengaluru, starting in Whitefield | Ride routes, other regions |
| Vouches from pasted text and a friend form | Bookmarklet, Reddit API, scraping |
| The owner approves every Spot | Automatic publishing or hiding |
| Labels set by people | Labels worked out by formulas |
| One optional photo per Spot, our own (D38) | Photos copied from Google or Instagram |

**Running cost: ₹0.** Extraction runs inside the owner's existing Claude Code access, and everything else uses free tiers.

## 2. The picture

```mermaid
flowchart LR
  P[Pasted text] --> C[Swap names<br/>owner checks]
  C --> R[(raw_notes)]
  R --> X[Claude session<br/>extract-vouches skill]
  X --> E[(extractions)]
  E --> G{Quality gate}
  G -->|pass: waiting<br/>fail: rejected with a reason| K[(candidates)]
  N[Nominatim<br/>pin proposal] --> A
  K -->|waiting| A[Owner approves]
  A --> S[(spots + vouches)]
  S --> M[Near-me map]

  F[Friend form<br/>stage 2] -.-> R
  B[(Phone Book<br/>stage 2)] -.-> A
```

This is **Write-Audit-Publish**: data is written privately, audited by checks and then by a person, and only then published.

| Step | What happens | What it guarantees |
|---|---|---|
| Write | Notes, extractions and Candidates are saved | The public can't see any of it |
| Audit | Row checks, then the owner | Every rejected row has a reason |
| Publish | One database transaction per Approval | A Spot goes live completely or not at all |

## 3. Follow one note

*The note, people and price are invented.*

**1. Save.** The owner runs `/save-note note.txt <link>`. Claude finds the people and fills in the command (D63): `musttry ingest note.txt --source <link> --people ravi_92,meera_k`.

```
before   ravi_92: Asha Tiffins in Brookefield, pudi dosa ₹60, worth the walk
         meera_k: agreed, that pudi dosa!
after    PERSON_1: Asha Tiffins in Brookefield, pudi dosa ₹60, worth the walk
         PERSON_2: agreed, that pudi dosa!
```

Claude rereads the "after" text for missed names, and the owner confirms a short list. Only that version is saved (D20, D63).

**2. Extract.** A separate Claude Code session runs `/extract-vouches` and writes an answer file (D27).

```json
{
  "raw_note_id": "7f3a…",
  "extractor_version": "claude-opus-5-6@skill-v3",
  "items": [
    {"person": "PERSON_1", "place": "Asha Tiffins", "area": "Brookefield", "landmark": null,
     "stance": "vouch", "strength": "strong", "dishes": ["pudi dosa"], "price_inr": 60, "price_kind": "dish",
     "unsure": false, "unsure_reason": null,
     "evidence": "pudi dosa ₹60, worth the walk"},
    {"person": "PERSON_2", "place": "Asha Tiffins", "area": "Brookefield", "landmark": null,
     "stance": "vouch", "strength": "strong", "dishes": ["pudi dosa"], "price_inr": null, "price_kind": null,
     "unsure": false, "unsure_reason": null,
     "evidence": "agreed, that pudi dosa!"}
  ]
}
```

`stance` is `vouch`, `criticism` or `neutral`. A Vouch also has a `strength`, `strong` or `weak` (D85). `price_kind` is `dish`, `per_person` or `for_two` (D67). `landmark` says how to find a small place, such as "opposite the post office" (D118). The owner runs `musttry load`, confirms the model, and the answer is saved as one row (D66).

**3. Check.** `musttry load` also runs the quality gate on each item (D79). Is the quote really in the note? Does `PERSON_2` exist? Is the price sensible? Both pass, so there are 2 Candidates.

**4. Approve.** `musttry review` shows the claim, its source and suggested pins as map links. The owner picks one or types another, and sees how far it is from the area in the note (D122). If a live Spot nearby has a similar name, it is shown too. The owner approves the first as a **new Spot** and the second as a **match** to it.

**5. Show.** The card reads: *Asha Tiffins · Pudi dosa · Best value · 2 vouchers · last vouched 3 weeks ago*.

## 4. Rules that keep the data honest

### Identity: running anything twice changes nothing

| Thing | Unique key | What it prevents |
|---|---|---|
| Raw note | source type + source ID + content hash | Pasting the same text twice |
| Extraction | raw note + extractor version | Two answers for one version; a different second one is refused (D65) |
| Score | extractor version + test set + answers, compared with the newest score | Trying again until it passes: a note keeps its first answers (D70) |
| Candidate | extraction + item number | Duplicates when a file is reloaded |
| Vouch | Spot + source + Voucher | An edited comment counting twice, or a second claim by the same person (D109) |
| Spot | A Candidate becomes one Spot, once. The same person, source and place can't start a second one (D99) | Approving twice, or approving a claim that was read again |

- **Source ID** is the cleaned-up link. A private message has no link, so its content hash is used.
- An edited post is saved as a **new snapshot**. The old one stays.

### Replaying a bad extraction (D16)

Say `skill-v1` misread 10 notes, and 3 of the Candidates were already approved.

```
skill-v2 re-reads the same raw notes
  7 undecided  → old ones marked "superseded", new ones created
  3 approved   → untouched; differences are listed for the owner
```

A decision the owner made is never overwritten by the pipeline. The database refuses it too (D93).

When the newer version finds a claim the owner already decided (D91):

| The new reading is | The new Candidate |
|---|---|
| The same | Rejected as `already_decided`, so the owner isn't asked twice |
| Different, such as another dish | Waits for the owner, with the difference listed |

"Undecided" includes what the gate rejected (D89). The newest answer is the one loaded last (D90).

### Unknown stays unknown

| Missing | Stored | Shown |
|---|---|---|
| Price | NULL | "price unknown" |
| What the price is for | NULL | "₹60 (for what: unknown)" |
| Landmark | NULL | To the owner: "unknown". The public card leaves landmarks out (D123) |
| Both Labels | NULL | "Label unknown". If one is known, only that one is shown |
| Date of the last Vouch | NULL | "date of last Vouch unknown", never today's date (D125) |
| Who said it | One unnamed Voucher per source | Counted as 1 per source (D35) |

### Mixed or unclear opinions (D39, D40)

| The text says | What happens |
|---|---|
| "Order the meals, avoid the biryani" | It recommends a dish, so it's a Vouch for the meals |
| "Good dosa", and nothing stronger | It's a weak Vouch, so it's rejected (D84) |
| Something Claude can't call either way | Marked unsure with a reason, and the owner decides |

### Criticism (D12)

A claim that a place isn't worth it is **not** a Vouch.
- **The place has a name like a live Spot's:** the Candidate waits. The owner says which Spot it is about with `musttry recheck`, and it is kept privately as a reason to re-check, or rejects it (D115, D116).
- **The place is unknown to us:** the Candidate is rejected as `not_a_vouch`, unless Claude marked it unsure.

The public never sees it, and clear Criticism never goes live as a Vouch. The owner settles an unsure claim either way (D113).

```
clear Criticism ──► name like a live Spot's? ──no──► rejected: not_a_vouch
                            │ yes
                            └──► pending ──► owner types the Spot's number ──► y ──► flagged
                                     └──► none of them ──► musttry reject … not_a_spot
```

## 5. Three quality gates (D17)

| Gate | Runs on | Blocks |
|---|---|---|
| **Row checks** | Every item | That item, with a reject reason |
| **Labelled notes** | Every new extractor version | Using that version on real notes |
| **Load check** (stage 2) | Every Phone Book snapshot | The whole snapshot; the last good one stays |

**The labelled notes gate.** `musttry score` compares 3 runs with the owner's labels and saves one row in `extractor_scores`. `musttry load` refuses any version whose newest score isn't a pass.

```
labelled notes ──► 3 runs, fresh sessions ──► musttry score ──► extractor_scores
(private folder)                                                      │ passed?
real note ───────► answer file ─────────────► musttry load ◄──────────┘
```

**Row checks in v1**

| Check | If it fails |
|---|---|
| The file matches the fixed format | Whole file refused, no row saved |
| Place name is present | `no_place_name` |
| Evidence appears word for word in the note | `evidence_not_found` |
| The person, when given, exists in the note | `unknown_person` |
| Price is within the configured range, ₹5 to ₹10,000, when given (D82) | `price_out_of_range` |
| Stance is a Vouch, or Criticism of a place named like a live Spot (D115) | `not_a_vouch`; an unsure claim skips this check and waits for the owner (D40) |
| A Vouch has strong praise | `praise_too_weak`; an unsure claim skips this check too (D84, D86) |
| The owner hasn't decided the same claim before | `already_decided` (D91) |
| A Vouch has at least one dish | Not rejected: waits as `needs_dish` (D22, D81) |

The 7 checks that have a reject reason all run, and each is saved as `passed`, `failed` or `skipped`, with what it saw and its limit. The first failure in this order is the reject reason (D80).

At Approval, the pin must also be inside the Bengaluru region (D95), and there must be at least one dish. The database checks both, whoever writes to it (D96).

## 6. Tables

Each module creates only what it needs (D26). Exact columns are agreed when that module starts.

```mermaid
erDiagram
  raw_notes ||--o{ note_people : "mentions"
  vouchers ||--o{ note_people : "is"
  raw_notes ||--o{ extractions : "read by"
  extractions ||--o{ candidates : "produces"
  candidates }o--o| spots : "approved as, or Criticism of"
  regions ||--o{ spots : "contains"
  spots ||--|{ spot_dishes : "has"
  spots ||--o{ vouches : "backed by"
  vouchers ||--o{ vouches : "makes"
  spots ||--o{ spot_events : "history"
  spots ||--o| spot_photos : "may have"
  candidates ||--o{ check_results : "checked by"
  reject_reasons |o--o{ candidates : "explains"
  pipeline_runs ||--o{ candidates : "made by"
  pipeline_runs ||--o{ place_lookups : "asked by"
  pipeline_runs |o--o{ candidates : "decided or superseded by"
  extractions |o--o{ candidates : "supersedes"
```

| Table | Module | Holds | Key rule |
|---|---|---|---|
| `raw_notes` | 1 | Cleaned text, source, dates | Never updated or deleted |
| `vouchers` | 1 | Scrambled ID per person per site (D52), plus one unnamed Voucher per source | No names |
| `note_people` | 1 | `PERSON_1` → Voucher, per note | Never sent to Claude |
| `pipeline_runs` | 1 | One row per command run; a `review` that searches for a pin adds a `locate` run for the place and one for its area (D101, D122) | Failed runs too |
| `extractions` | 2 | Claude's full answer and version | One good answer per version; never updated or deleted (D64) |
| `extractor_scores` | 2 | How each extractor version did on the labelled notes | The newest score decides whether `load` accepts the version; never updated or deleted (D69, D70) |
| `candidates` | 3 | One row per claim: waiting, approved, rejected, flagged or superseded (D78) | A rejected row always has a reason. Never deleted, and never changed once the owner has decided (D93) |
| `check_results`, `reject_reasons` | 3 | Every check, pass or fail | Results are never updated or deleted (D83). Reasons are a table, so adding one is easy |
| `place_lookups` | 4 | What was asked, of which service, and the whole reply (D101) | The same question is never sent twice. Never updated or deleted. A failed search leaves no row |
| `regions` | 4 | Where a Spot may be: one row, Bengaluru (D95) | Another city is another row |
| `spots`, `spot_dishes`, `vouches` | 4 | The Spots, closed ones too; the view `live_spots` leaves those out (D117) | Written only by the functions below. One column per pair of opposite Labels, so a Spot can't have both (D114) |
| `spot_events` | 4 | Every change to a Spot, with the whole Spot before and after | Never updated or deleted. A change without its event can't be committed (D96) |
| `spot_photos` | 5b | Photo file, who took it (owner or friend), and their agreement | At most one per Spot |
| `phone_book_loads`, `phone_book_places` | 6 | OSM snapshots with change history | Private |

**Candidate states:** `pending`, `needs_dish`, `rejected`, `superseded`, `approved`, `flagged` (kept as Criticism of a live Spot, D116).

**A row in `vouchers` is a possible Voucher.** It is added when a note is saved, before anyone knows whether that person makes a Vouch. Only Vouches are counted.

**The same username on one site** is one Voucher, however many pages it posts on (D52).

**The same person on two sites** counts as two Vouchers. We can't link them, and we don't try to.

**People with no name** count as 1 Voucher per source, however many unnamed claims it holds (D35).

| Pasted text | Vouchers |
|---|---|
| A blog with no author name | 1 |
| One thread with 3 unnamed claims | 1, as they might be the same person |
| Two different blogs, no names | 2 |

### From a live Spot back to its note

```sql
select s.name, e.extractor_version, c.evidence, n.source_id, n.cleaned_text
from musttry.spots s
    join musttry.vouches v using (spot_id)
    join musttry.candidates c using (candidate_id)
    join musttry.extractions e using (extraction_id)
    join musttry.raw_notes n using (raw_note_id);
```

### Who can change a Spot

Only these database functions, which also decide Candidates. The command line and the later web page both call them, so the rules live in one place (D15).

| Function | Does |
|---|---|
| `approve_new` | Creates a Spot with a pin, at least one dish and its first Vouch |
| `approve_match` | Adds a Vouch and its new dishes to an existing Spot (D109, D110) |
| `reject_candidate` (built in module 3, D42) | Closes a waiting Candidate for good, with one of the owner's reasons (D93) |
| `set_labels` | Gives a live Spot exactly these Labels, if it still has the ones the owner was shown; NULL is unknown (D114) |
| `flag_recheck` | Keeps a waiting Candidate privately as Criticism of a live Spot (D116) |
| `move_pin` | Corrects where a live Spot is, if its pin is still the one the owner was shown (D121) |
| `close_spot` | Takes a Spot off the map for good, and keeps its history (D117) |
| `set_photo` (5b) | Adds, replaces or removes a Spot's photo |

### What a visitor can reach

```
phone ──► GitHub Pages: the page, no data
  └─────► Supabase web API ──► public.nearest_spots() ──► live_spots ──► 5 cards
                         └──► anything else: refused
```

`nearest_spots` runs with its owner's rights, because a visitor can't read the private tables. It is the only function of ours that `anon` may call, and a test tries every table and function (D123, D124). The key in the page is meant to be public: it opens nothing more of ours than this.

## 7. Finding the pin

| Stage | Where proposals come from |
|---|---|
| 1 | Nominatim (OSM search), or coordinates the owner enters |
| 2 | The same, plus the Phone Book and a friend's optional location |

```
review (no --pin) ──► asked before? ──yes──► saved answer ──┐
                          │ no                              ├──► owner picks or types a pin ──► y ──► live
                          └──► Nominatim ──► saved ─────────┤
                                   └─ outage: nothing saved ┘
```

**Nominatim's rules.** Read on 2026-12-31 in its [usage policy](https://operations.osmfoundation.org/policies/nominatim/), before the first request. It can change without notice, and the owner is responsible for following it.

| Rule | How we follow it |
|---|---|
| At most 1 request a second, from one machine | A database lock, and a 1-second wait before each request (D102) |
| Results are cached; the same query isn't repeated | `place_lookups` (D101) |
| A User-Agent that names the app | `MustTry/0.1` with the repo link, in `config.toml` (D103) |
| No personal data | Only the place, its area and the city are sent, never the quote or the person. A place holding a stand-in, or too long to be a name, isn't sent (D105) |
| Able to switch service without a software update | `MUSTTRY_NOMINATIM_URL` |
| Credit OpenStreetMap, under the ODbL | Shown with the suggestions; the app's map shows it too |
| No bulk, grid or autocomplete searches | At most two new searches per Candidate, its place and its area, only when the owner runs `review` |

**Is the pin in the right place? (D122)** The area is looked up the same way, and compared with the chosen pin:

| The area's name fits | The pin is | `review` says |
|---|---|---|
| One place | Within 3 km | How far it is |
| One place | Farther | CAREFUL: far from it |
| Several places more than 3 km apart | Anywhere | CAREFUL: is it the right one? |
| Nothing, or wasn't looked up | Anywhere | The pin wasn't compared |

**The owner always chooses the final pin.** In the old S3 spike, typed area names failed for 6 of 25 places, so no source is trusted alone.

**Matching (D23).** A Candidate is proposed as an existing Spot when names are similar *and* the two are close. Both limits live in config: a name score of at least 0.5 (D106) and at most 200 m (D107). The owner confirms every match.

```
pin chosen ──► similar name within 200 m? ──no──► "new Spot?" ──► y ──► approve_new
                        │ yes
                        └──► owner types its number ──► y ──► approve_match
                                   or `new` ──► y ──► approve_new
```

| Example (invented) | Name score | Distance | Suggested? |
|---|---|---|---|
| Asha Tiffins → Asha Tiffin Room | 0.83 | 44 m | Yes |
| Asha Tiffins → Asha Tiffins, Kadugodi | 1.00 | about 6 km | No: another branch |
| Asha Tiffins → Malli Mane | 0.00 | 0 m | No: the shop next door |

**Never use** coordinates copied from Google Maps or Google's geocoder.

## 8. The app

- One page: a map of all live Spots, and the **5 nearest with distances**, however far (D25).
- If location access is refused, the list is measured from Whitefield and says so (D126). The map (#15) opens there too, and lets the user tap a starting point.
- Each card shows dishes, Labels, price, number of Vouchers, kinds of source, and the age of the last Vouch.
- "Open in Google Maps" gives directions.
- The map always shows "OpenFreeMap © OpenMapTiles Data from OpenStreetMap".
- The map lives in **one component**, so v2 can swap in Google Maps, and the tile address is a config setting (D36).
- **The list doesn't wait for the map.** The 5 nearest appear first, and still work if the tiles are down.

**Built in two steps (D37)**

| Step | What | When |
|---|---|---|
| 5a | A plain map that works | Closes stage 1 |
| 5b | The visual design and photos | Any time after 5a, before v1 is done |

The goal for 5b is an Awwwards-level look that is still quick for someone hungry, outdoors and on mobile data. The polish goes into type, colour, the map and small, quick motion. Three directions are compared on a phone before one is built.

**Photos (D38).** Only our own, or a friend's with their agreement. Location data is removed from the file before upload. A Spot with no photo gets bold lettering, never a stock picture.

## 9. Privacy and security

| Risk | Protection |
|---|---|
| Real names in our data | Claude finds them, code swaps them, and the owner confirms the list before saving (D20, D63). A missed name is still possible |
| Guessing a name from its scrambled ID | The hash uses a secret key kept outside the repo |
| Someone reading raw notes | Tables are in a private schema; the public can call only listed functions (D31) |
| The visitor's location | Sent to our database only to measure the distances. We save it nowhere, and it isn't in the web address |
| A photo giving away where or when it was taken | Hidden file data is removed before upload; only photo files are public |
| Nominatim learns which places we look up | Only the place, area and city are sent, with the app's name and the repo link (D103). The area is also asked about by itself (D122) |
| Claude sees the real names while finding them | Never stored in our database; the Claude Code session log on the laptop does hold them (D63) |
| A pasted note containing instructions for Claude | The skill treats notes as data (tested on an invented note), and the quality gate checks every item |
| Secrets or notes in the public repo | `.env`, notes, cleaned notes, answers and backups are git-ignored; CI scans for secrets |
| Spam in the friend form (stage 2) | Rate limit and a hidden trap field |

**OSM licence.** The pin list may count as a substantial extract of OSM. Names and coordinates of live Spots are therefore offered under the same open licence (ODbL), while our Labels, dishes and Vouches stay separate. This carries over from the old repo. It is our reading, not legal advice.

## 10. Technology

| Part | Chosen | Instead of | Why | Cost |
|---|---|---|---|---|
| Database | Supabase + PostGIS | BigQuery, DuckDB | Data, login and API in one; new resume skill | 500 MB; pauses when idle |
| Extraction | Claude Opus 5.6 through a skill | Gemini API | No key or limits | Manual step |
| Pipeline | Python command line | Airflow | No server | Runs when the owner runs it |
| Scheduling (stage 2) | GitHub Actions | Cloud Run | Already used for CI | Turned off after 60 quiet days |
| Web | TypeScript, Vite | React | One screen | Rewrite if it grows |
| Map | MapLibre + OpenFreeMap | Leaflet + OSM tiles | Our own map style; no key | About 10× heavier; no uptime promise |
| Photos (5b) | Supabase Storage | A separate image host | Already have it | 1 GB, and 5 GB of downloads a month |
| Hosting | GitHub Pages | Cloudflare Pages | No new account | Static files only |

**Dependencies** (approved 2026-12-30)

| Where | Packages |
|---|---|
| Python | `psycopg` (database), `httpx` (web calls), `pydantic` (format checks); `pytest` and `ruff` for development; managed by `uv` |
| Web | `maplibre-gl` (from #15), `vite`, `typescript`; tests use Node's own runner (D127) |
| Tools | Supabase CLI (applies the SQL migrations), Docker (local test database) |

## 11. Observability

- Every command that does work writes a `pipeline_runs` row: start, end, status, counts and code version. `status` and `spots` only look, so they aren't logged (D44, D117).
- Every check writes its observed value and its limit.
- `musttry status` shows recent runs, waiting Candidates, reject reasons, and where the newest reading differs from a decision.
- **Stage 2** adds an outside alert for jobs that fail **or never start**, a keep-alive, and encrypted backups with a restore test.

## 12. Risks

| Risk | Plan |
|---|---|
| 21 labelled mentions is a small test, and only the Vouches among them test strength (D87) | Error ranges are saved with each score, module 3 checks every item, and the owner approves every Spot |
| Claude may answer differently each time | Keep the first answer per version (D65); run the labelled set 3 times outside the database and report the spread (D70, D73) |
| The skill can't be sure which model is running | The skill asks for the model, but a blocked one falls back to the session's own, so the owner confirms it at `load` (D66) |
| Claude sees the answers to the test | Labels are kept outside the repo folder |
| Swapping a name damages a place name ("Ravi's Dosa") | The owner protects it with `--keep` (D54) and checks the cleaned text; covered by a test |
| Postgres's own server log can quote a whole refused row, note text included | Every `musttry` connection turns that off, and stops if it can't (D51); the hosted database accepts the setting too (checked in #3) |
| No backups until stage 2, and notes can't be re-fetched | A manual database dump after each collecting session in stage 1 |
| Supabase pauses during a quiet week in stage 1 | The owner resumes it from the dashboard; stage 2 fixes it |
| The old region box may cut off eastern Kadugodi | Checked on 2026-12-31: it cleared Kadugodi by about 450 m but cut the city's edge, so the box now ends at 77.79 (D95) |
| A pin more than 200 m off, or a very different spelling, hides a match, so one place could become two Spots | The owner checks the pin on a map first. Two Spots can't be merged in v1 |
| Nominatim is down, finds nothing, or blocks us | The owner types the pin; another server is one setting away |
| The rate limit is kept per database, so a search on the laptop's and one on the hosted database could overlap | One owner runs one command at a time |
| OpenFreeMap goes down or closes | The nearest list still works; change the tile address in config |
| MapLibre makes the first load slow | Measured in 5a against the 3-second limit; the list loads first |
| Too few good Vouches | Collect notes from day one, alongside the modules |

## 13. Scale path

Volumes marked * are estimates, not measurements.

| What breaks first | Roughly when* | Switch to |
|---|---|---|
| Manual extraction | More than about 5 notes a day | The same skill rules and format through an LLM API |
| One person approving | More than about 20 Candidates a day | Trusted approvers, or auto-approval of matches |
| Free map tiles with no uptime promise | A public launch | Our own copy of OpenFreeMap, a paid provider or Google Maps |
| Photo downloads | About 25,000 photo views a month, at 200 KB each | Smaller images, or a separate image host |
| The public Nominatim server | Regular lookups for many users, which its policy discourages | The Phone Book, a paid provider or our own Nominatim |
| Overpass for the Phone Book | Several cities | Regional OSM extract files, read as a stream |
| `status` working out differences in Python (D94) | Thousands of notes with a decision | Only notes re-read since the last look, or a saved table |
| `nearest_spots` measuring every live Spot | Thousands of Spots | An index on the pin, and a nearest-neighbour search |
| 500 MB database | About 50,000 notes, at 10 KB each with everything derived from them | Raw notes in object storage; paid database |

**Said openly:** v1 proves correctness, lineage and safe replays. It doesn't prove scale (D5).

## 14. Facts checked, and still open

| Checked 2026-12-30 | Source |
|---|---|
| Supabase free: 500 MB database, 1 GB files, 5 GB egress; pauses after 1 week of inactivity | [Pricing](https://supabase.com/pricing) |
| Hosted database: Mumbai (`ap-south-1`), Postgres 17.12, PostGIS 3.3.7 available. The local test database uses the same major version, 17 | Read-only queries on the project (#3) |
| OpenFreeMap: no key or request limit; credit required; no uptime promise, and it may close without notice | [Home page](https://openfreemap.org), [terms](https://openfreemap.org/tos/) |
| Compressed size: MapLibre 6.23.1 about 426 KB (script, worker and CSS); Leaflet's script 43 KB | Measured from unpkg with `gzip` |
| Kadugodi's eastern end is 77.7758; Bengaluru's is 77.7841, and its northern end 13.1426 (checked 2026-12-31) | OpenStreetMap boundaries, through Overpass |
| Nominatim: at most 1 request a second, results cached, the app named, no bulk use (checked 2026-12-31) | [Usage policy](https://operations.osmfoundation.org/policies/nominatim/); section 7 |
| GitHub Pages, checked 2027-01-02: a site up to 1 GB, about 100 GB of traffic a month and 10 minutes per deployment; not for running an online business | [GitHub docs](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) |
| GitHub Actions, checked 2027-01-02: standard runners are free for public repos; 20 jobs at once and 6 hours per job on the Free plan. Artifacts share 500 MB of storage | [Billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [limits](https://docs.github.com/en/actions/reference/limits) |
| Schedules in public repos stop after 60 days without activity | [GitHub docs](https://docs.github.com/actions/managing-workflow-runs/disabling-and-enabling-a-workflow) |

| Still to check | When |
|---|---|
| Google's rules on showing OSM pins | Only if v2 switches maps |

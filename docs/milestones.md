# Milestones

There are no dates. **The owner's understanding sets the pace (D9).** What "done" means for each module is in the [quality bar](quality-bar.md).

```mermaid
flowchart LR
  subgraph S1[Stage 1: thin slice]
    M1[1 Save note] --> M2[2 LLM extract] --> M3[3 Quality gate] --> M4[4 Locate + approve] --> M5a[5a Map on phone]
  end
  subgraph S2[Stage 2: finish v1]
    M6[6 Phone Book] --> M7[7 Friend form] --> M8[8 Approval page] --> M9[9 Alerts + backups]
  end
  M5a --> M6
  M5a --> M5b[5b Visual design]
  M9 --> D((v1 done))
  M5b --> D
```

## The loop for every module

```
agree the quality bar → build → test → second-AI review → fix
  → walkthrough → owner explains it back + 3 questions → stop and wait
```

## Stage 1: one pasted note reaches the phone

| # | Module | You can now… | Main idea to learn |
|---|---|---|---|
| 1 | Save the note | Paste text and keep a clean, unchangeable copy | Idempotency, append-only raw data |
| 2 | LLM extract | Turn a note into structured claims with Claude | Versioned output, measuring an LLM |
| 3 | Quality gate | See what passed, what failed and why | Write-Audit-Publish, safe replays |
| 4 | Locate and approve | Put a Spot live with a pin and dishes | Transactions, distance search, lineage |
| 5a | Map on the phone | Open the app and see what's near you | Safe public access to a private database |

Module 1 also sets up the project: Python tooling, the test database and CI.

**Exit:** a real note goes from paste to phone, and the extractor version in use has passed its test-set score (D41).

## 5b: make it beautiful

| # | Module | You can now… | Main idea to learn |
|---|---|---|---|
| 5b | Visual design | Show it off, with your own map style and photos | Design within a speed limit |

It can be built any time after 5a, so it never holds up the data modules (D37).

## Stage 2: friends can use it without you

| # | Module | You can now… | Main idea to learn |
|---|---|---|---|
| 6 | Phone Book | Get better pins, and learn when places vanish | Change history (SCD type 2), load gates |
| 7 | Friend form | Let friends vouch directly | Safe public writes |
| 8 | Approval page | Approve from a browser | Login and permissions |
| 9 | Alerts and backups | Trust it when you aren't watching | Monitoring, restore tests |

**Exit:** with 5b also finished, v1 is done (D7).

## Running alongside, from day one

| Who | What | Why |
|---|---|---|
| Owner | Collect real notes about Whitefield places | They feed the first 20 Spots |
| Owner | Label the test set by hand | **Done 2026-12-30:** 21 place mentions (D41) |
| Owner + UI/UX lead | Prepare 3 design directions, starting from 2 or 3 Awwwards sites the owner loves | 5b needs one chosen; can happen during modules 1–4 |
| Owner | Create a free Supabase project | **Created 2026-12-30** in Mumbai, Postgres 17 (#3). First needed when module 1 goes beyond the test database |

## After v1

Bookmarklet · merge tools · filters · automatic hiding · Hype and formula Labels · Reddit API (if ever approved) · ride regions · Google Maps display · extraction through an API

These start only after v1 is done, and each one needs its own decision row.

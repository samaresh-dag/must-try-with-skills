# MustTry

A hyper-local "must-try" food finder: spots near you, tagged by fame, value for money and format, with the dishes to order.

This repo is a fresh start. See the [design doc](docs/design.md), [quality bar](docs/quality-bar.md), [milestones](docs/milestones.md) and [decision log](docs/decisions.md).

## Run it on a laptop

You need [uv](https://docs.astral.sh/uv/), Docker and the [Supabase CLI](https://supabase.com/docs/guides/local-development).

```sh
supabase db start          # local Postgres 17 + PostGIS, with the tables created
echo 'MUSTTRY_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres' >> .env
echo "MUSTTRY_HASH_SECRET=$(openssl rand -hex 32)" >> .env    # once only; see below

uv run --env-file .env musttry ingest notes/tiffins.txt --source https://blog.example/tiffins \
  --posted-on 2026-11-02 --people ravi_92,meera_k --keep "Ravi's Dosa"
uv run --env-file .env musttry status
```

If the database was already running when a new migration arrived, apply it with `supabase migration up`.

**The easy way.** In Claude Code, run `/save-note notes/tiffins.txt https://blog.example/tiffins`. Claude finds the people, shows you a short list and saves after you say yes. It sees the real names, and the session log on your laptop keeps them (D63).

**By hand.** List everyone named in the note with `--people`. Each becomes `PERSON_1`, `PERSON_2`…, and you confirm the text before it is saved. `--keep` protects a place named after a person. A name you don't list is **not** swapped, so read the text and the link before you say yes: a saved note can't be changed. Put quotes around names with spaces: `--people "ravi_92,Asha Rao"`.

**The secret.** `MUSTTRY_HASH_SECRET` scrambles names into IDs. Keep a copy outside this laptop. If it changes or is lost, everyone looks like a new person.

**Then let Claude read it.** In a new Claude Code session, run `/extract-vouches cleaned/<note ID>.txt`. It writes `answers/<note ID>.json`. Save that yourself, and confirm which model wrote it (the skill asks for Opus 5.6, but can't be sure it got it):

```sh
uv run --env-file .env musttry load answers/<note ID>.json
```

`load` checks each claim and turns it into one Candidate: `pending`, `needs_dish`, or `rejected` with a reason. `musttry status` lists the ones waiting and counts the reject reasons. The price limits are in [src/musttry/config.toml](src/musttry/config.toml).

**Put a Candidate live** with its ID. It shows you the claim and suggested pins as map links. Type a number, or a pin of your own with the latitude first. It asks before anything goes live:

```sh
uv run --env-file .env musttry review 1a2b3c4d
uv run --env-file .env musttry review 1a2b3c4d --pin 12.9661,77.7169 --dish "Pudi dosa"
```

With `--pin`, nothing is searched for, and the pin isn't compared with the area. Without it, `review` also looks up the area, and warns you if the pin is far from it or if several places share its name. The place, area and city are sent to [Nominatim](https://nominatim.org), OpenStreetMap's search, and the answer is saved so the same search is never sent twice. Its public server is free and run on donated machines. **Read its [usage policy](https://operations.osmfoundation.org/policies/nominatim/) first, because you are responsible for following it:** at most 1 request a second, no bulk searches, and a User-Agent that names your app. If you run your own copy, put your app's name in [config.toml](src/musttry/config.toml). To use another server, set `MUSTTRY_NOMINATIM_URL`.

`--dish` adds a dish the note doesn't name, and is recorded as yours. A `needs_dish` Candidate can't go live without one. Don't copy the pin from Google Maps.

**When the place is already live,** `review` shows it once you have chosen the pin: any Spot with a similar name within 200 m. Type its number to add this Vouch to it, or `new` if it's another place, and then `y`. The Spot gains any new dishes, and its price only if that was unknown. One person in one source counts once, however often you match them. Both limits are under `[match]` in [config.toml](src/musttry/config.toml).

**Turn a Candidate away** with the ID that `status` shows and a reason. It shows you the claim and asks first, because it can't be undone:

```sh
uv run --env-file .env musttry reject 1a2b3c4d not_must_try
```

| Reason | Meaning |
|---|---|
| `not_must_try` | You don't find it worth a Spot |
| `misread` | Claude misread the note |
| `closed_down` | The place has closed |
| `not_a_spot` | It is Criticism, and not of a live Spot |

**Look after the live Spots.** `musttry spots` lists them with their IDs, Labels and any Criticism you kept. The other four commands show what will change and ask first:

```sh
uv run --env-file .env musttry spots
uv run --env-file .env musttry label 5e6f7a8b hidden_gem best_value
uv run --env-file .env musttry label 5e6f7a8b --remove best_value
uv run --env-file .env musttry recheck 1a2b3c4d
uv run --env-file .env musttry move-pin 5e6f7a8b 12.9661,77.7169
uv run --env-file .env musttry close 5e6f7a8b
```

| Command | What it does |
|---|---|
| `label` | Sets `famous` or `hidden_gem`, and `best_value` or `pricey`. Each replaces its opposite. A Label you never set stays unknown |
| `recheck` | Keeps a waiting Criticism privately against a live Spot. It takes the Candidate's ID from `musttry status`, where it is marked `(criticism)` |
| `move-pin` | Corrects where the Spot is. It shows both pins and how far apart they are. The old one stays in the history |
| `close` | Takes the Spot off the map for good. Its history stays |

Criticism waits for you only when a live Spot has a similar name. Any other is rejected as `not_a_vouch`. The name limit is the one under `[match]` that `review` uses too.

**Re-read an old note with a better version** by running `/extract-vouches` on it again and loading the new answer. Candidates you haven't decided are superseded and kept. Your decisions stay, and `load` and `status` list where the new reading differs from them.

**Before a new extractor version can be used,** it has to pass on notes labelled by hand. `load` refuses it until then. Keep the test set outside this repo, so Claude can't see the answers:

```sh
uv run python evals/extract-vouches/run_test_set.py ../private/test-set ../private/runs/skill-v3
uv run --env-file .env musttry score ../private/test-set ../private/runs/skill-v3/run-{1,2,3}
```

The first command starts one Claude Code session per note, 3 times over, on your own Claude plan. The second prints each measure's worst run, its error range and every disagreement, and saves the score. The format is in [evals/extract-vouches](evals/extract-vouches/README.md#the-private-test-set). Each database needs the score, so run `score` against the hosted one too.

**Folders.** Keep pasted notes in `notes/`; the cleaned copies for Claude go to `cleaned/`, Claude's answers to `answers/` and database dumps to `backups/`. Git ignores all four. (`MUSTTRY_CLEANED_DIR` moves the cleaned folder; if you point it elsewhere in the repo, ignore that folder too.) Your file in `notes/` still holds the real names, so delete it when you no longer need it. Your shell history also keeps what you typed after `--people`.

```sh
uv run pytest              # each test gets its own empty database
uv run pytest --part 2/4   # a quarter of the tests; CI runs the 4 parts side by side
uv run ruff check src tests evals
```

## The web page

`web/` is the public page: the 5 nearest Spots. You need [Node](https://nodejs.org) 24 or newer.

```sh
cd web
npm ci
npm run dev                # reads the hosted database
npm test && npm run build
```

It reads Spots through one database function, `nearest_spots`. To use another database, set `VITE_API_URL` (such as `http://127.0.0.1:54321/rest/v1`) and `VITE_PUBLISHABLE_KEY`. Both end up in the public page, so never put a secret there. A push to `main` puts the page live on GitHub Pages once CI passes. Apply new migrations to the hosted database first.

## Agent skills

`.agents/skills/` holds the engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) (MIT, see `.agents/skills/LICENSE`). `.claude/skills/` links to them for Claude Code. `skills-lock.json` pins each skill to an upstream commit.

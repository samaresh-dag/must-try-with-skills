# MustTry

A hyper-local "must-try" food finder: spots near you, tagged by fame, value for money and format, with the dishes to order.

This repo is a fresh start. See the [design doc](docs/design.md), [quality bar](docs/quality-bar.md), [milestones](docs/milestones.md) and [decision log](docs/decisions.md).

## Run it on a laptop

You need [uv](https://docs.astral.sh/uv/), Docker and the [Supabase CLI](https://supabase.com/docs/guides/local-development).

```sh
supabase db start          # local Postgres 17 + PostGIS, with the tables created
echo 'MUSTTRY_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres' > .env

uv run --env-file .env musttry ingest notes/tiffins.txt --source https://blog.example/tiffins --posted-on 2026-11-02
uv run --env-file .env musttry status
```

If the database was already running when a new migration arrived, apply it with `supabase migration up`.

Keep notes in `notes/`, Claude's answers in `answers/` and database dumps in `backups/`. Git ignores those folders.

**Invented notes only for now.** Names aren't swapped out until the next ticket (#5).

```sh
uv run pytest              # each test gets its own empty database
uv run ruff check src tests
```

## Agent skills

`.agents/skills/` holds the engineering skills from [mattpocock/skills](https://github.com/mattpocock/skills) (MIT, see `.agents/skills/LICENSE`). `.claude/skills/` links to them for Claude Code. `skills-lock.json` pins each skill to an upstream commit.

-- Module 1: the run log and the permanent copies of pasted notes.

-- PostGIS is first used in module 4. Turning it on here proves early that the
-- laptop and CI databases both have it.
create schema if not exists extensions;
create extension if not exists postgis with schema extensions;

-- Private on purpose (D31): the web API exposes only the public schema.
create schema musttry;

create table musttry.pipeline_runs (
    run_id uuid primary key,
    command text not null,
    status text not null default 'running'
        check (status in ('running', 'succeeded', 'failed')),
    started_at timestamptz not null default now(),
    finished_at timestamptz,
    counts jsonb,
    code_version text not null,
    error_message text,
    constraint finished_unless_running check ((status = 'running') = (finished_at is null)),
    constraint succeeded_has_counts check (status <> 'succeeded' or counts is not null),
    constraint error_only_when_failed check ((status = 'failed') = (error_message is not null))
);

comment on column musttry.pipeline_runs.counts is 'NULL means unknown: the run has not succeeded';
comment on column musttry.pipeline_runs.error_message is 'Never contains note text, links or file names';

create table musttry.raw_notes (
    raw_note_id uuid primary key default gen_random_uuid(),
    source_type text not null check (source_type in ('web', 'private_message')),
    source_id text not null check (source_id <> ''),
    content_hash text not null check (content_hash ~ '^[0-9a-f]{64}$'),
    cleaned_text text not null check (cleaned_text ~ '\S'),
    posted_on date,
    ingested_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_row_per_snapshot unique (source_type, source_id, content_hash)
);

comment on column musttry.raw_notes.content_hash is 'SHA-256 of cleaned_text in UTF-8';
comment on column musttry.raw_notes.posted_on is 'NULL means unknown, never guessed';

create function musttry.refuse_change() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    raise exception '% is append-only: % refused', tg_table_name, tg_op
        using errcode = 'restrict_violation';
end;
$$;

create trigger raw_notes_append_only
before update or delete or truncate on musttry.raw_notes
for each statement execute function musttry.refuse_change();

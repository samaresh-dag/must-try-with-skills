-- Module 2: what the extractor said about each note, kept exactly as it was.

create table musttry.extractions (
    extraction_id uuid primary key default gen_random_uuid(),
    raw_note_id uuid not null references musttry.raw_notes,
    extractor_version text not null
        check (extractor_version ~ '^[a-z0-9][a-z0-9.-]*@[a-z0-9][a-z0-9.-]*$'),
    answer jsonb not null
        check (jsonb_typeof(answer -> 'items') is not distinct from 'array'),
    loaded_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_answer_per_version unique (raw_note_id, extractor_version)
);

comment on table musttry.extractions is
    'One accepted answer per note and extractor version. A refused answer has no row here, '
    'only a failed run';
comment on column musttry.extractions.extractor_version is
    'Model and instructions, such as claude-opus-5-6@skill-v1';
comment on column musttry.extractions.answer is
    'Right shape only. Whether each claim is true to the note is checked later';

create trigger extractions_append_only
before update or delete or truncate on musttry.extractions
for each statement execute function musttry.refuse_change();

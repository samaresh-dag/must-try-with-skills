-- Module 2: how well each extractor version did on the owner's labelled notes.

create table musttry.extractor_scores (
    score_id uuid primary key default gen_random_uuid(),
    extractor_version text not null
        check (extractor_version ~ '^[a-z0-9][a-z0-9.-]*@[a-z0-9][a-z0-9.-]*$'),
    test_set_hash text not null check (test_set_hash ~ '^[0-9a-f]{64}$'),
    answers_hash text not null check (answers_hash ~ '^[0-9a-f]{64}$'),
    mentions integer not null check (mentions > 0),
    passed boolean not null,
    results jsonb not null
        check (jsonb_typeof(results -> 'measures') is not distinct from 'array'),
    scored_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_score_per_test_set unique (extractor_version, test_set_hash)
);

comment on table musttry.extractor_scores is
    'One row per extractor version and test set. The newest row decides whether load accepts it';
comment on column musttry.extractor_scores.test_set_hash is
    'SHA-256 of the labelled notes and their labels, which stay outside the database';
comment on column musttry.extractor_scores.answers_hash is
    'SHA-256 of the answers from the 3 runs, in any order';
comment on column musttry.extractor_scores.results is
    'Every measure with its pass mark, the 3 runs and the error range. Never note text';

create trigger extractor_scores_append_only
before update or delete or truncate on musttry.extractor_scores
for each statement execute function musttry.refuse_change();

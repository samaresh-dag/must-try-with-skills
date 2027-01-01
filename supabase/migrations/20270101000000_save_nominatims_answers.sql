-- Module 4: what Nominatim answered, so that the same question is never sent twice.

create table musttry.place_lookups (
    lookup_id uuid primary key default gen_random_uuid(),
    service text not null check (service ~ '\S'),
    question jsonb not null check (jsonb_typeof(question) = 'object'),
    answer jsonb not null check (jsonb_typeof(answer) = 'array'),
    asked_at timestamptz not null default clock_timestamp(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint ask_only_once unique (service, question)
);

comment on table musttry.place_lookups is 'Saved Nominatim answers. Data © OpenStreetMap contributors, ODbL';
comment on column musttry.place_lookups.service is 'The address that answered; another may answer differently';
comment on column musttry.place_lookups.question is 'Everything that was asked. Never a quote or a person';
comment on column musttry.place_lookups.answer is
    'The whole reply. [] means nothing was found. A failed search leaves no row';

create trigger place_lookups_append_only
before update or delete or truncate on musttry.place_lookups
for each statement execute function musttry.refuse_change();

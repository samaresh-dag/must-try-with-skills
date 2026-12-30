-- Module 1: who said what, without storing anyone's name.

create table musttry.vouchers (
    voucher_id uuid primary key default gen_random_uuid(),
    scope text not null check (scope <> ''),
    person_hash text check (person_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_voucher_per_person unique nulls not distinct (scope, person_hash)
);

comment on table musttry.vouchers is 'One row per person per site, plus one unnamed row per source';
comment on column musttry.vouchers.scope is 'The site if named, the source link if unnamed';
comment on column musttry.vouchers.person_hash is
    'HMAC-SHA256 of site and name, with a secret kept outside the database. NULL means unnamed';

create table musttry.note_people (
    raw_note_id uuid not null references musttry.raw_notes,
    stand_in text check (stand_in ~ '^PERSON_[1-9][0-9]*$'),
    voucher_id uuid not null references musttry.vouchers,
    constraint one_person_per_stand_in unique nulls not distinct (raw_note_id, stand_in)
);

comment on table musttry.note_people is 'Whose stand-in is whose, per note. Never shown to Claude';
comment on column musttry.note_people.stand_in is 'NULL means the unnamed people in the note';

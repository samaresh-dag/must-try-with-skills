-- Module 3: every claim becomes one Candidate, with the result of every check it went through.

create table musttry.reject_reasons (
    reason text primary key check (reason ~ '^[a-z]+(_[a-z]+)*$'),
    description text not null check (description ~ '\S')
);

comment on table musttry.reject_reasons is 'Why a Candidate can be rejected, in plain words';

insert into musttry.reject_reasons (reason, description) values
    ('no_place_name', 'The claim doesn''t name a place'),
    ('evidence_not_found', 'The quote isn''t in the note word for word'),
    ('unknown_person', 'The person isn''t in the note'),
    ('price_out_of_range', 'The price is outside the configured range'),
    ('not_a_vouch', 'The claim doesn''t recommend the place or a dish there');

create table musttry.candidates (
    candidate_id uuid primary key default gen_random_uuid(),
    extraction_id uuid not null references musttry.extractions,
    item_number integer not null check (item_number > 0),
    state text not null check (state in ('pending', 'needs_dish', 'rejected')),
    reject_reason text references musttry.reject_reasons,
    stand_in text check (stand_in ~ '^PERSON_[1-9][0-9]*$'),
    place text check (place ~ '\S'),
    area text check (area ~ '\S'),
    stance text not null check (stance in ('vouch', 'criticism', 'neutral')),
    dishes text[] not null,
    price_inr numeric check (price_inr = trunc(price_inr)),
    price_kind text check (price_kind in ('dish', 'per_person', 'for_two')),
    unsure_reason text check (unsure_reason ~ '\S'),
    evidence text not null check (evidence ~ '\S'),
    created_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_candidate_per_claim unique (extraction_id, item_number),
    constraint reason_exactly_when_rejected
        check ((state = 'rejected') = (reject_reason is not null)),
    constraint waiting_has_a_place check (state = 'rejected' or place is not null),
    constraint needs_dish_is_a_vouch_without_one
        check (state = 'rejected'
            or (state = 'needs_dish') = (stance = 'vouch' and cardinality(dishes) = 0)),
    constraint price_kind_needs_a_price check (price_kind is null or price_inr is not null)
);

comment on table musttry.candidates is
    'One row per claim in an extraction: waiting for the owner, or rejected with a reason';
comment on column musttry.candidates.item_number is
    'Position of the claim in extractions.answer, counted from 1';
comment on column musttry.candidates.stand_in is 'NULL means unnamed';
comment on column musttry.candidates.place is 'NULL means the note never names it';
comment on column musttry.candidates.area is 'NULL means unknown';
comment on column musttry.candidates.dishes is 'Empty means the claim recommends none';
comment on column musttry.candidates.price_inr is
    'NULL means unknown. Numeric, so that an absurd number is rejected instead of not fitting';
comment on column musttry.candidates.price_kind is 'NULL means unknown';
comment on column musttry.candidates.unsure_reason is 'NULL means Claude was sure of the stance';

create table musttry.check_results (
    candidate_id uuid not null references musttry.candidates,
    check_name text not null check (check_name ~ '\S'),
    outcome text not null check (outcome in ('passed', 'failed', 'skipped')),
    observed text,
    allowed text not null check (allowed ~ '\S'),
    primary key (candidate_id, check_name)
);

comment on table musttry.check_results is 'Every check on every Candidate, whatever the outcome';
comment on column musttry.check_results.observed is 'NULL means the claim gave no value';
comment on column musttry.check_results.allowed is 'The limit in force when the check ran';

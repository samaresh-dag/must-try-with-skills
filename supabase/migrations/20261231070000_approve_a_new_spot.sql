-- Module 4: the owner approves a Candidate, and it goes live as a Spot.

create table musttry.regions (
    region text primary key check (region ~ '^[a-z]+(_[a-z]+)*$'),
    bounds extensions.geometry(Polygon, 4326) not null
);

comment on table musttry.regions is 'Where a Spot may be. Another city is another row';

-- OpenStreetMap, 2026-12-31: Bengaluru ends at 77.7841 in the east and 13.1426 in the north, and
-- Kadugodi at 77.7758. The box is rounded outwards from the city.
insert into musttry.regions (region, bounds) values
    ('bengaluru', extensions.st_makeenvelope(77.45, 12.83, 77.79, 13.15, 4326));

create table musttry.spots (
    spot_id uuid primary key default gen_random_uuid(),
    name text not null check (name ~ '\S'),
    area text check (area ~ '\S'),
    region text not null references musttry.regions,
    pin extensions.geography(Point, 4326) not null,
    price_inr integer check (price_inr > 0),
    price_kind text check (price_kind in ('dish', 'per_person', 'for_two')),
    created_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint price_kind_needs_a_price check (price_kind is null or price_inr is not null)
);

comment on table musttry.spots is 'Live places. Written only by the approval functions';
comment on column musttry.spots.area is 'NULL means unknown';
comment on column musttry.spots.pin is 'Chosen by the owner. Never copied from Google';
comment on column musttry.spots.price_inr is 'NULL means unknown';
comment on column musttry.spots.price_kind is 'NULL means unknown';

create table musttry.spot_dishes (
    spot_id uuid not null references musttry.spots,
    dish text not null check (dish ~ '\S'),
    supplied_by text not null check (supplied_by in ('note', 'owner')),
    candidate_id uuid not null references musttry.candidates,
    run_id uuid not null references musttry.pipeline_runs
);

create unique index one_row_per_dish on musttry.spot_dishes (spot_id, lower(dish));

comment on column musttry.spot_dishes.supplied_by is
    'note: Claude read it in the note. owner: added during the review';
comment on column musttry.spot_dishes.candidate_id is 'The Candidate it was approved with';

create table musttry.vouches (
    vouch_id uuid primary key default gen_random_uuid(),
    spot_id uuid not null references musttry.spots,
    source_type text not null,
    source_id text not null,
    voucher_id uuid not null references musttry.vouchers,
    candidate_id uuid not null references musttry.candidates,
    created_at timestamptz not null default now(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint one_vouch_per_person_and_source
        unique (spot_id, source_type, source_id, voucher_id)
);

comment on column musttry.vouches.candidate_id is 'Leads back to the note, and to its posted date';

create table musttry.spot_events (
    event_id bigint generated always as identity primary key,
    spot_id uuid not null references musttry.spots,
    event_type text not null check (event_type ~ '^[a-z]+(_[a-z]+)*$'),
    before jsonb,
    after jsonb not null,
    candidate_id uuid references musttry.candidates,
    happened_at timestamptz not null default clock_timestamp(),
    run_id uuid not null references musttry.pipeline_runs,
    constraint only_a_new_spot_has_no_before check ((event_type = 'approved_new') = (before is null))
);

create index newest_event_per_spot on musttry.spot_events (spot_id, event_id desc);

comment on table musttry.spot_events is 'Every change to a Spot, with the whole Spot each time';
comment on column musttry.spot_events.before is 'NULL means the Spot didn''t exist yet';
comment on column musttry.spot_events.candidate_id is 'NULL means no Candidate led to it';

create trigger spot_events_append_only
before update or delete or truncate on musttry.spot_events
for each statement execute function musttry.refuse_change();

create trigger spots_are_never_deleted
before delete or truncate on musttry.spots
for each statement execute function musttry.refuse_change();

-- Emptying a table skips the row checks below, so it is refused outright.
create trigger spot_dishes_are_never_emptied
before truncate on musttry.spot_dishes
for each statement execute function musttry.refuse_change();

create trigger vouches_are_never_emptied
before truncate on musttry.vouches
for each statement execute function musttry.refuse_change();

create function musttry.keep_the_pin_in_its_region() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if not exists (
        select from musttry.regions r
        where r.region = new.region
            and extensions.st_covers(r.bounds, new.pin::extensions.geometry)
    ) then
        raise exception 'the pin is outside its region' using errcode = 'check_violation';
    end if;
    return new;
end;
$$;

create trigger spots_stay_in_their_region
before insert or update on musttry.spots
for each row execute function musttry.keep_the_pin_in_its_region();

create function musttry.keep_spots_in_a_changed_region() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if exists (
        select from musttry.spots s
        where s.region = new.region
            and not extensions.st_covers(new.bounds, s.pin::extensions.geometry)
    ) then
        raise exception 'the region would leave out a Spot' using errcode = 'check_violation';
    end if;
    return null;
end;
$$;

create trigger regions_keep_their_spots
after update on musttry.regions
for each row execute function musttry.keep_spots_in_a_changed_region();

-- It takes every column, so one added later is in the history without anyone remembering it.
-- Times are written in UTC, or the same Spot would look different to another connection.
create function musttry.spot_as_json(chosen_spot uuid) returns jsonb
language sql stable
set search_path = ''
set timezone = 'UTC'
as $$
    select to_jsonb(s) - 'pin' || jsonb_build_object(
        'latitude', extensions.st_y(s.pin::extensions.geometry),
        'longitude', extensions.st_x(s.pin::extensions.geometry),
        'dishes', (
            select coalesce(jsonb_agg(to_jsonb(d) order by d.dish), '[]')
            from musttry.spot_dishes d where d.spot_id = s.spot_id
        ),
        'vouches', (
            select coalesce(jsonb_agg(to_jsonb(v) order by v.vouch_id), '[]')
            from musttry.vouches v where v.spot_id = s.spot_id
        )
    )
    from musttry.spots s
    where s.spot_id = chosen_spot
$$;

create function musttry.newest_record(chosen_spot uuid) returns jsonb
language sql stable
set search_path = ''
as $$
    select e.after from musttry.spot_events e
    where e.spot_id = chosen_spot
    order by e.event_id desc
    limit 1
$$;

-- Call it last, after changing the Spot: "before" is what the previous event left behind.
create function musttry.record_spot_event(
    chosen_spot uuid, what_happened text, by_candidate uuid, by_run uuid
) returns void
language sql
set search_path = ''
as $$
    -- Changes to one Spot take turns. Otherwise two could each remove a different last dish.
    select from musttry.spots s where s.spot_id = chosen_spot for no key update;
    insert into musttry.spot_events (spot_id, event_type, before, after, candidate_id, run_id)
    values (chosen_spot, what_happened, musttry.newest_record(chosen_spot),
        musttry.spot_as_json(chosen_spot), by_candidate, by_run)
$$;

create function musttry.check_spot_is_whole() returns trigger
language plpgsql
set search_path = ''
as $$
declare
    changed uuid;
begin
    foreach changed in array array[old.spot_id, new.spot_id] loop
        continue when changed is null;
        if not exists (select from musttry.spot_dishes d where d.spot_id = changed) then
            raise exception 'a Spot needs at least one dish' using errcode = 'check_violation';
        end if;
        if musttry.newest_record(changed) is distinct from musttry.spot_as_json(changed) then
            raise exception 'the newest event doesn''t match the Spot'
                using errcode = 'check_violation';
        end if;
    end loop;
    return null;
end;
$$;

-- These wait for the commit, because a Spot is built in several steps.
create constraint trigger spots_are_whole
after insert or update on musttry.spots
deferrable initially deferred
for each row execute function musttry.check_spot_is_whole();

create constraint trigger spot_dishes_leave_a_whole_spot
after insert or update or delete on musttry.spot_dishes
deferrable initially deferred
for each row execute function musttry.check_spot_is_whole();

create constraint trigger spot_events_are_true
after insert on musttry.spot_events
deferrable initially deferred
for each row execute function musttry.check_spot_is_whole();

create constraint trigger vouches_leave_a_whole_spot
after insert or update or delete on musttry.vouches
deferrable initially deferred
for each row execute function musttry.check_spot_is_whole();

alter table musttry.candidates
    add column spot_id uuid references musttry.spots,
    drop constraint candidates_state_check,
    drop constraint a_decision_is_a_rejection,
    drop constraint needs_dish_is_a_vouch_without_one,
    add constraint candidates_state_check
        check (state in ('pending', 'needs_dish', 'rejected', 'superseded', 'approved')),
    add constraint a_decision_approves_or_rejects
        check (decided_at is null or state in ('approved', 'rejected')),
    add constraint approved_by_the_owner check (state <> 'approved' or decided_at is not null),
    add constraint approved_as_a_spot check ((state = 'approved') = (spot_id is not null)),
    add constraint needs_dish_is_a_vouch_without_one
        check (state in ('rejected', 'superseded', 'approved')
            or (state = 'needs_dish') = (stance = 'vouch' and cardinality(dishes) = 0));

comment on table musttry.candidates is
    'One row per claim in an extraction: waiting for the owner, approved as a Spot, rejected with '
    'a reason, or superseded by a newer reading of the note';
comment on column musttry.candidates.dishes is
    'As read from the note. A dish the owner adds is only in spot_dishes';
comment on column musttry.candidates.spot_id is 'The Spot it backs. NULL unless approved';
comment on column musttry.candidates.changed_by_run is
    'The run that approved, rejected or superseded it. NULL means it is as it was made';

create function musttry.lock_candidate(chosen_candidate uuid) returns musttry.candidates
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates;
begin
    -- Take turns with a load of the same note, which locks the note first too. Otherwise the
    -- load could miss this decision, and ask the owner about the same claim again.
    perform from musttry.raw_notes
    where raw_note_id = (
        select e.raw_note_id
        from musttry.candidates c join musttry.extractions e using (extraction_id)
        where c.candidate_id = chosen_candidate
    )
    for no key update;
    select * into current from musttry.candidates c
    where c.candidate_id = chosen_candidate for update;
    if not found then
        raise exception 'no Candidate has that ID';
    end if;
    return current;
end;
$$;

create or replace function musttry.reject_candidate(chosen_candidate uuid, chosen_reason text, by_run uuid)
returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates;
begin
    if not exists (
        select from musttry.reject_reasons r
        where r.reason = chosen_reason and r.chosen_by = 'owner'
    ) then
        raise exception 'that isn''t a reason the owner can give';
    end if;
    current := musttry.lock_candidate(chosen_candidate);
    if current.state = 'approved' then
        raise exception 'you already approved this Candidate, and that stays';
    end if;
    if current.decided_at is not null then
        if current.reject_reason = chosen_reason then
            return false;
        end if;
        raise exception 'you already rejected this Candidate for another reason, and that stays';
    end if;
    if current.state not in ('pending', 'needs_dish') then
        raise exception 'this Candidate isn''t waiting for you: it is %', current.state;
    end if;
    update musttry.candidates c
    set state = 'rejected', reject_reason = chosen_reason, decided_at = clock_timestamp(),
        changed_by_run = by_run
    where c.candidate_id = chosen_candidate;
    return true;
end;
$$;

-- The rule of names.py (D71): capitals, accents, spacing, punctuation, symbols and hidden
-- characters don't count. A test compares the two for Latin and Indian scripts. The collation is
-- fixed, so Kannada vowel marks stay on any server.
create function musttry.plain_name(typed text) returns text
language sql immutable
set search_path = ''
as $$
    select coalesce(nullif(regexp_replace(bare,
        '[[:space:][:punct:][:cntrl:]\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\u2427-\u2429\ufeff\U0001f10d-\U0001faff]',
        '', 'g'), ''), bare)
    from (
        select normalize(
            regexp_replace(
                replace(replace(lower(normalize(typed, NFKD) collate pg_catalog.pg_c_utf8),
                    'ß', 'ss'), 'ς', 'σ'),
                '[\u0300-\u036f]', '', 'g'),
            NFC) collate pg_catalog.pg_c_utf8 as bare
    ) as without_accents
$$;

-- The messages are shown to the owner and logged, so they never repeat a claim.
create function musttry.approve_new(
    chosen_candidate uuid, latitude float8, longitude float8, added_dishes text[], by_run uuid
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates;
    chosen_pin extensions.geometry := extensions.st_setsrid(
        extensions.st_makepoint(longitude, latitude), 4326);
    chosen_region text;
    source record;
    new_spot uuid;
begin
    current := musttry.lock_candidate(chosen_candidate);
    if current.state = 'approved' then
        return false;
    end if;
    if current.state not in ('pending', 'needs_dish') then
        raise exception 'this Candidate isn''t waiting for you: it is %', current.state;
    end if;
    if exists (select from unnest(added_dishes) as dish where dish is null or dish !~ '\S') then
        raise exception 'a dish can''t be blank';
    end if;
    if cardinality(current.dishes || added_dishes) = 0 then
        raise exception 'a Spot needs at least one dish; add it with --dish';
    end if;
    select r.region into chosen_region from musttry.regions r
    where extensions.st_covers(r.bounds, chosen_pin);
    if not found then
        raise exception 'the pin is outside the region; is the latitude first?';
    end if;

    select n.source_type, n.source_id, p.voucher_id into strict source
    from musttry.extractions e
        join musttry.raw_notes n using (raw_note_id)
        join musttry.note_people p using (raw_note_id)
    where e.extraction_id = current.extraction_id
        and p.stand_in is not distinct from current.stand_in;
    -- One person's claim about one place, read again or posted again, is still one Vouch (D91).
    -- Approvals of the same person's claims take turns, so neither misses the other.
    perform from musttry.vouchers w where w.voucher_id = source.voucher_id for no key update;
    if exists (
        select from musttry.vouches v join musttry.candidates c using (candidate_id)
        where v.source_type = source.source_type and v.source_id = source.source_id
            and v.voucher_id = source.voucher_id
            and musttry.plain_name(c.place) = musttry.plain_name(current.place)
            and (c.area is null or current.area is null
                or musttry.plain_name(c.area) = musttry.plain_name(current.area))
    ) then
        raise exception 'this person''s claim about this place already backs a Spot';
    end if;

    insert into musttry.spots (name, area, region, pin, price_inr, price_kind, run_id)
    values (current.place, current.area, chosen_region, chosen_pin::extensions.geography,
        current.price_inr, current.price_kind, by_run)
    returning spot_id into new_spot;
    -- The note's dishes go first, so one the owner repeats still counts as the note's.
    insert into musttry.spot_dishes (spot_id, dish, supplied_by, candidate_id, run_id)
    select new_spot, dish, 'note', chosen_candidate, by_run from unnest(current.dishes) as dish
    on conflict do nothing;
    insert into musttry.spot_dishes (spot_id, dish, supplied_by, candidate_id, run_id)
    select new_spot, dish, 'owner', chosen_candidate, by_run from unnest(added_dishes) as dish
    on conflict do nothing;
    insert into musttry.vouches (spot_id, source_type, source_id, voucher_id, candidate_id, run_id)
    values (new_spot, source.source_type, source.source_id, source.voucher_id, chosen_candidate,
        by_run);
    update musttry.candidates c
    set state = 'approved', spot_id = new_spot, decided_at = clock_timestamp(),
        changed_by_run = by_run
    where c.candidate_id = chosen_candidate;
    perform musttry.record_spot_event(new_spot, 'approved_new', chosen_candidate, by_run);
    return true;
end;
$$;

comment on function musttry.approve_new is
    'The owner puts a waiting Candidate live as a new Spot. False means it already is one';

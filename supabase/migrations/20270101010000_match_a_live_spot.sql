-- Module 4: a Vouch for a place that is already live joins that Spot, once the owner confirms it.

create extension if not exists pg_trgm with schema extensions;

-- It only suggests. The name score goes from 0 to 1 and compares the letters of the shorter name
-- with the best part of the longer one, so "Asha" and "Asha Tiffin Room" both find "Asha Tiffins".
create function musttry.similar_spots(
    place text, near_latitude float8, near_longitude float8, least_score float8, most_metres float8
) returns table (
    spot_id uuid, name text, area text, latitude float8, longitude float8, metres float8,
    dishes text[], price_inr integer, price_kind text, vouchers bigint
)
language sql stable
set search_path = ''
as $$
    select s.spot_id, s.name, s.area,
        extensions.st_y(s.pin::extensions.geometry), extensions.st_x(s.pin::extensions.geometry),
        extensions.st_distance(s.pin, here.pin),
        (select array_agg(d.dish order by d.dish) from musttry.spot_dishes d
            where d.spot_id = s.spot_id),
        s.price_inr, s.price_kind,
        (select count(distinct v.voucher_id) from musttry.vouches v where v.spot_id = s.spot_id)
    from musttry.spots s
        cross join (
            select extensions.st_setsrid(extensions.st_makepoint(near_longitude, near_latitude),
                4326)::extensions.geography as pin
        ) as here
        cross join lateral (
            select greatest(
                extensions.word_similarity(musttry.plain_name(place), musttry.plain_name(s.name)),
                extensions.word_similarity(musttry.plain_name(s.name), musttry.plain_name(place))
            ) as score
        ) as names
    where extensions.st_dwithin(s.pin, here.pin, most_metres) and names.score >= least_score
    order by names.score desc, extensions.st_distance(s.pin, here.pin), s.spot_id
$$;

comment on function musttry.similar_spots is
    'Live Spots with a similar name close to a pin. The limits are in config.toml';

create function musttry.claim_origin(chosen_candidate uuid)
returns table (source_type text, source_id text, voucher_id uuid)
language sql stable
set search_path = ''
as $$
    select n.source_type, n.source_id, p.voucher_id
    from musttry.candidates c
        join musttry.extractions e using (extraction_id)
        join musttry.raw_notes n using (raw_note_id)
        join musttry.note_people p using (raw_note_id)
    where c.candidate_id = chosen_candidate and p.stand_in is not distinct from c.stand_in
$$;

comment on function musttry.claim_origin is 'Where a claim was made, and by which Voucher';

-- One person's claim about one place, read again or posted again, is still the same claim (D91).
-- Two different areas are two branches. An approved claim that gave no area is about its Spot's.
create function musttry.spots_backed_by_claim(chosen_candidate uuid) returns setof uuid
language sql stable
set search_path = ''
as $$
    select distinct approved.spot_id
    from musttry.candidates chosen
        cross join musttry.claim_origin(chosen.candidate_id) mine
        join musttry.candidates approved on approved.state = 'approved'
        cross join musttry.claim_origin(approved.candidate_id) theirs
        join musttry.spots s on s.spot_id = approved.spot_id
    where chosen.candidate_id = chosen_candidate
        and theirs.source_type = mine.source_type and theirs.source_id = mine.source_id
        and theirs.voucher_id = mine.voucher_id
        and musttry.plain_name(approved.place) = musttry.plain_name(chosen.place)
        and (chosen.area is null or coalesce(approved.area, s.area) is null
            or musttry.plain_name(coalesce(approved.area, s.area))
                = musttry.plain_name(chosen.area))
$$;

comment on function musttry.spots_backed_by_claim is
    'Spots that already count this person''s claim about this place, from any reading of it';

create function musttry.add_dishes(
    chosen_spot uuid, chosen_candidate uuid, added_dishes text[], by_run uuid
) returns void
language plpgsql
set search_path = ''
as $$
declare
    read_dishes text[] := (
        select c.dishes from musttry.candidates c where c.candidate_id = chosen_candidate);
begin
    if exists (select from unnest(added_dishes) as dish where dish is null or dish !~ '\S') then
        raise exception 'a dish can''t be blank';
    end if;
    if cardinality(read_dishes || added_dishes) = 0 then
        raise exception 'an approved Candidate needs at least one dish; add it with --dish';
    end if;
    -- The note's dishes go first, so one the owner repeats still counts as the note's.
    insert into musttry.spot_dishes (spot_id, dish, supplied_by, candidate_id, run_id)
    select chosen_spot, dish, 'note', chosen_candidate, by_run from unnest(read_dishes) as dish
    on conflict do nothing;
    insert into musttry.spot_dishes (spot_id, dish, supplied_by, candidate_id, run_id)
    select chosen_spot, dish, 'owner', chosen_candidate, by_run from unnest(added_dishes) as dish
    on conflict do nothing;
end;
$$;

-- As before, except that the steps it shares with approve_match are functions of their own, and
-- that it also refuses a claim that was matched to a Spot without adding a Vouch.
create or replace function musttry.approve_new(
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
    select r.region into chosen_region from musttry.regions r
    where extensions.st_covers(r.bounds, chosen_pin);
    if not found then
        raise exception 'the pin is outside the region; is the latitude first?';
    end if;

    select * into strict source from musttry.claim_origin(chosen_candidate);
    -- Approvals of the same person's claims take turns, so neither misses the other.
    perform from musttry.vouchers w where w.voucher_id = source.voucher_id for no key update;
    if exists (select from musttry.spots_backed_by_claim(chosen_candidate)) then
        raise exception 'this person''s claim about this place already backs a Spot';
    end if;

    insert into musttry.spots (name, area, region, pin, price_inr, price_kind, run_id)
    values (current.place, current.area, chosen_region, chosen_pin::extensions.geography,
        current.price_inr, current.price_kind, by_run)
    returning spot_id into new_spot;
    perform musttry.add_dishes(new_spot, chosen_candidate, added_dishes, by_run);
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
    'The owner puts a waiting Candidate live as a new Spot. False means it was approved before, '
    'as a new Spot or as a match';

create function musttry.approve_match(
    chosen_candidate uuid, chosen_spot uuid, added_dishes text[], by_run uuid
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates;
    source record;
begin
    current := musttry.lock_candidate(chosen_candidate);
    if current.state = 'approved' then
        if current.spot_id = chosen_spot then
            return false;
        end if;
        raise exception 'you already approved this Candidate as another Spot, and that stays';
    end if;
    if current.state not in ('pending', 'needs_dish') then
        raise exception 'this Candidate isn''t waiting for you: it is %', current.state;
    end if;
    select * into strict source from musttry.claim_origin(chosen_candidate);
    -- Take turns with approve_new for the same person, and with other changes to this Spot.
    perform from musttry.vouchers w where w.voucher_id = source.voucher_id for no key update;
    perform from musttry.spots s where s.spot_id = chosen_spot for no key update;
    if not found then
        raise exception 'no Spot has that ID';
    end if;
    if exists (select from musttry.spots_backed_by_claim(chosen_candidate))
        and chosen_spot not in (select musttry.spots_backed_by_claim(chosen_candidate))
    then
        raise exception 'this person''s claim about this place already backs another Spot';
    end if;

    perform musttry.add_dishes(chosen_spot, chosen_candidate, added_dishes, by_run);
    update musttry.spots s
    set price_inr = current.price_inr, price_kind = current.price_kind
    where s.spot_id = chosen_spot and s.price_inr is null and current.price_inr is not null;
    -- The same person in the same source is still one Vouch, whatever else they said (D10, D35).
    insert into musttry.vouches (spot_id, source_type, source_id, voucher_id, candidate_id, run_id)
    values (chosen_spot, source.source_type, source.source_id, source.voucher_id,
        chosen_candidate, by_run)
    on conflict on constraint one_vouch_per_person_and_source do nothing;
    update musttry.candidates c
    set state = 'approved', spot_id = chosen_spot, decided_at = clock_timestamp(),
        changed_by_run = by_run
    where c.candidate_id = chosen_candidate;
    if musttry.spot_as_json(chosen_spot) is distinct from musttry.newest_record(chosen_spot) then
        perform musttry.record_spot_event(chosen_spot, 'approved_match', chosen_candidate, by_run);
    end if;
    return true;
end;
$$;

comment on function musttry.approve_match is
    'The owner adds a waiting Candidate to a live Spot. False means it already backs that Spot';
comment on column musttry.candidates.spot_id is
    'The Spot it was approved as. NULL unless approved. Its person may have only one Vouch there';

-- Module 4: how to find a small place, such as "opposite the post office". A cart may have no other
-- address.

alter table musttry.candidates add column landmark text check (landmark ~ '\S');
alter table musttry.spots
    add column landmark text check (landmark ~ '\S'),
    add constraint landmark_names_nobody check (landmark !~* 'PERSON_[0-9]');

insert into musttry.reject_reasons (reason, chosen_by, description) values
    ('landmark_names_a_person', 'gate', 'The landmark is somebody''s, such as their home');

comment on column musttry.candidates.landmark is
    'How the note says to find the place. NULL means the note gives none, or that the extractor '
    'version didn''t look for one yet';
comment on column musttry.spots.landmark is 'How to find the place. NULL means unknown';

-- A view keeps the columns it was made with, so it has to be told about the new one.
create or replace view musttry.live_spots as select * from musttry.spots where closed_at is null;

-- As before, with the landmark, which tells two carts with one name apart. A function can't gain a
-- result column in place, so it is made again.
drop function musttry.similar_spots;

create function musttry.similar_spots(
    place text, near_latitude float8, near_longitude float8, least_score float8, most_metres float8
) returns table (
    spot_id uuid, name text, area text, landmark text, latitude float8, longitude float8,
    metres float8, dishes text[], price_inr integer, price_kind text, vouchers bigint
)
language sql stable
set search_path = ''
as $$
    select s.spot_id, s.name, s.area, s.landmark,
        extensions.st_y(s.pin::extensions.geometry), extensions.st_x(s.pin::extensions.geometry),
        extensions.st_distance(s.pin, here.pin),
        (select array_agg(d.dish order by d.dish) from musttry.spot_dishes d
            where d.spot_id = s.spot_id),
        s.price_inr, s.price_kind,
        (select count(distinct v.voucher_id) from musttry.vouches v where v.spot_id = s.spot_id)
    from musttry.live_spots s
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
    where (here.pin is null or extensions.st_dwithin(s.pin, here.pin, most_metres))
        and names.score >= least_score
    order by names.score desc, extensions.st_distance(s.pin, here.pin), s.spot_id
$$;

comment on function musttry.similar_spots is
    'Live Spots with a similar name close to a pin, or anywhere if the pin is NULL. The limits are '
    'in config.toml';

-- As before, and the new Spot takes the landmark too.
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

    insert into musttry.spots (name, area, landmark, region, pin, price_inr, price_kind, run_id)
    values (current.place, current.area, current.landmark, chosen_region,
        chosen_pin::extensions.geography, current.price_inr, current.price_kind, by_run)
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

-- As before, and it fills in an unknown landmark. A known one stays, like the price (D110).
create or replace function musttry.approve_match(
    chosen_candidate uuid, chosen_spot uuid, added_dishes text[], by_run uuid
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates;
    source record;
    spot_before jsonb;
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
    perform musttry.lock_live_spot(chosen_spot);
    spot_before := musttry.spot_as_json(chosen_spot);
    if exists (select from musttry.spots_backed_by_claim(chosen_candidate))
        and chosen_spot not in (select musttry.spots_backed_by_claim(chosen_candidate))
    then
        raise exception 'this person''s claim about this place already backs another Spot';
    end if;

    perform musttry.add_dishes(chosen_spot, chosen_candidate, added_dishes, by_run);
    update musttry.spots s
    set price_inr = current.price_inr, price_kind = current.price_kind
    where s.spot_id = chosen_spot and s.price_inr is null and current.price_inr is not null;
    update musttry.spots s set landmark = current.landmark
    where s.spot_id = chosen_spot and s.landmark is null and current.landmark is not null;
    -- The same person in the same source is still one Vouch, whatever else they said (D10, D35).
    insert into musttry.vouches (spot_id, source_type, source_id, voucher_id, candidate_id, run_id)
    values (chosen_spot, source.source_type, source.source_id, source.voucher_id,
        chosen_candidate, by_run)
    on conflict on constraint one_vouch_per_person_and_source do nothing;
    update musttry.candidates c
    set state = 'approved', spot_id = chosen_spot, decided_at = clock_timestamp(),
        changed_by_run = by_run
    where c.candidate_id = chosen_candidate;
    if musttry.spot_as_json(chosen_spot) is distinct from spot_before then
        perform musttry.record_spot_event(chosen_spot, 'approved_match', chosen_candidate, by_run);
    end if;
    return true;
end;
$$;

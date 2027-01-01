-- Module 4: the owner looks after a live Spot: its Labels, Criticism of it, and closing it.

-- One column per pair of opposites, so a Spot can't have both.
alter table musttry.spots
    add column fame_label text check (fame_label in ('famous', 'hidden_gem')),
    add column value_label text check (value_label in ('best_value', 'pricey')),
    add column closed_at timestamptz;

comment on column musttry.spots.fame_label is 'NULL means unknown';
comment on column musttry.spots.value_label is 'NULL means unknown';
comment on column musttry.spots.closed_at is 'When the owner took it off the map. NULL means live';
comment on table musttry.spots is
    'Every Spot, closed ones too; live_spots leaves those out. Written only by the approval '
    'functions';

create view musttry.live_spots as select * from musttry.spots where closed_at is null;

comment on view musttry.live_spots is
    'The Spots on the map. The public page reads these, and only the columns it shows';

create function musttry.keep_a_closed_spot() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    raise exception 'this Spot is closed, so it can''t change' using errcode = 'restrict_violation';
end;
$$;

create trigger closed_spots_never_change
before update on musttry.spots
for each row when (old.closed_at is not null)
execute function musttry.keep_a_closed_spot();

-- A change to its dishes or Vouches needs an event to be committed, so this stops those too.
create function musttry.end_the_history_at_closing() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if musttry.newest_record(new.spot_id) ->> 'closed_at' is not null then
        raise exception 'this Spot is closed, so it can''t change'
            using errcode = 'restrict_violation';
    end if;
    return new;
end;
$$;

create trigger closing_is_the_last_event
before insert on musttry.spot_events
for each row execute function musttry.end_the_history_at_closing();

-- Every change to a live Spot starts here, so changes to one Spot take turns.
create function musttry.lock_live_spot(chosen_spot uuid) returns musttry.spots
language plpgsql
set search_path = ''
as $$
declare
    current musttry.spots;
begin
    select * into current from musttry.spots s where s.spot_id = chosen_spot for no key update;
    if not found then
        raise exception 'no Spot has that ID';
    end if;
    if current.closed_at is not null then
        raise exception 'this Spot is closed, and that stays';
    end if;
    return current;
end;
$$;

create function musttry.set_labels(
    chosen_spot uuid, shown_fame_label text, shown_value_label text,
    new_fame_label text, new_value_label text, by_run uuid
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.spots := musttry.lock_live_spot(chosen_spot);
begin
    if (current.fame_label, current.value_label)
        is not distinct from (new_fame_label, new_value_label)
    then
        return false;
    end if;
    if (current.fame_label, current.value_label)
        is distinct from (shown_fame_label, shown_value_label)
    then
        raise exception 'the Labels changed while you were deciding, so nothing was saved';
    end if;
    update musttry.spots s
    set fame_label = new_fame_label, value_label = new_value_label
    where s.spot_id = chosen_spot;
    perform musttry.record_spot_event(chosen_spot, 'labels_set', null, by_run);
    return true;
end;
$$;

comment on function musttry.set_labels is
    'Gives a live Spot exactly the new Labels, if it still has the ones the owner was shown. NULL '
    'means unknown. False means it has the new ones already';

create function musttry.close_spot(chosen_spot uuid, by_run uuid) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.spots;
begin
    -- Of two at the same moment, the second waits here and then finds it closed.
    select * into current from musttry.spots s where s.spot_id = chosen_spot for no key update;
    if not found then
        raise exception 'no Spot has that ID';
    end if;
    if current.closed_at is not null then
        return false;
    end if;
    update musttry.spots s set closed_at = clock_timestamp() where s.spot_id = chosen_spot;
    perform musttry.record_spot_event(chosen_spot, 'closed', null, by_run);
    return true;
end;
$$;

comment on function musttry.close_spot is
    'The owner takes a Spot off the map for good. Its rows and history stay. False means it was '
    'closed already';

-- As before, but only live Spots are suggested, and without a place on the map it looks everywhere.
create or replace function musttry.similar_spots(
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

-- As before, except that a closed Spot is refused, and that "nothing changed" compares the Spot with
-- itself. Its newest event may be older than some of its columns, such as the Labels.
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

comment on function musttry.similar_spots is
    'Live Spots with a similar name close to a pin, or anywhere if the pin is NULL. The limits are '
    'in config.toml';

insert into musttry.reject_reasons (reason, chosen_by, description) values
    ('not_a_spot', 'owner', 'The Criticism isn''t about a live Spot');

-- Criticism stays in candidates, with its quote and its run. Once the owner has said which live Spot
-- it is about, it is "flagged". It never becomes a Vouch.
alter table musttry.candidates
    drop constraint candidates_state_check,
    drop constraint a_decision_approves_or_rejects,
    drop constraint approved_by_the_owner,
    drop constraint approved_as_a_spot,
    drop constraint needs_dish_is_a_vouch_without_one,
    add constraint candidates_state_check check (
        state in ('pending', 'needs_dish', 'rejected', 'superseded', 'approved', 'flagged')),
    add constraint a_decision_approves_rejects_or_flags
        check (decided_at is null or state in ('approved', 'rejected', 'flagged')),
    add constraint approved_or_flagged_by_the_owner
        check (state not in ('approved', 'flagged') or decided_at is not null),
    add constraint approved_or_flagged_has_its_spot
        check ((state in ('approved', 'flagged')) = (spot_id is not null)),
    add constraint needs_dish_is_a_vouch_without_one
        check (state in ('rejected', 'superseded', 'approved', 'flagged')
            or (state = 'needs_dish') = (stance = 'vouch' and cardinality(dishes) = 0)),
    -- The owner settles an unsure claim either way (D40). A clear one stays what it is.
    add constraint clear_criticism_is_never_approved
        check (state <> 'approved' or stance <> 'criticism' or unsure_reason is not null),
    add constraint only_criticism_is_flagged
        check (state <> 'flagged' or stance = 'criticism' or unsure_reason is not null);

comment on table musttry.candidates is
    'One row per claim in an extraction: waiting for the owner, approved as a Spot, rejected with '
    'a reason, flagged as Criticism of a live Spot, or superseded by a newer reading of the note';
comment on column musttry.candidates.spot_id is
    'The Spot it was approved as, or is Criticism of. NULL otherwise. Its person may have only one '
    'Vouch there';
comment on column musttry.candidates.changed_by_run is
    'The run that approved, rejected, flagged or superseded it. NULL means it is as it was made';

-- As before, with the Criticism too. Only its ID: the quote stays in candidates.
create or replace function musttry.spot_as_json(chosen_spot uuid) returns jsonb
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
        ),
        'criticisms', (
            select coalesce(jsonb_agg(c.candidate_id order by c.candidate_id), '[]')
            from musttry.candidates c where c.spot_id = s.spot_id and c.state = 'flagged'
        )
    )
    from musttry.spots s
    where s.spot_id = chosen_spot
$$;

create constraint trigger flagged_candidates_are_in_the_history
after insert or update on musttry.candidates
deferrable initially deferred
for each row when (new.state = 'flagged')
execute function musttry.check_spot_is_whole();

create function musttry.flag_recheck(chosen_candidate uuid, chosen_spot uuid, by_run uuid)
returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.candidates := musttry.lock_candidate(chosen_candidate);
begin
    if current.state = 'flagged' then
        if current.spot_id = chosen_spot then
            return false;
        end if;
        raise exception 'you already kept this Criticism against another Spot, and that stays';
    end if;
    if current.state not in ('pending', 'needs_dish') then
        raise exception 'this Candidate isn''t waiting for you: it is %', current.state;
    end if;
    if current.stance <> 'criticism' and current.unsure_reason is null then
        raise exception 'this was clearly read as a Vouch, so it can''t be kept as Criticism';
    end if;
    perform musttry.lock_live_spot(chosen_spot);
    update musttry.candidates c
    set state = 'flagged', spot_id = chosen_spot, decided_at = clock_timestamp(),
        changed_by_run = by_run
    where c.candidate_id = chosen_candidate;
    perform musttry.record_spot_event(chosen_spot, 'flagged_recheck', chosen_candidate, by_run);
    return true;
end;
$$;

comment on function musttry.flag_recheck is
    'Keeps a waiting Candidate privately as Criticism of a live Spot. False means it already is';

-- As before, except for what it says about a flagged Candidate.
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
    if current.state = 'flagged' then
        raise exception 'you already kept this Candidate as Criticism, and that stays';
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

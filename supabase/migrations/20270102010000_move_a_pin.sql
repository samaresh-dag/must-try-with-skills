-- Module 4: the owner corrects a pin that was put in the wrong place.

create function musttry.move_pin(
    chosen_spot uuid, shown_latitude float8, shown_longitude float8,
    new_latitude float8, new_longitude float8, by_run uuid
) returns boolean
language plpgsql
set search_path = ''
as $$
declare
    current musttry.spots := musttry.lock_live_spot(chosen_spot);
    -- As numeric, because a server may round a float to 15 digits when it shows one. The owner's copy
    -- of a longer pin would then never equal the stored one.
    old_latitude numeric := extensions.st_y(current.pin::extensions.geometry)::numeric;
    old_longitude numeric := extensions.st_x(current.pin::extensions.geometry)::numeric;
    new_pin extensions.geometry := extensions.st_setsrid(
        extensions.st_makepoint(new_longitude, new_latitude), 4326);
begin
    if (old_latitude, old_longitude)
        is not distinct from (new_latitude::numeric, new_longitude::numeric)
    then
        return false;
    end if;
    if (old_latitude, old_longitude)
        is distinct from (shown_latitude::numeric, shown_longitude::numeric)
    then
        raise exception 'the pin changed while you were deciding, so nothing was saved';
    end if;
    if not exists (
        select from musttry.regions r
        where r.region = current.region and extensions.st_covers(r.bounds, new_pin)
    ) then
        raise exception 'the pin is outside the Spot''s region; is the latitude first?';
    end if;
    update musttry.spots s set pin = new_pin::extensions.geography where s.spot_id = chosen_spot;
    perform musttry.record_spot_event(chosen_spot, 'pin_moved', null, by_run);
    return true;
end;
$$;

comment on function musttry.move_pin is
    'The owner corrects where a live Spot is. False means its pin is already there';

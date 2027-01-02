-- Module 5a: the public page asks for the Spots nearest to a visitor.

-- The only thing the public can reach (D31). It lives in the public schema because that is the one
-- the web API offers, and it runs as its owner because visitors can't read the private tables.
create function public.nearest_spots(from_latitude float8, from_longitude float8)
returns table (
    name text, area text, latitude float8, longitude float8, metres float8, dishes text[],
    fame_label text, value_label text, price_inr integer, price_kind text,
    vouchers bigint, source_types text[], last_vouched_on date
)
language plpgsql stable security definer
set search_path = ''
as $$
begin
    -- NULL and NaN fail this too. PostGIS would move a point that is off the map to another place.
    if (from_latitude between -90 and 90 and from_longitude between -180 and 180) is not true then
        raise exception 'that isn''t a latitude and a longitude'
            using errcode = 'invalid_parameter_value';
    end if;
    return query
        with near as (
            select s.*, extensions.st_distance(s.pin, here.pin) as distance
            from musttry.live_spots s
                cross join (
                    select extensions.st_setsrid(
                        extensions.st_makepoint(from_longitude, from_latitude), 4326
                    )::extensions.geography as pin
                ) as here
            order by distance, s.spot_id
            limit 5
        )
        select n.name, n.area, extensions.st_y(n.pin::extensions.geometry),
            extensions.st_x(n.pin::extensions.geometry), n.distance,
            (select array_agg(d.dish order by d.dish) from musttry.spot_dishes d
                where d.spot_id = n.spot_id),
            n.fame_label, n.value_label, n.price_inr, n.price_kind,
            backing.vouchers, backing.source_types,
            -- Every approved claim counts here. An edited post adds no second Vouch, but its date is
            -- newer. Criticism is "flagged", so it is left out.
            (select max(r.posted_on)
                from musttry.candidates c
                    join musttry.extractions e using (extraction_id)
                    join musttry.raw_notes r using (raw_note_id)
                where c.spot_id = n.spot_id and c.state = 'approved')
        from near n
            cross join lateral (
                select count(distinct v.voucher_id) as vouchers,
                    array_agg(distinct v.source_type order by v.source_type) as source_types
                from musttry.vouches v
                where v.spot_id = n.spot_id
            ) as backing
        order by n.distance, n.spot_id;
end;
$$;

comment on function public.nearest_spots is
    'PUBLIC: anyone on the internet can call this. The 5 live Spots nearest to a point, however far. '
    'NULL means unknown; last_vouched_on is the newest posted date that is known';

-- Supabase opens every new function in this schema to everyone. Only visitors need this one.
revoke all on function public.nearest_spots from public, authenticated, service_role;
grant execute on function public.nearest_spots to anon;

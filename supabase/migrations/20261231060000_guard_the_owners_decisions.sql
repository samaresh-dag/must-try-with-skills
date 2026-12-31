-- Module 3: close the gaps the review found around the owner's decisions.

create function musttry.keep_reasons_apart() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if exists (
        select from musttry.reject_reasons r
        where r.reason = new.reject_reason
            and r.chosen_by <> case when new.decided_at is null then 'gate' else 'owner' end
    ) then
        raise exception 'only the owner''s decisions use the owner''s reasons'
            using errcode = 'check_violation';
    end if;
    return new;
end;
$$;

create trigger candidates_keep_reasons_apart
before insert or update on musttry.candidates
for each row execute function musttry.keep_reasons_apart();

comment on column musttry.check_results.observed is
    'NULL means there was nothing to check: the claim gave no value, or was never decided before';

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

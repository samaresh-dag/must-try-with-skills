-- Module 3: the owner can reject a Candidate, and a newer reading of a note replaces what the
-- owner hasn't decided yet.

alter table musttry.reject_reasons
    add column chosen_by text not null default 'gate' check (chosen_by in ('gate', 'owner'));
alter table musttry.reject_reasons alter column chosen_by drop default;

comment on column musttry.reject_reasons.chosen_by is 'Who may use it: the checks, or the owner';

insert into musttry.reject_reasons (reason, chosen_by, description) values
    ('already_decided', 'gate', 'The owner has already decided the same claim'),
    ('not_must_try', 'owner', 'The owner doesn''t find it worth a Spot'),
    ('misread', 'owner', 'Claude misread the note'),
    ('closed_down', 'owner', 'The place has closed');

alter table musttry.candidates
    add column decided_at timestamptz,
    add column superseded_by uuid references musttry.extractions,
    add column changed_by_run uuid references musttry.pipeline_runs,
    drop constraint candidates_state_check,
    drop constraint reason_exactly_when_rejected,
    drop constraint waiting_has_a_place,
    drop constraint needs_dish_is_a_vouch_without_one,
    add constraint candidates_state_check
        check (state in ('pending', 'needs_dish', 'rejected', 'superseded')),
    add constraint rejected_has_a_reason check (state <> 'rejected' or reject_reason is not null),
    -- A Candidate the gate rejected keeps its reason when it is superseded.
    add constraint waiting_has_no_reason
        check (state in ('rejected', 'superseded') or reject_reason is null),
    add constraint waiting_has_a_place
        check (state in ('rejected', 'superseded') or place is not null),
    add constraint needs_dish_is_a_vouch_without_one
        check (state in ('rejected', 'superseded')
            or (state = 'needs_dish') = (stance = 'vouch' and cardinality(dishes) = 0)),
    add constraint superseded_by_an_answer
        check ((state = 'superseded') = (superseded_by is not null)),
    add constraint a_decision_is_a_rejection check (decided_at is null or state = 'rejected'),
    add constraint every_change_has_its_run
        check ((changed_by_run is not null) = (decided_at is not null or superseded_by is not null));

comment on table musttry.candidates is
    'One row per claim in an extraction: waiting for the owner, rejected with a reason, or '
    'superseded by a newer reading of the note';
comment on column musttry.candidates.decided_at is
    'When the owner decided. NULL means the owner hasn''t';
comment on column musttry.candidates.superseded_by is
    'The newer answer about the same note. NULL means none has replaced it';
comment on column musttry.candidates.changed_by_run is
    'The run that rejected or superseded it. NULL means it is as it was made';

create function musttry.keep_the_owners_decision() returns trigger
language plpgsql
set search_path = ''
as $$
begin
    raise exception 'the owner has decided this Candidate, so it can''t change'
        using errcode = 'restrict_violation';
end;
$$;

create trigger decided_candidates_never_change
before update on musttry.candidates
for each row when (old.decided_at is not null)
execute function musttry.keep_the_owners_decision();

create trigger candidates_are_never_deleted
before delete or truncate on musttry.candidates
for each statement execute function musttry.refuse_change();

-- The messages are shown to the owner and logged, so they never repeat a claim.
create function musttry.reject_candidate(chosen_candidate uuid, chosen_reason text, by_run uuid)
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

comment on function musttry.reject_candidate is
    'The owner turns a waiting Candidate away. False means the same decision was already made';

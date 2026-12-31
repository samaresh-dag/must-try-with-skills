-- Module 3: rules the quality gate already follows, now enforced for every later writer too.

create function musttry.all_filled_in(items text[]) returns boolean
language sql immutable
set search_path = ''
as $$
    select not exists (select from unnest(items) as item where item is null or item !~ '\S')
$$;

alter table musttry.candidates
    add constraint no_blank_dishes check (musttry.all_filled_in(dishes)),
    add constraint unsure_is_never_not_a_vouch
        check (unsure_reason is null or reject_reason is distinct from 'not_a_vouch');

create trigger check_results_append_only
before update or delete or truncate on musttry.check_results
for each statement execute function musttry.refuse_change();

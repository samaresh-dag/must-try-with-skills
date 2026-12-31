-- Module 3: a place has to be better than "good" to become a must-try Spot.

insert into musttry.reject_reasons (reason, description) values
    ('praise_too_weak', 'The praise doesn''t go beyond "good"');

alter table musttry.candidates
    add column strength text check (strength in ('strong', 'weak')),
    add constraint only_a_vouch_has_strength check (strength is null or stance = 'vouch'),
    drop constraint unsure_is_never_not_a_vouch,
    add constraint unsure_is_left_to_the_owner
        check (unsure_reason is null or reject_reason is null
            or reject_reason not in ('not_a_vouch', 'praise_too_weak'));

comment on column musttry.candidates.strength is
    'How strong the praise in a Vouch is. NULL means unknown, or not a Vouch';
comment on column musttry.candidates.unsure_reason is
    'NULL means Claude was sure of the stance and the strength';

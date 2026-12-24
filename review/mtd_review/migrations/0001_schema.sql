-- Review desk schema: causes, texts, the rules' answers and the owner's answers.
-- The numbered rules are the ones tests/review/test_schema.py tries to break.

-- The causes an answer may name: the seed's, plus two no pattern can give.
create table cause (
    cause text primary key check (cause ~ '\S'),
    in_rule boolean not null
);

insert into cause (cause, in_rule) values
('No cause given', false),
('Other named cause', false);

-- One row per distinct status text, as int_status_causes normalises it.
create table reason (
    reason_text text not null,
    -- Rule 1: the key is computed from the text, so it can never disagree with it.
    reason_key text generated always as (md5(reason_text)) stored,
    line_ids text not null,
    minutes integer not null check (minutes >= 0),
    first_seen date not null,
    last_seen date not null,
    -- The rule's answer when the sample was drawn, and how many texts had it.
    sample_cause text references cause,
    sample_of integer check (sample_of > 0),
    constraint reason_pkey primary key (reason_key),
    constraint reason_seen_in_order check (first_seen <= last_seen),
    -- Rule 8: a sampled text records the size of its group.
    constraint reason_sample_both_or_neither
    check ((sample_cause is null) = (sample_of is null))
);

-- One row per text and judge. A judge is a version of the rules, e.g.
-- rule@ and the first 12 hex digits of the seed file's SHA-256.
create table prediction (
    judge text not null check (judge ~ '\S'),
    reason_key text not null references reason,
    -- Rule 2, for the rules' answers too.
    cause text not null constraint prediction_cause_fkey references cause,
    primary key (judge, reason_key)
);

-- One row per answer. Replacing an answer adds a row that supersedes it.
create table decision (
    decision_id uuid primary key,
    reason_key text not null references reason,
    pass smallint not null check (pass in (1, 2)),
    -- Rule 2: only a listed cause can be chosen.
    cause text not null constraint decision_cause_fkey references cause,
    note text,
    supersedes uuid,
    decided_at timestamptz not null default now(),
    -- The target of the replacement key below.
    constraint decision_id_text_pass_key unique (decision_id, reason_key, pass),
    -- Rule 4: an answer is replaced at most once, and never by itself.
    constraint decision_supersedes_key unique (supersedes),
    constraint decision_not_own_replacement check (supersedes <> decision_id),
    -- Rule 5: a replacement stays on the same text and pass.
    constraint decision_replaces_same_text_pass
    foreign key (supersedes, reason_key, pass)
    references decision (decision_id, reason_key, pass),
    -- Rule 6: a note is never blank, and a changed answer or
    -- "Other named cause" needs one.
    constraint decision_note_not_blank check (note ~ '\S'),
    constraint decision_replacement_has_note check (supersedes is null or note is not null),
    constraint decision_other_cause_has_note
    check (cause <> 'Other named cause' or note is not null)
);

-- Rule 3: one first answer per text and pass. A unique index, not a check
-- before insert, so two answers sent at once cannot both get in.
create unique index decision_one_first_answer
on decision (reason_key, pass)
where supersedes is null;

-- Rule 7: answers are never edited or deleted. A row trigger does not fire on
-- truncate, so the tests can still empty the table.
create function decision_refuse_change() returns trigger
language plpgsql as $$
begin
    raise exception 'decision % refused: add a decision that supersedes it', tg_op
        using errcode = 'restrict_violation';
end;
$$;

create trigger decision_append_only
before update or delete on decision
for each row execute function decision_refuse_change();

-- The answers nothing has replaced.
create view current_decision as
select d.*
from decision as d
where not exists (
    select 1
    from decision as r
    where r.supersedes = d.decision_id
);

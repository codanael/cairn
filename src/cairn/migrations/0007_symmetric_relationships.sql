-- A symmetric relationship (e.g. connected_to) means the same thing in both directions, so A -> B and B -> A are one
-- fact. The unique index ci_rel_uniq only sees (type, source, target): this trigger also refuses the reverse edge of
-- a live symmetric relationship. Undo: drop the trigger and the function; no data is changed.
set local search_path = cmdb, public;

-- Refuse a live symmetric relationship whose reverse edge is already live. The advisory lock on the unordered pair
-- makes two writers of A -> B and B -> A at the same time wait for each other, so only one of them gets in.
create function trg_ci_rel_symmetric() returns trigger language plpgsql set search_path = cmdb, public as $$
declare
    pair text := least(new.source_ci_id::text, new.target_ci_id::text) || greatest(new.source_ci_id::text,
                                                                                    new.target_ci_id::text);
    rt rel_type;
begin
    if new.deleted_at is not null then
        return new;
    end if;
    select * into rt from rel_type where id = new.rel_type_id;
    if not rt.is_symmetric then
        return new;
    end if;
    perform pg_advisory_xact_lock(hashtextextended(rt.code || ':' || pair, 0));
    if exists (select 1 from ci_rel x
               where x.rel_type_id = new.rel_type_id and x.source_ci_id = new.target_ci_id
                 and x.target_ci_id = new.source_ci_id and x.deleted_at is null and x.id <> new.id) then
        raise exception 'these two items are already linked by % in the other direction', rt.code
            using errcode = 'CMD01';
    end if;
    return new;
end $$;

create trigger ci_rel_symmetric before insert or update of deleted_at, source_ci_id, target_ci_id on ci_rel
    for each row execute function trg_ci_rel_symmetric();

-- Reconciliation, step 8: the JSON bundle loader (roadmap 4.4, part 2, ADR 0034), in the schema `recon`.
--
-- `POST /imports/bundle` loads a bundle in one request, and a request runs one statement (docs/data-access.md). This
-- function is that statement: it opens a run of the bundle's source, stores the records and completes the run, with
-- the functions of the push API (open_run, send_records, complete_run), so the rights, checks and answers are the
-- same as for a client that sends the same records in three calls. The API checks the bundle before (links name keys
-- of the bundle). The command line loader (`python -m cairn.recon.load`) uses the push API itself, in batches.
--
-- No new table. Not SECURITY DEFINER: it runs as the caller, like the push API.
--
-- Undo: drop function recon.load_bundle(text, boolean, jsonb).

set local search_path = recon, public;

-- Load the records p_records (`[{type, key, payload, links}]`, every one of the type `ci`) as one run of the source
-- p_code: open the run (full when p_full, mode auto), store the records, complete the run with their count. Returns
-- the run (state `loaded`: the worker plans and applies it), or null when the source is unknown. A refusal (the
-- source is busy, the caller may not send) rolls everything back.
create function load_bundle(p_code text, p_full boolean, p_records jsonb)
returns jsonb language plpgsql set search_path = recon, public as $$
declare
    opened jsonb;
    rid bigint;
begin
    opened := open_run(p_code, p_full, array['ci'], 'auto');
    if opened is null then
        return null;
    end if;
    rid := (opened ->> 'id')::bigint;
    perform send_records(p_code, rid, p_records);
    return complete_run(p_code, rid, jsonb_build_object('ci', jsonb_array_length(p_records)));
end $$;

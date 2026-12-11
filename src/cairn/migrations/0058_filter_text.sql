-- Phase 6, step 3: search inside attributes (roadmap 6.1, part 3; design docs/design/phase6-search-quality-reporting.md,
-- sections 2.1 and 2.6; ADR 0052), in the schema `cmdb`.
--
-- People search for a part of a host name, an IP address or a serial number. That is a search for a part of a text,
-- not for words of a language, so it uses trigrams (pg_trgm, installed by migration 0006), not `tsvector`.
--
-- - `cmdb.ci_search_text(name, attrs)`: the lower case text of the name and of every text and number value at the top
--   of `attrs` (texts, numbers, IP addresses, networks, MAC addresses, codes of list values, dates as written), one per
--   line. Not booleans, not JSON objects or lists.
-- - Two GIN trigram indexes: `ci_search_text_trgm` on that expression for live items (no new column on cmdb.ci, so no
--   new data in each version of cmdb.ci_history), and `ci_identifier_value_trgm` on the lower case value of
--   cmdb.ci_identifier, as written.
-- - The key `text` of a query (migration 0056 refused it): `"text": "db-prod 10.1."` is split into words at spaces,
--   tabs and line breaks (at most 5 words, at most 200 characters). An item matches when every word is a part of its
--   search text or of the value of one of its identifiers. Case is ignored; `%`, `_` and `\` are plain characters.
--   A word of 3 characters or more uses the indexes; a shorter one works but reads every live item.
--
-- Why cmdb.ci_search_text may be IMMUTABLE (PostgreSQL needs it for an index on an expression): its answer depends on
-- its two arguments only. It reads no table, no setting and no time; it names no function or operator that
-- search_path could change; the order of the values is the order of the keys inside the jsonb value, compared with
-- the collation "C" (bytes), not with the language of the database. The functions it calls (jsonb_each, jsonb_typeof,
-- `#>>`, string_agg, lower) are IMMUTABLE in PostgreSQL. A number is written by numeric output, which does not depend
-- on the locale. The one thing outside the arguments is the case rules of lower(): they are those of the character
-- type of the database (LC_CTYPE, or the ICU locale), fixed when the database is created, exactly as for the name
-- index ci_name_trgm_idx of migration 0006 and for the trigrams of pg_trgm itself. If an upgrade of the system C
-- library or of ICU changes those rules, every text index needs `reindex`, which PostgreSQL asks for anyway; then
-- reindex ci_search_text_trgm, ci_identifier_value_trgm and ci_name_trgm_idx too. When this function changes, its
-- index must be rebuilt in the same migration (drop and create it again).
--
-- The safety rules of migration 0056 (ADR 0052) stay as they are: the words are read from `$1` in the statement
-- (`cmdb.filter_text_like($1, 2)`: the second word of `$1 ->> 'text'`), by a position the engine counts; the text of
-- the statement holds no word of the query. Every function is SECURITY INVOKER; the search runs as the caller, so a
-- scoped caller matches only the items and identifiers the policies of migration 0016 let them read.
--
-- Replaces cmdb.filter_top and cmdb.filter_where of migration 0056 (their latest definition; migration 0057 did not
-- change them). New: cmdb.ci_search_text, cmdb.filter_text_words, cmdb.filter_text_like, the indexes
-- ci_search_text_trgm and ci_identifier_value_trgm. No table, no SECURITY DEFINER function, no new extension.
--
-- Undo: drop the indexes cmdb.ci_search_text_trgm and cmdb.ci_identifier_value_trgm, the functions
-- cmdb.filter_text_like, cmdb.filter_text_words and cmdb.ci_search_text; create cmdb.filter_top and cmdb.filter_where
-- of migration 0056 again (with `create or replace`). No data is changed.
set local search_path = cmdb, public;

-- 1. The search text of an item and its index ---------------------------------------------------------------------

-- The lower case text of the name and of the text and number values at the top of `attrs`, one per line. See the
-- header for why it is IMMUTABLE.
create function cmdb.ci_search_text(p_name text, p_attrs jsonb) returns text
language sql immutable parallel safe as $$
    select lower(p_name || coalesce(E'\n' || (select string_agg(e.value #>> '{}', E'\n' order by e.key collate "C")
                                               from jsonb_each(p_attrs) e
                                               where jsonb_typeof(e.value) in ('string', 'number')), ''))
$$;
comment on function cmdb.ci_search_text(text, jsonb) is
    'The lower case text of the name and of the text and number values of attrs, one per line: what the key text '
    'of a query searches (migration 0058). IMMUTABLE: it depends on its arguments only.';

create index ci_search_text_trgm on cmdb.ci using gin (cmdb.ci_search_text(name, attrs) gin_trgm_ops)
    where deleted_at is null;
create index ci_identifier_value_trgm on cmdb.ci_identifier using gin (lower(value) gin_trgm_ops);

-- 2. The words of `text` -------------------------------------------------------------------------------------------

-- The words of a text: split at spaces, tabs and line breaks (these four characters only, so the split never depends
-- on the language of the database). An empty list for a blank text or null.
create function cmdb.filter_text_words(p_text text) returns text[]
language sql immutable parallel safe as $$
    select case when coalesce(btrim(p_text, E' \t\r\n'), '') = '' then '{}'::text[]
                else regexp_split_to_array(btrim(p_text, E' \t\r\n'), E'[ \t\r\n]+') end
$$;

-- The LIKE pattern of word p_n of the key `text` of the query p_query: lower case, `%`, `_` and `\` plain, inside
-- `%...%`. The statement calls it with `$1` and a position the engine counted, so the word stays in the parameter.
create function cmdb.filter_text_like(p_query jsonb, p_n int) returns text
language sql immutable parallel safe as $$
    select '%' || cmdb.filter_like_text(lower((cmdb.filter_text_words(p_query ->> 'text'))[p_n])) || '%'
$$;

-- 3. The engine: the key `text` ------------------------------------------------------------------------------------

-- The checks of the whole query that come before any field: a JSON object of at most 32 kB, known keys, version 1,
-- at most 50 conditions, and `text`: a text of at most 200 characters and 5 words (or null). `at` (step 10) is the
-- place of a later step. Replaces cmdb.filter_top of migration 0056.
create or replace function cmdb.filter_top(p_query jsonb) returns void
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_key text;
begin
    if jsonb_typeof(p_query) is distinct from 'object' then
        perform filter_error('{}', 'the query must be a JSON object');
    end if;
    if octet_length(p_query::text) > 32768 then
        perform filter_error('{}', 'the query is larger than 32 kB');
    end if;
    for v_key in select k from jsonb_object_keys(p_query) k order by k loop
        if v_key = 'at' then
            perform filter_error(array[v_key], 'this key comes in a later version of the search');
        elsif v_key not in ('v', 'class', 'where', 'text', 'columns', 'sort', 'include_obsolete') then
            perform filter_error('{}', format('there is no key %s in a query', filter_name(v_key)));
        end if;
    end loop;
    if p_query ? 'v' and p_query -> 'v' <> '1'::jsonb then
        perform filter_error('{v}', 'the version of the query format must be 1');
    end if;
    if p_query ? 'include_obsolete' and jsonb_typeof(p_query -> 'include_obsolete') <> 'boolean' then
        perform filter_error('{include_obsolete}', 'must be true or false');
    end if;
    if jsonb_typeof(p_query -> 'text') not in ('string', 'null') then
        perform filter_error('{text}', 'must be a text: the words to find');
    elsif char_length(p_query ->> 'text') > 200 then
        perform filter_error('{text}', 'a text to find has 200 characters at most');
    elsif cardinality(filter_text_words(p_query ->> 'text')) > 5 then
        perform filter_error('{text}', 'a text to find has 5 words at most');
    end if;
    if (select count(*) from jsonb_path_query(p_query -> 'where', 'strict $.** ? (@.type() == "object")')) > 50 then
        perform filter_error('{where}', 'a query has 50 conditions at most');
    end if;
end $$;

-- The condition of `where` and of `text` for the alias `c`, after the checks of the whole query; `true` without
-- them. `text` is one set: `(c.id in (word 1 intersect word 2 ...)) is true`, where the items of a word are the live
-- items whose search text holds it (index ci_search_text_trgm) and the items with an identifier whose value holds it
-- (index ci_identifier_value_trgm). Each word is computed once, then the sets are intersected. Both parts run as the
-- caller. `is true` keeps the set a hashed subplan, built once: as a semi-join, PostgreSQL guesses 1 row for the set
-- (it may not read the statistics of a LIKE under row level security) and may compare each item of the caller with
-- each item of the set (4,200 x 4,200 on the large seed, 0.9 s; it grows with the square of the unit).
-- The word is read from `$1` by its position; the text holds only the position. Replaces cmdb.filter_where of
-- migration 0056.
create or replace function cmdb.filter_where(p_query jsonb) returns text
language plpgsql stable set search_path = cmdb, public as $$
declare
    v_classes smallint[];
    v_sql text;
    v_words text;
begin
    perform filter_top(p_query);
    v_classes := filter_classes(p_query);
    if p_query -> 'where' is null or p_query -> 'where' = 'null'::jsonb then
        v_sql := 'true';
    else
        v_sql := filter_node(p_query -> 'where', '{where}', v_classes, 0);
    end if;
    select string_agg(format(
               '(select x.id from cmdb.ci x where x.deleted_at is null'
               ' and cmdb.ci_search_text(x.name, x.attrs) like cmdb.filter_text_like($1, %1$s)'
               || E'\n         union all select i.ci_id from cmdb.ci_identifier i'
               ' where lower(i.value) like cmdb.filter_text_like($1, %1$s))', n),
           E'\n       intersect\n       ' order by n)
    into v_words
    from generate_series(1, cardinality(filter_text_words(p_query ->> 'text'))) n;
    if v_words is not null then
        v_sql := v_sql || E'\n      and (c.id in (\n       ' || v_words || ')) is true';
    end if;
    return v_sql;
end $$;

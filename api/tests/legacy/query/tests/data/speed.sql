-- Indexes for the query API's speed. Run after every import, after
-- planet.sql (the image's default command does), or by hand on an existing database:
--
--     psql -v ON_ERROR_STOP=1 -f sql/speed.sql
--
-- Idempotent and safe to run again (a second run only checks that everything is there), so it can be
-- run again after a reimport or after the key list below changes. It works on whichever of the tables
-- nodes, ways, relations (this image's import) or planet (the one-table import of
-- the benchmark's spot_full.lua) is a table in the connected database; a view is skipped.
--
-- 1. `spot_tag_tokens(tags)`: every tag as `key || chr(1) || value` in lower case, and every item
--    of a ";" list as well (`cuisine=italian;pizza` gives `cuisine\x01italian;pizza`,
--    `cuisine\x01italian` and `cuisine\x01pizza`). The query API's "=" on an ordinary key reads
--    the tag in any case and as one value of a ";" list; a plain jsonb containment
--    (`tags @> '{"k": "v"}'`) would find only the exact text. The token array answers "=" exactly,
--    from a GIN index: `spot_tag_tokens(tags) @> ARRAY['k' || chr(1) || lower('v')]`. The ";"
--    split is the one `equal_value_sql` in the query API uses; keep the two the same.
-- 2. A GIN index on the tokens per table. The function costs about 80 us a row, so the query API
--    writes each "=" twice: the plain test, and this one as a separate condition after it (the two
--    say the same, so the rows are the same). PostgreSQL runs the cheaper conditions first, so a plan
--    that reads the rows of the area first runs the function only on rows that match, and a plan from
--    this index never runs it on the rows it fetches. Do not lower the function's COST (the default,
--    100, puts it after the plain tests; a low one runs it first on every row).
-- 3. pg_trgm indexes on the name keys' cleaned text, the expression the query API's "~" (contains)
--    reads: lower(regexp_replace(tags->>'name', '[^[:alnum:]]', '', 'g')) LIKE '%text%'. Keys
--    not listed here still work (a scan, as before). The expression must stay byte for byte what
--    `contains_text_sql` writes.
-- 3a. One more trigram index per table on `spot_name_text(tags)`, every name of an object in one
--    text: "|<name>|<alt_name>|<name:de>|...|" with each value cleaned as above (lower case, letters and
--    digits of any script only) and the keys name, alt_name, official_name, short_name, old_name, int_name,
--    loc_name and every name:<language>. The query API's name test ("~" on `name`) reads it as LIKE
--    '%text%' (contains), '%|text%' (starts with) and '%text|%' (ends with), so a name in Cyrillic is
--    found by its German or English name without a scan. Without it the query API reads the key `name`
--    alone (`NAME_MATCH=auto`). Stamped and rebuilt like the token index (5).
-- 3b. A GIN index per table on `spot_ref_tokens(tags)`, the numbers of an object (ref, int_ref, nat_ref,
--    reg_ref, official_ref), each item of a ";" list on its own, cleaned like a name (lower case, letters and
--    digits only: "L 124", "L124" and "l-124" are all "l124"). The query API's name test ("~" on `name`) with a
--    value that holds a digit also reads it, as a whole token: `spot_ref_tokens(tags) @> ARRAY['l124']`, so
--    "the A 555" or "bus line 66" finds the road or the route by its number, and "106" never finds "1067".
--    NULL for an object without such a key (most of them). Stamped and rebuilt like the token index (5).
-- 4. The existing GIN indexes on tags (jsonb_ops) stay: they serve `tags ? key` ("has the key").
--
-- 5. A stale index is rebuilt, never left. An index on an IMMUTABLE function keeps what the function
--    returned when each row was indexed; `CREATE OR REPLACE FUNCTION` with another body changes
--    nothing in it, and "=" would silently lose rows. So every run stamps each token index
--    with a fingerprint of the function's source (`COMMENT ON INDEX`, "spot_tag_tokens <md5>"); an
--    index whose stamp is not the current source's (a changed body, or an index made before the stamp
--    existed) is rebuilt with REINDEX, with a notice. The query API's `TAG_TOKENS=auto` reads the same
--    stamp and does not use an index that lacks the current one (it logs a warning and reads "=" the
--    plain way), so rows are never dropped silently.
--
-- The query API checks that every table its view reads has a current token index before it uses it
-- (`TAG_TOKENS=auto`), so it is safe to deploy the API before this runs and to reimport.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE OR REPLACE FUNCTION spot_name_text(tags jsonb) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT '|' || COALESCE(string_agg(lower(regexp_replace(t.value, '[^[:alnum:]]', '', 'g')), '|'
                                      ORDER BY t.key), '') || '|'
    FROM jsonb_each_text(tags) AS t(key, value)
    WHERE t.key IN ('name', 'alt_name', 'official_name', 'short_name', 'old_name', 'int_name', 'loc_name')
       OR t.key ~ '^name:[a-z]{2,3}([-_][A-Za-z0-9]+)?$'
$$;

CREATE OR REPLACE FUNCTION spot_ref_tokens(tags jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT array_agg(DISTINCT c.token ORDER BY c.token)
    FROM jsonb_each_text(tags) AS t(key, value),
         LATERAL regexp_split_to_table(t.value, ';') AS part(item),
         LATERAL (SELECT lower(regexp_replace(part.item, '[^[:alnum:]]', '', 'g')) AS token) AS c
    WHERE t.key IN ('ref', 'int_ref', 'nat_ref', 'reg_ref', 'official_ref') AND c.token <> ''
$$;

CREATE OR REPLACE FUNCTION spot_tag_tokens(tags jsonb) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(array_agg(DISTINCT t.key || chr(1) || item), ARRAY[]::text[])
    FROM jsonb_each_text(tags) AS t(key, value),
         LATERAL unnest(
             CASE WHEN strpos(t.value, ';') > 0
                  THEN ARRAY[lower(t.value)] || regexp_split_to_array(lower(t.value), '[[:space:]]*;[[:space:]]*')
                  ELSE ARRAY[lower(t.value)] END
         ) AS item
$$;

DO $migration$
DECLARE
    tbl text;
    name_key text;
    token_index text;
    -- the fingerprint of the function's source as it is now (the query API computes the same)
    stamp text := 'spot_tag_tokens ' || (SELECT md5(prosrc) FROM pg_proc
                                           WHERE proname = 'spot_tag_tokens' AND pronargs = 1
                                             AND pronamespace = 'public'::regnamespace LIMIT 1);
    names_stamp text := 'spot_name_text ' || (SELECT md5(prosrc) FROM pg_proc
                                                WHERE proname = 'spot_name_text' AND pronargs = 1
                                                  AND pronamespace = 'public'::regnamespace LIMIT 1);
    names_index text;
    refs_stamp text := 'spot_ref_tokens ' || (SELECT md5(prosrc) FROM pg_proc
                                                WHERE proname = 'spot_ref_tokens' AND pronargs = 1
                                                  AND pronamespace = 'public'::regnamespace LIMIT 1);
    refs_index text;
    -- the keys the NLP's name searches use ("~"), and the street
    name_keys text[] := ARRAY['name', 'brand', 'short_name', 'name:en', 'int_name', 'official_name', 'addr:street'];
BEGIN
    FOREACH tbl IN ARRAY ARRAY['nodes', 'ways', 'relations', 'planet'] LOOP
        IF to_regclass(format('public.%I', tbl)) IS NULL
           -- relkind r is a table, p a partitioned one: a view (or no table) is skipped.
           OR (SELECT relkind FROM pg_class WHERE oid = to_regclass(format('public.%I', tbl))) NOT IN ('r', 'p') THEN
            CONTINUE;
        END IF;
        token_index := tbl || '_tag_tokens_gin';
        IF to_regclass(format('public.%I', token_index)) IS NULL THEN
            EXECUTE format('CREATE INDEX %I ON public.%I USING gin (spot_tag_tokens(tags))', token_index, tbl);
        ELSIF obj_description(to_regclass(format('public.%I', token_index)), 'pg_class') IS DISTINCT FROM stamp THEN
            RAISE NOTICE '% was built by another version of spot_tag_tokens(): rebuilding it', token_index;
            EXECUTE format('REINDEX INDEX public.%I', token_index);
        END IF;
        EXECUTE format('COMMENT ON INDEX public.%I IS %L', token_index, stamp);
        FOREACH name_key IN ARRAY name_keys LOOP
            EXECUTE format(
                'CREATE INDEX IF NOT EXISTS %I ON public.%I USING gin '
                '((lower(regexp_replace(tags->>%L, %L, '''', ''g''))) gin_trgm_ops)',
                tbl || '_trgm_' || replace(replace(name_key, ':', '_'), '-', '_'), tbl, name_key, '[^[:alnum:]]');
        END LOOP;
        names_index := tbl || '_trgm_names';
        IF to_regclass(format('public.%I', names_index)) IS NULL THEN
            EXECUTE format('CREATE INDEX %I ON public.%I USING gin (spot_name_text(tags) gin_trgm_ops)',
                           names_index, tbl);
        ELSIF obj_description(to_regclass(format('public.%I', names_index)), 'pg_class') IS DISTINCT FROM names_stamp THEN
            RAISE NOTICE '% was built by another version of spot_name_text(): rebuilding it', names_index;
            EXECUTE format('REINDEX INDEX public.%I', names_index);
        END IF;
        EXECUTE format('COMMENT ON INDEX public.%I IS %L', names_index, names_stamp);
        refs_index := tbl || '_ref_tokens_gin';
        IF to_regclass(format('public.%I', refs_index)) IS NULL THEN
            EXECUTE format('CREATE INDEX %I ON public.%I USING gin (spot_ref_tokens(tags))', refs_index, tbl);
        ELSIF obj_description(to_regclass(format('public.%I', refs_index)), 'pg_class') IS DISTINCT FROM refs_stamp THEN
            RAISE NOTICE '% was built by another version of spot_ref_tokens(): rebuilding it', refs_index;
            EXECUTE format('REINDEX INDEX public.%I', refs_index);
        END IF;
        EXECUTE format('COMMENT ON INDEX public.%I IS %L', refs_index, refs_stamp);
        EXECUTE format('ANALYZE public.%I', tbl);
    END LOOP;
END
$migration$;

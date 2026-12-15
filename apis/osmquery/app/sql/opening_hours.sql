-- Is an object open at a day and a time? Reads the usual subset of OSM's opening_hours:
--   24/7 | rules separated by ";" | each rule: [days] [times | off | closed | 24/7]
--   days  = Mo-Fr, Sa,Su, Mo-We,Fr, PH (public holidays: a rule of PH alone is skipped, PH inside a list is
--           left out, since the holidays of a place are not known)
--   times = 08:00-12:00,14:00-18:00, also past midnight (22:00-02:00) and 24:00
-- A later rule replaces an earlier one for the days it names. A value that is not in this form (a comment
-- in quotes, "sunrise", months, weeks, "+") is never open: no answer is not a yes.
--   dow: 0 = Monday ... 6 = Sunday;  mins: minutes after midnight, or NULL for "at some time of that day".
-- Safe to run again. The query API runs it itself when the function is missing and its role may create it
-- (OPENING_HOURS=auto); a read-only role needs it run once, with: psql -f sql/opening_hours.sql
CREATE OR REPLACE FUNCTION spot_open_at(oh text, dow integer, mins integer)
RETURNS boolean
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
AS $function$
DECLARE
  day_re constant text := '(?:mo|tu|we|th|fr|sa|su|ph)';
  one_re constant text := '(?:[0-2]?[0-9]:[0-5][0-9]\s*-\s*[0-2]?[0-9]:[0-5][0-9])';
  rule_re constant text := '^\s*(' || day_re || '(?:\s*-\s*' || day_re || ')?(?:\s*,\s*' || day_re
                           || '(?:\s*-\s*' || day_re || ')?)*)?\s*(off|closed|24/7|' || one_re
                           || '(?:\s*,\s*' || one_re || ')*)?\s*$';
  names constant text[] := ARRAY['mo','tu','we','th','fr','sa','su'];
  rule text; m text[]; sel text; tm text; item text; parts text[]; rng text; hm text[];
  -- hit_t / hit_p: the rule names today / the day before; iv_t / iv_p: the time ranges
  -- of the last such rule (the day before matters for ranges that run past midnight).
  hit_t boolean; hit_p boolean; only_ph boolean; a integer; b integer;
  iv_t text := ''; iv_p text := ''; prev integer; s integer; e integer;
BEGIN
  IF oh IS NULL OR dow IS NULL OR length(oh) > 600 THEN RETURN FALSE; END IF;
  oh := btrim(oh);
  IF lower(oh) = '24/7' THEN RETURN TRUE; END IF;
  -- The day before: a range past midnight (22:00-02:00) is still open the next morning.
  prev := (dow + 6) % 7;
  FOREACH rule IN ARRAY string_to_array(oh, ';') LOOP
    rule := btrim(rule);
    CONTINUE WHEN rule = '';
    m := regexp_match(lower(rule), rule_re);
    IF m IS NULL THEN RETURN FALSE; END IF;
    sel := btrim(coalesce(m[1], ''));
    tm := btrim(coalesce(m[2], ''));
    IF sel = '' AND tm = '' THEN RETURN FALSE; END IF;
    IF sel = '' THEN
      hit_t := TRUE; hit_p := TRUE;
    ELSE
      hit_t := FALSE; hit_p := FALSE; only_ph := TRUE;
      FOREACH item IN ARRAY string_to_array(sel, ',') LOOP
        item := regexp_replace(item, '\s', '', 'g');
        CONTINUE WHEN item = 'ph';
        only_ph := FALSE;
        a := array_position(names, split_part(item, '-', 1)) - 1;
        b := CASE WHEN position('-' IN item) > 0 THEN array_position(names, split_part(item, '-', 2)) - 1 ELSE a END;
        IF a IS NULL OR b IS NULL OR a < 0 OR b < 0 THEN RETURN FALSE; END IF;
        IF a <= b THEN
          hit_t := hit_t OR (dow BETWEEN a AND b);
          hit_p := hit_p OR (prev BETWEEN a AND b);
        ELSE
          -- A range that wraps over the week end, such as Sa-Mo.
          hit_t := hit_t OR dow >= a OR dow <= b;
          hit_p := hit_p OR prev >= a OR prev <= b;
        END IF;
      END LOOP;
      CONTINUE WHEN only_ph;
    END IF;
    IF tm = '' OR tm = '24/7' THEN tm := '00:00-24:00';
    ELSIF tm IN ('off', 'closed') THEN tm := '';
    END IF;
    IF hit_t THEN iv_t := tm; END IF;
    IF hit_p THEN iv_p := tm; END IF;
  END LOOP;

  IF iv_t <> '' THEN
    FOREACH rng IN ARRAY string_to_array(iv_t, ',') LOOP
      hm := regexp_match(rng, '([0-9]{1,2}):([0-9]{2})\s*-\s*([0-9]{1,2}):([0-9]{2})');
      s := hm[1]::integer * 60 + hm[2]::integer; e := hm[3]::integer * 60 + hm[4]::integer;
      CONTINUE WHEN s = e;
      IF mins IS NULL THEN RETURN TRUE; END IF;
      IF s < e THEN
        IF mins >= s AND mins < e THEN RETURN TRUE; END IF;
      ELSIF mins >= s THEN
        RETURN TRUE;                       -- 22:00-02:00 is open from 22:00 to midnight today
      END IF;
    END LOOP;
  END IF;
  IF iv_p <> '' THEN                       -- and from midnight to 02:00 on the day after
    FOREACH rng IN ARRAY string_to_array(iv_p, ',') LOOP
      hm := regexp_match(rng, '([0-9]{1,2}):([0-9]{2})\s*-\s*([0-9]{1,2}):([0-9]{2})');
      s := hm[1]::integer * 60 + hm[2]::integer; e := hm[3]::integer * 60 + hm[4]::integer;
      IF s > e AND (mins IS NULL OR mins < e) THEN RETURN TRUE; END IF;
    END LOOP;
  END IF;
  RETURN FALSE;
END
$function$;

import os
import re
from psycopg2 import sql

from ..utils import LENGTH_KEYS, filter_value, is_any
from ..speed import name_index_ready, ref_index_ready, tag_tokens_ready
from ..opening_hours import KEY as OPENING_HOURS_KEY, always_open, open_at_sql, parse_need
from .construct_search_area import construct_search_area_filter

def construct_cte_where_clause(filters):
    """
    Constructs a SQL WHERE clause for filtering OSM features based on tag conditions
    and spatial intersection with the search area.

    Args:
        filters (list): A list of dictionaries representing filter conditions.
                        Each filter can use logical operators ("and", "or") or
                        direct key/operator/value conditions.

    Returns:
        psycopg2.sql.Composed: A composed SQL WHERE clause combining the search
        area filter and user-defined tag filters.

    Notes:
        - Always adds the search area filter of the current request, see
          `construct_search_area_filter`.
        - Returns an empty string if no filters are provided.
    """

    if not filters:
        return ""

    where_filters = [construct_filter(f) for f in filters]
    if tag_tokens_ready():
        # Every "=" a second time, from the GIN index on the tokens (`equal_value_sql`), as separate
        # conditions after the plain ones. Each token test says what its plain test says, so the
        # rows do not change; PostgreSQL runs the cheaper conditions first, so a plan that reads the
        # rows of the area first (it often thinks an area holds one row) runs the token function
        # (about 80 us a row) only on rows that already match, while a plan that starts from the
        # index never runs it on the rows it fetches.
        where_filters += [indexed for indexed, plain in
                          ((construct_filter(f, tokens=True), p) for f, p in zip(filters, where_filters))
                          if indexed != plain]
    where_filters.insert(0, construct_search_area_filter())

    return sql.SQL(" AND ").join(where_filters)


# What a "~" name test ignores, on both sides: everything but letters and digits, in any script
# (spaces, dots, hyphens, apostrophes), so "St. Peter" finds "St Peter". In PostgreSQL the class
# follows the database's character type, which must be a UTF-8 locale (en_US.utf8 in the
# PostGIS images): under "C", letters outside A-Z would be dropped as well.
IGNORED_IN_NAMES_SQL = "[^[:alnum:]]"


def sanitize_for_regex(value):
    """The value without the characters a "~" test ignores (`IGNORED_IN_NAMES_SQL`), in Python.

    Letters and digits of every script stay: "Café" stays "Café", "Кафе Москва" becomes
    "КафеМосква". It used to keep only A-Z and 0-9, so "Café" became "Caf" (and found "Cafe"),
    and a Cyrillic or Greek name became "", which matched every object with the key.

    Args:
        value (str or any): The string to clean. Non-string values are returned as-is.

    Returns:
        str or original type: The cleaned string or original input if not a string.
    """
    if isinstance(value, str):
        return "".join(character for character in value if character.isalnum())
    return value


# The keys a name test reads besides "name": other names of the same place, in the tags where
# OSM keeps them, and every "name:<language>" (name:de, name:en, name:mk ...), so a place whose "name" is
# in Cyrillic is found by its German or English name, and a bridge by its other name. They are read from
# `spot_name_text(tags)` (sql/speed.sql, one trigram index) and only for the key "name": "brand" and the
# street keep their own key.
NAME_KEY = "name"


def name_match_wide():
    """`NAME_MATCH` (default `auto`): `plain` tests the key alone and takes the value as written, as
    before the wide match; otherwise a "*" at the end or start of the value and the German spellings count
    (`wide` also always reads the other name keys, `auto` only when the database has the index)."""
    return os.getenv("NAME_MATCH", "auto").strip().lower() not in ("plain", "off", "false", "0", "no")


def split_wildcards(value):
    """(mode, text) of a text value: "Ma*" starts with Ma, "*bahnhof" ends with bahnhof, "*Ma*" and
    "Ma" contain it. Only a "*" at the very start or end counts (a "*" inside a value is ignored like
    any mark); a value with nothing but marks is looked for as written, "*" included."""
    text = str(value).strip()
    core = text.strip("*").strip()
    if not sanitize_for_regex(core):
        return "contains", text
    # "starts" is a "*" at the end ("Ma*" starts with Ma), "ends" one at the start.
    starts, ends = text.endswith("*"), text.startswith("*")
    if starts and not ends:
        return "starts", core
    if ends and not starts:
        return "ends", core
    return "contains", core


# German spellings that are one name: ä/ae, ö/oe, ü/ue, ß/ss ("Muenchen", "Strasse", "Kennedybruecke").
_UMLAUTS = (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"))


def spelling_variants(text):
    """The cleaned, lower-case text as written and in the two German spellings (umlauts as letters,
    umlauts as digraphs), without duplicates; the written one first."""
    lowered = text.lower()
    letters, digraphs = lowered, lowered
    for umlaut, pair in _UMLAUTS:
        letters = letters.replace(pair, umlaut)
        digraphs = digraphs.replace(umlaut, pair)
    return list(dict.fromkeys([lowered, letters, digraphs]))


def _cleaned_sql(expression):
    return sql.SQL("lower(regexp_replace({expression}, {ignored}, '', 'g'))").format(
        expression=expression, ignored=sql.Literal(IGNORED_IN_NAMES_SQL))


def contains_text_sql(key, value):
    """The tag contains the value, in any case, ignoring what is not a letter or digit.

    A plain substring test (`strpos`), so the value is never read as a regular expression. A
    value with no letter or digit at all ("&") is looked for as written, in any case, instead
    of becoming an empty pattern that every tag contains.

    `NAME_MATCH` (`auto` by default): a "*" at the end of the value ("Ma*") means "starts with",
    at the start ("*bahnhof") "ends with"; the German spellings (ae/ä, oe/ö, ue/ü, ss/ß) are one
    name; and a test on "name" also reads, when the database has the index of sql/speed.sql,
    `alt_name`, `official_name`, `short_name`, `old_name`,
    `int_name`, `loc_name` and every `name:*`.
    """
    text = str(value)
    as_written = sql.SQL("COALESCE(strpos(lower(tags->>{key}), lower({value})) > 0, FALSE)").format(
        key=sql.Literal(key), value=sql.Literal(text)
    )
    wide = name_match_wide()
    mode, core = split_wildcards(text) if wide else ("contains", text)
    cleaned_core = sanitize_for_regex(core)
    if not cleaned_core:
        return as_written
    # both sides cleaned by the same SQL class, so a letter PostgreSQL and Python classify
    # differently (a combining mark) is dropped or kept on both; a value PostgreSQL cleans to
    # nothing ("½", which Python counts as a digit) is looked for as written, never as ''
    cleaned = _cleaned_sql(sql.Literal(core))
    # LIKE on the cleaned text, not strpos: the same test (the cleaned value holds letters and digits
    # only, so no "%" or "_" in it is a wildcard), and the form a pg_trgm index on the same
    # expression answers (sql/speed.sql of the import repository). A missing tag gives NULL, which a
    # WHERE reads as "no", so there is no COALESCE: it would hide the expression from the index.
    if not wide:
        return sql.SQL(
            "(CASE WHEN {cleaned} = '' THEN {as_written} ELSE"
            " {tag} LIKE '%' || {cleaned} || '%' END)"
        ).format(cleaned=cleaned, as_written=as_written,
                 tag=_cleaned_sql(sql.SQL("tags->>{}").format(sql.Literal(key))))
    spellings = spelling_variants(cleaned_core)
    all_names = key == NAME_KEY and name_index_ready()
    if all_names:
        # "|alt|name|name:de|" (spot_name_text): a "|" stands for the start and the end of a name
        tag = sql.SQL("spot_name_text(tags)")
        patterns = {"contains": "%{}%", "starts": "%|{}%", "ends": "%{}|%"}
    else:
        tag = _cleaned_sql(sql.SQL("tags->>{}").format(sql.Literal(key)))
        patterns = {"contains": "%{}%", "starts": "{}%", "ends": "%{}"}
    tests = [sql.SQL("{tag} LIKE {pattern}").format(tag=tag, pattern=sql.Literal(patterns[mode].format(variant)))
             for variant in spellings]
    if key == NAME_KEY and mode == "contains" and any(c.isdigit() for c in cleaned_core) and ref_index_ready():
        # A road or line number ("A 555", "L124", "66") is in `ref` (and int_ref, nat_ref, reg_ref,
        # official_ref), not in the name: a whole item of a ";" list, spaces, hyphens and case ignored
        # (sql/speed.sql); never part of one ("106" does not find "1067")
        tests.append(sql.SQL("spot_ref_tokens(tags) @> ARRAY[{cleaned}]").format(cleaned=cleaned))
    # a value PostgreSQL cleans to nothing ("½") is looked for as written, as before
    return sql.SQL("(CASE WHEN {cleaned} = '' THEN {as_written} ELSE ({tests}) END)").format(
        cleaned=cleaned, as_written=as_written, tests=sql.SQL(" OR ").join(tests))


# A number as a tag may hold it: a sign, digits with "," and "." marks ("1,000", "1.000,5", "-2,5"), or
# ".5". Which mark is the decimal one is decided by `number_text_sql`, by the rules of `parse_length`.
TAG_NUMBER = "[-+\u2212]?[[:space:]]*(?:[0-9]+(?:[.,][0-9]+)*|[.,][0-9]+)"

# The number's text without its sign, as `_read_number` in lib/utils.py reads it: (pattern, marks
# to drop, decimal comma), in this order. Anything else is NULL (never a match).
NUMBER_FORMS = [
    ("^[0-9]+$", "", False),                                   # 12
    ("^[0-9]{1,3}([.][0-9]{3})+,[0-9]+$", ".", True),          # 1.000,5: both marks, the last decimal
    ("^[0-9]{1,3}(,[0-9]{3})+[.][0-9]+$", ",", False),         # 1,000.5
    ("^([1-9][0-9]{0,2}|0[0-9]{1,2})(,[0-9]{3})+$", ",", False),  # 1,000 and 12,345,678, not 0,500
    ("^[0-9]*,[0-9]+$", "", True),                             # 1,5 and 0,500: a decimal comma
    ("^[0-9]*[.][0-9]+$", "", False),                          # 1.5 and 1.000: a single dot
    ("^([1-9][0-9]{0,2}|0[0-9]{1,2})([.][0-9]{3}){2,}$", ".", False),  # 1.000.000
]


def number_text_sql(text):
    """The number in `text` (SQL text such as "-1,000" or "2.5"), by the rules of `parse_length`.

    "1,000" is 1000 and "1,5" is 1.5, as in a value; a tag "1,000" used to read as 1.0. NULL when
    the text is not one number ("1,5,6", "1.2.3").
    """
    sign = sql.SQL("CASE WHEN {text} ~ {minus} THEN -1 ELSE 1 END").format(
        text=text, minus=sql.Literal("^[-\u2212]"))
    digits = sql.SQL("regexp_replace({text}, {prefix}, '')").format(
        text=text, prefix=sql.Literal("^[-+\u2212][[:space:]]*"))
    branches = []
    for pattern, drop, decimal_comma in NUMBER_FORMS:
        value = digits
        if drop:
            value = sql.SQL("replace({value}, {mark}, '')").format(value=value, mark=sql.Literal(drop))
        if decimal_comma:
            value = sql.SQL("replace({value}, ',', '.')").format(value=value)
        branches.append(sql.SQL("WHEN {digits} ~ {pattern} THEN ({value})::float").format(
            digits=digits, pattern=sql.Literal(pattern), value=value))
    return sql.SQL("({sign} * (CASE {branches} END))").format(sign=sign, branches=sql.SQL(" ").join(branches))


# How a length tag (height, width, length, ele, ...) is read in metres: a number with or without "m", or
# with "km", "ft"/"'" or feet and inches (6'5"), the forms the OSM wiki lists. Anything else
# gives NULL, which never matches.
# Each: unit words as a regex, metres per unit, case-insensitive match; a number with no
# unit counts as metres (the "?" added in `length_tag_sql`).
LENGTH_TAG_UNITS = [
    ("m|meters?|metres?", 1, "~*"),
    ("km|kilometers?|kilometres?", 1000, "~*"),
    ("ft|feet|foot|'", 0.3048, "~*"),
]

# Two lengths are equal when they differ by less than a millimetre (10 ft = 3.048 m).
LENGTH_TOLERANCE = 0.001


def length_tag_sql(key):
    """The tag's value in metres, as SQL (NULL when the tag holds no length)."""
    tag = sql.SQL("(tags->>{key})").format(key=sql.Literal(key))
    number = number_text_sql(sql.SQL("substring({tag} from {pattern})").format(
        tag=tag, pattern=sql.Literal(f"^[[:space:]]*({TAG_NUMBER})")
    ))
    branches = [
        sql.SQL("WHEN {tag} {match} {pattern} THEN {number} * {factor}").format(
            tag=tag,
            match=sql.SQL(match),
            pattern=sql.Literal(f"^[[:space:]]*{TAG_NUMBER}[[:space:]]*({units})" + ("?" if factor == 1 else "")
                                + "[[:space:]]*$"),
            number=number,
            factor=sql.Literal(factor),
        )
        for units, factor, match in LENGTH_TAG_UNITS
    ]
    branches.append(
        sql.SQL(
            "WHEN {tag} ~ {pattern} THEN substring({tag} from {feet})::float * 0.3048"
            " + substring({tag} from {inches})::float * 0.0254"
        ).format(
            tag=tag,
            pattern=sql.Literal("^[[:space:]]*[0-9]+'[[:space:]]*[0-9]+([.][0-9]+)?\"[[:space:]]*$"),
            feet=sql.Literal("^[[:space:]]*([0-9]+)"),
            inches=sql.Literal("'[[:space:]]*([0-9]+(?:[.][0-9]+)?)\""),
        )
    )
    return sql.SQL("(CASE {branches} END)").format(branches=sql.SQL(" ").join(branches))


def number_tag_sql(key):
    """The tag's value as a number, as SQL (NULL unless the tag is a plain number like -1, 2,5 or 1,000)."""
    tag = sql.SQL("(tags->>{key})").format(key=sql.Literal(key))
    return sql.SQL("(CASE WHEN {tag} ~ {pattern} THEN {number} END)").format(
        tag=tag,
        pattern=sql.Literal(f"^[[:space:]]*{TAG_NUMBER}[[:space:]]*$"),
        number=number_text_sql(sql.SQL("trim({tag})").format(tag=tag)),
    )


def equal_value_sql(key, value, tokens=False):
    """The tag equals the value, in any case, or one of the values of a ";" list equals it.

    OSM writes several values of one key with ";" ("cuisine=italian;pizza"), so a restaurant
    with "italian;pizza" is an Italian restaurant; and "=" used to be case-sensitive, so
    "cuisine=Italian" was not "italian". Spaces around a ";" do not count.

    With `tokens`, the same test as a condition the GIN index on `spot_tag_tokens(tags)` answers.
    """
    # lowered by PostgreSQL like the tag: Python folds "İ" and a final "Σ" differently
    wanted = sql.SQL("lower({value})").format(value=sql.Literal(str(value)))
    if tokens:
        # the same test from the GIN index on the tokens (sql/speed.sql): every tag as lower-case
        # "key<chr(1)>value", and every item of a ";" list as well
        return sql.SQL("spot_tag_tokens(tags) @> ARRAY[{key} || chr(1) || {wanted}]").format(
            key=sql.Literal(key), wanted=wanted)
    tag = sql.SQL("lower(tags->>{key})").format(key=sql.Literal(key))
    return sql.SQL(
        "({tag} = {wanted} OR (strpos({tag}, ';') > 0 AND {wanted} = ANY("
        "regexp_split_to_array({tag}, {separator}))))"
    ).format(tag=tag, wanted=wanted, separator=sql.Literal("[[:space:]]*;[[:space:]]*"))


def construct_filter(filter, tokens=False):
    """
    Recursively constructs a SQL condition from a filter dictionary.

    Supports:
      - Logical combinations with "and"/"or".
      - Basic key/operator/value filters.
      - Special handling for numeric comparisons and regex matches.

    Args:
        filter (dict): A filter clause. Can be a logical group (with "and"/"or") or
                       a leaf filter with "key", "operator", and "value".

    Returns:
        psycopg2.sql.Composed: A SQL expression representing the filter clause.

    Notes:
        - Converts distance units for numeric comparisons involving tags like "height"
          (`filter_value`, which raises SpotQueryError for a value it cannot convert).
        - Translates `***any***` (in any case) to `tags ? key` (tag presence), before any conversion.
        - "=" on any other key compares in any case and matches one value of a ";" list
          (`equal_value_sql`; with `tokens` from the token index, see `construct_cte_where_clause`).
        - `opening_hours` with a need ("open now", "open Sunday 14:30", `lib/opening_hours.py`) is read by the
          SQL function `spot_open_at`; any other value is the equality below.
        - A length key (height, width, length) with "=" or "~" compares the tag's value in
          metres (`length_tag_sql`) with the value in metres, within a millimetre.
        - "<" and ">" compare the tag in metres for a length key, as a plain number
          (`number_tag_sql`) for any other key; a tag that cannot be read never matches.
        - "~" is "contains", in any case, letters and digits of any script only
          (`contains_text_sql`); the value is never a regular expression.
        - Supports numeric filtering with type casting.
    """
    if "and" in filter:
        return sql.SQL("({})").format(
            sql.SQL(" AND ").join([construct_filter(f, tokens) for f in filter["and"]])
        )

    if "or" in filter:
        return sql.SQL("({})").format(
            sql.SQL(" OR ").join([construct_filter(f, tokens) for f in filter["or"]])
        )

    key = filter.get("key", "key")
    operator = filter.get("operator", "operator")
    value = filter_value(filter)

    if is_any(value):
        return sql.SQL("tags ? {key}").format(key=sql.Literal(key))

    if key == OPENING_HOURS_KEY and operator in ("=", "~"):
        # "open now", "open Sunday 14:30": read by spot_open_at; any other value stays an equality
        if always_open(value):
            return equal_value_sql(key, "24/7", tokens)
        need = parse_need(value)
        if need is not None:
            return open_at_sql(need)

    if key in LENGTH_KEYS and operator in ("=", "~"):
        # a length equals the value in metres, whatever unit the tag uses: "=" used to compare
        # the text ("10" with "10.0", never equal) and "~" the digits ("2" matched 20 and 120)
        return sql.SQL("COALESCE(ABS({measured} - {value}) < {tolerance}, FALSE)").format(
            measured=length_tag_sql(key),
            value=sql.Literal(float(value)),
            tolerance=sql.Literal(LENGTH_TOLERANCE),
        )

    if operator == "~":
        sql_template = contains_text_sql(key, value)

    elif operator in [">", "<"]:
        # a length key compares in metres, whatever unit the tag uses; any other key compares
        # plain numbers. Before, a tag with a unit ("30 m") or a sign ("-1") never matched.
        measured = length_tag_sql(key) if key in LENGTH_KEYS else number_tag_sql(key)
        sql_template = sql.SQL("COALESCE({measured} {operator} {value}, FALSE)").format(
            measured=measured,
            operator=sql.SQL(operator),
            value=sql.Literal(float(value)),
        )

    else:
        sql_template = equal_value_sql(key, value, tokens)

    return sql_template

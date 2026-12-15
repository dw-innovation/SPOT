"""The settings of the speed work and the check that the database has its indexes.

`TAG_TOKENS` (default `auto`): "=" on an ordinary key is answered from the GIN index on
`spot_tag_tokens(tags)` that `sql/speed.sql` of the import repository creates, instead of reading
`tags->>key` of every row. `auto` uses it when every table the view reads has that index (checked
in the database, remembered for `SPEED_CHECK_SECONDS`, default 30, so an import or a migration is
noticed), `on` always (the migration must have run), `off` never (today's SQL). The answers are
the same either way; only the time differs. `auto` also refuses an index that is stale: `sql/speed.sql`
stamps each token index with a fingerprint of `spot_tag_tokens`'s source, and an index without the
current stamp (the function's body changed since it was built, or it is older than the stamp) would
miss rows, so "=" is read the plain way, with a warning, until `speed.sql` has run again (it rebuilds it).

`TEMP_TABLES` (default `on`): the objects of a node that takes part in a relation are put in an
indexed temporary table before the join (`lib/constructor.py`), so the join probes an index instead
of comparing every pair. `off` keeps the single query. A read replica (`pg_is_in_recovery()`) or a
role without the TEMP privilege cannot make them: that is checked (remembered for `SPEED_CHECK_SECONDS`)
and the single query is used, and a search whose `CREATE TEMP TABLE` is refused anyway is run again once
as the single query (`app.py`), never a 500.
"""

import logging
import os
import threading
import time

from psycopg2 import sql

log = logging.getLogger(__name__)
_lock = threading.Lock()
# Remembered database checks (token index, temporary tables, name index, ref index):
# `value` holds until the time.monotonic() deadline `until`.
_remembered = {"until": 0.0, "value": False, "warned": False}
_temp = {"until": 0.0, "value": True}
_names = {"until": 0.0, "value": False}
_refs = {"until": 0.0, "value": False}


def setting(name: str, default: str) -> str:
    return os.getenv(name, default).strip().lower()


# Whether this connection may make temporary tables: not a read replica, and the TEMP privilege
CAN_TEMP_SQL = "SELECT NOT pg_is_in_recovery() AND has_database_privilege(current_database(), 'TEMP')"


def temp_tables_enabled(connection=None) -> bool:
    """True when searches with a relation may use temporary tables: `TEMP_TABLES` is not off, and
    the database allows them (checked, remembered for `SPEED_CHECK_SECONDS`). When the check itself
    cannot run, the answer is yes and a refused `CREATE TEMP TABLE` is caught by the route."""
    if setting("TEMP_TABLES", "on") in ("off", "false", "0", "no"):
        return False
    now = time.monotonic()
    with _lock:
        if now < _temp["until"]:
            return _temp["value"]
    value = True
    try:
        if connection is None:
            from .database import get_db
            connection = get_db()
        with connection.cursor() as cursor:
            cursor.execute(CAN_TEMP_SQL)
            value = bool(cursor.fetchone()[0])
        connection.rollback()
    except Exception:
        try:
            connection.rollback()
        except Exception:
            pass
        return True
    if not value:
        log.warning("temporary tables are not possible here (a read replica, or no TEMP privilege): "
                    "searches with a relation run as one query")
    remember_temp(value)
    return value


def remember_temp(value: bool) -> None:
    """Remember for `SPEED_CHECK_SECONDS` that temporary tables work (True) or do not (False)."""
    with _lock:
        _temp["until"] = time.monotonic() + float(os.getenv("SPEED_CHECK_SECONDS", "30"))
        _temp["value"] = value


# The tables the view reads (or the table itself): whether each has an index on the tokens, and whether
# that index carries the stamp of the function's current source (sql/speed.sql, "spot_tag_tokens <md5>")
TOKEN_INDEXES_SQL = sql.SQL(
    """
    WITH fn AS (
        SELECT {function} || ' ' || md5(prosrc) AS stamp FROM pg_proc
        WHERE proname = {function} AND pronargs = 1 AND pronamespace = 'public'::regnamespace LIMIT 1
    ),
    tables AS (
        SELECT c.oid FROM pg_class c WHERE c.oid = {view}::regclass AND c.relkind IN ('r', 'p')
        UNION
        SELECT d.refobjid FROM pg_rewrite r
        JOIN pg_depend d ON d.objid = r.oid AND d.classid = 'pg_rewrite'::regclass
        JOIN pg_class base ON base.oid = d.refobjid AND base.relkind IN ('r', 'p')
        WHERE r.ev_class = {view}::regclass AND d.refobjid <> r.ev_class
    )
    SELECT COALESCE(bool_and(EXISTS (
               SELECT 1 FROM pg_index i
               WHERE i.indrelid = t.oid AND i.indisvalid AND pg_get_indexdef(i.indexrelid) LIKE {pattern}
           )), FALSE),
           COALESCE(bool_and(EXISTS (
               SELECT 1 FROM pg_index i
               WHERE i.indrelid = t.oid AND i.indisvalid AND pg_get_indexdef(i.indexrelid) LIKE {pattern}
                 AND obj_description(i.indexrelid, 'pg_class') = (SELECT stamp FROM fn)
           )), FALSE)
    FROM tables t(oid)
    """
)


def tag_tokens_ready(connection=None) -> bool:
    """True when "=" may read the token index (`TAG_TOKENS`, see the module's text)."""
    return _index_ready("spot_tag_tokens", _remembered, setting("TAG_TOKENS", "auto"), connection)


def name_index_ready(connection=None) -> bool:
    """True when a name test may read `spot_name_text(tags)`: `NAME_MATCH=wide` says yes, `plain`
    no, `auto` (the default) yes when every table the view reads has the trigram index on that function
    and it carries the stamp of the function's current source (`sql/speed.sql`); checked in the database
    and remembered for `SPEED_CHECK_SECONDS`, like the token index. A database without it: the name test
    reads the key `name` alone (no scan of every row's other names)."""
    return _index_ready("spot_name_text", _names, _name_match(), connection)


def ref_index_ready(connection=None) -> bool:
    """True when a name test may also read `spot_ref_tokens(tags)` (road and line numbers in `ref`),
    by the same rules and the same setting `NAME_MATCH` as `name_index_ready`. Without the index (an older
    `speed.sql`) the numbers are not read: a scan of every row's `ref` would be slow."""
    return _index_ready("spot_ref_tokens", _refs, _name_match(), connection)


def _name_match() -> str:
    mode = setting("NAME_MATCH", "auto")
    # The setting says plain/wide, the checks say off/on; "auto" and others pass through.
    return {"plain": "off", "wide": "on"}.get(mode, mode)


def _index_ready(function: str, state: dict, mode: str, connection=None) -> bool:
    if mode in ("off", "false", "0", "no"):
        return False
    if mode in ("on", "true", "1", "yes"):
        return True
    now = time.monotonic()
    with _lock:
        if now < state["until"]:
            return state["value"]
    value = False
    try:
        if connection is None:
            from .database import get_db
            connection = get_db()
        with connection.cursor() as cursor:
            cursor.execute(TOKEN_INDEXES_SQL.format(
                view=sql.Literal(os.getenv("TABLE_VIEW")), function=sql.Literal(function),
                pattern=sql.Literal(f"%{function}%")))
            has_index, current = (bool(v) for v in cursor.fetchone())
        connection.rollback()
        value = has_index and current
        if has_index and not current and state.get("warned") is False:
            # a stale token index would drop rows silently: not used until speed.sql has rebuilt it
            state["warned"] = True
            log.warning("the token index does not carry the stamp of spot_tag_tokens()'s current source (the "
                        "function changed, or the index is older than the stamp): \"=\" is read without it "
                        "until sql/speed.sql has run again (it rebuilds the index)")
    except Exception:
        try:
            connection.rollback()
        except Exception:
            pass
        return False
    with _lock:
        state["until"] = now + float(os.getenv("SPEED_CHECK_SECONDS", "30"))
        state["value"] = value
    return value


def forget() -> None:
    """Forget the remembered checks (tests, and a migration run while the service is up)."""
    with _lock:
        _remembered["until"] = 0.0
        _remembered["warned"] = False
        _temp["until"] = 0.0
        _names["until"] = 0.0
        _refs["until"] = 0.0

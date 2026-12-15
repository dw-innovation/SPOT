import copy
import os
import sys
import threading
import time
from datetime import datetime
from flask import Flask, request, jsonify, g
from flask_cors import CORS
from jsonschema import exceptions
from werkzeug.exceptions import HTTPException
import psycopg2
import psycopg2.errors
from psycopg2 import DatabaseError, ProgrammingError, InterfaceError, OperationalError
from psycopg2.extensions import QueryCanceledError
from psycopg2.pool import PoolError
from lib.ctes.construct_search_area import (
    AreaInvalidError,
)
from lib.utils import (
    get_spots,
    set_area,
    results_to_geojson,
    check_area_surface,
    validate_spot_query,
    clean_spot_query,
    response_area,
    unwrap_area_feature,
    check_area_resolved,
)
from lib.database import initialize_connection_pool, get_db, close_db
from lib.opening_hours import ensure_function as ensure_opening_hours
from lib import area_kinds
from lib.imr_schema import check_draft, check_resolved, error_message
import lib.constructor as constructor
from lib.speed import remember_temp, temp_tables_enabled
from lib.construct_relations import get_max_nodes_per_set
from collections import Counter
from lib.timer import Timer
from flask_compress import Compress
from dotenv import load_dotenv
import service_auth

load_dotenv()

# The names this service used before the service token: JWT_SECRET is the secret,
# AUTH_ENABLED=false switches the check off. The check is on unless SERVICE_AUTH or AUTH_ENABLED
# say off (it was off by default).
if os.getenv("JWT_SECRET") and not os.getenv("SERVICE_TOKEN_SECRET"):
    os.environ["SERVICE_TOKEN_SECRET"] = os.environ["JWT_SECRET"]
if os.getenv("AUTH_ENABLED", "").strip().lower() in ("false", "0", "no", "off") and not os.getenv("SERVICE_AUTH"):
    os.environ["SERVICE_AUTH"] = "off"

def check_env_vars():
    """
    Ensure all required environment variables are present.

    Raises:
        EnvironmentError: If one or more required variables are missing.

    Required vars:
        DATABASE_NAME, DATABASE_USER, DATABASE_PASSWORD, DATABASE_HOST, DATABASE_PORT,
        TABLE_VIEW, TIMEOUT; and, unless SERVICE_AUTH=off, SERVICE_TOKEN_SECRET (the old name
        JWT_SECRET is read when it is unset)
    """
    required_vars = [
        "DATABASE_NAME",
        "DATABASE_USER",
        "DATABASE_PASSWORD",
        "DATABASE_HOST",
        "DATABASE_PORT",
        "TABLE_VIEW",
        "TIMEOUT"
    ]
    missing_vars = [var for var in required_vars if os.getenv(var) is None]
    if missing_vars:
        raise EnvironmentError(f"Missing required environment variables: {', '.join(missing_vars)}")

check_env_vars()
if service_auth.startup_problem():
    raise EnvironmentError(service_auth.startup_problem())

environment = os.getenv("ENVIRONMENT") or "production"

compress = Compress()
app = Flask(__name__)
compress.init_app(app)
CORS(app)

DATABASE = {
    "name": os.getenv("DATABASE_NAME"),
    "user": os.getenv("DATABASE_USER"),
    "password": os.getenv("DATABASE_PASSWORD"),
    "host": os.getenv("DATABASE_HOST"),
    "port": os.getenv("DATABASE_PORT"),
}

_pool_lock = threading.Lock()
_pool_ready = False

@app.before_request
def check_service_token():
    """Every route but /health needs the service token: `Authorization: Bearer <token>`
    signed with SERVICE_TOKEN_SECRET (see service_auth.py). A monitor token (scope "monitor") is
    read-only, and every route here only reads. The caller's name is `g.caller`.

    Returns:
        flask.Response | None: 401 response on failure; None to continue on success.
    """
    if request.endpoint in ("static", "health"):
        return None
    try:
        g.caller = service_auth.authorize(request.headers)["sub"]
    except service_auth.ServiceTokenError as exc:
        return jsonify({"status": "error", "errorType": "unauthenticated",
                        "message": f"unauthenticated: {exc}"}), 401
    return None

# Registered after check_service_token, so a caller without a token never makes the service
# connect to the database.
@app.before_request
def setup():
    """
    Initialize the database connection pool once, before the first request.

    Replaces Flask's removed `before_first_request` hook (gone in Flask 2.3+). A failed start is
    tried again on the next request; for /health it is not an error of the route: it answers 503
    and names it.
    """
    global _pool_ready
    if _pool_ready:
        return
    with _pool_lock:
        if not _pool_ready:
            try:
                initialize_connection_pool(DATABASE)
            except Exception as exc:  # noqa: BLE001 - /health reports it, other routes raise it
                if request.endpoint == "health":
                    g.pool_error = exc
                    return
                raise
            _pool_ready = True

@app.teardown_appcontext
def teardown(e=None):
    """
    Close/return database connections at the end of the app context.

    Args:
        e (Exception | None): Optional teardown exception provided by Flask.
    """
    close_db(e)

HEALTH_TIMEOUT = float(os.getenv("HEALTH_TIMEOUT_SECONDS", "5"))


@app.errorhandler(HTTPException)
def http_error(error):
    """Errors Flask raises itself (unknown route, wrong method, a body that is not JSON) as JSON,
    like every other answer of this API, instead of an HTML page."""
    return (
        jsonify(
            {
                "status": "error",
                "errorType": type(error).__name__[:1].lower() + type(error).__name__[1:],
                "message": error.description,
            }
        ),
        error.code,
    )


@app.errorhandler(Exception)
def internal_error(error):
    """Anything a route did not expect is a bug: logged with its traceback, answered as a JSON
    500 that says so, without internals. Expected failures (a bad query, a bad area, a timeout,
    the database) are answered by the routes themselves."""
    app.logger.exception("Unexpected error on %s", request.path)
    return (
        jsonify(
            {
                "status": "error",
                "errorType": "internalError",
                "message": "internalError: the query API failed on this request; the error is logged",
            }
        ),
        500,
    )


def database_unreachable(error) -> bool:
    """Whether the database could not be reached or went away (a connection error, a pool that
    cannot give a connection), as opposed to a query it refused. The first is the service being
    unavailable (503), the second a bug or a bad query of ours (500)."""
    # A timeout is an OperationalError too, but then the database did answer.
    return isinstance(error, (OperationalError, InterfaceError, PoolError)) and not isinstance(
        error, QueryCanceledError)


def area_too_large_fields(error) -> dict:
    """What a 422 `areaExceedsLimit` after counting adds: the reason in words (`detail`),
    the objects counted per node (`counts`, each cut at AREA_COUNT_LIMIT + 1) and the area's size
    (`areaKm2`). The message stays "areaExceedsLimit", the key clients know."""
    reason = error.args[0] if error.args else None
    if not isinstance(reason, area_kinds.AreaTooLarge):
        return {}
    return {"detail": reason.detail, "counts": reason.counts,
            **({"areaKm2": round(reason.area_km2, 1)} if reason.area_km2 is not None else {})}


def database_error(timing=None, error=None):
    """A database failure as a JSON answer that says what kind it is and nothing more: the text of
    a PostgreSQL error holds the SQL, table and column names and sometimes values. The
    error and its traceback are in the log. A database that cannot be reached is a 503
    `databaseUnavailable` (it was a 500, which looked like a bug of this API); a query it
    refused is a 500 `databaseError`."""
    app.logger.exception("Database error on %s", request.path)
    unreachable = database_unreachable(error or sys.exc_info()[1])
    body = {
        "status": "error",
        "errorType": "databaseUnavailable" if unreachable else "databaseError",
        "message": ("databaseUnavailable: the database does not answer; try again shortly"
                    if unreachable else
                    "databaseError: the database failed on this request; the error is logged"),
    }
    if timing is not None:
        body["timing"] = timing
    return jsonify(body), 503 if unreachable else 500


@app.errorhandler(OperationalError)
@app.errorhandler(InterfaceError)
@app.errorhandler(PoolError)
def database_unreachable_handler(error):
    """A connection that cannot be made outside a route's own handler (the pool's start, a
    connection taken before the query)."""
    return database_error(error=error)


@app.route("/health", methods=["GET"])
def health():
    """
    Report whether this service can actually run a query.

    Reachable without a token even when AUTH_ENABLED is set, so an uptime
    checker does not need credentials. It exposes no data beyond the state of
    the service's own dependencies.

    Returns:
        flask.Response: 200 while PostgreSQL answers, 503 otherwise. The body
        names each dependency with its latency, so an alert can say what broke
        rather than only that something did.
    """
    started = time.monotonic()

    try:
        if "pool_error" in g:
            raise g.pool_error
        connection = get_db()
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL statement_timeout = {int(HEALTH_TIMEOUT * 1000)}")
            cursor.execute("SELECT 1")
            cursor.fetchone()
        database = {"ok": True, "detail": "SELECT 1 ok"}
    except Exception as exc:
        database = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}

    database["latencyMs"] = int((time.monotonic() - started) * 1000)
    database["critical"] = True

    return (
        jsonify(
            {
                "status": "ok" if database["ok"] else "degraded",
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "durationMs": database["latencyMs"],
                "checks": {"database": database},
            }
        ),
        200 if database["ok"] else 503,
    )


@app.route("/validate-spot-query", methods=["POST"])
def validate_spot_query_route():
    """
    Validate a spot query JSON payload against the JSON Schema and custom rules.

    Expects:
        JSON body matching the draft form of ./schemas/imr.v2.json (the area may still be a
        name, or a bbox area without its box) plus extra semantic checks applied by
        `validate_spot_query`.

    Returns:
        (flask.Response, int): 200 with {"status":"success"} on success;
        400 with {"status":"error","errorType":"spot_queryInvalid","message": "..."} on failure.
    """
    data = unwrap_area_feature(request.json)

    try:
        check_draft(data)
        validate_spot_query(data)

        return jsonify({"status": "success"}), 200
    except (exceptions.ValidationError, ValueError) as e:
        return (
            jsonify(
                {"status": "error", "errorType": "spot_queryInvalid", "message": error_message(e)}
            ),
            400,
        )

@app.route("/get-pg-query", methods=["POST"])
def get_spot_query_route():
    """
    Build and return the generated PostgreSQL query for a valid spot query.

    Process:
        1) Validate input JSON (the resolved form of schemas/imr.v2.json + custom checks).
        2) Clean the spot query.
        3) Set/derive the search area in Flask `g`.
        4) Construct the SQL using `constructor.construct_query_from_graph`.
        5) Return the SQL string (cursor.as_string).

    Returns:
        str | flask.Response: SQL query string on success; JSON error response otherwise.

    Errors:
        400 (spot_queryInvalid): The schema or the checks of `validate_spot_query` failed,
            including a value the query cannot convert ("invalidDistance: ...").
        400 (spot_queryInvalid) "areaNotResolved: ...": an area by name without its outline, a
            bbox area without its box (`check_area_resolved`).
        422 (areaInvalid): When the area is invalid.
        400 (valueError): A value error while building the query.
        500: Database-related exceptions (InterfaceError, ProgrammingError, DatabaseError,
            OperationalError); anything else is a JSON 500 "internalError" (`internal_error`).
    """
    data = unwrap_area_feature(request.json)
    db = get_db()
    cursor = db.cursor(cursor_factory=psycopg2.extras.DictCursor)

    try:
        check_area_resolved(data)
        check_resolved(data)
        validate_spot_query(data)
    except (exceptions.ValidationError, ValueError) as e:
        return (
            jsonify(
                {"status": "error", "errorType": "spot_queryInvalid", "message": error_message(e)}
            ),
            400,
        )

    try:
        cleaned_spot_query = clean_spot_query(data)
        set_area(cleaned_spot_query)
        check_area_surface(db, cleaned_spot_query)
        ensure_opening_hours(db, cleaned_spot_query)
        query = constructor.construct_query_from_graph(cleaned_spot_query)

        return query.as_string(cursor)

    except AreaInvalidError as e:
        response = {
            "status": "error",
            "errorType": "areaInvalid",
            "message": str(e),
            **area_too_large_fields(e),
        }

        return jsonify(response), 422

    except ValueError as e:
        response = {
            "status": "error",
            "errorType": "valueError",
            "message": str(e),
        }

        return jsonify(response), 400

    except (InterfaceError, ProgrammingError, DatabaseError, OperationalError):
        return database_error()

@app.route("/run-spot-query", methods=["POST"])
def run_spot_query_route():
    """
    Execute a validated spot query and return results as GeoJSON along with metadata.

    Process:
        1) Validate input JSON (the resolved form of schemas/imr.v2.json + custom checks).
        2) Clean query, set area, and verify area surface (via `check_area_surface`).
        3) Construct the SQL from the graph (`constructor.construct_plan`: temporary tables and a query).
        4) Apply statement timeout from TIMEOUT env var and execute the query.
        5) Transform rows to GeoJSON; compute set stats; include timing checkpoints.

    Returns:
        (flask.Response, int): 200 with payload:
            {
              "results": <GeoJSON FeatureCollection>,
              "query": <SQL string> (only in development),
              "area": <area value> (if available),
              "sets": {"distinct_sets": [...], "stats": {...}},
              "timing": [...],
              "status": "success"
            }
        Error responses:
            400 spot_queryInvalid (schema "schemaInvalid: ... (at <place>)", `validate_spot_query`,
                e.g. "invalidDistance: ..."),
                "areaNotResolved: ..." for an area without its outline or box,
            422 areaInvalid,
            504 queryTimeout (QueryCanceledError; it was a 408, which clients may retry at once),
            400 valueError,
            500 database exceptions; anything else a JSON 500 internalError.
    """
    timer = Timer()
    data = unwrap_area_feature(request.json)
    db = get_db()

    try:
        check_area_resolved(data)
        check_resolved(data)
        validate_spot_query(data)

    except (exceptions.ValidationError, ValueError) as e:
        return (
            jsonify(
                {"status": "error", "errorType": "spot_queryInvalid", "message": error_message(e)}
            ),
            400,
        )

    try:
        cleaned_spot_query = clean_spot_query(data)
        set_area(cleaned_spot_query)
        timer.add_checkpoint("area_setting")
        counted = check_area_surface(db, cleaned_spot_query)
        timer.add_checkpoint("area_check")

        ensure_opening_hours(db, cleaned_spot_query)
        use_temp = temp_tables_enabled(db)
        plain_source = copy.deepcopy(cleaned_spot_query) if use_temp else None
        setup, query = constructor.construct_plan(cleaned_spot_query, temp_tables=use_temp)

        timer.add_checkpoint("query_construction")

        cursor = db.cursor(cursor_factory=psycopg2.extras.DictCursor)
        timeout = int(os.getenv("TIMEOUT", 20000))
        cursor.execute("SET statement_timeout = %s", (timeout,))
        db.commit()
        if setup:
            # the temporary tables of the related nodes, then the query, in one transaction that
            # shares one time limit: each statement gets what is left of it
            deadline = time.monotonic() + timeout / 1000
            in_setup = True
            try:
                for index, statement in enumerate([*setup, query]):
                    # True while a setup statement (a temporary table) runs; the query is last.
                    in_setup = index < len(setup)
                    if timeout > 0:   # TIMEOUT=0 is PostgreSQL's "no limit", not a limit of 1 ms
                        remaining = max(1, int((deadline - time.monotonic()) * 1000))
                        cursor.execute(f"SET LOCAL statement_timeout = {remaining}")
                    cursor.execute(statement)
            except (psycopg2.errors.InsufficientPrivilege, psycopg2.errors.ReadOnlySqlTransaction) as refused:
                # a read replica or a role without TEMP that the check did not see: once, the single
                # query, and the check remembers it (never a 500 for a search the database can answer).
                # Only a refused CREATE TEMP TABLE: a search refused for another reason (a role
                # without SELECT on the view) is the database's error, not a reason to turn the
                # temporary tables off.
                if not in_setup or (isinstance(refused, psycopg2.errors.InsufficientPrivilege)
                                    and "temporary" not in str(refused).lower()):
                    raise
                db.rollback()
                remember_temp(False)
                print("CREATE TEMP TABLE was refused: running the search as one query")
                setup, query = constructor.construct_plan(plain_source, temp_tables=False)
                cursor.execute(query)
        else:
            cursor.execute(query)
        timer.add_checkpoint("query_execution")

        # Fetch all results as a list of dictionaries
        results = [dict(record) for record in cursor]
        if setup:
            db.rollback()   # ends the transaction: the temporary tables go with it

        # The query returns at most max_nodes_per_set + 1 rows per set; the
        # extra row only signals that a set exceeded the limit.
        max_nodes_per_set = get_max_nodes_per_set()
        raw_set_counts = Counter(result["set_name"] for result in results)
        truncated_sets = sorted(
            name for name, count in raw_set_counts.items() if count > max_nodes_per_set
        )
        if truncated_sets:
            kept_counts = Counter()
            capped_results = []
            for result in results:
                if kept_counts[result["set_name"]] < max_nodes_per_set:
                    kept_counts[result["set_name"]] += 1
                    capped_results.append(result)
            results = capped_results

        # spots = get_spots(results)
        geojson = results_to_geojson(results)
        timer.add_checkpoint("results_transformation_to_geojson")

        distinct_set_names = list({result["set_name"] for result in results})
        set_name_counts = dict(Counter(result["set_name"] for result in results))
        area_value = response_area(data)

        response = {
            "results": geojson,
            **(
                {"query": ";\n".join(statement.as_string(cursor) for statement in [*setup, query])}
                if environment == "development"
                else {}
            ),
            **({"area": area_value} if area_value is not None else {}),
            # an area larger than MAX_AREA was counted first and held few enough objects
            **({"counted": {"areaKm2": round(g.area["area_km2"], 1), "counts": counted}} if counted is not None else {}),
            "sets": {"distinct_sets": distinct_set_names, "stats": set_name_counts},
            **(
                {
                    "warnings": [
                        {
                            "type": "maxNodesExceeded",
                            "sets": truncated_sets,
                            "message": (
                                f"The following sets exceeded the maximum of "
                                f"{max_nodes_per_set} nodes and were truncated: "
                                f"{', '.join(truncated_sets)}"
                            ),
                        }
                    ]
                }
                if truncated_sets
                else {}
            ),
            # "spots": spots,
            "timing": timer.get_all_checkpoints(),
            "status": "success",
        }

        return jsonify(response), 200

    except AreaInvalidError as e:
        timer.add_checkpoint("error")
        response = {
            "status": "error",
            "errorType": "areaInvalid",
            "message": str(e),
            **area_too_large_fields(e),
            "timing": timer.get_all_checkpoints(),
        }

        return jsonify(response), 422

    except QueryCanceledError:
        timer.add_checkpoint("timeout")
        response = {
            "status": "error",
            "errorType": "queryTimeout",
            "message": "queryTimeout: the query ran longer than the time limit; try a smaller area or fewer objects",
            "timing": timer.get_all_checkpoints(),
        }

        # 504, not 408: a 408 says the client was too slow to send its request, and some
        # clients and proxies repeat the request at once, running the same slow query again
        return jsonify(response), 504

    except ValueError as e:
        timer.add_checkpoint("error")
        response = {
            "status": "error",
            "errorType": "valueError",
            "message": str(e),
            "timing": timer.get_all_checkpoints(),
        }

        return jsonify(response), 400

    except (InterfaceError, ProgrammingError, DatabaseError, OperationalError):
        timer.add_checkpoint("error")
        return database_error(timer.get_all_checkpoints())

if __name__ == "__main__":
    app.run(debug=True)

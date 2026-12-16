"""The answers and the request of the query routes, without the database: what the routes share and what the
module's own wiring needs before anything heavy (the driver, shapely, the schema) is imported.

Flask's `jsonify` made sorted keys, compact separators and a line feed at the end; the errors of its web framework
(`HTTPException`) were JSON with the class's name as `errorType`. Both are kept, byte for byte.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import Request, Response


# --- answers --------------------------------------------------------------------------------------------------------

def _json_default(value: Any) -> Any:
    """What Flask's JSON provider added to the standard library's encoder."""
    if isinstance(value, (datetime, date)):
        return _http_date(value)
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if hasattr(value, "__html__"):
        return str(value.__html__())
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _http_date(value: date) -> str:
    from email.utils import formatdate
    from calendar import timegm
    if isinstance(value, datetime):
        stamp = timegm(value.utctimetuple()) if value.tzinfo else timegm(value.timetuple())
    else:
        stamp = timegm(value.timetuple())
    return formatdate(stamp, usegmt=True)


class FlaskJSON(Response):
    """What Flask's `jsonify` made: sorted keys, compact separators, ASCII, a line feed at the end."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return (json.dumps(content, default=_json_default, ensure_ascii=True, sort_keys=True,
                           separators=(",", ":")) + "\n").encode("utf-8")


def jsonify(content: Any, status_code: int = 200) -> FlaskJSON:
    return FlaskJSON(content, status_code=status_code)


class HttpError(Exception):
    """What werkzeug's HTTPException was: a status, the class's name (the `errorType`) and a description."""

    def __init__(self, status_code: int, name: str, description: str):
        super().__init__(description)
        self.status_code, self.name, self.description = status_code, name, description


def http_error_body(name: str, description: str) -> dict:
    return {"status": "error", "errorType": name[:1].lower() + name[1:], "message": description}


# The names and texts werkzeug gives them
_HTTP_ERRORS = {
    400: ("BadRequest", "The browser (or proxy) sent a request that this server could not understand."),
    404: ("NotFound", "The requested URL was not found on the server. If you entered the URL manually please check "
                      "your spelling and try again."),
    405: ("MethodNotAllowed", "The method is not allowed for the requested URL."),
    415: ("UnsupportedMediaType", "Did not attempt to load JSON data because the request Content-Type was not "
                                  "'application/json'."),
}


def http_error_response(status_code: int, description: str | None = None) -> Response:
    name, default = _HTTP_ERRORS.get(status_code, (None, None))
    if name is None:
        from http import HTTPStatus
        phrase = HTTPStatus(status_code).phrase
        name, default = phrase.title().replace(" ", "").replace("-", ""), phrase
    return jsonify(http_error_body(name, description or default), status_code)



class RawBody:
    """The body as it came, not read as JSON yet: the old routes read it (`request.json`) after the pool was opened, so
    that a body that is not JSON is the route's 400 or 415."""

    def __init__(self, content_type: str, body: bytes):
        self.content_type, self.body = content_type, body

    def json(self) -> Any:
        mimetype = self.content_type.split(";")[0].strip().lower()
        if mimetype != "application/json" and not (mimetype.startswith("application/") and mimetype.endswith("+json")):
            raise HttpError(415, *_HTTP_ERRORS[415])
        try:
            return json.loads(self.body)
        except (ValueError, UnicodeDecodeError) as exc:
            # Flask says why only in debug mode; the answer of a service is the general text
            raise HttpError(400, *_HTTP_ERRORS[400]) from exc


async def read_body(request: Request) -> RawBody:
    return RawBody(request.headers.get("content-type", ""), await request.body())



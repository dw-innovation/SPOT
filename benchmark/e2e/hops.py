"""The hops of a request against the local stack, one method each.

Each method does what the frontend's server (or the browser) does at that step and returns a
`HopResult`; none of them raises for a failing service. The runner (runner.py) only sees this
interface, so its tests replace it with stubs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import net
from .config import Settings
from .frontend import FrontendBridge
from .geocode import Area, GeocodeCache


@dataclass
class HopResult:
    ok: bool
    status: int            # HTTP status, or the status the frontend route would answer
    output: Any
    seconds: float
    error: str | None = None
    fetches: list = field(default_factory=list)   # HTTP calls made inside the hop (tag search)


def _error_text(response: net.Response) -> str | None:
    if response.ok:
        return None
    body = response.body
    if isinstance(body, dict):
        for key in ("detail", "message", "error"):
            if body.get(key):
                return f"{response.status}: {body[key]}" if response.status else str(body[key])
    return response.error or f"HTTP {response.status}"


def features_summary(body: Any) -> dict | None:
    """The run's answer without geometries: OSM ids per feature, sets, warnings."""
    if not isinstance(body, dict) or not isinstance(body.get("results"), dict):
        return None
    features = []
    for feature in body["results"].get("features") or []:
        properties = dict(feature.get("properties") or {})
        properties.pop("center", None)
        geometry = feature.get("geometry") or {}
        features.append({**properties, "geometry_type": geometry.get("type")})
    return {"features": features, "count": len(features), "sets": body.get("sets"),
            "warnings": body.get("warnings", []), "timing": body.get("timing"),
            "status": body.get("status")}


class LiveHops:
    """The real services of the local stack, and the frontend code through the Node bridge."""

    def __init__(self, settings: Settings, bridge: FrontendBridge | None, geocoder: GeocodeCache):
        self.settings = settings
        self.bridge = bridge
        self.geocoder = geocoder
        self._token = None

    def _headers(self, request_id: str, extra: dict | None = None) -> dict:
        return {"X-Request-ID": request_id, **(extra or {})}

    def _auth(self, request_id: str) -> dict:
        if self._token is None:
            self._token = net.jwt_token(self.settings.jwt_secret, "e2e")
        return self._headers(request_id, {"Authorization": f"Bearer {self._token}"})

    # The one-shot path: /api/transformSentence forwards to the NLP with these fields.
    def nlp_body(self, sentence: str, request_id: str) -> dict:
        return {"sentence": sentence, "model": self.settings.nlp_model,
                "environment": self.settings.nlp_environment, "username": f"e2e-{request_id}"}

    def nlp(self, sentence: str, request_id: str) -> HopResult:
        response = net.call("POST", f"{self.settings.nlp}/transform-sentence-to-imr",
                            self.nlp_body(sentence, request_id), self._headers(request_id),
                            timeout=self.settings.hop_timeout)
        imr = response.body.get("imr") if isinstance(response.body, dict) else None
        ok = response.ok and isinstance(imr, dict) and bool(imr)
        error = _error_text(response) or (None if ok else "no IMR in the answer")
        return HopResult(ok, response.status, response.body, response.seconds, error)

    # The chat path: /api/transformSentence posts {message, query, history} to the chat API.
    def chat(self, message: str, query: dict | None, history: list, request_id: str) -> HopResult:
        headers = self._headers(request_id, {"X-API-Key": self.settings.chat_key,
                                             "X-Spot-User": f"e2e-{request_id}"})
        response = net.call("POST", f"{self.settings.chat}/chat",
                            {"message": message, "query": query, "history": history}, headers,
                            timeout=self.settings.hop_timeout)
        ok = response.ok and isinstance(response.body, dict) and isinstance(response.body.get("query"), dict)
        error = _error_text(response) or (None if ok else "no query in the answer")
        return HopResult(ok, response.status, response.body, response.seconds, error)

    def _bridge(self, op: str, request_id: str, **payload) -> HopResult:
        answer, seconds = self.bridge.request(op, request_id, **payload)
        fetches = answer.get("fetches") or []
        if answer.get("ok"):
            return HopResult(True, 200, answer.get("result"), seconds, None, fetches)
        return HopResult(False, answer.get("httpStatus") or 500,
                         {"errorClass": answer.get("errorClass")}, seconds,
                         f"{answer.get('errorClass')}: {answer.get('error')}", fetches)

    def convert(self, chat_query: dict, request_id: str) -> HopResult:
        return self._bridge("convert", request_id, query=chat_query)

    def sync(self, chat_query: dict, spot_query: dict, request_id: str) -> HopResult:
        return self._bridge("sync", request_id, chatQuery=chat_query, spotQuery=spot_query)

    def merge(self, current: dict, sent: dict, received: dict, imr: dict, request_id: str) -> HopResult:
        return self._bridge("merge", request_id, current=current, sent=sent, received=received, imr=imr)

    def geocode(self, name: str) -> Area | None:
        """Raises GeocodeCacheMiss for a name that was never recorded."""
        return self.geocoder.lookup(name)

    def resolve_area(self, area: dict) -> tuple[dict | None, dict]:
        """A circle, a band or several areas (CAP-c3); raises GeocodeCacheMiss like `geocode`."""
        return self.geocoder.resolve(area)

    def validate(self, spot_query: dict, request_id: str) -> HopResult:
        response = net.call("POST", f"{self.settings.query}/validate-spot-query", spot_query,
                            self._auth(request_id), timeout=self.settings.hop_timeout)
        return HopResult(response.ok, response.status, response.body, response.seconds, _error_text(response))

    def run(self, spot_query: dict, request_id: str) -> HopResult:
        response = net.call("POST", f"{self.settings.query}/run-spot-query", spot_query,
                            self._auth(request_id), timeout=self.settings.hop_timeout)
        summary = features_summary(response.body) if response.ok else response.body
        return HopResult(response.ok, response.status, summary, response.seconds, _error_text(response))

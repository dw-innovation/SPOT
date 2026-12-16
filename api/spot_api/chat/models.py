"""The request and answer bodies of the chat's two routes (pydantic), apart from `main.py` so that the routes can be declared
without importing the model client, the tools or the policy."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .results import SearchResult

MAX_BODY_BYTES = 256_000        # one request, including history and query
MAX_MESSAGE_CHARS = 2_000
MAX_HISTORY_MESSAGES = 200      # the model only sees the latest ones (Settings.history_turns)
MAX_HISTORY_CHARS = 4_000       # one message of the history: a user message or a reply
MAX_USER_CHARS = 80             # of the X-Spot-User header, see check_rate



class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_HISTORY_CHARS,
                         description="A user message is at most as long as `message`; a reply a little longer.")
    refusal: str | None = Field(
        default=None, max_length=40,
        description="Set by the server on the reply of a declined turn. Send it back unchanged: "
                    "it is what keeps a chat closed after a harmful request.",
    )
    signature: str | None = Field(
        default=None, max_length=100,
        description="Set by the server on every assistant message. Send it back unchanged: an "
                    "assistant message without a valid signature is refused.",
    )


class ChatRequest(BaseModel):
    message: str = Field(max_length=MAX_MESSAGE_CHARS, description="What the user typed.")
    query: dict | None = Field(default=None, description="The current query; omit to start fresh.")
    query_yaml: str | None = Field(default=None, description="The current query as YAML (alternative to query).")
    history: list[Message] = Field(
        default_factory=list, max_length=MAX_HISTORY_MESSAGES, description="Earlier turns, oldest first.")
    model: str | None = Field(default=None, description="One of the models the server offers (LLM_MODELS).")
    search_result: SearchResult | None = Field(
        default=None,
        description="What the last search of the current query found (counts, a cut, a large area's counts, "
                    "up to five examples). The chat answers questions about the results from it. Never logged.")
    country: str | None = Field(
        default=None, pattern=r"^[A-Za-z]{2}$",
        description="Where the user is, as a two-letter ISO 3166-1 code (e.g. DE). Optional; only "
                    "used to show local helplines with a self-harm reply.")


class ToolCall(BaseModel):
    name: str
    ok: bool
    message: str
    arguments: dict = {}
    warnings: list[str] = []
    notes: list[str] = []


class Helpline(BaseModel):
    name: str
    phone: str = Field(description="As dialled inside the country, e.g. \"0800 111 0 111\".")
    note: str = ""


class Refusal(BaseModel):
    category: str = Field(description="self_harm, violence, targeting_people, crime, hate or off_topic")
    locked: bool = Field(description="True: the chat is closed until it is reset (empty history).")
    url: str | None = Field(default=None, description="A link to show with the reply (self_harm: helpline directory).")
    helplines: list[Helpline] = Field(
        default_factory=list,
        description="self_harm only: phone numbers for the user's country, for a help card. Empty "
                    "when the request has no country or SPOT has no checked numbers for it.")
    rule: str | None = Field(
        default=None,
        description="self_harm only: what declined the message: code (a rule on the words), model, guard "
                    "or locked (a later message of a closed chat). For the minimal record of a flagged "
                    "message; never the message itself.")
    matched: list[str] = Field(
        default_factory=list,
        description="self_harm only: the trigger words (a crisis phrase, a place to fall from) that the "
                    "message contains. Empty when the model alone judged it.")
    language: str | None = Field(
        default=None,
        description="self_harm only: a rough language code of the message (en, de, ..., und when unsure).")


class Limitation(BaseModel):
    category: str
    detail: str = Field(description="The user's words for the part that could not be expressed.")
    message: str = Field(description="A fixed explanation that can be shown to the user.")


class TagCandidate(BaseModel):
    name: str = Field(description="The matched descriptor; the entity renamed to it searches for this bundle.")
    score: float = Field(description="The tag search's score (0-1 with its default fusion), best first.")
    descriptors: list[str] = Field(default_factory=list, description="Some descriptors of the same bundle.")


class EntityCandidates(BaseModel):
    entity: int = Field(description="The entity's id in `query`.")
    name: str = Field(description="Its name, which is not an exact SPOT descriptor.")
    close: int = Field(description="How many of the first candidates score within 5% of each other (1: the "
                                   "first is clearly ahead).")
    candidates: list[TagCandidate] = Field(description="What SPOT may read the name as; it searches for the first.")


class ChatResponse(BaseModel):
    reply: str
    model: str = Field(description="The language model that answered, to show next to the chat.")
    query: dict
    query_yaml: str
    changed: bool
    history: list[Message]
    tool_calls: list[ToolCall]
    refusal: Refusal | None = Field(default=None, description="Set when the message was declined.")
    limitations: list[Limitation] = Field(
        default_factory=list, description="Parts of the request the query could not express.")
    tag_candidates: list[EntityCandidates] = Field(
        default_factory=list, description="Entities whose name is not an exact SPOT descriptor, with the tag "
                                          "search's candidates (CAP-c1); empty when SPOT_TAG_CANDIDATES=off.")
    focus: str | None = Field(
        default=None, description="A place the message only asks to look at ('show me Paris'; CAP-c17): the "
                                  "client moves the map there. The query is not changed for it.")


class ValidateRequest(BaseModel):
    query: dict | None = None
    query_yaml: str | None = None


class ValidateResponse(BaseModel):
    valid: bool
    error: str | None = None
    query: dict | None = None
    query_yaml: str | None = None

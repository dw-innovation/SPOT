"""Errors the API answers with a 400 and a reason, instead of a 500."""


class SpotQueryError(ValueError):
    """A query this API cannot run, for a reason the caller can fix.

    `code` names the reason (e.g. "invalidDistance"); the message starts with it, then says what
    was wrong and where, so the frontend can show it and a log can be grepped for it. It is a
    ValueError, so every route that answers a ValueError with a 400 answers this one too.
    """

    def __init__(self, code: str, detail: str):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")

    def where(self, place: str) -> "SpotQueryError":
        """The same error, with the part of the query it was found in."""
        return SpotQueryError(self.code, f"{self.detail} ({place})")

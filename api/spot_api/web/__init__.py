"""The website's server routes in the API (sign-in session, consent, saved searches, feedback, signals, flag reports,
error records). Nothing is loaded at import: the settings are read and the client is made when the service starts."""

from .module import WebModule

__all__ = ["WebModule"]

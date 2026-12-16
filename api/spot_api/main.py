"""`uvicorn spot_api.main:app`. The modules are added here as they move in (one per step of the review)."""

from .app import create_app
from .chat import ChatModule
from .nlp import NlpModule
from .query import QueryModule
from .tagsearch import TagSearchModule
from .web import WebModule

MODULES: list = [TagSearchModule(), QueryModule(), NlpModule(), ChatModule(), WebModule()]

app = create_app(MODULES)

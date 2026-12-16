"""`uvicorn spot_api.main:app`. The modules are added here as they move in (one per step of the review)."""

from .app import create_app
from .nlp import NlpModule
from .query import QueryModule
from .tagsearch import TagSearchModule

MODULES: list = [TagSearchModule(), QueryModule(), NlpModule()]

app = create_app(MODULES)

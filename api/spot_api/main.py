"""`uvicorn spot_api.main:app`. The modules are added here as they move in (one per step of the review)."""

from .app import create_app
from .query import QueryModule
from .tagsearch import TagSearchModule

MODULES: list = [TagSearchModule(), QueryModule()]

app = create_app(MODULES)

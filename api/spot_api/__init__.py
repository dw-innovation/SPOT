"""The one SPOT API: the chat, the NLP, the OSM query and the tag search as modules of one FastAPI service.

Nothing in this package loads a model, reads the environment, opens a connection or raises when it is imported:
`create_app()` builds the application, and the settings are read when the service starts (see `spot_api.app`).
"""

__version__ = "0.1.0"

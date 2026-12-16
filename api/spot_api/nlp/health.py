"""The NLP's own health checks (the LLM hub and the tag search); MongoDB's is the API's (`MongoStore.ping`).

The API's registry runs each one at the same time, bounded and never raising, and builds the body (`spot_api.common.health`).
The names are the old body's: `tagSearch`, `llmHub`, `mongodb`.
"""

import asyncio
import os

import httpx

from ..common.config import get_settings


async def check_tag_search() -> str:
    """The tag search answers: in the same process now, so this asks that the search index does (without loading the
    sentence transformer, which the first lookup does)."""
    from .. import tagsearch
    detail = await asyncio.to_thread(tagsearch.check)
    return f"tag search in this process, {detail} (Elasticsearch is answering)"


async def check_llm_hub() -> str:
    """List the hub's models — proves reachability and credentials, no inference."""
    endpoint = os.getenv("LLMHUB_ENDPOINT")
    if not endpoint:
        raise RuntimeError("LLMHUB_ENDPOINT is not set")

    key = os.getenv("LLMHUB_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    timeout = get_settings().health_timeout

    # Once more after a short pause when the first try cannot connect: this host's DNS fails now
    # and then, and one such failure made /health 503 for a hub that was up.
    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(f"{endpoint.rstrip('/')}/models", headers=headers)
            break
        except httpx.ConnectError:
            if attempt == 2:
                raise
            await asyncio.sleep(0.5)
    response.raise_for_status()

    return "reachable, credentials accepted (no inference performed)"

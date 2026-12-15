"""Fill an index without taking the search down.

Each run fills a new index named `<alias>-<UTC time>` (for example `manual_mapping_v5-20261127093000`),
checks it, and only then points the alias (`manual_mapping_v5`, what the service searches) at
it, in one atomic alias update. Until that moment the service answers from the old index; when
anything fails before it, the new index is deleted and the old one keeps serving.

- Every document has a fixed id (from its content), so sending a batch twice cannot duplicate it.
- A bulk answer with errors stops the run (they were ignored), and so does a count that differs.
- An index that has the alias's own name (filled before this change) is replaced in the same
  atomic update (`remove_index`), so the first run after the change is not an outage either.
- The newest `keep` versions stay (default 2: the live one and the one before, to roll back by
  pointing the alias at it, see the README); older ones are deleted.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Iterable

from loguru import logger

BATCH_SIZE = 500


class IndexingError(RuntimeError):
    """The new index could not be filled; the alias still points at the old one."""


def document_id(*parts) -> str:
    """A fixed id for a document, from the fields that make it what it is."""
    # The unit separator (\x1f) keeps ("ab", "c") and ("a", "bc") apart.
    return hashlib.sha1("\x1f".join(str(part) for part in parts).encode("utf-8")).hexdigest()


def versioned_name(alias: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{alias}-{now:%Y%m%d%H%M%S}"


def _versions(es, alias: str) -> list[str]:
    pattern = re.compile(rf"^{re.escape(alias)}-\d{{14}}$")
    found = es.indices.get(index=f"{alias}-*", allow_no_indices=True, expand_wildcards="open")
    return sorted(name for name in dict(found) if pattern.match(name))


def bulk_index(es, index: str, documents: Iterable[tuple[str, dict]], batch_size: int = BATCH_SIZE) -> int:
    """Send (id, document) pairs in batches; any failed document raises IndexingError."""
    sent, batch = 0, []

    def flush():
        if not batch:
            return
        answer = es.bulk(operations=batch)
        if answer["errors"]:
            failed = [item for item in answer["items"] if "error" in next(iter(item.values()))]
            first = next(iter(failed[0].values()))["error"] if failed else answer
            raise IndexingError(f"{len(failed)} of {len(batch) // 2} documents failed in {index}, e.g. {first}")
        batch.clear()

    for doc_id, document in documents:
        batch.append({"index": {"_index": index, "_id": doc_id}})
        batch.append(document)
        sent += 1
        # Two entries per document: the action line, then the document.
        if len(batch) >= 2 * batch_size:
            flush()
    flush()
    return sent


def swap_alias(es, alias: str, index: str) -> list[str]:
    """Point `alias` at `index` only, atomically; returns what it pointed at before."""
    actions = [{"add": {"index": index, "alias": alias}}]
    if es.indices.exists_alias(name=alias):
        before = sorted(dict(es.indices.get_alias(name=alias)))
        actions += [{"remove": {"index": old, "alias": alias}} for old in before if old != index]
    elif es.indices.exists(index=alias):
        before = [alias]
        actions.append({"remove_index": {"index": alias}})  # deleted in the same atomic step
    else:
        before = []
    es.indices.update_aliases(actions=actions)
    return before


def rebuild(es, alias: str, documents: Iterable[tuple[str, dict]], settings: dict | None = None,
            mappings: dict | None = None, keep: int = 2, now: datetime | None = None) -> dict:
    """Fill a new version of `alias` with `documents` and switch the alias to it."""
    if keep < 1:
        raise ValueError("keep must be at least 1 (the live version)")
    index = versioned_name(alias, now)
    if es.indices.exists(index=index):
        raise IndexingError(f"{index} exists already; wait a second and run again")
    es.indices.create(index=index, settings=settings, mappings=mappings)
    logger.info(f"created {index}")
    try:
        sent = bulk_index(es, index, documents)
        es.indices.refresh(index=index)
        count = es.count(index=index)["count"]
        if count != sent:
            raise IndexingError(f"{index} holds {count} documents, {sent} were sent (an id twice?)")
    except Exception:
        es.indices.delete(index=index, ignore_unavailable=True)
        logger.error(f"{index} deleted; {alias} is unchanged")
        raise
    before = swap_alias(es, alias, index)
    logger.info(f"{alias} -> {index} ({count} documents; before: {before or 'nothing'})")
    versions = [name for name in _versions(es, alias) if name != index]
    # `versions` leaves out the new index, so keep - 1 older ones stay; the oldest are removed.
    removed = versions[:max(0, len(versions) - (keep - 1))]
    for old in removed:
        es.indices.delete(index=old, ignore_unavailable=True)
    if removed:
        logger.info(f"deleted old versions {removed}")
    return {"index": index, "count": count, "before": before, "removed": removed}

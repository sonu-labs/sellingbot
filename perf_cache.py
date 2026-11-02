"""Non-blocking helpers for the bot's synchronous MongoDB driver.

PyMongo is synchronous, so every ``find_one`` blocks the whole asyncio event
loop (and therefore *every* user) for the duration of a network round-trip.
On a remote Atlas cluster that is easily 30–120 ms per call, and the menu /
ban-check paths read the same user document several times per tap.

``cached_db`` wraps the database so that:

* ``find_one({"_id": ...})`` on the configured collections is served from a
  very short TTL cache (default 2.5 s) instead of hitting Mongo again;
* **every write through the wrapper invalidates the affected entry** (so a
  balance/discount/ban change is visible immediately in this process);
* results are deep-copied, so a handler that mutates the returned dict can
  never poison the cache;
* any other query (projections, ``$or`` filters, aggregates …) passes straight
  through to the real collection, unchanged.

Only the collections listed in ``DB_CACHE_COLLECTIONS`` (``users`` by default)
are wrapped; money/order collections stay un-cached on purpose.
"""

from __future__ import annotations

import copy
import os
import time
from typing import Any, Iterable

DEFAULT_CACHE_TTL = float(os.getenv("DB_CACHE_TTL", "2.5"))
DEFAULT_MAX_ENTRIES = int(os.getenv("DB_CACHE_MAX_ENTRIES", "5000"))

# Methods that can modify a document -> the whole collection cache is dropped.
_WRITE_METHODS = (
    "insert_one", "insert_many", "update_one", "update_many", "replace_one",
    "delete_one", "delete_many", "find_one_and_update", "find_one_and_replace",
    "find_one_and_delete", "bulk_write", "drop",
)


class CachedCollection:
    """A ``Collection`` proxy with a short TTL cache for ``_id`` lookups."""

    def __init__(self, collection: Any, ttl: float = DEFAULT_CACHE_TTL,
                 max_entries: int = DEFAULT_MAX_ENTRIES):
        self._collection = collection
        self._ttl = max(0.0, float(ttl))
        self._max_entries = max(1, int(max_entries))
        self._cache: dict[Any, tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    # ------------------------------------------------------------------
    # cache plumbing
    # ------------------------------------------------------------------
    @staticmethod
    def _key_from_filter(query: Any) -> Any | None:
        """Cache key for ``{"_id": value}`` filters, else ``None`` (= bypass)."""
        if not isinstance(query, dict) or len(query) != 1:
            return None
        if "_id" not in query:
            return None
        value = query["_id"]
        try:
            hash(value)
        except TypeError:
            return None
        return value

    def _store(self, key: Any, value: Any) -> None:
        if self._ttl <= 0:
            return
        if len(self._cache) >= self._max_entries:
            # Cheap eviction: dropping everything is cheaper than bookkeeping
            # and the cache refills within milliseconds.
            self._cache.clear()
        self._cache[key] = (time.time(), copy.deepcopy(value))

    def invalidate(self, key: Any = None) -> None:
        """Drop one cached document, or the whole collection cache."""
        if key is None:
            self._cache.clear()
        else:
            self._cache.pop(key, None)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "entries": len(self._cache),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "ttl": self._ttl,
        }

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    def find_one(self, query: Any = None, *args: Any, **kwargs: Any) -> Any:
        if args or kwargs:
            self.misses += 1
            return self._collection.find_one(query, *args, **kwargs)
        key = self._key_from_filter(query)
        if key is None:
            self.misses += 1
            return self._collection.find_one(query)
        entry = self._cache.get(key)
        if entry is not None and (time.time() - entry[0]) < self._ttl:
            self.hits += 1
            return copy.deepcopy(entry[1])
        doc = self._collection.find_one(query)
        self.misses += 1
        self._store(key, doc)
        return copy.deepcopy(doc) if doc is not None else None

    # ------------------------------------------------------------------
    # writes (always invalidate, never cached)
    # ------------------------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._collection, name)
        if name not in _WRITE_METHODS:
            return attr

        def _write(*args: Any, **kwargs: Any) -> Any:
            try:
                result = attr(*args, **kwargs)
            finally:
                query = args[0] if args else kwargs.get("filter")
                key = self._key_from_filter(query)
                self.invalidate(key)
            return result

        return _write

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"CachedCollection({getattr(self._collection, 'name', '?')}, ttl={self._ttl})"


class CachedDatabase:
    """``Database`` proxy that wraps only the configured collections."""

    def __init__(self, database: Any, collections: Iterable[str] = ("users",),
                 ttl: float = DEFAULT_CACHE_TTL, max_entries: int = DEFAULT_MAX_ENTRIES):
        self._database = database
        self._names = {str(name).strip() for name in collections if str(name).strip()}
        self._ttl = ttl
        self._max_entries = max_entries
        self._wrapped: dict[str, CachedCollection] = {}

    def __getitem__(self, name: str) -> Any:
        if name not in self._names:
            return self._database[name]
        wrapper = self._wrapped.get(name)
        if wrapper is None:
            wrapper = CachedCollection(self._database[name], self._ttl, self._max_entries)
            self._wrapped[name] = wrapper
        return wrapper

    def __getattr__(self, name: str) -> Any:
        return getattr(self._database, name)

    def cached(self) -> dict[str, dict]:
        """Per-collection cache stats (used by /ping style diagnostics)."""
        return {name: wrapper.stats() for name, wrapper in self._wrapped.items()}


def cached_db(database: Any, collections: str | Iterable[str] = "users",
              ttl: float = DEFAULT_CACHE_TTL) -> CachedDatabase:
    """Wrap ``database`` so the listed collections get the short TTL cache."""
    if isinstance(collections, str):
        names = [part.strip() for part in collections.split(",") if part.strip()]
    else:
        names = list(collections)
    return CachedDatabase(database, names, ttl=ttl)

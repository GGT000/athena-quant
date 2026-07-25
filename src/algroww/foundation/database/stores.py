"""Generic storage contracts (doc 09 §8).

The Database Layer's job is to hide storage technology behind contracts so the
choice is swappable and never leaks into the domain (doc 09 §8.3). This module
defines the *generic access-pattern shapes* — mechanism — that the four concrete
stores of doc 09 §8.2 are built on:

- **Append-only** (market-data time-series, experiment ledger): facts are added
  and read, never mutated in place; corrections are new versions, not edits
  (doc 02 / doc 07 §4.4).
- **Versioned artifact** (model-artifact store): content stored under an
  immutable version and fetched by :class:`VersionRef`; re-publishing a version
  with different content is an integrity violation (doc 09 §8.2).

The **knowledge base** is a curated, queryable store whose query contract is
owned by doc 07 and lives in the Research ring, so it is intentionally *not*
modelled here — the foundation supplies persistence primitives, not research
queries.

Each Protocol has an in-memory reference implementation, suitable for
backtests and tests, that enforces the store's integrity invariant structurally.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol, TypeVar

from algroww.foundation.core.errors import StorageIntegrityError
from algroww.foundation.database.references import VersionRef

_T = TypeVar("_T")


class AppendOnlyStore(Protocol[_T]):
    """A store to which facts may be appended and from which they may be read,
    but never updated or deleted in place (doc 09 §8.3).

    The absence of any mutate/delete method is deliberate: append-only is
    enforced by the *shape of the contract*, so a caller cannot even express a
    mutation. History is therefore trustworthy by construction.
    """

    def append(self, item: _T) -> None: ...

    def __iter__(self) -> Iterator[_T]: ...

    def __len__(self) -> int: ...


class InMemoryAppendOnlyStore(list[_T]):
    """In-memory append-only store (reference implementation).

    Backed by a list but exposing only append/iterate/len semantics through the
    :class:`AppendOnlyStore` contract. Mutating list methods are overridden to
    raise :class:`StorageIntegrityError`, so an attempt to rewrite published
    history fails loudly rather than silently corrupting the record (doc 09 §10).
    """

    def _reject(self, *_args: object, **_kwargs: object) -> None:
        raise StorageIntegrityError("append-only store forbids in-place mutation")

    # Published facts are immutable: block every in-place mutator.
    __setitem__ = _reject
    __delitem__ = _reject
    insert = _reject
    remove = _reject
    pop = _reject  # type: ignore[assignment]
    clear = _reject
    sort = _reject
    reverse = _reject
    __iadd__ = _reject  # type: ignore[assignment]


class VersionedArtifactStore(Protocol):
    """A store of immutable, version-addressed artifacts (doc 09 §8.2).

    Used for trained-model artifacts and any content referenced by the ledger.
    Publishing content under a version returns a :class:`VersionRef` that names
    it forever; the same version can never be re-published with different
    content.
    """

    def put(self, version: str, content: bytes) -> VersionRef: ...

    def get(self, ref: VersionRef) -> bytes: ...


class InMemoryVersionedArtifactStore:
    """In-memory versioned artifact store (reference implementation).

    Enforces the integrity invariant: putting a version that already exists with
    *different* content raises :class:`StorageIntegrityError`; putting identical
    content again is idempotent and returns the same reference.
    """

    STORE_NAME = "artifacts"

    def __init__(self) -> None:
        self._content: dict[str, bytes] = {}

    def put(self, version: str, content: bytes) -> VersionRef:
        existing = self._content.get(version)
        if existing is not None and existing != content:
            raise StorageIntegrityError(
                f"version '{version}' already published with different content"
            )
        self._content[version] = content
        return VersionRef(store=self.STORE_NAME, version=version)

    def get(self, ref: VersionRef) -> bytes:
        try:
            return self._content[ref.version]
        except KeyError:
            raise StorageIntegrityError(f"no artifact for reference {ref}") from None

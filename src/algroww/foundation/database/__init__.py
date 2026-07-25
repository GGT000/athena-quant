"""Database Layer (doc 09 §8): persistence behind storage contracts for the four
stores (market-data, experiment ledger, knowledge base, model artifacts), so
storage technology is swappable and never leaks into the domain.

This package provides the generic *mechanism* — versioned references and the
append-only / versioned-artifact access-pattern contracts. Concrete per-store
record schemas (the Run Record shape, market-data artifacts) are owned by their
subsystems (docs 02/07) and arrive in later phases. Concrete storage
technologies per store are a deferred build-phase decision (doc 09 §12 item 4).
"""

from __future__ import annotations

from algroww.foundation.database.references import VersionRef
from algroww.foundation.database.stores import (
    AppendOnlyStore,
    InMemoryAppendOnlyStore,
    InMemoryVersionedArtifactStore,
    VersionedArtifactStore,
)

__all__ = [
    "AppendOnlyStore",
    "InMemoryAppendOnlyStore",
    "InMemoryVersionedArtifactStore",
    "VersionRef",
    "VersionedArtifactStore",
]

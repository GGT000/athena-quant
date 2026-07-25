"""Versioned references — the "versioned handle" mechanism (doc 07 §4.4).

Provenance throughout Algroww is by *versioned reference*, never by a mutable
"latest" pointer (doc 07 §4.4, §4.5): a run records the exact data-snapshot
version and code versions it consumed, so the reference cannot silently drift.
These value types are that mechanism. They are pure identifiers — they carry no
content — so the Database Layer can hand them upward without leaking storage
technology (doc 09 §8.3).
"""

from __future__ import annotations

from dataclasses import dataclass

from algroww.foundation.core.errors import ContractViolation


def _clean(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise ContractViolation(f"{field} must be a str, got {type(value).__name__}")
    cleaned = value.strip()
    if not cleaned:
        raise ContractViolation(f"{field} must be non-empty")
    return cleaned


@dataclass(frozen=True, slots=True)
class VersionRef:
    """An immutable, versioned handle to a stored artifact or snapshot.

    ``store`` names the logical store (e.g., a data snapshot, a code artifact);
    ``version`` is the immutable version identifier within it. Because both are
    fixed at construction and the type is frozen, a reference always denotes the
    same content — the property the experiment ledger relies on for
    reproducibility (doc 07 §5).
    """

    store: str
    version: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "store", _clean(self.store, "store"))
        object.__setattr__(self, "version", _clean(self.version, "version"))

    def __str__(self) -> str:
        return f"{self.store}@{self.version}"

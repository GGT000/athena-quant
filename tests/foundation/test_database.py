"""Database-layer tests (doc 09 §8): versioned references and append-only /
versioned-artifact integrity.
"""

from __future__ import annotations

import pytest

from algroww.foundation.core.errors import ContractViolation, StorageIntegrityError
from algroww.foundation.database.references import VersionRef
from algroww.foundation.database.stores import (
    InMemoryAppendOnlyStore,
    InMemoryVersionedArtifactStore,
)


def test_version_ref_is_frozen_and_validated() -> None:
    ref = VersionRef(store="snapshot", version="v1")
    assert str(ref) == "snapshot@v1"
    with pytest.raises(ContractViolation):
        VersionRef(store="  ", version="v1")


def test_append_only_store_appends_and_reads() -> None:
    store: InMemoryAppendOnlyStore[int] = InMemoryAppendOnlyStore()
    store.append(1)
    store.append(2)
    assert list(store) == [1, 2]
    assert len(store) == 2


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.__setitem__(0, 99),
        lambda s: s.__delitem__(0),
        lambda s: s.insert(0, 99),
        lambda s: s.pop(),
        lambda s: s.clear(),
        lambda s: s.remove(1),
        lambda s: s.sort(),
        lambda s: s.reverse(),
    ],
)
def test_append_only_store_rejects_in_place_mutation(mutate: object) -> None:
    store: InMemoryAppendOnlyStore[int] = InMemoryAppendOnlyStore()
    store.append(1)
    with pytest.raises(StorageIntegrityError):
        mutate(store)  # type: ignore[operator]


def test_artifact_store_round_trips() -> None:
    store = InMemoryVersionedArtifactStore()
    ref = store.put("model-v1", b"weights")
    assert store.get(ref) == b"weights"


def test_artifact_store_is_idempotent_for_identical_content() -> None:
    store = InMemoryVersionedArtifactStore()
    first = store.put("model-v1", b"weights")
    second = store.put("model-v1", b"weights")
    assert first == second


def test_artifact_store_rejects_version_reuse_with_new_content() -> None:
    store = InMemoryVersionedArtifactStore()
    store.put("model-v1", b"weights")
    with pytest.raises(StorageIntegrityError):
        store.put("model-v1", b"different")


def test_artifact_store_missing_reference_is_an_error() -> None:
    store = InMemoryVersionedArtifactStore()
    with pytest.raises(StorageIntegrityError):
        store.get(VersionRef(store="artifacts", version="absent"))

"""Smoke test: the architecture ring packages import cleanly.

This locks the doc-01 §9 ring decomposition as an importable baseline. Real
subsystem tests arrive with their implementations in Phase 0.
"""

import importlib

import pytest

RING_PACKAGES = [
    "algroww",
    "algroww.foundation",
    "algroww.data",
    "algroww.domain",
    "algroww.execution",
    "algroww.research",
]


@pytest.mark.parametrize("module_name", RING_PACKAGES)
def test_ring_package_imports(module_name: str) -> None:
    assert importlib.import_module(module_name) is not None

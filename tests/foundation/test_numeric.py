"""Decimal-context tests (doc 00 §14, doc 03 §5).

Byte-identical reproducibility rests on a pinned, explicit precision rather than the
interpreter default. These tests prove the pin is installed and that the composition
root installs it, so no dependency can silently move the precision out from under a
``Decimal.sqrt`` or division and change a result.
"""

from __future__ import annotations

from decimal import getcontext, localcontext

from algroww.foundation.composition import CompositionRoot
from algroww.foundation.config.loader import MappingConfigLoader
from algroww.foundation.core.numeric import DECIMAL_PRECISION, install_decimal_context

_BACKTEST = {
    "run_mode": "backtest",
    "environment": "dev",
    "random_seed": 1,
    "simulation_start": "2024-01-01T09:15:00+00:00",
}


def test_install_sets_the_pinned_precision() -> None:
    # A rogue dependency drops precision; installing the context restores the pin.
    with localcontext():
        getcontext().prec = 5
        install_decimal_context()
        assert getcontext().prec == DECIMAL_PRECISION


def test_build_pins_the_decimal_context_before_anything_computes() -> None:
    with localcontext():
        getcontext().prec = 7  # simulate a corrupted ambient context
        CompositionRoot(MappingConfigLoader(_BACKTEST)).build()
        # Step 0 of the startup sequence pinned it back, before any construction.
        assert getcontext().prec == DECIMAL_PRECISION

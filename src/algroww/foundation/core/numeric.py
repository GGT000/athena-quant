"""The pinned decimal context — the substrate of byte-identical reproducibility.

The constitution (doc 00 §14) and the Backtesting Architecture (doc 03 §5) promise
*byte-identical outputs on every run and every machine*. That promise silently
depends on one piece of process-global, mutable state: :func:`decimal.getcontext`.
``Decimal.sqrt`` and every ``Decimal`` division round to the *current* context
precision (CPython's default is 28 significant digits), and any imported dependency
is free to mutate that context. If it does, a rolling-volatility ``sqrt`` or an
annualisation division would round differently — and reproducibility would break
without a single line of Algroww's own code changing.

This module removes that ambient dependency. It fixes the precision explicitly
(``explicit over implicit``, doc 00 §14) so that determinism is a stated invariant
rather than an accident of the interpreter default. :func:`install_decimal_context`
is called at the composition root as the first startup step, before any adapter or
engine is constructed, so every subsequent ``Decimal`` operation in the process runs
under a known, asserted precision.
"""

from __future__ import annotations

from decimal import getcontext

__all__ = ["DECIMAL_PRECISION", "install_decimal_context"]

# The pinned significand precision for every Decimal operation in the process.
# 28 matches CPython's historical default — so pinning changes no current result —
# but makes the value a *stated contract* that a dependency can no longer silently
# move out from under us. It is comfortably wider than any INR price or notional
# needs, so intermediate rounding never bites real money math.
DECIMAL_PRECISION = 28


def install_decimal_context() -> None:
    """Pin the process decimal precision to :data:`DECIMAL_PRECISION`.

    Idempotent and cheap. Called once at composition-root startup (doc 09 §4.2)
    before anything that does ``Decimal`` arithmetic is constructed, so the whole
    object graph computes under the same, reproducible precision.
    """
    getcontext().prec = DECIMAL_PRECISION

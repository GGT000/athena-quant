"""Shared pipeline-driver building blocks (doc 01 §4.13, doc 03 §6).

The Backtesting Engine and the Live Runtime are *peers* — both drive the identical
Feature -> Strategy -> Portfolio -> Risk core, one over simulated time and one over
wall-clock time (doc 01 §7 rule 11). The protective, mode-agnostic pieces of that drive
therefore belong to neither driver exclusively; they live here so both consume one
implementation and cannot drift apart:

- ``_Decide`` — the single pluggable seam: how a point-in-time observation becomes a
  proposed target. Single- and multi-strategy drives differ *only* in this callable.
- ``RejectedTarget`` — a risk refusal recorded as first-class control flow (doc 05 §5.4),
  produced identically whether the driver runs in backtest or live.
- ``observe`` — the anti-lookahead observation seam: everything a strategy sees flows
  through one point-in-time query (doc 02 §7), in both modes.
- ``apply_fill`` / ``settle_cash`` / ``account_value`` — the position-book, cash, and
  marked-to-market accounting a driver keeps so it can emit an equity timeline (doc 11 §4).

This module holds no loop and no mode logic. The backtest loop (``_drive``) and the live
tick (``LiveRuntime.tick``) each sequence these pieces; the difference between them —
simulated calendar vs. wall-clock ticks, and the backtest-only settlement invariant — is
expressed by each driver, not here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from algroww.data.market_data import MarketDataPort
from algroww.domain.portfolio import TargetPortfolio
from algroww.domain.risk import RiskVerdict
from algroww.domain.strategy import Observation
from algroww.execution.broker import Fill, OrderSide
from algroww.foundation.core.identifiers import Symbol

# How intent becomes a proposed target: the one step that differs between the single- and
# multi-strategy drives. Everything else a driver does is shared (doc 05 §2).
_Decide = Callable[[datetime, Observation, Mapping[Symbol, Decimal]], TargetPortfolio]


@dataclass(frozen=True, slots=True)
class RejectedTarget:
    """A target the Risk Engine refused, recorded as first-class control flow (doc 05 §5.4).

    A risk rejection is data, not an error: it is recorded so the run's honest outcome
    includes every target that was proposed and refused, in both backtest and live.
    """

    as_of: datetime
    verdict: RiskVerdict


def observe(
    market_data: MarketDataPort, universe: Sequence[Symbol], as_of: datetime
) -> Observation:
    """Observe the market strictly as of ``as_of`` — the anti-lookahead seam (doc 02 §7).

    Only what is knowable at the decision instant enters the observation. Everything a
    strategy sees flows through this one point-in-time query, so no driver can hand a
    strategy a future bar regardless of whether time is simulated or real.
    """
    bars = {}
    for symbol in universe:
        bar = market_data.bar_as_of(symbol, as_of)
        if bar is not None:
            bars[symbol] = bar
    return Observation(as_of=as_of, bars=bars)


def apply_fill(positions: dict[Symbol, int], fill: Fill) -> None:
    """Apply a fill to a driver's local position book (BUY adds, SELL subtracts)."""
    signed = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
    positions[fill.symbol] = positions.get(fill.symbol, 0) + signed


def settle_cash(cash: Decimal, fill: Fill) -> Decimal:
    """Move cash by the traded notional net of the fill's statutory charges (doc 03 §8).

    A BUY spends notional plus charges; a SELL receives notional less charges. Charges
    always leave the account regardless of side.
    """
    notional = fill.price * fill.quantity
    if fill.side is OrderSide.BUY:
        return cash - notional - fill.charges.total
    return cash + notional - fill.charges.total


def account_value(
    cash: Decimal, positions: Mapping[Symbol, int], last_price: Mapping[Symbol, Decimal]
) -> Decimal:
    """Total account value = cash + positions marked at their last observed price.

    A held symbol always has a price: it was priced when its fill settled (seeded from
    the fill) and refreshed at every observation. Flat positions contribute nothing and
    are skipped. Marks are last-observed (carry-forward), never a future price, so the
    value carries no lookahead.
    """
    value = cash
    for symbol, quantity in positions.items():
        if quantity == 0:
            continue
        price = last_price.get(symbol)
        if price is not None:
            value += price * quantity
    return value

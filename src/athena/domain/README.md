# `athena.domain`

Core domain ring (docs 03/04/05): the stable, abstract trading/research core and its pipeline drivers.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Feature Engine, Strategy Engine, Portfolio Engine, Risk Engine, and the pipeline drivers Backtesting Engine (simulated time) and Live Runtime (wall-clock time). Contracts (feature/strategy/model/portfolio/risk) live here.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

**Present (Phase 1 slice):** `features` (the `FeatureEngine` and `FeatureRegistry`, the `Feature` port with `FeatureId`/`FeatureValue` value types, and the reference features `SimpleMovingAverage`/`Momentum`/`RollingVolatility`/`PriceToMovingAverageRatio`/`CrossSectionalRank` — point-in-time inputs to decisions, never decisions, with insufficient data as an explicit state, doc 04 §4/§10), `strategy` (the `Strategy` port, `Intent`/`Observation` value types, `BuyAndHoldStrategy`, and `FeatureThresholdStrategy` — the first strategy that consumes the Feature Engine as-of `K`, doc 04 §8), `portfolio` (the `PortfolioEngine`, the `PortfolioConstructor` port, `WeightedConstructor` reference, and the `TargetPortfolio` value type — construction *proposes* an absolute target, doc 05), `risk` (the independent `RiskEngine` gate, the `RiskRule` port with `MaxWeightRule`/`MaxPositionValueRule` references, the `RiskState`/`RuleResult`/`RiskVerdict` value types, and the concrete `KillSwitch` — the engine *disposes*, approving or rejecting each proposed target, doc 05 §5), and `backtesting` (the `BacktestingEngine` driver, which routes only Risk-approved targets, plus `BacktestResult` and `RejectedTarget`). The Risk gate is unbypassable: no path reaches the broker without a verdict.


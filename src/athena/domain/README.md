# `athena.domain`

Core domain ring (docs 03/04/05): the stable, abstract trading/research core and its pipeline drivers.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Feature Engine, Strategy Engine, Portfolio Engine, Risk Engine, and the pipeline drivers Backtesting Engine (simulated time) and Live Runtime (wall-clock time). Contracts (feature/strategy/model/portfolio/risk) live here.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.

**Present (Phase 1 slice):** `strategy` (the `Strategy` port, `Intent`/`Observation` value types, and `BuyAndHoldStrategy` reference), `portfolio` (the `PortfolioEngine`, the `PortfolioConstructor` port, `WeightedConstructor` reference, and the `TargetPortfolio` value type — construction *proposes* an absolute target, doc 05), `risk` (the independent `RiskEngine` gate, the `RiskRule` port with `MaxWeightRule`/`MaxPositionValueRule` references, the `RiskState`/`RuleResult`/`RiskVerdict` value types, and the concrete `KillSwitch` — the engine *disposes*, approving or rejecting each proposed target, doc 05 §5), and `backtesting` (the `BacktestingEngine` driver, which routes only Risk-approved targets, plus `BacktestResult` and `RejectedTarget`). The Risk gate is unbypassable: no path reaches the broker without a verdict.


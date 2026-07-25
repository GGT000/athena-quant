# Project Algroww — Documentation Index

This folder holds the authoritative, numbered architecture documentation for Project Algroww. Each document derives from and must remain consistent with the ones above it; where two conflict, the lower-numbered (higher) document prevails until amended.

> **New here? Start with [`00_PROJECT_SPEC.md`](00_PROJECT_SPEC.md)** — the constitution — then read in order.

## Design lineage

| Doc | Scope |
|-----|-------|
| [`00_PROJECT_SPEC.md`](00_PROJECT_SPEC.md) | Constitution — vision, principles, research philosophy |
| [`01_SYSTEM_ARCHITECTURE.md`](01_SYSTEM_ARCHITECTURE.md) | System blueprint — subsystems, dependency rules, flows |
| [`02_DATA_ARCHITECTURE.md`](02_DATA_ARCHITECTURE.md) | Data layer — point-in-time, survivorship-free, corporate actions |
| [`03_BACKTESTING_ARCHITECTURE.md`](03_BACKTESTING_ARCHITECTURE.md) | Backtesting & simulation — no-lookahead, deterministic, reproducible |
| [`04_STRATEGY_AND_FEATURE_ARCHITECTURE.md`](04_STRATEGY_AND_FEATURE_ARCHITECTURE.md) | Feature & strategy contracts, ML integration |
| [`05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`](05_PORTFOLIO_AND_RISK_ARCHITECTURE.md) | Portfolio construction & independent risk gate |
| [`06_EXECUTION_AND_BROKER_ARCHITECTURE.md`](06_EXECUTION_AND_BROKER_ARCHITECTURE.md) | Execution & broker-agnostic routing |
| [`07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md`](07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md) | Experiment ledger & compounding knowledge base |
| [`08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`](08_RESEARCH_LIFECYCLE_ARCHITECTURE.md) | Research Engine — gated scientific lifecycle |
| [`09_PLATFORM_SERVICES_ARCHITECTURE.md`](09_PLATFORM_SERVICES_ARCHITECTURE.md) | Cross-cutting foundation (config, logging, monitoring, infra, DB) |
| [`10_AI_INTEGRATION_ARCHITECTURE.md`](10_AI_INTEGRATION_ARCHITECTURE.md) | Bounded AI research-collaborator surface |
| [`11_ANALYTICS_ARCHITECTURE.md`](11_ANALYTICS_ARCHITECTURE.md) | Analytics — versioned metrics, tax-aware total return |

## Reference & process

| Doc | Purpose |
|-----|---------|
| [`GLOSSARY.md`](GLOSSARY.md) | Precise definitions of cross-cutting terms (`K`, bitemporal, intent/target/order, ports/adapters, …) |
| [`adr/`](adr/README.md) | Architecture Decision Records — significant, immutable, dated decisions |
| [`99_ROADMAP.md`](99_ROADMAP.md) | Phase sequence, milestones, and progress |

## Status

The architecture design phase is complete (docs `00`–`11`). Implementation begins with **Phase 0 — Foundations & Contracts**; see [`99_ROADMAP.md`](99_ROADMAP.md).

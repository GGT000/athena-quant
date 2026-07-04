# Project Athena

**Athena is an AI-assisted quantitative research operating system for the Indian financial markets.**

It is **not** a trading bot. Athena is the machinery *around* trading — the system a single quantitative researcher uses to **discover, validate, compare, optimize, and (eventually) deploy** systematic strategies on NSE equities, ETFs, and indices, with futures and options planned for later phases. It optimizes for **research velocity and honesty**, not execution latency: every strategy is treated as a scientific hypothesis, every experiment is reproducible, and knowledge compounds permanently.

> **Start here → [`docs/00_PROJECT_SPEC.md`](docs/00_PROJECT_SPEC.md)** — the constitutional document that defines what Athena is, why it exists, and the principles that govern every design decision.

## Documentation

The architecture is specified as a numbered, authoritative lineage. Each document derives from and must remain consistent with the ones above it.

| Doc | Scope |
|-----|-------|
| [`00_PROJECT_SPEC.md`](docs/00_PROJECT_SPEC.md) | Constitution — vision, principles, research philosophy |
| [`01_SYSTEM_ARCHITECTURE.md`](docs/01_SYSTEM_ARCHITECTURE.md) | System blueprint — subsystems, dependency rules, flows |
| [`02_DATA_ARCHITECTURE.md`](docs/02_DATA_ARCHITECTURE.md) | Data layer — point-in-time, survivorship-free, corporate actions |
| [`03_BACKTESTING_ARCHITECTURE.md`](docs/03_BACKTESTING_ARCHITECTURE.md) | Backtesting & simulation — no-lookahead, deterministic, reproducible |
| [`04_STRATEGY_AND_FEATURE_ARCHITECTURE.md`](docs/04_STRATEGY_AND_FEATURE_ARCHITECTURE.md) | Feature & strategy contracts, ML integration |
| [`05_PORTFOLIO_AND_RISK_ARCHITECTURE.md`](docs/05_PORTFOLIO_AND_RISK_ARCHITECTURE.md) | Portfolio construction & independent risk gate |
| [`06_EXECUTION_AND_BROKER_ARCHITECTURE.md`](docs/06_EXECUTION_AND_BROKER_ARCHITECTURE.md) | Execution & broker-agnostic routing |
| [`07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md`](docs/07_EXPERIMENT_AND_KNOWLEDGE_ARCHITECTURE.md) | Experiment ledger & compounding knowledge base |
| [`08_RESEARCH_LIFECYCLE_ARCHITECTURE.md`](docs/08_RESEARCH_LIFECYCLE_ARCHITECTURE.md) | Research Engine — gated scientific lifecycle |
| [`09_PLATFORM_SERVICES_ARCHITECTURE.md`](docs/09_PLATFORM_SERVICES_ARCHITECTURE.md) | Cross-cutting foundation (config, logging, monitoring, infra, DB) |
| [`10_AI_INTEGRATION_ARCHITECTURE.md`](docs/10_AI_INTEGRATION_ARCHITECTURE.md) | Bounded AI research-collaborator surface |
| [`11_ANALYTICS_ARCHITECTURE.md`](docs/11_ANALYTICS_ARCHITECTURE.md) | Analytics — versioned metrics, tax-aware total return |
| [`99_ROADMAP.md`](docs/99_ROADMAP.md) | Phase sequence, milestones, and progress |

The architecture design phase is complete (docs `00`–`11`).

## Repository Layout

| Path | Purpose |
|------|---------|
| `docs/` | Authoritative design documents (above) |
| `src/` | Source code — `src/athena/` ring packages (`foundation`/`data`/`domain`/`execution`/`research`); module layout within each established in Phase 0 (see `01` §9) |
| `tests/` | Unit, contract, and integration tests |
| `research/` | Exploratory research notes and references |
| `notebooks/` | Interactive exploration (never the home of production logic) |
| `experiments/` | Recorded experiment outputs/artifacts |
| `data/` | Market data by reference (`raw`/`processed`/`external` are git-ignored) |
| `scripts/` | Operational tooling |
| `config/` | Explicit, version-controlled run parameters (secrets never committed) |

## Status

**Architecture design phase complete.** The full architecture documentation (docs `00`–`11`) is written; implementation begins with **Phase 0 — Foundations & Contracts** (see [`docs/99_ROADMAP.md`](docs/99_ROADMAP.md)).

## Setup

Create a virtual environment and install dependencies:

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt
```

## License

Add license info here.

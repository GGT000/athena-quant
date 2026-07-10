# ADR-0003: Dependency injection via a hand-wired composition root

- **Status:** Accepted
- **Date:** 2026-07-10
- **Deciders:** Project owner
- **Related:** `01_SYSTEM_ARCHITECTURE.md` §8, §10; `09_PLATFORM_SERVICES_ARCHITECTURE.md` §4.2; `00_PROJECT_SPEC.md` §8 (Design Principles)

## Context

The architecture mandates dependency injection everywhere (`00` §8, `01` §8): subsystems never construct their own collaborators (data sources, brokers, clocks, RNGs) — these are supplied from outside. The composition root (`09` §4.2) is the single place where concrete adapters are constructed and injected into ports, and where run mode (backtest/paper/live) is chosen by *wiring*, not by branching. The *mechanism* for DI was left open (`09` §12 open item 5).

## Decision

We will use a **hand-wired composition root** — plain Python constructor injection, assembled explicitly in one place — with **no DI framework**.

- Ports are expressed as typed interfaces (`typing.Protocol` / abstract base classes); adapters implement them.
- The composition root constructs the object graph in the validated startup sequence of `09` §4.2 (load+validate config → select mode → resolve secrets → construct clock → construct edge adapters → construct core → construct driver → wire cross-cutting services).
- No runtime magic, no reflection-based container, no framework dependency.

## Alternatives considered

- **A DI framework (e.g., `dependency-injector`)** — declarative wiring and lifecycle management, but adds a dependency, indirection, and framework-specific concepts that reduce legibility. For a single-maintainer platform whose code is frequently read and modified by AI assistants, explicit construction is easier to reason about and verify.
- **Service-locator / global registry** — rejected outright: it reintroduces hidden global state, which the constitution forbids and which breaks testability and reproducibility.

## Consequences

- **Easier:** maximum legibility (the entire object graph is visible in one place); trivial to inject fakes/simulated adapters in tests; no framework to learn or depend on; the AI-scaffolding role (`10`) can follow an explicit, mechanical wiring pattern.
- **Harder / obligations:** the composition root is written and maintained by hand and will grow as subsystems are added — accepted deliberately, since that growth is explicit and reviewable rather than hidden in framework configuration. If wiring ever becomes unwieldy, this ADR can be superseded, but the bar is high.

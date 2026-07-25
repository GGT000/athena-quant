# `algroww.foundation`

Cross-cutting foundation (doc 09): mechanism, never policy; depends on nothing above.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4 and `docs/09` §3):** Core
Infrastructure (composition root, injectable clock, event bus, error taxonomy,
identifiers/value types), Configuration, Logging, System-Health Monitoring,
Database Layer (storage contracts).

## Module layout (established in Phase 0)

The doc 09 §3 components map to subpackages so the layout communicates the design:

| Package | Doc 09 § | Status |
|---|---|---|
| `core/` | §4 | **Implemented** — `errors`, `identifiers`, `clock`, `events` (pure primitives; nothing here imports `config` or any outer ring). |
| `composition.py` | §4.2 | **Implemented** — the composition root. It is the *assembler* for the whole foundation, so it sits one level above `core` (which must stay dependency-free) and depends on both `core` and `config`. |
| `config/` | §5 | **Implemented** — `models` (`RunMode`, `AlgrowwConfig`), `loader` (`MappingConfigLoader` + `TomlConfigLoader`, per ADR-0004), `secrets`. |
| `logging/` | §6 | **Implemented** — `core` (`StructuredLogger`, `LogSink`, `CorrelationContext`); clock-stamped, immutable records. |
| `monitoring/` | §7 | **Implemented** — `core` (`HealthMonitor`, `HealthCheck`, signal-only `KillSwitchSignal`, `AlertChannel`). |
| `database/` | §8 | **Implemented** — `references` (`VersionRef`), `stores` (append-only + versioned-artifact contracts and in-memory reference impls). |

Dependency direction is inward only (doc 01 §7): `config` may depend on `core`;
`core` depends on nothing in the foundation; `composition` depends on both.
Nothing here may depend on an outer ring's implementation.

The steps of the composition root's startup sequence that construct edge
adapters, the core pipeline, and the driver (doc 09 §4.2 steps 5-7) are present as
explicit, named extension points; later phases fill them in.


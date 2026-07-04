# `athena.foundation`

Cross-cutting foundation (doc 09): mechanism, never policy; depends on nothing above.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Core Infrastructure (composition root, injectable clock, event bus, error taxonomy), Configuration, Logging, System-Health Monitoring, Database Layer (storage contracts).

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.


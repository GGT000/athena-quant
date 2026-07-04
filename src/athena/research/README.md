# `athena.research`

Research & knowledge ring (docs 07/08/10/11): orchestration, memory, analysis, and the AI surface.

**Subsystems (per `docs/01_SYSTEM_ARCHITECTURE.md` §3-§4):** Research Engine (gated lifecycle), Experiment Manager (immutable ledger + knowledge base + hypothesis registry), Analytics (versioned metrics), Live-vs-Expected Surveillance, AI Integration Surface.

This package's internal module layout is established during **Phase 0 - Foundations & Contracts** (see `docs/99_ROADMAP.md`). Dependencies point inward only (doc 01 §7); nothing here may depend on an outer ring's implementation.


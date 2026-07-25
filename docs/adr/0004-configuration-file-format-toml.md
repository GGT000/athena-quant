# ADR-0004: Configuration file format — TOML via stdlib `tomllib`

- **Status:** Accepted
- **Date:** 2026-07-10
- **Deciders:** Project owner
- **Related:** `09_PLATFORM_SERVICES_ARCHITECTURE.md` §5 (Configuration), §12 item 1; `00_PROJECT_SPEC.md` §13 (Technology Stack Rationale); ADR-0003 (hand-wired composition root)

## Context

Doc 09 §5 requires configuration to be a *single validated source*, injected rather than fetched globally, with secrets held by reference. To keep the on-disk *format* from blocking Phase 0, the loader was split: a format-specific step parses bytes into a plain mapping, and `MappingConfigLoader` turns that mapping into a validated `AlgrowwConfig` (all shape and cross-field checks in one place). Doc 09 §12 item 1 left the concrete file format open. Phase 0 now needs a file-backed loader so a run can be configured from disk rather than an in-memory mapping.

## Decision

Configuration files are **TOML**, parsed by the **standard-library `tomllib`** (Python 3.11+). `TomlConfigLoader(path)` reads the file, decodes UTF-8, parses with `tomllib`, and delegates to `MappingConfigLoader` for all validation — the adapter adds **no parallel validation path**. Native TOML datetimes flow straight through to `simulation_start`. Every failure (missing file, unreadable bytes, malformed TOML) surfaces as `ConfigurationError`, so a bad file fails at startup's edge rather than deep in the object graph.

## Alternatives considered

- **YAML (PyYAML)** — familiar and widely used, but adds a third-party dependency, has looser typing, and is historically error-prone (implicit type coercion, indentation sensitivity, unsafe-load foot-guns). Rejected for a single-operator, correctness-first config surface.
- **JSON** — dependency-free and typed, but no comments and no native datetime type; poor ergonomics for a hand-edited operator config.
- **Environment variables only** — good for secrets (already handled by reference via `SecretResolver`), but awkward for structured/nested config and offers no single reviewable artifact.
- **Custom `.env`/INI** — weaker typing than TOML and no standard parser with datetime support.

## Consequences

- **Easier:** zero new dependencies; typed scalars and native datetimes; format consistent with `pyproject.toml`; validation stays centralized in `MappingConfigLoader`, so adding another format later is a thin adapter, not a second validator.
- **Harder / obligations:** operators edit TOML (a mild learning curve vs. YAML for some); **environment overlays and layered/profile configuration remain deferred** (doc 09 §12 item 1) and must, when added, still funnel through the one validated mapping path.

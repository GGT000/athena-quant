# ADR-0002: Toolchain — uv, Python 3.12, ruff, mypy (strict), pytest

- **Status:** Accepted
- **Date:** 2026-07-10
- **Deciders:** Project owner
- **Related:** `00_PROJECT_SPEC.md` §13 (Technology Stack Rationale), §14 (Coding Standards), §16 (Testing Philosophy); `09_PLATFORM_SERVICES_ARCHITECTURE.md` §12

## Context

Phase 0 cannot begin without a fixed toolchain. The constitution (`00` §13) requires: a mature numerical/data ecosystem (Python), strong typing at the seams, reproducible installs with pinned dependencies and isolated environments, and first-class testing. The repository previously had an empty `requirements.txt`, a placeholder test, `requires-python = ">=3.8"`, and no linter/type-checker/test configuration.

## Decision

We will standardize the Phase 0 toolchain as:

- **Package/dependency manager: `uv`** — dependencies declared in `pyproject.toml`, resolved and locked in `uv.lock` (committed), environment created via `uv sync`. `uv` also manages the Python interpreter.
- **Python: 3.12** (`requires-python = ">=3.12"`), pinned as the modern floor so current typing features are available.
- **Lint + format: `ruff`** (line length 100; rule sets `E,F,I,UP,B,SIM`).
- **Type checking: `mypy` in `strict` mode** over `src` and `tests` — the enforcement of the constitution's "strong typing at the seams."
- **Tests: `pytest`** with `src`-layout (`pythonpath = ["src"]`, package under `src/algroww/`).

Dev tools live in a `[dependency-groups] dev` group. The `.venv` is git-ignored; `uv.lock` is committed for reproducibility.

## Alternatives considered

- **Poetry** — mature and lockfile-based, but slower and heavier than `uv`; `uv` unifies interpreter + dependency + venv management in one fast tool.
- **pip + venv + requirements.txt** — simplest and already scaffolded, but no first-class lockfile and no integrated interpreter management; weaker reproducibility guarantee.
- **conda/mamba** — strong for binary scientific stacks, but heavier than needed for a pure-Python core; can be revisited if native-dependency pain emerges.
- **Keeping Python 3.8** — rejected; too old for the typing the architecture leans on.

## Consequences

- **Easier:** reproducible, fast installs (`uv sync`); one tool for interpreter + deps + venv; strict typing and linting enforce the coding standards from day one; `requirements.txt` retained only as a pointer to `uv`.
- **Harder / obligations:** contributors must install `uv`; `uv.lock` must be kept current and committed with dependency changes; new code must pass `ruff`, `mypy --strict`, and `pytest` (candidate CI gates).

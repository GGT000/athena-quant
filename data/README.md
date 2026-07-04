# Data

Market data storage, owned by the Data / Database layers **by reference** (see
`docs/02_DATA_ARCHITECTURE.md` and `docs/01_SYSTEM_ARCHITECTURE.md` §9).

Data is never mixed into source and is versioned by reference so that any result
can name the exact snapshot that produced it.

## Subdirectories (git-ignored)

These hold actual data files and are excluded from version control via `.gitignore`:

- `raw/`       — immutable source-of-record data exactly as ingested (e.g., NSE Bhavcopy)
- `processed/` — normalized / derived artifacts (e.g., adjusted OHLCV, feature caches)
- `external/`  — third-party datasets (e.g., Yahoo Finance cross-check, corporate actions)

The four-store market-data model (Raw OHLCV, Corporate Actions, Adjustment Factors,
derived Adjusted OHLCV) is specified in `docs/02_DATA_ARCHITECTURE.md` §5.6. Concrete
storage technology is a Phase 0/1 build decision behind the storage contracts.

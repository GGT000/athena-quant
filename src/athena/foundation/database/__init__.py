"""Database Layer (doc 09 §8): persistence behind storage contracts for the four
stores (market-data, experiment ledger, knowledge base, model artifacts), so
storage technology is swappable and never leaks into the domain.

Module layout established in Phase 0; concrete storage technologies per store are
a deferred build-phase decision (doc 09 §12 item 4). No implementation yet.
"""

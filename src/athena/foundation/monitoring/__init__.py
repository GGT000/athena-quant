"""System-Health Monitoring (doc 09 §7): operational health/liveness observation
and alerting; may signal the kill-switch but never places or cancels orders.

Distinct from live-vs-expected *surveillance* (doc 01 §4.19), which lives in the
Research ring because it reads the knowledge base. Module layout established in
Phase 0; alerting channels are a deferred build-phase decision (doc 09 §12
item 3). No implementation yet.
"""

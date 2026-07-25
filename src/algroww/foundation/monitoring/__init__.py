"""System-Health Monitoring (doc 09 §7): operational health/liveness observation
and alerting; may signal the kill-switch but never places or cancels orders.

Distinct from live-vs-expected *surveillance* (doc 01 §4.19), which lives in the
Research ring because it reads the knowledge base. Concrete alerting channels and
checks are a deferred build-phase decision (doc 09 §12 item 3).
"""

from __future__ import annotations

from algroww.foundation.monitoring.core import (
    AlertChannel,
    HealthCheck,
    HealthMonitor,
    HealthResult,
    HealthStatus,
    KillSwitchSignal,
)

__all__ = [
    "AlertChannel",
    "HealthCheck",
    "HealthMonitor",
    "HealthResult",
    "HealthStatus",
    "KillSwitchSignal",
]

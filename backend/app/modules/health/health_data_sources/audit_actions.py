"""Audit actions written by the health data sources: which credential writes a user's health data.

Ids are stable forever: rows outlive the code.
"""

import jasil.audit as jasil_audit

HEALTH_DATA_SOURCE_CREATE = jasil_audit.AuditAction(
    id="health.data_source.create",
    category=jasil_audit.Category.INTEGRATION,
    severity=jasil_audit.Severity.LOW,
    description_key="audit.health.data_source.create",
    description_default="An API key started writing health data as a new source",
)

HEALTH_DATA_SOURCE_BIND_KEY = jasil_audit.AuditAction(
    id="health.data_source.bind_key",
    category=jasil_audit.Category.INTEGRATION,
    severity=jasil_audit.Severity.LOW,
    description_key="audit.health.data_source.bind_key",
    description_default="The API key a health data source writes with changed",
)

#: Every action this package writes, registered by the composition root.
ACTIONS: tuple[jasil_audit.AuditAction, ...] = (HEALTH_DATA_SOURCE_CREATE, HEALTH_DATA_SOURCE_BIND_KEY)

"""Shared verified engineering calculation report generation.

The module is local-only: renderers consume the shared report model, never
fetch remote resources, and fail closed on stale/unverified inputs.
"""
from __future__ import annotations

REPORT_SCHEMA_VERSION = "engineering-report-v1"
MAX_REPORT_BYTES = 25_000_000


class ReportError(RuntimeError):
    """Base reporting failure with a machine-readable prefix."""


class ReportGateError(ReportError):
    """Verified/stale/provenance gate rejected report generation."""


class ReportLimitError(ReportError):
    """Bounded report resource or output-size gate failed."""

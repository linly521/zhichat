"""Thread-safe, process-local counters and redacted tool-call logging."""

import json
import logging
from collections.abc import Mapping, Sequence
from threading import Lock
from typing import Any


logger = logging.getLogger(__name__)

_OUTCOMES = frozenset({"success", "format_error", "business_miss", "system_error"})
_COUNTERS = (
    "total", "success", "format_error", "business_miss", "system_error",
    "retry", "retry_exhausted",
)
_lock = Lock()
_metrics: dict[str, dict[str, Any]] = {}


def _new_counters() -> dict[str, Any]:
    return {**dict.fromkeys(_COUNTERS, 0), "validation_errors": {}}


def _received_preview(value: Any) -> str:
    # Limit the value before encoding, and escape line breaks for one-line logs.
    preview = str(value)[:60]
    return json.dumps(preview, ensure_ascii=False)


def record_call(
    tool_name: str,
    outcome: str,
    *,
    retries: int = 0,
    errors: Sequence[Mapping[str, Any]] | None = None,
    retry: bool = False,
    retry_exhausted: bool = False,
    exception_type: str | None = None,
) -> None:
    """Count one completed call and emit exactly one bounded log record.

    ``retry`` counts a correction opportunity returned to the model. Exhausted
    calls count as format errors without granting another correction attempt.
    Only exception class names, never exception messages, belong in this API.
    """
    if outcome not in _OUTCOMES:
        raise ValueError(f"Unknown tool-call outcome: {outcome}")

    field_errors = list(errors or ())
    with _lock:
        counters = _metrics.setdefault(tool_name, _new_counters())
        counters["total"] += 1
        counters[outcome] += 1
        counters["retry"] += int(retry)
        counters["retry_exhausted"] += int(retry_exhausted)
        for error in field_errors:
            field = str(error["field"])
            fields = counters["validation_errors"]
            fields[field] = fields.get(field, 0) + 1

    parts = [f"tool_call tool={tool_name} outcome={outcome} retries={retries}"]
    for error in field_errors:
        field = json.dumps(str(error["field"])[:60], ensure_ascii=False)[1:-1]
        parts.append(
            f"field={field} received={_received_preview(error.get('received'))}"
        )
    if retry_exhausted:
        parts.append("retry_exhausted=true")
    if exception_type:
        # Reject accidental exception messages passed instead of class names.
        safe_type = exception_type if exception_type.isidentifier() else "Exception"
        parts.append(f"exception_type={safe_type}")
    log = logger.info if outcome == "success" else logger.warning
    log("%s", " ".join(parts))


def snapshot() -> dict[str, dict[str, Any]]:
    """Return an independent copy of all per-tool counters."""
    with _lock:
        return {
            tool_name: {
                **counters,
                "validation_errors": dict(counters["validation_errors"]),
            }
            for tool_name, counters in _metrics.items()
        }


def reset() -> None:
    """Clear all counters, primarily for isolated tests."""
    with _lock:
        _metrics.clear()

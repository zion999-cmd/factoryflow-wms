"""Unified structured logging.

One factory, one configuration entry point. Modules never touch the root logger
themselves — they ask for a :class:`BoundLogger`, which always emits a stable
JSON Lines record with the shared context fields attached.

Record shape (P0003.2 §二):
  timestamp, level, service, environment, component, event, message,
  trace_id, correlation_id
  + optional: request_id, task_id, transport_request_id, command_ref,
    warehouse_id, location_id, duration_ms, error_code
  + on exceptions: exception_type, traceback (redacted, truncated)
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from datetime import datetime, timezone
from typing import Any, Mapping

from factoryflow.config import Settings, settings as default_settings
from factoryflow.observability.context import current_context
from factoryflow.observability.redaction import redact_text, safe_traceback, sanitize

SERVICE_LOGGER_NAME = "factoryflow"

#: Fields a caller may pass as structured extras.
OPTIONAL_FIELDS = (
    "request_id",
    "task_id",
    "transport_request_id",
    "command_ref",
    "warehouse_id",
    "location_id",
    "duration_ms",
    "error_code",
)

_HANDLER_MARKER = "_factoryflow_json_handler"

#: Explicit correlation ids an emitter may override per record.
_CORRELATION_FIELDS = frozenset({"trace_id", "request_id", "correlation_id"})


def utc_now_iso() -> str:
    """UTC ISO-8601 with an explicit ``+00:00`` offset."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class JsonFormatter(logging.Formatter):
    """Render one log record as a single JSON object."""

    def __init__(self, service: str, environment: str, max_traceback_chars: int = 4000):
        super().__init__()
        self.service = service
        self.environment = environment
        self.max_traceback_chars = max_traceback_chars

    def format(self, record: logging.LogRecord) -> str:
        ctx = current_context()

        payload: dict[str, Any] = {
            "timestamp": utc_now_iso(),
            "level": record.levelname,
            "service": getattr(record, "service", self.service),
            "environment": self.environment,
            "component": getattr(record, "component", record.name),
            "event": getattr(record, "event", "log"),
            "message": record.getMessage(),
        }

        # Correlation fields come from the ambient context, then any
        # explicit record value overrides it (e.g. an exception handler that
        # runs outside the request context).
        for key, value in ctx.as_log_fields().items():
            payload[key] = value
        for key in ("trace_id", "request_id", "correlation_id"):
            explicit = getattr(record, key, None)
            if explicit is not None:
                payload[key] = explicit

        for field in OPTIONAL_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        details = getattr(record, "details", None)
        if details:
            payload["details"] = details

        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
            payload["traceback"] = safe_traceback(
                "".join(traceback.format_exception(*record.exc_info)),
                max_chars=self.max_traceback_chars,
            )

        # Never serialise arbitrary objects: sanitize() replaces them.
        return json.dumps(sanitize(payload), ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Human-readable single line for local development.

    Applies exactly the same redaction rules as :class:`JsonFormatter` so the
    text format can never leak what the JSON format hides.
    """

    def __init__(self, max_detail_chars: int = 300):
        super().__init__()
        self.max_detail_chars = max_detail_chars

    def format(self, record: logging.LogRecord) -> str:
        ctx = current_context()
        parts = [
            utc_now_iso(),
            record.levelname,
            getattr(record, "component", record.name),
            str(getattr(record, "event", "log")),
        ]
        trace_id = getattr(record, "trace_id", None) or ctx.trace_id
        correlation_id = getattr(record, "correlation_id", None) or ctx.correlation_id
        if trace_id:
            parts.append(f"trace={redact_text(str(trace_id))}")
        if correlation_id:
            parts.append(f"corr={redact_text(str(correlation_id))}")

        message = record.getMessage()
        if message:
            # Redact free text: a careless caller may embed a DSN or token.
            parts.append(redact_text(message))

        # Structured extras: sanitize, then render as compact key=value pairs.
        details: dict[str, Any] = {}
        for field in OPTIONAL_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                details[field] = value
        extra_details = getattr(record, "details", None)
        if extra_details:
            details["details"] = extra_details
        if details:
            rendered = json.dumps(
                sanitize(details), ensure_ascii=False, default=str, sort_keys=True
            )
            if len(rendered) > self.max_detail_chars:
                rendered = rendered[: self.max_detail_chars] + "…"
            parts.append(rendered)

        if record.exc_info and record.exc_info[0] is not None:
            parts.append(f"exception={record.exc_info[0].__name__}")
            parts.append(
                safe_traceback(
                    "".join(traceback.format_exception(*record.exc_info))
                ).replace("\n", " ")
            )
        return " ".join(parts)


class BoundLogger:
    """Logger bound to a component, emitting stable structured records."""

    __slots__ = ("_logger", "_component")

    def __init__(self, logger: logging.Logger, component: str) -> None:
        self._logger = logger
        self._component = component

    def _log(
        self,
        level: int,
        event: str,
        message: str = "",
        *,
        exc_info: bool = False,
        **fields: Any,
    ) -> None:
        extra: dict[str, Any] = {
            "component": self._component,
            "event": event,
        }
        details: dict[str, Any] = {}
        for key, value in fields.items():
            if key in OPTIONAL_FIELDS or key in _CORRELATION_FIELDS:
                extra[key] = value
            else:
                # Free-form extras stay inside a single ``details`` object so
                # the record shape stays stable; redaction still applies.
                details[key] = value
        if details:
            extra["details"] = details
        self._logger.log(level, message, extra=extra, exc_info=exc_info)

    def debug(self, event: str, message: str = "", **fields: Any) -> None:
        self._log(logging.DEBUG, event, message, **fields)

    def info(self, event: str, message: str = "", **fields: Any) -> None:
        self._log(logging.INFO, event, message, **fields)

    def warning(self, event: str, message: str = "", **fields: Any) -> None:
        self._log(logging.WARNING, event, message, **fields)

    def error(
        self, event: str, message: str = "", *, exc_info: bool = False, **fields: Any
    ) -> None:
        self._log(logging.ERROR, event, message, exc_info=exc_info, **fields)

    def exception(self, event: str, message: str = "", **fields: Any) -> None:
        self._log(logging.ERROR, event, message, exc_info=True, **fields)

    def critical(self, event: str, message: str = "", **fields: Any) -> None:
        self._log(logging.CRITICAL, event, message, **fields)


def configure_logging(
    config: Settings | None = None,
    *,
    stream=None,
    force: bool = False,
) -> logging.Logger:
    """Install the shared handler on the ``factoryflow`` logger.

    Idempotent: calling it twice will not duplicate handlers unless ``force``.
    """
    config = config or default_settings
    logger = logging.getLogger(SERVICE_LOGGER_NAME)
    logger.setLevel(config.log_level.upper())
    logger.propagate = False

    if force:
        for handler in list(logger.handlers):
            if getattr(handler, _HANDLER_MARKER, False):
                logger.removeHandler(handler)

    for handler in logger.handlers:
        if getattr(handler, _HANDLER_MARKER, False):
            return logger

    handler = logging.StreamHandler(stream or sys.stdout)
    setattr(handler, _HANDLER_MARKER, True)

    if config.log_format == "text":
        handler.setFormatter(TextFormatter())
    else:
        handler.setFormatter(
            JsonFormatter(
                service=config.service_name,
                environment=str(config.environment),
                max_traceback_chars=config.log_max_traceback_chars,
            )
        )
    logger.addHandler(handler)
    return logger


def reset_logging() -> None:
    """Remove the shared handler (tests only)."""
    logger = logging.getLogger(SERVICE_LOGGER_NAME)
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            logger.removeHandler(handler)
            handler.close()


def get_logger(component: str) -> BoundLogger:
    """Return a component logger. Never creates or mutates the root logger."""
    logger = logging.getLogger(f"{SERVICE_LOGGER_NAME}.{component}")
    if not logger.handlers and not logging.getLogger(SERVICE_LOGGER_NAME).handlers:
        # Safe default before configure_logging() ran: keep records, stay silent.
        logger.addHandler(logging.NullHandler())
    return BoundLogger(logger, component)


def parse_json_line(line: str) -> Mapping[str, Any]:
    """Parse one emitted JSON Lines record (used by tests)."""
    return json.loads(line)

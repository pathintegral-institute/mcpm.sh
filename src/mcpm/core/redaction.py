"""
Redaction of resolved secret values from MCPM output.

Values that MCPM resolves from secret references are registered here. Every log
record, every error MCPM prints, and every error the proxy returns to an MCP client
passes through ``redact``, so those values never reach stderr, client MCP logs, the
terminal, or the access log.
"""

import json
import logging
from collections.abc import Mapping
from urllib.parse import quote

REDACTED = "***"
MIN_SECRET_LENGTH = 8

_secrets: set[str] = set()

# Characters HTTP clients leave unescaped when they normalize a URL's query, path and
# userinfo (the WHATWG URL Standard percent-encode sets, which httpx follows). Space,
# non-ASCII and the other characters are percent-encoded; existing %XX escapes stay.
_PRINTABLE_ASCII = "".join(chr(i) for i in range(0x21, 0x7F))
_URL_COMPONENT_SAFE = [
    "".join(c for c in _PRINTABLE_ASCII if c not in excluded) for excluded in ('"#<>', '"#<>?`{}', '"#/;<=>?@[\\]^`{|}')
]


def register_secret(value: str) -> None:
    """Register a resolved value, and the escaped forms it takes in output, for redaction.

    Values shorter than MIN_SECRET_LENGTH are ignored so that short values such as
    "0" or "true" are not replaced throughout the output. Registering also installs
    log record redaction, because programs that use the proxy API without the CLI
    never call setup_logging.
    """
    if len(value) < MIN_SECRET_LENGTH:
        return
    _secrets.add(value)
    _secrets.add(quote(value, safe=""))  # fully percent-encoded, e.g. a URL query value
    for safe in _URL_COMPONENT_SAFE:  # inside a URL as an HTTP client normalizes it
        _secrets.add(quote(value, safe=safe))
    _secrets.add(repr(value)[1:-1])  # inside a Python repr, e.g. "%r" or a dict in a message
    _secrets.add(json.dumps(value)[1:-1])  # inside a JSON document
    install_log_record_redaction()


def redact(text: str) -> str:
    """Replace every registered value in text with REDACTED, longest values first."""
    for value in sorted(_secrets, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return text


def has_registered_secrets() -> bool:
    return bool(_secrets)


def clear_registered_secrets() -> None:
    _secrets.clear()


def _holds_secret(text: str) -> bool:
    return redact(text) != text


def _redact_arg(arg):
    """Redact one log argument, keeping its type unless its text holds a registered value."""
    if isinstance(arg, str):
        return redact(arg)
    try:
        text = str(arg)
        if _holds_secret(text) or _holds_secret(repr(arg)):
            return redact(text)
    except Exception:
        pass
    return arg


def _redact_args(args):
    if isinstance(args, tuple):
        return tuple(_redact_arg(arg) for arg in args)
    if isinstance(args, Mapping):
        return {key: _redact_arg(arg) for key, arg in args.items()}
    return args


def _redact_record(record: logging.LogRecord) -> None:
    """Remove registered values from a log record, in place.

    Arguments are redacted one by one so formatters that read record.args, such as
    uvicorn's access log formatter, keep working. A record with a traceback or stack, or
    whose formatted message still holds a value, is folded into one redacted message
    instead: that drops rich tracebacks for the record, but no handler sees a raw value.
    """
    if isinstance(record.msg, str):
        record.msg = redact(record.msg)
    record.args = _redact_args(record.args)
    try:
        message = record.getMessage()
    except Exception:
        # A message that does not match its arguments would fail later in the handler,
        # which then prints msg and args verbatim; keep both as redacted plain text instead.
        message = f"{record.msg} {record.args!r}"
    else:
        if not record.exc_info and not record.stack_info and not _holds_secret(message):
            return
    if record.exc_info:
        message = f"{message}\n{logging.Formatter().formatException(record.exc_info)}"
        record.exc_info = None
        record.exc_text = None
    if record.stack_info:
        message = f"{message}\n{record.stack_info}"
        record.stack_info = None
    record.msg = redact(message)
    record.args = None


class _RedactingRecordFactory:
    """Wraps the current log record factory and redacts each record it creates."""

    def __init__(self, base):
        self.base = base

    def __call__(self, *args, **kwargs) -> logging.LogRecord:
        record = self.base(*args, **kwargs)
        # Leave records untouched (including rich tracebacks) when nothing is registered.
        if _secrets:
            _redact_record(record)
        return record


def install_log_record_redaction() -> None:
    """Redact every log record when it is created, whichever logger or handler prints it.

    A filter on the root handler is not enough: fastmcp and uvicorn give their loggers
    their own handlers and turn off propagation, so their records, which include failed
    request URLs, never reach the root. The record factory runs for every logger. Safe to
    call more than once.
    """
    current = logging.getLogRecordFactory()
    if not isinstance(current, _RedactingRecordFactory):
        logging.setLogRecordFactory(_RedactingRecordFactory(current))

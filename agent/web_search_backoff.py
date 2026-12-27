"""Shared cooldowns for web search providers that asked this client to slow down.

One small file per provider and access class under ``<hermes home>/rate_limits`` holds only the time
the provider may be called again, so every process on that home leaves it alone until then. Nothing
here paces a search: a caller asks :func:`retry_at` before a request and picks another route while it
answers. State that cannot be read or written means "no cooldown", never a failed search.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Iterable
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Optional

from agent.retry_utils import parse_retry_after_seconds
from hermes_constants import get_hermes_home
from utils import atomic_write_text

logger = logging.getLogger(__name__)

BRAVE_FREE = "brave-free"
DEFAULT_COOLDOWN_SECONDS = 30.0
_THROTTLE_STATUSES = (429, 503)
_LOCK_TIMEOUT_SECONDS = 1.0
_MAX_PRINTABLE_TIME = datetime(9999, 12, 31, tzinfo=UTC).timestamp()

_lock_holder = threading.local()


def keyless(vendor: str) -> str:
    """Access class of *vendor*'s anonymous endpoint; its keyed route is never cooled."""
    return f"keyless-{vendor}"


def _state_path(access: str) -> Path:
    return Path(get_hermes_home()) / "rate_limits" / f"web-search-{access}.json"


def _read_deadline(path: Path) -> float:
    """The stored deadline, or 0.0 when there is none usable."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["retry_at"]
        deadline = 0.0 if isinstance(value, bool) else float(value)
        return deadline if math.isfinite(deadline) else 0.0
    except FileNotFoundError:
        return 0.0
    except Exception as exc:
        logger.debug("Ignoring unreadable web search cooldown %s: %s", path.name, exc)
        return 0.0


def retry_at(access: str) -> Optional[float]:
    """Epoch time *access* may be called again, or None when it may be called now."""
    try:
        deadline = _read_deadline(_state_path(access))
    except Exception as exc:
        logger.debug("Web search cooldown lookup failed: %s", exc)
        return None
    return deadline if deadline > time.time() else None


def _wait_seconds(headers: Any) -> float:
    value = headers.get("Retry-After")
    try:
        # Checked before parsing: the parser's clamp at zero turns "nan" into "no wait".
        if value is not None and not math.isfinite(float(value)):
            return DEFAULT_COOLDOWN_SECONDS
    except ValueError:
        pass  # an HTTP date, or nothing usable
    try:
        wait = parse_retry_after_seconds(value)
    except (OverflowError, ValueError):  # an HTTP date with an absurd offset
        wait = None
    return DEFAULT_COOLDOWN_SECONDS if wait is None else wait


def record_throttle(access: str, headers: Any) -> None:
    """Cool *access* for the response's ``Retry-After``; a later stored deadline stands."""
    wait = _wait_seconds(headers)
    if wait <= 0:
        return
    deadline = time.time() + wait
    try:
        from hermes_cli.auth import _file_lock
        path = _state_path(access)
        with _file_lock(path.with_suffix(".lock"), _lock_holder, _LOCK_TIMEOUT_SECONDS,
                        "Timed out waiting for the web search cooldown lock"):
            if deadline > _read_deadline(path):
                atomic_write_text(path, json.dumps({"retry_at": deadline}))
        logger.info("Web search provider %s asked for a pause; not calling it for %.0fs", access, wait)
    except Exception as exc:
        logger.debug("Could not store web search cooldown for %s: %s", access, exc)


def record_response(access: str, response: Any) -> None:
    """:func:`record_throttle` when the provider's own HTTP *response* is a 429 or 503."""
    if getattr(response, "status_code", None) in _THROTTLE_STATUSES:
        record_throttle(access, response.headers)


def format_retry(deadline: float) -> str:
    """``2026-01-02T03:04:05Z``, rounded up so a retry at the named second is allowed."""
    moment = datetime.fromtimestamp(min(math.ceil(deadline), _MAX_PRINTABLE_TIME), UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def add_retry_time(result: dict[str, Any], accesses: Iterable[str]) -> dict[str, Any]:
    """Name the earliest retry time among the cooling *accesses* on a failed result."""
    deadlines = [d for d in map(retry_at, accesses) if d is not None]
    if deadlines:
        result["retry_at"] = format_retry(min(deadlines))
        result["error"] = f"{result.get('error', '')} Earliest retry: {result['retry_at']}.".lstrip()
    return result

"""Shared cooldowns for web search providers that asked this client to slow down.

Small files under ``<hermes home>/rate_limits`` hold only the time a provider and access class may be
called again, so every process on that home leaves it alone until then. Each recorded deadline is its
own file and the latest one counts, so writers never wait for each other or overwrite a later deadline.
Nothing here paces a search: a caller asks :func:`retry_at` before a request and picks another route
while it answers. State that cannot be read or written means "no cooldown", never a failed search.
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from collections.abc import Iterable
from contextlib import suppress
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
_NO_DEADLINE = 0.0
_MAX_PRINTABLE_TIME = datetime(9999, 12, 31, tzinfo=UTC).timestamp()


def keyless(vendor: str) -> str:
    """Access class of *vendor*'s anonymous endpoint; its keyed route is never cooled."""
    return f"keyless-{vendor}"


def _state_dir() -> Path:
    return Path(get_hermes_home()) / "rate_limits"


def _read_deadline(path: Path) -> float:
    """The stored deadline, or one long past when there is none usable."""
    try:
        deadline = float(json.loads(path.read_bytes())["retry_at"])
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _NO_DEADLINE
    return deadline if math.isfinite(deadline) else _NO_DEADLINE


def _deadlines(access: str) -> dict[Path, float]:
    return {path: _read_deadline(path) for path in _state_dir().glob(f"web-search-{access}.*.json")}


def retry_at(access: str) -> Optional[float]:
    """Epoch time *access* may be called again, or None when it may be called now."""
    deadline = max(_deadlines(access).values(), default=_NO_DEADLINE)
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
        return DEFAULT_COOLDOWN_SECONDS
    return DEFAULT_COOLDOWN_SECONDS if wait is None else wait


def record_throttle(access: str, headers: Any) -> None:
    """Cool *access* for the response's ``Retry-After``; a later stored deadline stands."""
    wait = _wait_seconds(headers)
    if wait <= 0:
        return
    now = time.time()
    deadline = now + wait
    stored = _deadlines(access)
    if deadline > max(stored.values(), default=_NO_DEADLINE):
        path = _state_dir() / f"web-search-{access}.{uuid.uuid4().hex}.json"
        try:
            atomic_write_text(path, json.dumps({"retry_at": deadline}))
        except OSError as exc:
            logger.warning("Could not store the web search cooldown for %s: %s", access, exc)
            return
    # Only expired files go: removing a live one could hide a cooldown from a process mid-read.
    for old_path, old_deadline in stored.items():
        if _NO_DEADLINE < old_deadline <= now:
            with suppress(OSError):
                old_path.unlink()
    logger.info("Web search provider %s asked for a pause of %.0fs", access, wait)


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
        result["error"] = f"{result['error']} Earliest retry: {result['retry_at']}."
    return result

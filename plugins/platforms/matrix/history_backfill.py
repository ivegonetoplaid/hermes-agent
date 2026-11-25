"""Bounded, mention-triggered Matrix history reads for one inbound turn.

The reader anchors at the triggering event, decrypts fetched events through the
connected client's existing crypto machine, and returns no persistent state.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
import logging
import time
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from gateway.session import neutralize_untrusted_inline_text


logger = logging.getLogger(__name__)

INCOMPLETE_HISTORY_NOTE = (
    "[Some recent messages were not retrieved before the catch-up time limit.]"
)


try:
    from mautrix.api import Method
except ImportError:
    class Method(str, Enum):
        GET = "GET"


@dataclass(frozen=True)
class HistoryBackfillConfig:
    """Limits applied to one trigger-bound history read."""

    limit: int = 50
    max_age_seconds: int = 30 * 60
    image_limit: int = 4
    time_budget_seconds: float = 10.0


@dataclass(frozen=True)
class HistoryImage:
    """An image event for the adapter to download through its normal media path."""

    event_id: str
    body: str
    url: str
    encrypted_file: dict[str, Any] | None
    mimetype: str
    size: int


@dataclass(frozen=True)
class CatchupResult:
    """Ephemeral context and image descriptors for the admitted turn."""

    context: str = ""
    images: tuple[HistoryImage, ...] = ()
    incomplete: bool = False


@dataclass(frozen=True)
class _HistoryEntry:
    sender: str
    body: str
    timestamp_ms: int
    image: HistoryImage | None = None


@dataclass(frozen=True)
class _CollectedHistory:
    entries: tuple[_HistoryEntry, ...]
    missing_decryptions: int
    incomplete: bool


DisplayName = Callable[[str], Awaitable[str]]
AsyncCall = Callable[[], Awaitable[Any]]


async def wait_within_deadline(call: AsyncCall, deadline: float) -> Any:
    """Run one catch-up operation within the turn's remaining time budget."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Matrix history catch-up time budget expired")
    return await asyncio.wait_for(call(), timeout=remaining)


def _deserialize_encrypted_event(raw: dict[str, Any]) -> Any:
    from mautrix.types import EncryptedEvent, JSON

    return EncryptedEvent.deserialize(JSON(raw))


async def _decrypt_event(
    client: Any,
    room_id: str,
    raw: dict[str, Any],
    deadline: float,
) -> Any | None:
    crypto = getattr(client, "crypto", None)
    if crypto is None:
        logger.warning(
            "Matrix: could not decrypt history event %s in %s: no crypto machine is attached",
            raw.get("event_id"),
            room_id,
        )
        return None
    try:
        event = _deserialize_encrypted_event(raw)
        return await wait_within_deadline(lambda: crypto.decrypt_megolm_event(event), deadline)
    except TimeoutError:
        raise
    except Exception as exc:
        logger.warning(
            "Matrix: could not decrypt history event %s in %s: %s",
            raw.get("event_id"), room_id, exc, exc_info=True,
        )
        return None


def _content_dict(event: Any) -> dict[str, Any]:
    content = event.get("content", {}) if isinstance(event, dict) else getattr(event, "content", {})
    if isinstance(content, dict):
        return content
    if hasattr(content, "serialize"):
        serialized = content.serialize()
        return serialized if isinstance(serialized, dict) else {}
    return dict(content) if hasattr(content, "items") else {}


def thread_root(content: dict[str, Any]) -> str | None:
    relation = content if "rel_type" in content else content.get("m.relates_to")
    if not isinstance(relation, dict) or relation.get("rel_type") != "m.thread":
        return None
    root = relation.get("event_id")
    return str(root) if root else None


def _event_timestamp_ms(raw: dict[str, Any]) -> int:
    try:
        return int(raw.get("origin_server_ts") or raw.get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def _image_from_content(event_id: str, content: dict[str, Any]) -> HistoryImage | None:
    if content.get("msgtype") != "m.image":
        return None
    encrypted = content.get("file") if isinstance(content.get("file"), dict) else None
    url = encrypted.get("url", "") if encrypted else content.get("url", "")
    if not isinstance(url, str) or not url.startswith("mxc://"):
        return None
    info = content.get("info") if isinstance(content.get("info"), dict) else {}
    try:
        size = int(info.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return HistoryImage(
        event_id=event_id,
        body=str(content.get("body") or "image"),
        url=url,
        encrypted_file=encrypted,
        mimetype=str(info.get("mimetype") or "image/png"),
        size=size,
    )


async def _fetch_event_page(
    client: Any,
    room_id: str,
    trigger_event_id: str,
    limit: int,
    thread_id: str | None,
    deadline: float,
) -> list[dict[str, Any]]:
    room = quote(room_id, safe="")
    trigger = quote(trigger_event_id, safe="")
    context_path = f"/_matrix/client/v3/rooms/{room}/context/{trigger}"
    messages_path = f"/_matrix/client/v3/rooms/{room}/messages"
    boundary = await wait_within_deadline(
        lambda: client.api.request(Method.GET, context_path, query_params={"limit": "0"}),
        deadline,
    )
    token = boundary.get("start") if isinstance(boundary, dict) else None
    if not isinstance(token, str) or not token:
        response = await wait_within_deadline(
            lambda: client.api.request(
                Method.GET,
                context_path,
                query_params={"limit": str(limit * 2)},
            ),
            deadline,
        )
        events = response.get("events_before") if isinstance(response, dict) else None
        return events[:limit] if isinstance(events, list) else []
    response = await wait_within_deadline(
        lambda: client.api.request(
            Method.GET,
            messages_path,
            query_params={"from": token, "dir": "b", "limit": str(limit)},
        ),
        deadline,
    )
    events = response.get("chunk") if isinstance(response, dict) else None
    if not thread_id:
        return events if isinstance(events, list) else []
    fallback = events if isinstance(events, list) else []
    thread_events = await _fetch_thread_page(
        client,
        room,
        thread_id,
        response,
        fallback,
        limit,
        deadline,
    )
    root = await _fetch_thread_root(client, room, thread_id, deadline)
    if root is None or any(
        isinstance(event, dict) and event.get("event_id") == thread_id
        for event in thread_events
    ):
        return thread_events
    return [*thread_events, root]


async def _fetch_thread_page(
    client: Any,
    encoded_room_id: str,
    thread_id: str,
    room_page: dict[str, Any],
    fallback: list[dict[str, Any]],
    limit: int,
    deadline: float,
) -> list[dict[str, Any]]:
    token = room_page.get("start")
    if not isinstance(token, str) or not token:
        return fallback
    path = (
        f"/_matrix/client/v1/rooms/{encoded_room_id}/relations/"
        f"{quote(thread_id, safe='')}/m.thread"
    )
    try:
        response = await wait_within_deadline(
            lambda: client.api.request(
                Method.GET,
                path,
                query_params={"from": token, "dir": "b", "limit": str(limit)},
            ),
            deadline,
        )
    except TimeoutError:
        raise
    except Exception as exc:
        logger.warning("Matrix: thread history cursor failed for %s: %s", thread_id, exc, exc_info=True)
        return fallback
    events = response.get("chunk") if isinstance(response, dict) else None
    return events if isinstance(events, list) else fallback


async def _fetch_thread_root(
    client: Any,
    encoded_room_id: str,
    thread_id: str,
    deadline: float,
) -> dict[str, Any] | None:
    path = (
        f"/_matrix/client/v3/rooms/{encoded_room_id}/event/"
        f"{quote(thread_id, safe='')}"
    )
    try:
        response = await wait_within_deadline(
            lambda: client.api.request(Method.GET, path),
            deadline,
        )
    except TimeoutError:
        raise
    except Exception as exc:
        logger.warning(
            "Matrix: thread root fetch failed for %s: %s",
            thread_id,
            exc,
            exc_info=True,
        )
        return None
    return response if isinstance(response, dict) else None


async def _history_content(
    client: Any,
    room_id: str,
    raw: dict[str, Any],
    deadline: float,
) -> dict[str, Any] | None:
    event_type = raw.get("type", "m.room.message")
    if event_type == "m.room.encrypted":
        decrypted = await _decrypt_event(client, room_id, raw, deadline)
        return _content_dict(decrypted) if decrypted is not None else None
    if event_type != "m.room.message":
        return {}
    return _content_dict(raw)


def _format_time(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC).strftime("%H:%M UTC")


async def _collect_history(
    client: Any,
    room_id: str,
    raw_events: list[dict[str, Any]],
    *,
    bot_user_id: str,
    trigger_event_id: str,
    thread_id: str | None,
    cutoff_ms: int,
    image_limit: int,
    deadline: float,
) -> _CollectedHistory:
    entries: list[_HistoryEntry] = []
    missing_decryptions = 0
    image_count = 0
    for raw in raw_events:
        if not isinstance(raw, dict) or raw.get("event_id") == trigger_event_id:
            continue
        timestamp_ms = _event_timestamp_ms(raw)
        if not timestamp_ms or timestamp_ms < cutoff_ms:
            break
        try:
            content = await _history_content(client, room_id, raw, deadline)
        except TimeoutError:
            return _CollectedHistory(tuple(entries), missing_decryptions, True)
        sender = str(raw.get("sender") or "")
        if content is None:
            missing_decryptions += 1
            if sender == bot_user_id:
                break
            continue
        if thread_id is None and sender == bot_user_id:
            break
        is_thread_root = thread_id is not None and raw.get("event_id") == thread_id
        if thread_root(content) != thread_id and not is_thread_root:
            continue
        if sender == bot_user_id:
            break
        relation = content.get("m.relates_to")
        if isinstance(relation, dict) and relation.get("rel_type") == "m.replace":
            continue
        msgtype = str(content.get("msgtype") or "")
        if msgtype not in {"m.text", "m.notice", "m.image"}:
            continue
        body = str(content.get("body") or "").strip()
        if not body:
            continue
        image = _image_from_content(str(raw.get("event_id") or ""), content)
        if image is not None:
            if image_count >= max(0, image_limit):
                image = None
            else:
                image_count += 1
        entries.append(_HistoryEntry(sender, body, timestamp_ms, image))
    return _CollectedHistory(tuple(entries), missing_decryptions, False)


async def _format_history(
    collected: _CollectedHistory,
    display_name: DisplayName,
    deadline: float,
) -> CatchupResult:
    lines = ["[Recent room messages]"]
    images: list[HistoryImage] = []
    incomplete = collected.incomplete
    if collected.missing_decryptions:
        lines.append(
            f"[{collected.missing_decryptions} recent encrypted message(s) "
            "could not be decrypted and are missing.]"
        )
    if incomplete:
        lines.append(INCOMPLETE_HISTORY_NOTE)
    for entry in reversed(collected.entries):
        raw_name = entry.sender or "unknown"
        if not incomplete and entry.sender:
            try:
                raw_name = await wait_within_deadline(
                    lambda: display_name(entry.sender),
                    deadline,
                )
            except TimeoutError:
                incomplete = True
                lines.append(INCOMPLETE_HISTORY_NOTE)
        name = neutralize_untrusted_inline_text(raw_name)
        body = neutralize_untrusted_inline_text(entry.body, max_chars=1200)
        lines.append(f"[{_format_time(entry.timestamp_ms)}] [{name}] {body}")
        if entry.image is not None:
            images.append(entry.image)
    if len(lines) == 1:
        return CatchupResult()
    return CatchupResult("\n".join(lines), tuple(images), incomplete)


async def fetch_catchup(
    client: Any,
    room_id: str,
    trigger_event_id: str,
    *,
    bot_user_id: str,
    trigger_timestamp_ms: int,
    thread_id: str | None,
    config: HistoryBackfillConfig,
    display_name: DisplayName,
    deadline: float | None = None,
) -> CatchupResult:
    """Read and format the dropped messages immediately before one admitted mention."""
    limit = max(0, min(int(config.limit), 100))
    if client is None or limit == 0:
        return CatchupResult()
    if deadline is None:
        deadline = time.monotonic() + max(0.0, config.time_budget_seconds)
    try:
        raw_events = await _fetch_event_page(
            client,
            room_id,
            trigger_event_id,
            limit,
            thread_id,
            deadline,
        )
    except TimeoutError:
        return CatchupResult(context=INCOMPLETE_HISTORY_NOTE, incomplete=True)
    except Exception as exc:
        logger.warning("Matrix: history fetch failed for %s at %s: %s", room_id, trigger_event_id, exc, exc_info=True)
        return CatchupResult()

    collected = await _collect_history(
        client,
        room_id,
        raw_events,
        bot_user_id=bot_user_id,
        trigger_event_id=trigger_event_id,
        thread_id=thread_id,
        cutoff_ms=trigger_timestamp_ms - max(0, config.max_age_seconds) * 1000,
        image_limit=config.image_limit,
        deadline=deadline,
    )
    return await _format_history(collected, display_name, deadline)

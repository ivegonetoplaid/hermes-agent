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
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from gateway.session import neutralize_untrusted_inline_text


logger = logging.getLogger(__name__)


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


@dataclass(frozen=True)
class _HistoryEntry:
    sender: str
    body: str
    timestamp_ms: int
    image: HistoryImage | None = None


DisplayName = Callable[[str], Awaitable[str]]


def _deserialize_encrypted_event(raw: dict[str, Any]) -> Any:
    from mautrix.types import EncryptedEvent, JSON

    return EncryptedEvent.deserialize(JSON(raw))


async def _decrypt_event(client: Any, room_id: str, raw: dict[str, Any]) -> Any | None:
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
        return await asyncio.wait_for(crypto.decrypt_megolm_event(event), timeout=10.0)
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
) -> list[dict[str, Any]]:
    room = quote(room_id, safe="")
    trigger = quote(trigger_event_id, safe="")
    context_path = f"/_matrix/client/v3/rooms/{room}/context/{trigger}"
    messages_path = f"/_matrix/client/v3/rooms/{room}/messages"
    boundary = await asyncio.wait_for(
        client.api.request(Method.GET, context_path, query_params={"limit": "0"}),
        timeout=10.0,
    )
    token = boundary.get("start") if isinstance(boundary, dict) else None
    if not isinstance(token, str) or not token:
        response = await asyncio.wait_for(
            client.api.request(Method.GET, context_path, query_params={"limit": str(limit * 2)}),
            timeout=10.0,
        )
        events = response.get("events_before") if isinstance(response, dict) else None
        return events[:limit] if isinstance(events, list) else []
    response = await asyncio.wait_for(
        client.api.request(
            Method.GET,
            messages_path,
            query_params={"from": token, "dir": "b", "limit": str(limit)},
        ),
        timeout=10.0,
    )
    events = response.get("chunk") if isinstance(response, dict) else None
    if not thread_id or not isinstance(events, list):
        return events if isinstance(events, list) else []
    return await _fetch_thread_page(client, room, thread_id, response, events, limit)


async def _fetch_thread_page(
    client: Any,
    encoded_room_id: str,
    thread_id: str,
    room_page: dict[str, Any],
    fallback: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    token = room_page.get("start")
    if not isinstance(token, str) or not token:
        return fallback
    path = (
        f"/_matrix/client/v1/rooms/{encoded_room_id}/relations/"
        f"{quote(thread_id, safe='')}/m.thread"
    )
    try:
        response = await asyncio.wait_for(
            client.api.request(
                Method.GET,
                path,
                query_params={"from": token, "dir": "b", "limit": str(limit)},
            ),
            timeout=10.0,
        )
    except Exception as exc:
        logger.warning("Matrix: thread history cursor failed for %s: %s", thread_id, exc, exc_info=True)
        return fallback
    events = response.get("chunk") if isinstance(response, dict) else None
    return events if isinstance(events, list) else fallback


async def _history_content(client: Any, room_id: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    event_type = raw.get("type", "m.room.message")
    if event_type == "m.room.encrypted":
        decrypted = await _decrypt_event(client, room_id, raw)
        return _content_dict(decrypted) if decrypted is not None else None
    if event_type != "m.room.message":
        return {}
    return _content_dict(raw)


def _format_time(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC).strftime("%H:%M UTC")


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
) -> CatchupResult:
    """Read and format the dropped messages immediately before one admitted mention."""
    limit = max(0, min(int(config.limit), 100))
    if client is None or limit == 0:
        return CatchupResult()
    try:
        raw_events = await _fetch_event_page(client, room_id, trigger_event_id, limit, thread_id)
    except Exception as exc:
        logger.warning("Matrix: history fetch failed for %s at %s: %s", room_id, trigger_event_id, exc, exc_info=True)
        return CatchupResult()

    cutoff_ms = trigger_timestamp_ms - max(0, config.max_age_seconds) * 1000
    newest_first: list[_HistoryEntry] = []
    missing_decryptions = 0
    image_count = 0
    for raw in raw_events[:limit]:
        if not isinstance(raw, dict) or raw.get("event_id") == trigger_event_id:
            continue
        timestamp_ms = _event_timestamp_ms(raw)
        if not timestamp_ms or timestamp_ms < cutoff_ms:
            break
        content = await _history_content(client, room_id, raw)
        if content is None:
            missing_decryptions += 1
            if str(raw.get("sender") or "") == bot_user_id:
                break
            continue
        relation_thread = thread_root(content)
        if relation_thread != thread_id:
            continue
        sender = str(raw.get("sender") or "")
        if sender == bot_user_id:
            break
        if content.get("m.relates_to", {}).get("rel_type") == "m.replace":
            continue
        msgtype = str(content.get("msgtype") or "")
        if msgtype not in {"m.text", "m.notice", "m.image"}:
            continue
        body = str(content.get("body") or "").strip()
        if not body:
            continue
        image = _image_from_content(str(raw.get("event_id") or ""), content)
        if image is not None:
            if image_count >= max(0, config.image_limit):
                image = None
            else:
                image_count += 1
        newest_first.append(_HistoryEntry(sender, body, timestamp_ms, image))

    lines = ["[Recent room messages]"]
    images: list[HistoryImage] = []
    if missing_decryptions:
        lines.append(
            f"[{missing_decryptions} recent encrypted message(s) could not be decrypted and are missing.]"
        )
    for entry in reversed(newest_first):
        name = neutralize_untrusted_inline_text(await display_name(entry.sender) if entry.sender else "unknown")
        body = neutralize_untrusted_inline_text(entry.body, max_chars=1200)
        lines.append(f"[{_format_time(entry.timestamp_ms)}] [{name}] {body}")
        if entry.image is not None:
            images.append(entry.image)
    if len(lines) == 1:
        return CatchupResult()
    return CatchupResult("\n".join(lines), tuple(images))

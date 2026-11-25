"""Attach Matrix mention catch-up text and images to one normalized event."""

from __future__ import annotations

import logging
import time
from typing import Any

from gateway.platforms._shared import extra_or_secret
from gateway.platforms.event import MessageType
from plugins.platforms.matrix.history_backfill import (
    CatchupResult,
    HistoryBackfillConfig,
    HistoryImage,
    INCOMPLETE_HISTORY_NOTE,
    fetch_catchup,
    thread_root,
    wait_within_deadline,
)
from plugins.platforms.matrix.settings import bounded_number


logger = logging.getLogger(__name__)

_DEFAULT_LIMIT = 50
_DEFAULT_MAX_MINUTES = 30.0
_MAX_HISTORY_IMAGES = 4


def _enabled(adapter: Any) -> bool:
    value = extra_or_secret(
        adapter.config.extra,
        "history_backfill",
        "MATRIX_HISTORY_BACKFILL",
        True,
    )
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "on"}


def _config(adapter: Any) -> HistoryBackfillConfig:
    limit = bounded_number(
        extra_or_secret(
            adapter.config.extra,
            "history_backfill_limit",
            "MATRIX_HISTORY_BACKFILL_LIMIT",
            _DEFAULT_LIMIT,
        ),
        _DEFAULT_LIMIT,
        int,
        0,
        100,
    )
    minutes = bounded_number(
        extra_or_secret(
            adapter.config.extra,
            "history_backfill_max_minutes",
            "MATRIX_HISTORY_BACKFILL_MAX_MINUTES",
            _DEFAULT_MAX_MINUTES,
        ),
        _DEFAULT_MAX_MINUTES,
        float,
        0.0,
        24 * 60.0,
    )
    return HistoryBackfillConfig(
        limit=limit,
        max_age_seconds=int(minutes * 60),
        image_limit=_MAX_HISTORY_IMAGES,
    )


async def _download_image(
    adapter: Any,
    image: HistoryImage,
    deadline: float,
) -> str | None:
    if image.size and image.size > adapter._max_media_bytes:
        logger.warning(
            "Matrix: skipping oversized history image %s (%d > %d bytes)",
            image.event_id,
            image.size,
            adapter._max_media_bytes,
        )
        return None
    try:
        return await wait_within_deadline(
            lambda: adapter._download_and_cache_media(
                image.url,
                image.event_id,
                image.encrypted_file,
                MessageType.PHOTO,
                image.mimetype,
                False,
                image.body,
            ),
            deadline,
        )
    except TimeoutError:
        raise
    except Exception as exc:
        logger.warning(
            "Matrix: could not retrieve history image %s: %s", image.event_id, exc, exc_info=True)
        return None


async def _download_images(
    adapter: Any,
    result: CatchupResult,
    deadline: float,
) -> tuple[list[str], list[str], int, bool]:
    urls: list[str] = []
    types: list[str] = []
    missing = 0
    for image in result.images:
        try:
            path = await _download_image(adapter, image, deadline)
        except TimeoutError:
            return urls, types, missing, True
        if path is None:
            missing += 1
            continue
        urls.append(path)
        types.append(image.mimetype)
    return urls, types, missing, False


def _append_context_note(context: str, note: str) -> str:
    if note in context:
        return context
    return f"{context}\n{note}" if context else note


async def _apply_history_backfill(
    adapter: Any,
    body: str,
    room_id: str,
    event_id: str,
    event_timestamp_seconds: float,
    is_dm: bool,
    source_content: dict[str, Any],
    extra: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    original_body = str(source_content.get("body") or "")
    mentioned = adapter._content_mentions_bot(original_body, source_content)
    if is_dm or not mentioned or not _enabled(adapter):
        return body, extra

    config = _config(adapter)
    deadline = time.monotonic() + max(0.0, config.time_budget_seconds)
    timestamp_ms = int((event_timestamp_seconds or time.time()) * 1000)
    result = await fetch_catchup(
        adapter._client,
        room_id,
        event_id,
        bot_user_id=adapter._user_id,
        trigger_timestamp_ms=timestamp_ms,
        thread_id=thread_root(source_content),
        config=config,
        display_name=lambda sender: adapter._get_display_name(room_id, sender),
        deadline=deadline,
    )
    history_urls, history_types, missing_images, images_incomplete = await _download_images(
        adapter,
        result,
        deadline,
    )
    context = result.context
    if missing_images:
        context = _append_context_note(
            context,
            f"[{missing_images} recent image(s) could not be retrieved.]",
        )
    if images_incomplete:
        context = _append_context_note(context, INCOMPLETE_HISTORY_NOTE)

    updated_extra = dict(extra)
    if context:
        updated_extra["channel_context"] = context
    if history_urls:
        updated_extra["media_urls"] = history_urls + list(extra.get("media_urls") or [])
        updated_extra["media_types"] = history_types + list(extra.get("media_types") or [])
    if not body.strip():
        body = "Catch me up on the recent room conversation and join in."
    return body, updated_extra


async def apply_history_backfill(
    adapter: Any,
    body: str,
    room_id: str,
    event_id: str,
    event_timestamp_seconds: float,
    is_dm: bool,
    source_content: dict[str, Any],
    extra: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Return the trigger body and event fields with ephemeral catch-up attached."""
    try:
        return await _apply_history_backfill(
            adapter,
            body,
            room_id,
            event_id,
            event_timestamp_seconds,
            is_dm,
            source_content,
            extra,
        )
    except Exception as exc:
        logger.warning(
            "Matrix: mention history catch-up failed for %s at %s: %s",
            room_id,
            event_id,
            exc,
            exc_info=True,
        )
        return body, extra

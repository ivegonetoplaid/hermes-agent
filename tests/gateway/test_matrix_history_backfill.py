"""Matrix mention catch-up recovers only the bounded conversation gap."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gateway.config import PlatformConfig


ROOM_ID = "!room:example.org"
BOT_ID = "@hermes:example.org"
TRIGGER_ID = "$trigger"
TRIGGER_MS = 2_000_000_000_000


class _HistoryApi:
    def __init__(self, events):
        self.events = events

    async def request(self, method, path, *, query_params):
        if "/context/" in path and query_params.get("limit") == "0":
            return {"start": "cursor"}
        return {"start": "cursor", "chunk": self.events}


class _Crypto:
    def __init__(self, decrypted):
        self.decrypted = decrypted
        self.decrypt_megolm_event = AsyncMock(side_effect=self._decrypt)

    async def _decrypt(self, event):
        return self.decrypted[event["event_id"]]


def _event(event_id, sender, body, *, age_minutes=1, thread_id=None, msgtype="m.text"):
    content = {"msgtype": msgtype, "body": body}
    if thread_id:
        content["m.relates_to"] = {"rel_type": "m.thread", "event_id": thread_id}
    return {
        "type": "m.room.message",
        "event_id": event_id,
        "sender": sender,
        "origin_server_ts": TRIGGER_MS - age_minutes * 60_000,
        "content": content,
    }


def _adapter(monkeypatch, client):
    from plugins.platforms.matrix.adapter import MatrixAdapter, MatrixRoomIdentity

    monkeypatch.setenv("MATRIX_AUTO_THREAD", "false")
    adapter = MatrixAdapter(PlatformConfig(
        enabled=True,
        token="test-token",
        extra={"homeserver": "https://matrix.example.org", "user_id": BOT_ID},
    ))
    adapter._startup_ts = 0
    adapter._text_batch_delay_seconds = 0
    adapter._client = client
    adapter._resolve_room_identity = AsyncMock(return_value=MatrixRoomIdentity(
        room_id=ROOM_ID,
        room_name="Test",
        room_topic="",
        canonical_alias=None,
        server_name="example.org",
        joined_member_count=3,
        is_direct_account_data=False,
        display_name="Test",
        has_explicit_name=True,
        chat_type="group",
    ))
    adapter._get_display_name = AsyncMock(side_effect=lambda _room, sender: sender.split(":", 1)[0][1:])
    adapter._background_read_receipt = lambda *_args: None
    adapter.handle_message = AsyncMock()
    return adapter


@pytest.mark.asyncio
async def test_room_catchup_stops_at_last_bot_reply_and_time_cap():
    """A previous bot turn and the 30-minute ceiling must not leak older room history."""
    from plugins.platforms.matrix.history_backfill import HistoryBackfillConfig, fetch_catchup

    events = [
        _event("$new", "@alice:example.org", "new detail", age_minutes=2),
        _event("$bot", BOT_ID, "previous answer", age_minutes=3),
        _event("$before-bot", "@bob:example.org", "must not appear", age_minutes=4),
        _event("$too-old", "@carol:example.org", "also excluded", age_minutes=31),
    ]
    client = SimpleNamespace(api=_HistoryApi(events), crypto=None)

    result = await fetch_catchup(
        client,
        ROOM_ID,
        TRIGGER_ID,
        bot_user_id=BOT_ID,
        trigger_timestamp_ms=TRIGGER_MS,
        thread_id=None,
        config=HistoryBackfillConfig(limit=50, max_age_seconds=30 * 60),
        display_name=AsyncMock(side_effect=lambda sender: sender.split(":", 1)[0][1:]),
    )

    assert "new detail" in result.context
    assert "alice" in result.context
    assert "must not appear" not in result.context
    assert "also excluded" not in result.context


@pytest.mark.asyncio
async def test_encrypted_thread_catchup_decrypts_text_and_collects_image(monkeypatch):
    """Encrypted thread history must reach the admitted turn as text and model-visible media."""
    from plugins.platforms.matrix import history_backfill

    root = "$thread-root"
    encrypted_text = {
        "type": "m.room.encrypted",
        "event_id": "$text",
        "sender": "@alice:example.org",
        "origin_server_ts": TRIGGER_MS - 120_000,
        "content": {"ciphertext": "opaque"},
    }
    encrypted_image = {
        "type": "m.room.encrypted",
        "event_id": "$image",
        "sender": "@bob:example.org",
        "origin_server_ts": TRIGGER_MS - 60_000,
        "content": {"ciphertext": "opaque"},
    }
    other_thread = _event("$other", "@carol:example.org", "wrong thread", thread_id="$elsewhere")
    decrypted = {
        "$text": SimpleNamespace(content={
            "msgtype": "m.text",
            "body": "encrypted detail",
            "m.relates_to": {"rel_type": "m.thread", "event_id": root},
        }),
        "$image": SimpleNamespace(content={
            "msgtype": "m.image",
            "body": "pantry.jpg",
            "file": {"url": "mxc://example.org/image", "key": {"k": "key"}, "hashes": {"sha256": "hash"}, "iv": "iv"},
            "info": {"mimetype": "image/jpeg", "size": 1234},
            "m.relates_to": {"rel_type": "m.thread", "event_id": root},
        }),
    }
    crypto = _Crypto(decrypted)
    client = SimpleNamespace(api=_HistoryApi([encrypted_image, encrypted_text, other_thread]), crypto=crypto)
    monkeypatch.setattr(history_backfill, "_deserialize_encrypted_event", lambda raw: raw)
    adapter = _adapter(monkeypatch, client)
    adapter._download_and_cache_media = AsyncMock(return_value="/tmp/pantry.jpg")
    trigger = SimpleNamespace(
        room_id=ROOM_ID,
        sender="@alice:example.org",
        event_id=TRIGGER_ID,
        timestamp=TRIGGER_MS,
        content={
            "msgtype": "m.text",
            "body": f"{BOT_ID} what is in the pantry?",
            "m.relates_to": {"rel_type": "m.thread", "event_id": root},
        },
    )

    await adapter._on_room_message(trigger)

    event = adapter.handle_message.await_args.args[0]
    assert event.text == "what is in the pantry?"
    assert "encrypted detail" in event.channel_context
    assert "pantry.jpg" in event.channel_context
    assert "wrong thread" not in event.channel_context
    assert event.media_urls == ["/tmp/pantry.jpg"]
    assert event.media_types == ["image/jpeg"]
    assert crypto.decrypt_megolm_event.await_count == 2


@pytest.mark.asyncio
async def test_undecryptable_history_is_noted_without_blocking_the_mention(monkeypatch, caplog):
    """Missing room keys must leave an explicit gap instead of failing the admitted turn."""
    from plugins.platforms.matrix import history_backfill

    raw = {
        "type": "m.room.encrypted",
        "event_id": "$missing-key",
        "sender": "@alice:example.org",
        "origin_server_ts": TRIGGER_MS - 60_000,
        "content": {"ciphertext": "opaque"},
    }
    crypto = SimpleNamespace(decrypt_megolm_event=AsyncMock(side_effect=RuntimeError("missing session")))
    client = SimpleNamespace(api=_HistoryApi([raw]), crypto=crypto)
    monkeypatch.setattr(history_backfill, "_deserialize_encrypted_event", lambda event: event)

    result = await history_backfill.fetch_catchup(
        client,
        ROOM_ID,
        TRIGGER_ID,
        bot_user_id=BOT_ID,
        trigger_timestamp_ms=TRIGGER_MS,
        thread_id=None,
        config=history_backfill.HistoryBackfillConfig(limit=50, max_age_seconds=30 * 60),
        display_name=AsyncMock(return_value="alice"),
    )

    assert "could not be decrypted" in result.context
    assert result.images == ()
    assert "could not decrypt history event $missing-key" in caplog.text


@pytest.mark.asyncio
async def test_unmentioned_room_message_never_fetches_history(monkeypatch):
    """Catch-up must remain mention-triggered and must not make passive room reads."""
    client = SimpleNamespace(api=_HistoryApi([]), crypto=None)
    adapter = _adapter(monkeypatch, client)
    client.api.request = AsyncMock(side_effect=AssertionError("unmentioned messages must not read history"))
    event = SimpleNamespace(
        room_id=ROOM_ID,
        sender="@alice:example.org",
        event_id="$unmentioned",
        timestamp=TRIGGER_MS,
        content={"msgtype": "m.text", "body": "quiet background"},
    )

    await adapter._on_room_message(event)

    client.api.request.assert_not_awaited()
    adapter.handle_message.assert_not_awaited()

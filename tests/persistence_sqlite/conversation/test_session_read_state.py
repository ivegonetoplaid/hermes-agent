import time

import pytest

from persistence.sqlite.conversation._store.messages import append_message
from persistence.sqlite.conversation._store.sessions import create_session, list_sessions_rich, session_unread, set_session_read


@pytest.fixture
def db(backend, scope_a):
    return backend.open(scope_a).holder()


def _last_read(db, sid):
    row = db._read_one(
        "SELECT last_read_at FROM sessions WHERE id = ?", (sid,)
    )
    return row["last_read_at"] if row is not None else None


def _row(db, sid):
    rows = list_sessions_rich(db, include_archived=True)
    return next(s for s in rows if s["id"] == sid)


def test_untracked_sessions_are_read(db):
    """NULL watermark = never tracked = read, so shipping the column doesn't
    badge a user's entire pre-feature history at once."""
    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")

    assert _last_read(db, "s1") is None
    assert _row(db, "s1")["unread"] is False


def test_mark_read_then_new_activity_flips_back_to_unread(db):
    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")

    assert set_session_read(db, "s1") is True
    assert _row(db, "s1")["unread"] is False

    # New activity postdating the watermark makes it unread again without
    # any write on the message path.
    time.sleep(0.01)  # health: allow HX013 -- the next message's timestamp must postdate the read watermark
    append_message(db, session_id="s1", role="assistant", content="reply")
    assert _row(db, "s1")["unread"] is True


def test_mark_unread_explicitly(db):
    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")
    set_session_read(db, "s1")

    assert set_session_read(db, "s1", read=False) is True
    assert _last_read(db, "s1") == 0.0
    assert _row(db, "s1")["unread"] is True


def test_missing_session_returns_false(db):
    assert set_session_read(db, "nope") is False


def _compression_pair(db):
    base = time.time() - 100
    create_session(db, "root", source="cli")
    create_session(db, "tip", source="cli", parent_session_id="root")
    db._write_sql(
        "UPDATE sessions SET started_at = ?, ended_at = ?, end_reason = 'compression', message_count = 1 WHERE id = 'root'",
        (base, base + 10),
    )
    db._write_sql(
        "UPDATE sessions SET started_at = ?, message_count = 1 WHERE id = 'tip'",
        (base + 20,),
    )


def test_reading_compression_tip_stamps_whole_lineage(db):
    _compression_pair(db)

    assert set_session_read(db, "tip") is True

    root_read = _last_read(db, "root")
    assert root_read is not None and root_read > 0
    assert root_read == _last_read(db, "tip")

    # The projected conversation row (root surfaced as tip) derives read.
    rows = list_sessions_rich(db, order_by_last_active=True)
    assert [s["id"] for s in rows] == ["tip"]
    assert rows[0]["unread"] is False


def test_marking_root_unread_marks_projected_conversation(db):
    _compression_pair(db)
    set_session_read(db, "tip")

    assert set_session_read(db, "root", read=False) is True

    rows = list_sessions_rich(db, order_by_last_active=True)
    assert [s["id"] for s in rows] == ["tip"]
    assert rows[0]["unread"] is True


def test_activity_without_a_new_message_keeps_a_read_session_read(db):
    """A background subagent's heartbeat (or any activity-only stamp) moves
    last_activity_at but writes no message: a chat the user read must stay
    read until a new message lands (NousResearch/hermes-agent#168706)."""
    from persistence.sqlite.conversation._store.sessions import touch_session_activity

    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")
    append_message(db, session_id="s1", role="assistant", content="reply")
    set_session_read(db, "s1")
    assert _row(db, "s1")["unread"] is False

    time.sleep(0.01)  # health: allow HX013 -- the activity stamp must postdate the read watermark
    touch_session_activity(db, "s1", description="delegate_task: subagent running execute_code (iteration 47)")
    assert _row(db, "s1")["unread"] is False

    time.sleep(0.01)  # health: allow HX013 -- the next message must postdate the activity stamp
    append_message(db, session_id="s1", role="assistant", content="the helper finished")
    assert _row(db, "s1")["unread"] is True


def test_an_undone_turn_after_a_read_keeps_the_session_read(db):
    """/undo soft-deletes the turn (active = 0) but keeps its rows: a turn undone after a read is
    nothing new on screen, so a read chat stays read."""
    from persistence.sqlite.conversation._store.messages import rewind_to_message

    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")
    append_message(db, session_id="s1", role="assistant", content="reply")
    set_session_read(db, "s1")

    time.sleep(0.01)  # health: allow HX013 -- the undone turn must postdate the read watermark
    turn = append_message(db, session_id="s1", role="user", content="a prompt the user takes back")
    append_message(db, session_id="s1", role="assistant", content="an answer to the taken-back prompt")
    rewind_to_message(db, "s1", turn)
    assert db._read_one("SELECT COUNT(*) AS n FROM messages WHERE session_id = 's1' AND active = 0", ())["n"] == 2
    assert _row(db, "s1")["unread"] is False


def test_activity_on_a_read_chat_with_no_active_message_keeps_it_read(db):
    """A chat whose only turn was undone or refused holds no active message. Activity after the read
    (a heartbeat, a tool tick) is still nothing new on screen, so the read chat stays read."""
    from persistence.sqlite.conversation._store.sessions import touch_session_activity

    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="a prompt that was taken back")
    set_session_read(db, "s1")
    read_at = _last_read(db, "s1")
    assert read_at
    db._write_sql("UPDATE messages SET active = 0 WHERE session_id = 's1'", ())

    touch_session_activity(db, "s1", ts=read_at + 60, description="tool tick")
    row = _row(db, "s1")
    assert row["last_active"] > read_at
    assert row["unread"] is False


def test_every_chat_in_one_listing_gets_its_newest_message(db):
    """The sidebar lists many chats in one call; each one with a message after its read shows unread."""
    for sid in ("s1", "s2"):
        create_session(db, session_id=sid, source="cli")
        append_message(db, session_id=sid, role="user", content="hi")
        set_session_read(db, sid)

    time.sleep(0.01)  # health: allow HX013 -- the new messages must postdate the read watermarks
    for sid in ("s1", "s2"):
        append_message(db, session_id=sid, role="assistant", content="a reply the user has not seen")

    rows = {s["id"]: s for s in list_sessions_rich(db, include_archived=True)}
    assert rows["s1"]["unread"] is True
    assert rows["s2"]["unread"] is True


def _read_then_compact(db, tail):
    from persistence.sqlite.conversation._store.messages import archive_and_compact

    create_session(db, session_id="s1", source="cli")
    append_message(db, session_id="s1", role="user", content="hi")
    append_message(db, session_id="s1", role="assistant", content="reply")
    replied_at = db._read_one("SELECT MAX(timestamp) AS at FROM messages WHERE session_id = 's1'", ())["at"]
    set_session_read(db, "s1")
    time.sleep(0.01)  # health: allow HX013 -- the compaction must postdate the read watermark
    summary = {"role": "user", "content": "[summary of the earlier turns]", "_compressed_summary": True}
    archive_and_compact(db, "s1", [summary, tail(replied_at)])


def test_a_compaction_summary_after_a_read_keeps_the_session_read(db):
    """Compaction writes its summary row at compaction time, but the summary is not a new message."""
    _read_then_compact(db, lambda at: {"role": "assistant", "content": "reply", "timestamp": at})
    assert _row(db, "s1")["unread"] is False

    time.sleep(0.01)  # health: allow HX013 -- the next message must postdate the compaction
    append_message(db, session_id="s1", role="assistant", content="a new reply")
    assert _row(db, "s1")["unread"] is True


@pytest.mark.xfail(strict=True, reason="a compaction that restamps its kept tail rows marks a read chat unread once")
def test_a_compaction_that_restamps_its_tail_keeps_the_session_read(db):
    _read_then_compact(db, lambda at: {"role": "assistant", "content": "reply"})
    assert _row(db, "s1")["unread"] is False


@pytest.mark.parametrize(("row", "unread"), [
    ({"last_read_at": None, "last_message_at": 9.0}, False),
    ({"last_read_at": 5.0, "last_message_at": 9.0, "last_active": 1.0}, True),
    ({"last_read_at": 5.0, "last_message_at": 5.0}, False),
    ({"last_read_at": 5.0, "last_message_at": 1.0, "last_active": 9.0}, False),
    ({"last_read_at": 5.0, "last_message_at": None, "started_at": 9.0}, True),
    ({"last_read_at": 0.5, "last_message_at": None, "started_at": None}, False),
    # Rows from a reader that does not annotate messages keep the activity clock.
    ({"last_read_at": 5.0, "last_active": 9.0, "started_at": 1.0}, True),
    ({"last_read_at": 5.0, "last_active": 1.0, "started_at": 9.0}, False),
    ({"last_read_at": 5.0, "last_active": None, "started_at": 9.0}, True),
    ({"last_read_at": 5.0, "last_active": 5.0}, False),
    ({"last_read_at": 0.5}, False),
])
def test_session_unread_compares_the_newest_content_with_the_read_stamp(row, unread):
    assert session_unread(row) is unread


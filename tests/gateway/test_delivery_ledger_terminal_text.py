"""A delivered or abandoned ledger row keeps no reply text.

The ledger lives in the launch home's shared ``state.db``, so in a multiplexed gateway a served
profile's replies used to sit in the default profile's store for the whole retention window. Once a
row can never be sent again its text is blanked; a hash stays behind so crash-left dedupe still
recognises a reply that was already delivered.
"""

import sqlite3
import time

import pytest

from gateway import delivery_ledger as dl

SESSION = "agent:secondary:telegram:dm:42"
REPLY = "a private reply"


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(dl, "_db_path", lambda: home / "state.db")


def _record(oid="ob-1"):
    dl.record_obligation(obligation_id=oid, session_key=SESSION, platform="telegram", chat_id="42",
                         thread_id=None, content=REPLY, adapter_profile="secondary")


def _rows():
    with dl._connect() as conn:
        return conn.execute(
            "SELECT obligation_id, state, content FROM delivery_obligations ORDER BY obligation_id"
        ).fetchall()


def test_delivered_row_no_longer_holds_the_reply_text():
    _record()
    dl.mark_delivered("ob-1")
    assert _rows() == [("ob-1", "delivered", "")]


def test_row_abandoned_by_the_sweep_no_longer_holds_the_reply_text():
    _record()
    with dl._connect() as conn:
        conn.execute("UPDATE delivery_obligations SET owner_pid=NULL, attempts=?", (dl.MAX_ATTEMPTS,))
    assert dl.sweep_recoverable() == []
    assert _rows() == [("ob-1", "abandoned", "")]


def test_crash_left_copy_of_a_delivered_reply_is_not_ledgered_again():
    """A blanked row must still dedupe, or a crash after delivery sends the reply twice."""
    started = time.time() - 5
    _record()
    dl.mark_delivered("ob-1")
    dl.record_crash_left_reply(obligation_id="ob-2", session_key=SESSION, platform="telegram",
                               chat_id="42", thread_id=None, content=REPLY, since=started,
                               adapter_profile="secondary")
    assert [row[0] for row in _rows()] == ["ob-1"]


def test_a_late_state_write_does_not_revive_a_settled_row():
    """A blanked row brought back as 'failed' would be claimed and sent as an empty recovered reply."""
    _record()
    dl.mark_delivered("ob-1")
    dl.mark_failed("ob-1", "late timeout")
    assert _rows() == [("ob-1", "delivered", "")]


def test_rows_settled_before_the_upgrade_lose_their_text_but_still_dedupe():
    """Rows an older build left settled are blanked on first open, hashed first so dedupe holds."""
    db = sqlite3.connect(dl._db_path())
    db.execute("""CREATE TABLE delivery_obligations (
        obligation_id TEXT PRIMARY KEY, session_key TEXT NOT NULL, platform TEXT NOT NULL,
        chat_id TEXT NOT NULL, thread_id TEXT, content TEXT NOT NULL, state TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        owner_pid INTEGER, owner_started_at INTEGER, last_error TEXT, adapter_profile TEXT)""")
    now = time.time()
    db.executemany(
        "INSERT INTO delivery_obligations VALUES (?, ?, 'telegram', '42', NULL, ?, ?, 0, ?, ?, NULL, NULL, NULL, 'secondary')",
        [("old-sent", SESSION, REPLY, "delivered", now, now), ("old-open", SESSION, "still owed", "pending", now, now)])
    db.commit()
    db.close()
    assert _rows() == [("old-open", "pending", "still owed"), ("old-sent", "delivered", "")]
    dl.record_crash_left_reply(obligation_id="ob-2", session_key=SESSION, platform="telegram",
                               chat_id="42", thread_id=None, content=REPLY, since=now - 5,
                               adapter_profile="secondary")
    assert [row[0] for row in _rows()] == ["old-open", "old-sent"]

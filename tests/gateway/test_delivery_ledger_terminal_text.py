"""A delivered or abandoned ledger row keeps no reply text.

The ledger lives in the launch home's shared ``state.db``, so in a multiplexed gateway a served
profile's replies used to sit in the default profile's store for the whole retention window. Once a
row can never be sent again its text is blanked; a hash stays behind so crash-left dedupe still
recognises a reply that was already delivered.
"""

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

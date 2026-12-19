"""Test bed, spot pr148419-echo-cut-is-marked: a cut brief is always marked as cut.

Properties over (text, limit) for the echo helpers and the dispatch receipt built
from them. The test bed copies this file to tests/tools/ in its scratch tree.
"""

from types import SimpleNamespace
from unittest import mock

from hypothesis import example, given, settings, strategies as st

from agent.completion_notices.rendering import _echo_pointer, _task_echo
from agent.subagents.batch import _BACKGROUND_NOTES, _dispatched_payload

TEXT = st.text(alphabet=st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=80)
WORDY = st.lists(st.sampled_from(["a", "bb", "ccc", " ", "  ", "\n", "\t", "x y"]), max_size=40).map("".join)
TEXTS = st.one_of(TEXT, WORDY)
LIMIT = st.integers(min_value=-3, max_value=60)
CAP = "agent.subagents.config._get_max_task_echo_chars"


def flat(text) -> str:
    return " ".join(str(text or "").split())


@settings(max_examples=300, deadline=None)
@given(text=st.one_of(st.none(), TEXTS), limit=LIMIT)
def test_echo_is_verbatim_flat_or_marked_cut(text, limit):
    out = _task_echo(text, limit)
    if limit <= 0:
        assert out == str(text or "")
    elif len(flat(text)) <= limit:
        assert out == flat(text)
    else:
        assert out == flat(text)[:limit] + "..."


@settings(max_examples=300, deadline=None)
@example(texts=["abc"], limit=3, deleg="deleg_a")  # exactly at the cap: not cut, no pointer
@example(texts=["abcd"], limit=3, deleg="deleg_a")
@given(texts=st.lists(st.one_of(st.none(), TEXTS), max_size=4), limit=LIMIT,
       deleg=st.from_regex(r"deleg_[a-z0-9]{1,8}", fullmatch=True))
def test_pointer_appears_exactly_when_something_was_cut(texts, limit, deleg):
    lines = _echo_pointer(deleg, texts, limit)
    cut = limit > 0 and any(len(flat(t)) > limit for t in texts)
    assert bool(lines) == cut
    if cut:
        (line,) = lines
        assert line.startswith(f"Task text in this message is cut to {limit} chars; the full text is in your delegate_task call")
        assert f"async_delegations.task_json (delegation_id {deleg}) in " in line
        assert line.endswith("/state.db.")


class _Child:
    def __init__(self, sid=None):
        if sid is not None:
            self._subagent_id = sid


def _batch(goals, *, sids=(), refused=(), live_paths=(), live_id="deleg_live"):
    children = [(i, {"goal": g}, _Child(sids[i] if i < len(sids) else None)) for i, g in enumerate(goals)]
    return SimpleNamespace(task_list=[{"goal": g} for g in goals], children=children, live_deleg_id=live_id,
                           refused=list(refused), live_paths=list(live_paths))


@settings(max_examples=150, deadline=None)
@given(goals=st.lists(TEXTS, min_size=1, max_size=4), limit=st.integers(min_value=0, max_value=40))
def test_receipt_echoes_each_goal_and_leaves_the_task_list_alone(goals, limit):
    batch = _batch(goals)
    with mock.patch(CAP, lambda: limit):
        payload = _dispatched_payload(batch, [(batch, "deleg_unit")])
    assert payload["goals"] == [_task_echo(g, limit) for g in goals]
    assert [t["goal"] for t in batch.task_list] == goals
    n = len(goals)
    assert (payload["status"], payload["mode"], payload["count"]) == ("dispatched", "background", n)
    assert payload["delegation_id"] == "deleg_live"
    assert payload["note"] == (_BACKGROUND_NOTES["one"] if n == 1 else _BACKGROUND_NOTES["many"].format(n=n, k=1))
    assert not {"units", "refused", "live_transcripts", "subagent_ids", "control_hint"} & set(payload)


def test_receipt_lists_units_subagents_refusals_and_transcripts():
    whole = _batch(["first goal", "second goal"], sids=("sa-1", ""), refused=[{"task_index": 2}],
                   live_paths=["/t/a.log"], live_id=None)
    a = SimpleNamespace(group="g1", children=whole.children[:1])
    b = SimpleNamespace(group=None, children=whole.children[1:])
    with mock.patch(CAP, lambda: 5):
        payload = _dispatched_payload(whole, [(a, "deleg_a"), (b, "deleg_b")])
    assert payload["goals"] == ["first...", "secon..."]
    assert payload["delegation_id"] == "deleg_a"
    assert payload["note"] == _BACKGROUND_NOTES["many"].format(n=2, k=2)
    assert payload["units"] == [
        {"delegation_id": "deleg_a", "group": "g1", "task_indexes": [0]},
        {"delegation_id": "deleg_b", "group": None, "task_indexes": [1]},
    ]
    assert payload["subagent_ids"] == ["sa-1", ""]
    assert payload["control_hint"] == _BACKGROUND_NOTES["control_hint"]
    assert payload["refused"] == [{"task_index": 2}]
    assert payload["live_transcripts"] == ["/t/a.log"]
    assert payload["live_transcripts_hint"] == _BACKGROUND_NOTES["live_transcripts_hint"]


def test_receipt_with_only_empty_subagent_ids_has_no_control_hint():
    whole = _batch(["only goal"], sids=("",))
    with mock.patch(CAP, lambda: 0):
        payload = _dispatched_payload(whole, [(whole, "deleg_x")])
    assert payload["goals"] == ["only goal"]
    assert payload["count"] == 1 and payload["note"] == _BACKGROUND_NOTES["one"]
    assert "subagent_ids" not in payload and "control_hint" not in payload

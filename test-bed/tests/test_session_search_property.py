"""Test bed, spot pr151689-search-no-loss: the title-first reorder loses no chat and shows none twice.

A Hypothesis property over a throwaway state.db: random conversations (compression
lineages of one to three segments, plus branches), titles on each live tip and message text built
from four words no one of which is a prefix of another, sources, and a needle drawn
from the same words. The test bed copies this file to tests/hermes_cli/.
"""

import asyncio
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

from hypothesis import HealthCheck, example, given, settings, strategies as st

import hermes_cli.web_routers.sessions as routes
import hermes_cli.web_server_sessions as web_sessions
from persistence_assembly import open_persistence, profile_scope
from persistence.conversation.sessions import SessionLineageKind
from tests.fixtures.storage_seed import seed_messages, seed_session

WORDS = ("alpha", "bravo", "charlie", "delta")
SOURCES = ("cli", "telegram", "discord")
PHRASE = st.lists(st.sampled_from(WORDS), min_size=1, max_size=3)


@dataclass
class Chat:
    """One conversation: its segments oldest first (all but the last ended by compression)."""

    ids: list[str]
    source: str
    titles: list[str | None]
    texts: list[list[str]] = field(default_factory=list)

    @property
    def tip(self) -> str:
        return self.ids[-1]

    def title_hit(self, needle: str) -> bool:
        return any(t is not None and needle in " ".join(t.lower().split()) for t in self.titles)

    def text_hit(self, needle: str, relaxed: bool = False) -> bool:
        """A message holds every needle word, or any one of them when the store relaxed the query to OR."""
        words = needle.split()
        test = any if relaxed else all
        return any(test(w in msg.lower().split() for w in words) for seg in self.texts for msg in seg)


@st.composite
def chats(draw):
    out: list[Chat] = []
    for n in range(draw(st.integers(min_value=1, max_value=6))):
        segments = draw(st.integers(min_value=1, max_value=3))
        ids = [f"c{n}s{i}" for i in range(segments)]
        title = st.one_of(st.none(), PHRASE.map(lambda ws: " ".join(w.title() if i % 2 else w for i, w in enumerate(ws))))
        titles = [None] * (segments - 1) + [draw(title)]  # the live tip carries the chat's title
        texts = [draw(st.lists(PHRASE.map(" ".join), min_size=1, max_size=2)) for _ in ids]
        out.append(Chat(ids, draw(st.sampled_from(SOURCES)), titles, texts))
    if draw(st.booleans()):  # a branch off one chat's live tip: its own conversation, never folded in
        parent = draw(st.sampled_from(out))
        branch = Chat([f"b{parent.tip}"], parent.source, [draw(st.one_of(st.none(), PHRASE.map(" ".join)))],
                      [draw(st.lists(PHRASE.map(" ".join), min_size=1, max_size=2))])
        branch.parent = parent.tip
        out.append(branch)
    used: set[str] = set()  # the store refuses a title another session already holds
    for chat in out:
        for i, title in enumerate(chat.titles):
            key = title and " ".join(title.lower().split())
            if key in used:
                chat.titles[i] = None
            elif key:
                used.add(key)
    return out


def build(home: Path, convs: list[Chat]) -> None:
    with open_persistence(profile_scope(home=home)) as store:
        for chat in convs:
            parent = getattr(chat, "parent", None)
            for i, sid in enumerate(chat.ids):
                kind = SessionLineageKind.BRANCH if parent and i == 0 else SessionLineageKind.NONE
                seed_session(store, sid, chat.source, model="m", parent_session_id=parent, lineage_kind=kind,
                             title=chat.titles[i])
                for text in chat.texts[i]:
                    seed_messages(store, sid, {"role": "user", "content": text})
                if i < len(chat.ids) - 1:
                    store.sessions.end(sid, "compression")
                parent = sid


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@example(  # the reported case: a chat titled with the search words, behind a chat that only mentions them
    convs=[Chat(["c0s0"], "cli", [None], [["alpha"]]), Chat(["c1s0", "c1s1"], "cli", [None, "alpha bravo"], [["delta"], ["delta"]])],
    needle="alpha", limit=1, exclude=None)
@given(convs=chats(), needle=PHRASE.map(" ".join), limit=st.integers(min_value=1, max_value=8),
       exclude=st.one_of(st.none(), st.sampled_from(SOURCES)))
def test_search_returns_each_matching_conversation_once_title_hits_first(convs, needle, limit, exclude):
    with tempfile.TemporaryDirectory(prefix="search-prop-") as tmp:
        home = Path(tmp)
        build(home, convs)
        with mock.patch.object(web_sessions, "_session_db_path_for_profile", lambda profile: home / "state.db"):
            response = asyncio.run(routes.search_sessions(q=needle, limit=limit, exclude_sources=exclude))
    results = response["results"]
    by_tip = {c.tip: c for c in convs}
    live = [c for c in convs if c.source != exclude]
    # The store's message search retries as OR when the AND query finds nothing (_or_relaxed_query).
    relaxed = not any(c.text_hit(needle) for c in live)
    matching = [c for c in live if c.title_hit(needle) or c.text_hit(needle, relaxed)]
    ids = [r["session_id"] for r in results]

    assert len(ids) == len(set(ids)), f"a conversation shown twice: {ids}"
    assert set(ids) <= set(by_tip), f"a result is not a live tip: {ids}"
    shown = [by_tip[i] for i in ids]
    assert all(c.source != exclude for c in shown), "an excluded source appeared"
    assert all(c in matching for c in shown), f"a non-matching conversation appeared for {needle!r}: {ids}"
    assert len(results) == min(limit, len(matching)), (needle, limit, ids, [c.tip for c in matching])
    kinds = [c.title_hit(needle) for c in shown]
    assert kinds == sorted(kinds, reverse=True), f"a content-only hit came before a title hit: {ids}"
    exact = [c for c in matching if any(t is not None and " ".join(t.lower().split()) == needle for t in c.titles)]
    title_hits = [c for c in matching if c.title_hit(needle)]
    if len(title_hits) <= limit:
        assert all(c in shown for c in title_hits), f"a title hit was buried: {needle!r} {ids}"
    if len(exact) <= limit:
        assert all(c in shown for c in exact), f"an exact title was buried: {needle!r} {ids}"


# Example cases for the title lane: each pins one rule the property above rarely reaches.

def _search(home: Path, q: str, limit: int, **filters) -> list[dict]:
    with mock.patch.object(web_sessions, "_session_db_path_for_profile", lambda profile: home / "state.db"):
        return asyncio.run(routes.search_sessions(q=q, limit=limit, **filters))["results"]


def _store(seed) -> Path:
    home = Path(tempfile.mkdtemp(prefix="search-case-"))
    with open_persistence(profile_scope(home=home)) as store:
        seed(store)
    return home


def test_title_hits_rank_exact_then_prefix_then_mid_title_against_recency():
    def seed(store):  # created oldest first, so recency alone would list them mid, prefix, exact
        seed_session(store, "exact", "cli", model="m", title="Alpha  Bravo")
        seed_session(store, "prefix", "cli", model="m", title="alpha bravo charlie")
        seed_session(store, "mid", "cli", model="m", title="delta alpha bravo")
        seed_session(store, "content", "cli", model="m")
        seed_messages(store, "content", {"role": "user", "content": "alpha bravo in a message"})

    results = _search(_store(seed), "alpha   bravo", 4)
    assert [r["session_id"] for r in results] == ["exact", "prefix", "mid", "content"]


def test_a_compact_title_match_comes_after_content_hits_and_each_lane_stops_at_the_limit():
    def seed(store):
        seed_session(store, "an-a", "cli", model="m", title="AN-94 notes")
        seed_session(store, "an-b", "cli", model="m", title="AN-94 range")
        seed_session(store, "content", "cli", model="m")
        seed_messages(store, "content", {"role": "user", "content": "an94 came up"})

    home = _store(seed)
    assert [r["session_id"] for r in _search(home, "an94", 3)] == ["content", "an-b", "an-a"]
    assert len(_search(home, "an94", 2)) == 2
    assert [r["session_id"] for r in _search(home, "an94", 1)] == ["content"]


def test_the_title_lane_stops_at_the_limit():
    def seed(store):
        for i in range(3):
            seed_session(store, f"t{i}", "cli", model="m", title=f"gamma {i}")

    assert len(_search(_store(seed), "gamma", 2)) == 2


def test_title_hits_include_archived_chats_and_keep_the_source_filter():
    def seed(store):
        seed_session(store, "archived", "cli", model="m", title="omega", archived=True)
        seed_session(store, "other-source", "telegram", model="m", title="omega two")

    home = _store(seed)
    assert [r["session_id"] for r in _search(home, "omega", 5, source="cli")] == ["archived"]
    assert [r["session_id"] for r in _search(home, "omega", 5, sources="cli")] == ["archived"]
    assert {r["session_id"] for r in _search(home, "omega", 5)} == {"archived", "other-source"}


def test_an_older_exact_title_wins_over_many_newer_partial_titles():
    def seed(store):
        seed_session(store, "exact", "cli", model="m", title="kilo")
        for i in range(30):
            seed_session(store, f"partial{i}", "cli", model="m", title=f"kilo {i}")

    assert [r["session_id"] for r in _search(_store(seed), "kilo", 1)] == ["exact"]


def test_a_title_hit_reports_its_own_row():
    def seed(store):
        seed_session(store, "titled", "cli", model="m", title="sierra")

    home = _store(seed)
    (hit,) = _search(home, "sierra", 5)
    with open_persistence(profile_scope(home=home)) as store:
        row = store.sessions.summary("titled").session
    assert hit["snippet"] == "Session title matched: sierra"
    assert hit["role"] is None
    assert hit["session_started"] == row.started_at
    assert (hit["source"], hit["model"]) == ("cli", "m")


def test_a_failing_title_lane_is_logged_and_skipped(caplog):
    q = "z" * 250

    def seed(store):
        seed_session(store, "content", "cli", model="m")
        seed_messages(store, "content", {"role": "user", "content": q})

    home = _store(seed)
    store_type = None
    with open_persistence(profile_scope(home=home)) as store:
        store_type = type(store.sessions)
    with caplog.at_level("DEBUG"), mock.patch.object(store_type, "list_sessions", side_effect=RuntimeError("old store")):
        results = _search(home, q, 5)
    assert [r["session_id"] for r in results] == ["content"]
    assert f"Title-match lane skipped for {q[:200]!r}" in [r.getMessage() for r in caplog.records]


def _store_type(home: Path):
    with open_persistence(profile_scope(home=home)) as store:
        return type(store.sessions)


def test_a_title_hit_keeps_its_own_fields_when_the_tip_row_cannot_be_read():
    def seed(store):
        seed_session(store, "titled", "cli", model="m", title="tango")

    home = _store(seed)
    with open_persistence(profile_scope(home=home)) as store:
        entry = store.sessions.summary("titled")
    with mock.patch.object(_store_type(home), "summary", side_effect=RuntimeError("no row")):
        (hit,) = _search(home, "tango", 5)
    assert (hit["source"], hit["model"]) == ("cli", "m")
    assert hit["session_started"] == entry.session.started_at
    assert hit["last_active"] == entry.last_active


def test_the_title_lane_is_skipped_when_id_matches_fill_the_limit():
    def seed(store):
        seed_session(store, "uniform-a", "cli", model="m", title="uniform")

    home = _store(seed)
    real = _store_type(home).list_sessions
    with mock.patch.object(_store_type(home), "list_sessions", autospec=True, side_effect=real) as lane:
        assert [r["session_id"] for r in _search(home, "uniform-a", 1)] == ["uniform-a"]
    assert lane.call_count == 0


def test_the_title_lane_reads_a_bounded_window():
    """Ranking needs more rows than the page (older exact titles), but never the whole store."""
    def seed(store):
        seed_session(store, "v1", "cli", model="m", title="victor")

    home = _store(seed)
    real = _store_type(home).list_sessions
    for limit, window in [(1, 50), (10, 50), (11, 55), (20, 100)]:
        with mock.patch.object(_store_type(home), "list_sessions", autospec=True, side_effect=real) as lane:
            _search(home, "victor", limit)
        assert lane.call_args.args[2].limit == window


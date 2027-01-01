"""``X-Hermes-Stream-Commentary`` on streaming /v1/chat/completions: text a model writes before a
tool call reaches the client once, as content, ahead of the tool's progress event. The ``vc-server-*``
IDs name rows of ``docs/spec/voice-commentary.md``."""
import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agent.agent_init import _STREAM_STATE
from agent.transports.anthropic import AnthropicTransport
from run_agent import AIAgent
from tests.gateway.test_api_canonical_projection import _turn_runner
from tests.gateway.test_api_server import _create_app, _make_adapter
from tests.gateway.test_chat_completions_approval import _ProductionServer

OPT_IN = {"X-Hermes-Stream-Commentary": "true"}
BODY = {"model": "hermes-agent", "stream": True, "messages": [{"role": "user", "content": "go"}]}
CALL = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}


class _Agent(AIAgent):
    """The real delivery code (dedup, already_streamed, think stripping) around a scripted turn."""

    def __init__(self, script, callbacks):  # no provider client: only delivery is under test
        self.script, self.interrupted = script, threading.Event()
        self.session_prompt_tokens = self.session_completion_tokens = self.session_total_tokens = 0
        for name, value in _STREAM_STATE.items():
            setattr(self, name, value() if callable(value) else value)
        for name in ("stream_delta_callback", "interim_assistant_callback", "reasoning_callback",
                     "tool_start_callback", "tool_complete_callback"):
            setattr(self, name, callbacks.get(name))

    def interrupt(self, *_a, **_kw):
        self.interrupted.set()

    hard_interrupt = interrupt

    def run_conversation(self, **_kw):
        return {"messages": [], **self.script(self)}

    def tool(self):
        self.tool_start_callback("c1", "read_file", {"path": "a"})
        self.tool_complete_callback("c1", "read_file", {"path": "a"}, "body")


def _codex_items(phase, text):
    return [{"type": "message", "phase": phase, "content": [{"type": "output_text", "text": text}]}]


async def _post(script, headers=None):
    """-> (frames, callbacks): each frame is ("content" | "reasoning" | "tool", value), in wire order."""
    adapter, seen = _make_adapter(), {}

    def create(**kwargs):
        seen.update(kwargs)
        return _Agent(script, kwargs)
    async with TestClient(TestServer(_create_app(adapter))) as cli:
        with patch.object(adapter, "_create_agent", side_effect=create):
            resp = await cli.post("/v1/chat/completions", json=BODY, headers=headers or {})
            text = await asyncio.wait_for(resp.text(), 20)
    assert resp.status == 200 and text.rstrip().endswith("data: [DONE]"), text
    return _frames(text), seen


def _frames(text):
    out = []
    for block in text.split("\n\n"):
        data = next((ln[6:] for ln in block.splitlines() if ln.startswith("data: {")), None)
        if data is None:
            continue
        payload = json.loads(data)
        if "event: hermes.tool.progress" in block:
            out.append(("tool", payload["status"]))
        for choice in payload.get("choices", ()):
            for key, kind in (("content", "content"), ("reasoning_content", "reasoning")):
                if choice["delta"].get(key):
                    out.append((kind, choice["delta"][key]))
    return out


def _content(frames):
    return "".join(value for kind, value in frames if kind == "content")


def _codex_turn(agent):
    """A blank-content tool call whose only visible text is a ``phase=commentary`` item."""
    agent._fire_streamed_codex_commentary("I'll check the file.")
    agent._emit_interim_assistant_message(
        {"role": "assistant", "content": "", "tool_calls": [CALL],
         "codex_message_items": _codex_items("commentary", "I'll check the file.")})
    agent.tool()
    agent._fire_stream_delta("It is fine.")
    return {"final_response": "It is fine."}


@pytest.mark.asyncio
async def test_codex_commentary_arrives_once_before_the_tool():
    """vc-server-before-tool"""
    frames, _ = await _post(_codex_turn, OPT_IN)
    assert frames == [("content", "I'll check the file."), ("tool", "running"), ("tool", "completed"),
                      ("content", "\n\nIt is fine.")]


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"X-Hermes-Stream-Commentary": "false"}, {"X-Hermes-Stream-Commentary": "x"}])
async def test_without_the_opt_in_nothing_changes(headers):
    """vc-server-opt-in"""
    frames, callbacks = await _post(_codex_turn, headers)
    assert "interim_assistant_callback" not in callbacks or callbacks["interim_assistant_callback"] is None
    assert frames == [("tool", "running"), ("tool", "completed"), ("content", "It is fine.")]


@pytest.mark.asyncio
@pytest.mark.parametrize("streamed", ["Let me look.", "Let me"], ids=["whole", "beginning"])
async def test_text_that_already_streamed_is_not_repeated(streamed):
    """vc-server-before-tool: Anthropic streams the text block itself; a cut-off stream is completed, not restarted."""
    def turn(agent):
        agent._fire_stream_delta(streamed)
        agent._emit_interim_assistant_message(
            {"role": "assistant", "content": "Let me look.", "tool_calls": [CALL]})
        agent.tool()
        agent._fire_stream_delta("\n\nDone.")
        return {"final_response": "Done."}
    frames, _ = await _post(turn, OPT_IN)
    assert _content(frames) == "Let me look.\n\nDone."
    assert [kind for kind, _ in frames][-3:] == ["tool", "tool", "content"]


def _anthropic_message(*blocks):
    """The assistant message the real transport assembles from ``(type, text)`` content blocks."""
    parts = [SimpleNamespace(type=kind, **{kind: text}) for kind, text in blocks]
    content = AnthropicTransport().normalize_response(SimpleNamespace(content=parts, stop_reason="tool_use")).content
    return {"role": "assistant", "content": content, "tool_calls": [CALL]}


TWO_BLOCKS = [("text", "I'll look."), ("text", "Reading  now.\n- a")]
THINKING_BETWEEN = [("thinking", "SECRET 1"), TWO_BLOCKS[0], ("thinking", "SECRET 2"), TWO_BLOCKS[1]]


@pytest.mark.asyncio
@pytest.mark.parametrize("dropped", [None, "I'll look.", "I'll look.Read"], ids=["clean", "retry", "retry-mid-block"])
@pytest.mark.parametrize("blocks", [TWO_BLOCKS, THINKING_BETWEEN], ids=["adjacent", "thinking-between"])
async def test_several_streamed_text_blocks_are_not_repeated(blocks, dropped):
    """vc-server-before-tool: blocks stream back to back, but the assembled message puts a newline
    between them. A dropped attempt leaves its text on the wire ahead of the full retry."""
    def turn(agent):
        if dropped:
            agent._fire_stream_delta(dropped)
            agent._current_streamed_assistant_text = ""  # the retry starts a new response
        for kind, text in blocks:
            (agent._fire_stream_delta if kind == "text" else agent.reasoning_callback)(text)
        agent._emit_interim_assistant_message(_anthropic_message(*blocks))
        agent.tool()
        agent._fire_stream_delta("Done.")
        return {"final_response": "Done."}
    opted_in, _ = await _post(turn, OPT_IN)
    default, _ = await _post(turn)
    assert opted_in == default
    assert _content(default) == (dropped or "") + "I'll look.Reading  now.\n- aDone."


@pytest.mark.asyncio
@pytest.mark.parametrize(("streamed", "expected"), [
    ("I'll look.", "I'll look.\nReading  now.\n- a"),
    ("I'll look.Read", "I'll look.Reading  now.\n- a"),
    ("I'll look.Reading ", "I'll look.Reading  now.\n- a"),
    ("Something else.", "Something else.\n\nI'll look.\nReading  now.\n- a"),
], ids=["first-block", "mid-second-block", "ends-in-space", "unrelated"])
async def test_a_partly_streamed_message_gets_only_its_unsent_rest(streamed, expected):
    """vc-server-before-tool"""
    def turn(agent):
        agent._fire_stream_delta(streamed)
        agent._emit_interim_assistant_message(_anthropic_message(*TWO_BLOCKS))
        agent.tool()
        agent._fire_stream_delta("Done.")
        return {"final_response": "Done."}
    frames, _ = await _post(turn, OPT_IN)
    assert _content(frames) == expected + "\n\nDone."


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, OPT_IN], ids=["default", "opted-in"])
async def test_a_whitespace_only_final_is_sent_as_before(headers):
    """vc-server-final, vc-server-opt-in"""
    frames, _ = await _post(lambda _agent: {"final_response": " \n"}, headers)
    assert _content(frames) == " \n"


@pytest.mark.asyncio
async def test_reasoning_and_analysis_never_become_content():
    """vc-server-public-only"""
    def turn(agent):
        agent.reasoning_callback("SECRET live")
        agent._emit_interim_assistant_message(
            {"role": "assistant", "content": "<think>SECRET inline</think>", "reasoning_content": "SECRET field",
             "reasoning": "SECRET field", "tool_calls": [CALL],
             "codex_message_items": _codex_items("analysis", "SECRET analysis")})
        agent.tool()
        return {"final_response": "Done."}
    frames, _ = await _post(turn, OPT_IN)
    assert _content(frames) == "Done."
    assert ("reasoning", "SECRET live") in frames


@pytest.mark.asyncio
@pytest.mark.parametrize(("final", "expected"), [
    ("Answer.", "Checking.\n\nAnswer."),  # commentary must not count as the streamed answer
    ("Checking.", "Checking."),  # the turn reused the line as its answer: already on the wire
])
async def test_an_unstreamed_final_answer_is_still_delivered(final, expected):
    """vc-server-final"""
    def turn(agent):
        agent._fire_streamed_codex_commentary("Checking.")
        agent.tool()
        return {"final_response": final}
    frames, _ = await _post(turn, OPT_IN)
    assert _content(frames) == expected


@pytest.mark.asyncio
async def test_disconnect_after_commentary_interrupts_the_agent(monkeypatch):
    monkeypatch.setattr("gateway.platforms.api_server.CHAT_COMPLETIONS_SSE_KEEPALIVE_SECONDS", 0.05)
    adapter, agents, stopped = _make_adapter(), [], threading.Event()

    def turn(agent):
        agent._fire_streamed_codex_commentary("Checking.")
        if agent.interrupted.wait(10):
            stopped.set()
        agent._fire_streamed_codex_commentary("Too late.")  # nobody is reading: must not raise
        return {"final_response": "", "interrupted": True}

    def create(**kwargs):
        agents.append(_Agent(turn, kwargs))
        return agents[-1]
    async with TestClient(_ProductionServer(_create_app(adapter))) as cli:
        with patch.object(adapter, "_create_agent", side_effect=create):
            resp = await cli.post("/v1/chat/completions", json=BODY, headers=OPT_IN)
            while b"Checking." not in (line := await asyncio.wait_for(resp.content.readline(), 10)):
                assert line, "the stream ended without the commentary"
            resp.close()
            assert await asyncio.to_thread(stopped.wait, 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("opted_in", [True, False])
async def test_a_continued_session_under_the_authority_streams_commentary(api, owner, opted_in):
    """vc-server-before-tool, vc-server-opt-in: the route clients use with ``X-Hermes-Session-Id``.
    The turn runs as an admission and the commentary comes back through its observers."""
    from gateway.session_api_turn import wire_api_observers
    from tests.fixtures.storage_seed import seed_session

    async def handle(event):
        from gateway.session_results import execution_result
        turn = _turn_runner(owner, SimpleNamespace(session_id=event.source.chat_id))
        agent = SimpleNamespace(tool_progress_callback=None, status_callback=None, interim_assistant_callback=None)
        wire_api_observers(agent, turn._approval_owner, True)
        agent.interim_assistant_callback("Checking.", already_streamed=False)
        agent.interim_assistant_callback("Streamed.", already_streamed=True)
        execution_result.get()["result"] = {"final_response": "Answer.", "messages": []}
        return "Answer."
    owner.runner._handle_message = handle
    api._api_key = "test-commentary-key-long-enough"
    seed_session(owner.persistence, "commentary-session", "api_server")
    app = web.Application()
    app.router.add_post("/v1/chat/completions", api._handle_chat_completions)
    headers = {"Authorization": "Bearer " + api._api_key, "X-Hermes-Session-Id": "commentary-session",
               **(OPT_IN if opted_in else {})}
    async with TestClient(TestServer(app)) as cli:
        resp = await cli.post("/v1/chat/completions", json=BODY, headers=headers)
        text = await asyncio.wait_for(resp.text(), 20)
    assert resp.status == 200, text
    assert resp.headers["X-Hermes-Session-Id"] == "commentary-session"
    assert _content(_frames(text)) == ("Checking.\n\nAnswer." if opted_in else "Answer.")


@pytest.mark.asyncio
async def test_a_browser_may_send_the_header():
    """vc-server-browser"""
    origin = "http://localhost:3000"
    async with TestClient(TestServer(_create_app(_make_adapter(cors_origins=[origin])))) as cli:
        resp = await cli.options("/v1/chat/completions", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Hermes-Stream-Commentary"})
    assert resp.status == 200
    assert resp.headers["Access-Control-Allow-Origin"] == origin
    allowed = {name.strip().lower() for name in resp.headers["Access-Control-Allow-Headers"].split(",")}
    assert "x-hermes-stream-commentary" in allowed

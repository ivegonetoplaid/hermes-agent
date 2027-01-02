"""``X-Hermes-Stream-Commentary`` on a continued session, the route a voice client uses: text a model
writes before a tool call reaches the client once, as content, and only when it asked.
``test_chat_completions_commentary_providers.py`` runs the real agent and provider parsing. The
``vc-server-*`` IDs name rows of ``docs/spec/voice-commentary.md``."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.gateway.test_api_canonical_projection import _turn_runner

OPT_IN = {"X-Hermes-Stream-Commentary": "true"}
BODY = {"model": "hermes-agent", "stream": True, "messages": [{"role": "user", "content": "go"}]}


def _frames(text):
    """Each frame is ("content" | "reasoning" | "tool", value), in wire order."""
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


@pytest.mark.asyncio
@pytest.mark.parametrize("opted_in", [True, False])
async def test_a_continued_session_under_the_authority_streams_commentary(api, owner, opted_in):
    """vc-server-before-tool, vc-server-opt-in, vc-server-final: the route clients use with
    ``X-Hermes-Session-Id``. The turn runs as an admission and the commentary comes back through its
    observers. The final answer does not stream, and must still arrive after the commentary."""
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

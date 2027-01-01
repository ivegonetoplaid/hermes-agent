"""Commentary on streaming /v1/chat/completions with a real agent and real provider SDK parsing.

The providers are the loopback Anthropic Messages and OpenAI Responses fakes; nothing else is faked
but the ``read_file`` handler, which a test can hold open. Promises: ``docs/spec/voice-commentary.md``.
"""
import asyncio
import json
import re
import threading
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

import hermes_yaml as yaml
from hermes_constants import get_hermes_home
from tests.fakes.providers import anthropic_messages as anthropic
from tests.fakes.providers import openai_responses as openai
from tests.fixtures.storage_read import transcript_rows
from tests.gateway.test_api_server import _create_app, _make_adapter
from tests.gateway.test_chat_completions_commentary import _content, _frames
from tools.registry import registry

OPT_IN = {"X-Hermes-Stream-Commentary": "1"}
KEY = "test-commentary-key-long-enough"
SESSION = "commentary-session"
LINE, ANSWER = "Let me check.", "It says hello."
CREDENTIAL = "sk-proj-" + "a1B2c3D4" * 5
PROVIDERS = ["anthropic", "openai"]


def _call(provider, *texts, thought="PRIVATE thought"):
    """A response that says ``texts`` (one block or message each), then calls the tool."""
    if provider == "anthropic":
        return anthropic.Reply([anthropic.Thinking(thought, "sig"), *map(anthropic.Text, texts),
                                anthropic.ToolUse("read_file", {"path": "a.txt"})])
    return openai.Turn([openai.Message(thought, "analysis"), *(openai.Message(t, "commentary") for t in texts),
                        openai.FunctionCall("read_file", {"path": "a.txt"})])


def _answer(provider, text=ANSWER):
    if provider == "anthropic":
        return anthropic.Reply([anthropic.Text(text)])
    return openai.Turn([openai.Message(text, "final_answer")])


def _failure(provider):
    if provider == "anthropic":
        return anthropic.ApiError(400, "invalid_request_error", "Your credit balance is too low to access the API.")
    return openai.HttpError(429, "You exceeded your current quota.", "insufficient_quota", "insufficient_quota")


class _Tool:
    """The ``read_file`` handler: reports that it started, then waits for ``release``."""

    def __init__(self):
        self.started, self.release, self.finished = threading.Event(), threading.Event(), threading.Event()

    def __call__(self, *_a, **_kw):
        self.started.set()
        assert self.release.wait(30), "the test never released the tool"
        self.finished.set()
        return json.dumps({"content": "hello"})


@pytest.fixture
def tool(monkeypatch):
    held = _Tool()
    monkeypatch.setattr(registry.get_entry("read_file"), "handler", held)
    yield held
    held.release.set()


@pytest.fixture
def servers(monkeypatch):
    build = openai._built_item

    def build_any_phase(item, idx):
        """The SDK's ``phase`` literal has no ``analysis``, so it is set after validation."""
        if getattr(item, "phase", None) != "analysis":
            return build(item, idx)
        return build(openai.Message(item.text), idx).model_copy(update={"phase": "analysis"})

    monkeypatch.setattr(openai, "_built_item", build_any_phase)
    with anthropic.AnthropicMessagesServer() as claude, openai.FakeResponsesServer() as gpt:
        yield {"anthropic": claude, "openai": gpt}


@pytest.fixture(autouse=True)
def gateway_home(monkeypatch):
    """The gateway reads config from the home it was imported under; follow the test's own home."""
    monkeypatch.setattr("gateway.run._hermes_home", Path(get_hermes_home()))


def _configure(servers, primary, fallback=None, display=None):
    modes = {"anthropic": "anthropic_messages", "openai": "codex_responses"}
    models = {"anthropic": anthropic.MODEL_ID, "openai": openai.MODEL_ID}
    config = {
        "model": {"provider": f"custom:fake-{primary}", "default": models[primary], "context_length": 128000},
        "custom_providers": [
            {"name": f"fake-{name}", "base_url": server.base_url, "api_key": "fake", "api_mode": modes[name],
             "model": models[name]} for name, server in servers.items()],
        "fallback_providers": [{"provider": f"custom:fake-{fallback}", "model": models[fallback]}] if fallback else [],
        "agent": {"api_max_retries": 1},
        "platform_toolsets": {"api_server": ["file"]},
        "tools": {"tool_search": {"enabled": "off"}},
        "display": display or {},
    }
    Path(get_hermes_home(), "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")


def _script(server, *steps):
    server._script[:] = steps


async def _chat(headers, *prompts, tool=None):
    """One turn per prompt in one session -> (frames of the last turn, stored rows, what the client had
    read when the held tool was running)."""
    adapter, early = _make_adapter(api_key=KEY), None
    headers = {"Authorization": f"Bearer {KEY}", "X-Hermes-Session-Id": SESSION, **headers}
    async with TestClient(TestServer(_create_app(adapter))) as cli:
        for prompt in prompts:
            body = {"model": "hermes-agent", "stream": True, "messages": [{"role": "user", "content": prompt}]}
            resp = await cli.post("/v1/chat/completions", json=body, headers=headers)
            text = ""
            if tool is not None and early is None:
                while '"status": "running"' not in text:
                    line = await asyncio.wait_for(resp.content.readline(), 30)
                    assert line, text
                    text += line.decode()
                assert await asyncio.to_thread(tool.started.wait, 30)
                assert not tool.finished.is_set()
                early = _frames(text + "\n\n")
                tool.release.set()
            text += await asyncio.wait_for(resp.text(), 60)
            assert resp.status == 200 and text.rstrip().endswith("data: [DONE]"), text
        rows = transcript_rows(await adapter._ensure_store_async(), SESSION)
    return _frames(text), rows, early


def _spoken(frames):
    """Frames without reasoning, with adjacent content chunks joined."""
    out = []
    for kind, value in frames:
        if kind == "content" and out and out[-1][0] == "content":
            out[-1] = (kind, out[-1][1] + value)
        elif kind != "reasoning":
            out.append((kind, value))
    return out


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_words_arrive_once_while_the_tool_is_still_running(provider, servers, tool):
    """vc-server-before-tool, vc-server-final"""
    _configure(servers, provider)
    _script(servers[provider], _call(provider, LINE), _answer(provider))
    frames, _, early = await _chat(OPT_IN, "what does it say", tool=tool)
    assert _spoken(early) == [("content", LINE), ("tool", "running")]
    assert _spoken(frames) == [("content", LINE), ("tool", "running"), ("tool", "completed"),
                               ("content", "\n\n" + ANSWER)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("primary", "fallback", "before"), [
    (*PROVIDERS, ()), (*PROVIDERS[::-1], ()), (*PROVIDERS, (LINE,)),
], ids=["anthropic-to-openai", "openai-to-anthropic", "anthropic-to-openai-after-a-tool"])
async def test_the_fallback_provider_keeps_the_promise(primary, fallback, before, servers, tool):
    """vc-server-fallback, vc-server-before-tool: a line that starts with the words said ``before``
    an earlier tool is still a new line, so it arrives whole."""
    line = " ".join([*before, LINE])
    _configure(servers, primary, fallback)
    said = [_call(primary, text) for text in before]
    servers[primary]._responder = lambda _request: said.pop(0) if said else _failure(primary)
    _script(servers[fallback], _call(fallback, line), _answer(fallback))
    frames, _, early = await _chat(OPT_IN, "what does it say", tool=tool)
    assert servers[primary].main_requests(), "the first provider was never asked"
    assert len(servers[fallback].main_requests()) == 2
    assert _spoken(early) == [("content", LINE), ("tool", "running")]
    assert _spoken(frames) == [
        *(item for text in before for item in (("content", text), ("tool", "running"), ("tool", "completed"))),
        ("content", "\n\n" + line if before else line), ("tool", "running"), ("tool", "completed"),
        ("content", "\n\n" + ANSWER)]


HIDDEN = {
    "inline-think": "<think>PRIVATE</think>",
    "recalled-memory": "<memory-context>\nPRIVATE\n</memory-context>",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("hidden", HIDDEN.values(), ids=HIDDEN)
async def test_private_text_beside_a_public_line_stays_out(provider, hidden, servers, tool):
    """vc-server-public-only: every response here also holds thinking or an ``analysis`` message."""
    tool.release.set()
    _configure(servers, provider)
    _script(servers[provider], _call(provider, f"{hidden}\n\n{LINE}"), _answer(provider))
    frames, _, _ = await _chat(OPT_IN, "what does it say")
    content = _content(frames)
    assert "PRIVATE" not in content and "<" not in content
    assert content.split() == f"{LINE} {ANSWER}".split()


@pytest.mark.asyncio
async def test_openai_secrets_are_redacted_and_the_placeholder_is_dropped(servers, tool):
    """vc-server-public-only"""
    tool.release.set()
    _configure(servers, "openai")
    _script(servers["openai"], _call("openai", "(empty)", f"Trying {CREDENTIAL} now."), _answer("openai"))
    content = _content((await _chat(OPT_IN, "what does it say"))[0])
    assert CREDENTIAL not in content and "(empty)" not in content
    assert content.startswith("Trying ") and content.endswith(f" now.\n\n{ANSWER}")


@pytest.mark.asyncio
@pytest.mark.parametrize("texts", [
    [f"Trying {CREDENTIAL} now."], ["(empty)"], [f"Trying {CREDENTIAL}", "Reading now."],
    ["Calling +15551234567", "890 items to read."],
], ids=["secret", "placeholder", "secret-at-block-edge", "phone-at-block-edge"])
async def test_anthropic_text_the_stream_already_carried_gains_nothing(texts, servers, tool):
    """vc-server-before-tool, vc-server-public-only: Anthropic text streams with or without the header,
    and the stored message is redacted, so the two differ. The line must not be sent a second time."""
    tool.release.set()
    _configure(servers, "anthropic")
    sent = []
    for headers in ({}, OPT_IN):
        _script(servers["anthropic"], _call("anthropic", *texts), _answer("anthropic"))
        sent.append(_content((await _chat(headers, "what does it say"))[0]))
    default, opted_in = sent
    assert opted_in == default
    assert opted_in.count(texts[0].split()[0]) == 1
    assert opted_in.endswith(f"\n\n{ANSWER}")


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", ["interim_assistant_messages", "show_commentary"])
async def test_commentary_display_turned_off(setting, servers, tool):
    """vc-server-public-only"""
    tool.release.set()
    _configure(servers, "openai", display={setting: False})
    _script(servers["openai"], _call("openai", LINE), _answer("openai"))
    assert _content((await _chat(OPT_IN, "what does it say"))[0]).strip() == ANSWER


def _stable(value):
    """``value`` without what differs between any two runs: times and generated ids."""
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items() if k not in ("timestamp", "created_at", "prompt_cache_key")}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    if not isinstance(value, str):
        return value
    return re.sub(r"\b[0-9a-f]{32}\b", "uid", re.sub(r"\b(msg|fc|call|toolu)_\w+", r"\1_id", value))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_history_and_replay_are_the_same_with_and_without_the_header(
        provider, servers, tool, tmp_path, monkeypatch):
    """vc-server-history, over a tool turn and the turn after it."""
    tool.release.set()
    server, runs = servers[provider], []
    for name, headers in (("off", {}), ("on", OPT_IN)):
        home = tmp_path / name
        home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(home))
        monkeypatch.setattr("gateway.run._hermes_home", home)
        _configure(servers, provider)
        server.requests.clear()
        _script(server, _call(provider, LINE), _answer(provider), _answer(provider, "Goodbye."))
        _, rows, _ = await _chat(headers, "what does it say", "thanks")
        sent = [r["body"]["messages" if provider == "anthropic" else "input"]
                for r in server.requests if r["kind"] == "main"]
        assert len(sent) == 3
        runs.append((_stable(rows), _stable(sent)))
    assert runs[0][0] == runs[1][0]
    assert runs[0][1] == runs[1][1]
    replayed = runs[1][1][-1]
    assert LINE in json.dumps(replayed)
    if provider == "openai":
        assert [i["phase"] for i in replayed if i.get("phase") in ("commentary", "final_answer")] == [
            "commentary", "final_answer"]

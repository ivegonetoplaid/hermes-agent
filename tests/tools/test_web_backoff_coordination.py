"""A web search provider's "slow down" reply is honoured by every process sharing a Hermes home.

Each search runs ``web_search_tool`` in its own interpreter. Only the socket destination is changed:
every HTTP request the worker sends, whatever its host, lands on a stub on 127.0.0.1. "Calls" are the
requests that stub received. Exa is the only keyless vendor left enabled, so the fallback is fixed.
"""

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.waiting import wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]
BRAVE, EXA = "api.search.brave.com", "mcp.exa.ai"
KEY = "synthetic-brave-key-7f3a"
THROTTLE_BODY = "synthetic-throttle-body"
WORKER_TIMEOUT = 60  # under the 120 s cooldown, so sleeping through it cannot pass

WORKER = r"""
import json, sys, threading, time
import httpx, requests
port = int(sys.argv[1])

real_handle = httpx.HTTPTransport.handle_request
def handle(self, request):
    request.headers["X-Stub-Host"] = request.url.host
    request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=port)
    return real_handle(self, request)
httpx.HTTPTransport.handle_request = handle

real_send = requests.adapters.HTTPAdapter.send
def send(self, request, **kwargs):
    parts = requests.compat.urlsplit(request.url)
    request.headers["X-Stub-Host"] = parts.hostname
    request.url = parts._replace(scheme="http", netloc=f"127.0.0.1:{port}").geturl()
    return real_send(self, request, **kwargs)
requests.adapters.HTTPAdapter.send = send

from tools.web_tools import web_search_tool
print("ready", flush=True)
query = json.loads(sys.stdin.readline())

sleeps, real_sleep, caller = [], time.sleep, threading.get_ident()
def sleep(seconds):
    if threading.get_ident() == caller:
        sleeps.append(seconds)
    real_sleep(seconds)
time.sleep = sleep
result = json.loads(web_search_tool(query, 5))
print(json.dumps({"result": result, "sleeps": sleeps}), flush=True)
"""


class Stub(ThreadingHTTPServer):
    """Healthy unless ``throttle`` names the Brave query; ``hold`` keeps a reply back until it is set."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.calls: list[tuple[str, str]] = []
        self.throttle: dict[str, str] = {}
        self.hold: dict[str, threading.Event] = {}

    def queries(self, host):
        return [query for called, query in list(self.calls) if called == host]


class _Handler(BaseHTTPRequestHandler):
    server: Stub

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._serve(parse_qs(urlsplit(self.path).query).get("q", [""])[0])

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._serve(body.get("params", {}).get("arguments", {}).get("query", ""))

    def _serve(self, query):
        host = self.headers.get("X-Stub-Host", "")
        self.server.calls.append((host, query))
        if host == BRAVE:
            if query in self.server.hold:
                self.server.hold[query].wait(WORKER_TIMEOUT)
            if query in self.server.throttle:
                return self._reply(429, THROTTLE_BODY, {"Retry-After": self.server.throttle[query]})
            return self._reply(200, json.dumps({"web": {"results": [
                {"title": "Brave hit", "url": "https://brave.example/", "description": "from brave"}]}}))
        if host == EXA:
            text = "Title: Exa hit\nURL: https://exa.example/\nHighlights:\nfrom exa"
            return self._reply(200, json.dumps({"result": {"content": [{"type": "text", "text": text}]}}))
        return self._reply(404, "unexpected host")

    def _reply(self, status, body, headers=None):
        data = body.encode()
        self.send_response(status)
        for name, value in {**(headers or {}), "Content-Type": "application/json", "Content-Length": str(len(data))}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def stub():
    server = Stub()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    for event in server.hold.values():
        event.set()
    server.shutdown()
    server.server_close()
    thread.join(timeout=10)


def configure(home, backend="brave-free", rescue=True):
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(json.dumps({"web": {
        "search_backend": backend,
        "keyless_rescue": rescue,
        "provider_tier": {"parallel": "paid", "firecrawl": "paid", "keenable": "paid"},
    }}), encoding="utf-8")
    return home


@pytest.fixture
def home(tmp_path):
    return configure(tmp_path / "home")


@pytest.fixture
def start(stub, tmp_path):
    """Start a separate interpreter and send it one query; returns a callable that collects the outcome."""
    workers = []
    user_home = tmp_path / "user"
    user_home.mkdir()

    def _start(hermes_home, query):
        # The import path and MUTANT_UNDER_TEST let the test bed's mutation run reach the worker too.
        env = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "MUTANT_UNDER_TEST")
               if name in os.environ}
        env |= {"PYTHONPATH": os.pathsep.join(filter(None, sys.path)),
                "HOME": str(user_home), "USERPROFILE": str(user_home), "HERMES_HOME": str(hermes_home),
                "BRAVE_SEARCH_API_KEY": KEY, "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1"}
        worker = subprocess.Popen(
            [sys.executable, "-c", WORKER, str(stub.server_port)], cwd=REPO_ROOT, env=env, text=True, encoding="utf-8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        workers.append(worker)
        assert worker.stdout.readline().strip() == "ready", worker.stderr.read()
        worker.stdin.write(json.dumps(query) + "\n")
        worker.stdin.flush()

        def finish():
            out, err = worker.communicate(timeout=WORKER_TIMEOUT)
            assert worker.returncode == 0, err
            return json.loads(out.splitlines()[-1])
        return finish

    yield _start
    for worker in workers:
        if worker.poll() is None:
            worker.kill()
            worker.communicate()


def urls(outcome):
    assert outcome["result"].get("success"), outcome
    return [row["url"] for row in outcome["result"]["data"]["web"]]


def throttle_brave(stub, start, home, query="first", retry_after="120"):
    stub.throttle[query] = retry_after
    assert urls(start(home, query)()) == ["https://exa.example/"]
    assert stub.queries(BRAVE)[-1] == query


def test_other_process_with_same_home_skips_the_cooling_provider(stub, start, home):
    throttle_brave(stub, start, home)

    outcome = start(home, "second")()

    assert stub.queries(BRAVE) == ["first"]
    assert stub.queries(EXA) == ["first", "second"]
    assert urls(outcome) == ["https://exa.example/"]
    assert outcome["sleeps"] == []


def test_other_home_still_calls_the_provider(stub, start, home, tmp_path):
    throttle_brave(stub, start, home)

    outcome = start(configure(tmp_path / "other"), "second")()

    assert stub.queries(BRAVE) == ["first", "second"]
    assert urls(outcome) == ["https://brave.example/"]


@pytest.mark.parametrize("order", [("long", "short"), ("short", "long"), None], ids=["long-first", "short-first", "together"])
def test_latest_deadline_survives_two_processes(stub, start, home, order):
    stub.throttle = {"long": "120", "short": "1"}
    stub.hold = {"long": threading.Event(), "short": threading.Event()}
    finish = {query: start(home, query) for query in ("long", "short")}
    # Both requests are in flight before either process can learn of a cooldown.
    wait_until(lambda: sorted(stub.queries(BRAVE)) == ["long", "short"], timeout=WORKER_TIMEOUT)

    if order is None:
        for event in list(stub.hold.values()):
            event.set()
        order = ("long", "short")
    for query in order:
        stub.hold[query].set()
        finish[query]()
    short_deadline = time.monotonic() + 1.5
    wait_until(lambda: time.monotonic() > short_deadline, timeout=10)

    assert urls(start(home, "probe")()) == ["https://exa.example/"]
    assert "probe" not in stub.queries(BRAVE)


def test_healthy_provider_is_unaffected_while_another_cools(stub, start, home, tmp_path):
    untouched = start(configure(tmp_path / "untouched", backend="exa"), "second")()
    throttle_brave(stub, start, home)
    stub.calls.clear()

    outcome = start(configure(home, backend="exa"), "second")()

    assert stub.calls == [(EXA, "second")]
    assert outcome == untouched
    assert urls(outcome) == ["https://exa.example/"]
    assert outcome["sleeps"] == []


def _files(home):
    return {path: path.read_bytes() for path in home.rglob("*") if path.is_file()}


def test_stored_state_holds_no_secrets_and_corruption_does_not_block_search(stub, start, home):
    start(home, "warm-up")()
    before = _files(home)
    throttle_brave(stub, start, home, query="marker-query-91c2")
    state = {path: data for path, data in _files(home).items() if before.get(path) != data}
    urls(start(home, "second")())
    assert "second" not in stub.queries(BRAVE), "no cooldown was shared, so there is no state to inspect"

    stored = b"\n".join(str(path.relative_to(home)).encode() + b"\n" + data for path, data in state.items()).lower()
    digests = [hashlib.new(name, KEY.encode()).hexdigest()[:12] for name in ("md5", "sha1", "sha256", "sha512", "blake2b")]
    assert state
    assert [text for text in (KEY, "marker-query-91c2", THROTTLE_BODY, *digests) if text.encode() in stored] == []

    for path in state:
        path.write_bytes(b"\x00 not state \xff")
    # Without the rescue, only a real Brave call can answer.
    assert urls(start(configure(home, rescue=False), "third")()) == ["https://brave.example/"]

"""A web search provider's "slow down" reply is honoured by every process sharing a Hermes home.

Each search runs ``web_search_tool`` in its own interpreter, or in this one through ``search_here``
where the clock or a file removal must be controlled. Only the socket destination is changed: every
HTTP request, whatever its host, lands on a stub on 127.0.0.1. "Calls" are the requests that stub
received. Exa is the only keyless vendor left enabled, so the fallback is fixed.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, UTC
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import requests

from agent import web_search_backoff as backoff
from hermes_constants import get_hermes_home
from tests.waiting import wait_until
from tools.web_tools import web_search_tool

REPO_ROOT = Path(__file__).resolve().parents[2]
BRAVE, EXA = "api.search.brave.com", "mcp.exa.ai"
KEY = "fake-key"
THROTTLE_BODY = "synthetic-throttle-body"
WORKER_TIMEOUT = 60  # under the 120 s cooldown, so sleeping through it cannot pass

# One search per input line. With ``pause_at`` N, the worker stops before its Nth file operation in the
# Hermes home after the provider replied, says so, and goes on when it reads the next line.
WORKER = r"""
import json, os, sys, threading, time
import httpx, requests
port = int(sys.argv[1])
caller, pause_at, steps = threading.get_ident(), 0, None

def pause(event, args):
    global steps
    if not pause_at or steps is None or threading.get_ident() != caller:
        return
    paths = [os.fsdecode(arg) for arg in args if isinstance(arg, (str, bytes, os.PathLike))]
    if any(path.startswith(os.environ["HERMES_HOME"]) for path in paths):
        steps += 1
        if steps == pause_at:
            print(json.dumps({"paused": [event, *paths]}), flush=True)
            sys.stdin.readline()
sys.addaudithook(pause)

real_handle = httpx.HTTPTransport.handle_request
def handle(self, request):
    global steps
    request.headers["X-Stub-Host"] = request.url.host
    request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=port)
    response = real_handle(self, request)
    steps = 0
    return response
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

sleeps, real_sleep = [], time.sleep
def sleep(seconds):
    if threading.get_ident() == caller:
        sleeps.append(seconds)
    real_sleep(seconds)
time.sleep = sleep
while line := sys.stdin.readline():
    command = json.loads(line)
    os.environ["HERMES_HOME"] = command["home"]
    pause_at, steps = command["pause_at"], None
    sleeps.clear()
    result = json.loads(web_search_tool(command["query"], 5))
    print(json.dumps({"result": result, "sleeps": sleeps}), flush=True)
"""


class Stub(ThreadingHTTPServer):
    """Healthy unless ``throttle`` names the Brave query; ``hold`` keeps a reply back until it is set.
    ``in_flight`` runs once Brave has the query and before it replies."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.calls: list[tuple[str, str]] = []
        self.throttle: dict[str, str] = {}
        self.hold: dict[str, threading.Event] = {}
        self.in_flight: dict[str, Callable[[], None]] = {}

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
            if query in self.server.in_flight:
                self.server.in_flight[query]()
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


def send(worker, line):
    worker.stdin.write(json.dumps(line) + "\n")
    worker.stdin.flush()


def ask(worker, home, query, pause_at=0):
    send(worker, {"home": str(home), "query": query, "pause_at": pause_at})


def answer(worker):
    """The worker's next line. One that never comes fails here instead of hanging the test."""
    watchdog = threading.Timer(WORKER_TIMEOUT, worker.kill)
    watchdog.start()
    line = worker.stdout.readline()
    watchdog.cancel()
    assert line, worker.stderr.read()
    return json.loads(line)


@pytest.fixture
def launch(stub, tmp_path):
    """Start a separate interpreter that is ready to search."""
    workers = []
    user_home = tmp_path / "user"
    user_home.mkdir()

    def _launch(hermes_home):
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
        return worker

    yield _launch
    for worker in workers:
        if worker.poll() is None:
            worker.kill()
        worker.communicate()


@pytest.fixture
def start(launch):
    """Send one query to a new interpreter; returns a callable that collects the outcome."""
    def _start(hermes_home, query):
        worker = launch(hermes_home)
        ask(worker, hermes_home, query)

        def finish():
            out, err = worker.communicate(timeout=WORKER_TIMEOUT)
            assert worker.returncode == 0, err
            return json.loads(out.splitlines()[-1])
        return finish
    return _start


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


@pytest.mark.parametrize("order", [("long", "short"), ("short", "long")], ids=["long-first", "short-first"])
def test_latest_deadline_survives_two_processes(stub, start, home, order):
    stub.throttle = {"long": "120", "short": "1"}
    stub.hold = {"long": threading.Event(), "short": threading.Event()}
    finish = {query: start(home, query) for query in ("long", "short")}
    # Both requests are in flight before either process can learn of a cooldown.
    wait_until(lambda: sorted(stub.queries(BRAVE)) == ["long", "short"], timeout=WORKER_TIMEOUT)

    for query in order:
        stub.hold[query].set()
        finish[query]()
    short_deadline = time.monotonic() + 1.5
    wait_until(lambda: time.monotonic() > short_deadline, timeout=10)

    assert urls(start(home, "probe")()) == ["https://exa.example/"]
    assert "probe" not in stub.queries(BRAVE)


@pytest.fixture
def overlaps(stub, launch, tmp_path):
    """Two throttled searches overlapped at every point where one could lose the other's deadline.

    Round N holds both replies until both requests are in flight, stops the short-deadline process
    before its Nth file operation, and lets the long-deadline one run to its end. The short one then
    finishes and a third search reads what is left. Rounds go on until there is no Nth operation.
    Every round's home starts with the same expired cooldown, so both processes try to clear it.
    """
    short, long = launch(tmp_path), launch(tmp_path)
    expired = configure(tmp_path / "expired", rescue=False)
    stub.throttle["expired"] = "1"
    ask(long, expired, "expired")
    assert "429" in answer(long)["result"]["error"]
    expiry = time.monotonic() + 1.5
    wait_until(lambda: time.monotonic() > expiry, timeout=10)
    rounds = []
    while not rounds or rounds[-1]["paused"]:
        step = len(rounds) + 1
        home = Path(shutil.copytree(expired, tmp_path / f"overlap-{step}"))
        queries = f"short-{step}", f"long-{step}"
        stub.throttle |= dict(zip(queries, ("60", "3600")))
        stub.hold |= {query: threading.Event() for query in queries}
        ask(short, home, queries[0], pause_at=step)
        ask(long, home, queries[1])
        wait_until(lambda: set(queries) <= set(stub.queries(BRAVE)), timeout=WORKER_TIMEOUT)

        stub.hold[queries[0]].set()
        reply = answer(short)
        paused = reply.get("paused")
        stub.hold[queries[1]].set()
        outcome = answer(long)
        if paused:
            send(short, "go on")
            reply = answer(short)
        ask(long, home, f"probe-{step}")
        rounds.append({"paused": paused, "short": reply, "long": outcome, "probe": answer(long)["result"]})
    assert len(rounds) > 1, "the throttled search never touched its home, so nothing overlapped"
    return rounds


def test_later_deadline_survives_every_overlap_of_two_processes(overlaps):
    earliest_long = datetime.now(UTC) + timedelta(seconds=1800)
    lost = [r["paused"] for r in overlaps
            if datetime.fromisoformat(r["probe"].get("retry_at", "1970-01-01T00:00:00Z")) < earliest_long]
    assert lost == []


def test_a_search_never_waits_for_another_process_using_the_state(overlaps):
    assert [(r["paused"], r["long"]["sleeps"]) for r in overlaps if r["long"]["sleeps"]] == []
    assert [r["long"]["result"]["error"] for r in overlaps if "429" not in r["long"]["result"]["error"]] == []


def test_a_search_survives_another_process_clearing_the_same_expired_cooldown(overlaps):
    clearing = [r for r in overlaps if r["paused"] and r["paused"][0] == "os.remove"]
    assert clearing, "no search was stopped just before it cleared the expired cooldown"
    assert [r["short"]["result"]["error"] for r in clearing if "429" not in r["short"]["result"]["error"]] == []


needs_permissions = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="needs file permissions that stop this user")


@needs_permissions
def test_a_later_deadline_survives_a_throttle_recorded_while_it_was_unreadable():
    backoff.record_throttle(backoff.BRAVE_FREE, {"Retry-After": "3600"})
    [state] = (get_hermes_home() / "rate_limits").iterdir()
    state.chmod(0)
    assert backoff.retry_at(backoff.BRAVE_FREE) is None
    backoff.record_throttle(backoff.BRAVE_FREE, {"Retry-After": "60"})
    state.chmod(0o600)

    deadline = backoff.retry_at(backoff.BRAVE_FREE)
    assert deadline is not None and deadline > time.time() + 1800


@needs_permissions
def test_a_read_only_state_folder_is_reported_and_does_not_fail_the_caller(caplog):
    backoff.record_throttle(backoff.BRAVE_FREE, {"Retry-After": "0.01"})
    wait_until(lambda: backoff.retry_at(backoff.BRAVE_FREE) is None, timeout=10)
    folder = get_hermes_home() / "rate_limits"
    [expired] = folder.iterdir()
    folder.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            expired.unlink()
        backoff.record_throttle(backoff.BRAVE_FREE, {"Retry-After": "60"})
        assert backoff.retry_at(backoff.BRAVE_FREE) is None
    finally:
        folder.chmod(0o700)
    [message] = [r.getMessage() for r in caplog.records if r.name == backoff.__name__]
    assert message.startswith("Could not store the web search cooldown for brave-free: [Errno 13]")


@pytest.fixture
def search_here(stub, monkeypatch):
    """Search in this process against the stub, with the same outcome shape as a worker."""
    def to_stub(real):
        return lambda url, **kwargs: real(f"http://127.0.0.1:{stub.server_port}/", **{
            **kwargs, "headers": {**kwargs["headers"], "X-Stub-Host": urlsplit(url).hostname}})
    with httpx.Client(trust_env=False) as client, requests.Session() as session:
        session.trust_env = False  # like the client: no proxy or .netrc of the machine running the test
        monkeypatch.setattr(httpx, "get", to_stub(client.get))
        monkeypatch.setattr(requests, "post", to_stub(session.post))
        monkeypatch.setenv("BRAVE_SEARCH_API_KEY", KEY)
        sleeps = []
        monkeypatch.setattr(time, "sleep", sleeps.append)
        yield lambda query: {"result": json.loads(web_search_tool(query, 5)), "sleeps": sleeps}


@pytest.mark.parametrize("removable", [True, False], ids=["removal-allowed", "removal-refused"])
def test_a_throttle_clears_only_its_own_expired_cooldowns(stub, search_here, monkeypatch, removable):
    configure(get_hermes_home())
    clock = SimpleNamespace(now=float(int(time.time())))
    monkeypatch.setattr(backoff, "time", SimpleNamespace(time=lambda: clock.now))
    records = {}

    # A live record would stop the search, so other searches store theirs while this one is in flight.
    def store_records():
        for name, access, wait in (
                ("past", backoff.BRAVE_FREE, "10"), ("exactly now", backoff.BRAVE_FREE, "20"),
                ("live", backoff.BRAVE_FREE, "60"), ("unreadable", backoff.BRAVE_FREE, "60"),
                ("other provider's past", backoff.keyless("exa"), "10")):
            backoff.record_throttle(access, {"Retry-After": wait})
            [records[name]] = set((get_hermes_home() / "rate_limits").iterdir()) - set(records.values())
        records["unreadable"].write_bytes(b"\x00 not state \xff")
        clock.now += 20
    stub.in_flight["first"] = store_records

    def refuse(path, **_):
        raise PermissionError(13, "removal refused", str(path))
    if not removable:
        monkeypatch.setattr(os, "unlink", refuse)
        monkeypatch.setattr(os, "remove", refuse)
    stub.throttle["first"] = "120"
    outcome = search_here("first")

    assert {name for name, path in records.items() if not path.exists()} == (
        {"past", "exactly now"} if removable else set())
    # The same expectations for both cases: a refused removal changes nothing the caller sees.
    assert stub.calls == [(BRAVE, "first"), (EXA, "first")]
    assert urls(outcome) == ["https://exa.example/"]
    assert backoff.format_retry(clock.now + 120) in outcome["result"]["data"]["backend_error"]
    assert outcome["sleeps"] == []

    clock.now += 119  # past the live record, so only the new cooldown can hold Brave back
    assert urls(search_here("second")) == ["https://exa.example/"]
    assert stub.queries(BRAVE) == ["first"]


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

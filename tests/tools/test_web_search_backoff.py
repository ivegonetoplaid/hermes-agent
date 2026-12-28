"""A provider's "slow down" reply stops searches to it until its deadline, and nothing else.

Every search goes through ``web_search_tool``; only the HTTP calls and the cooldown clock are
replaced. ``net.calls`` is the list of vendors that received a request.
"""

import json
import time
from datetime import datetime, timedelta, UTC
from email.utils import format_datetime
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
import requests

from agent import web_search_backoff as backoff
from hermes_constants import get_hermes_home
from plugins.web import keyless_mcp
from tools.web_tools import web_search_tool

RING = ("exa", "parallel", "firecrawl", "keenable")
HOSTS = {
    "api.search.brave.com": "brave-free", "mcp.exa.ai": "exa", "search.parallel.ai": "parallel",
    "api.firecrawl.dev": "firecrawl", "api.keenable.ai": "keenable",
}
EXA_NOTICE = "You've hit Exa's free MCP rate limit. Add an API key to continue."
EXA_PHRASE_QUERY = "Exa free MCP rate limit"


def _mcp(text, **result):
    return json.dumps({"result": {"content": [{"type": "text", "text": text}], **result}})


def _healthy(vendor):
    url = f"https://{vendor}.example/"
    row = {"title": vendor, "url": url}
    return {
        "brave-free": lambda: json.dumps({"web": {"results": [row]}}),
        "exa": lambda: _mcp(f"Title: exa\nURL: {url}"),
        "parallel": lambda: _mcp(json.dumps({"results": [row]})),
        "firecrawl": lambda: json.dumps({"data": {"web": [row]}}),
        "keenable": lambda: json.dumps({"results": [row]}),
    }[vendor]()


class Net:
    def __init__(self):
        self.calls = []
        self.sent = []
        self.replies = {}

    def reply(self, vendor, status, body="busy", **headers):
        self.replies[vendor] = lambda: (status, body, {k.replace("_", "-"): v for k, v in headers.items()})

    def _answer(self, url, request):
        self.sent.append(json.dumps(request, default=str))
        vendor = HOSTS[urlsplit(url).hostname]
        self.calls.append(vendor)
        return self.replies.get(vendor, lambda: (200, _healthy(vendor), {}))()

    def httpx(self, url, **request):
        status, body, headers = self._answer(url, request)
        return httpx.Response(status, text=body, headers=headers, request=httpx.Request("POST", url))

    def requests(self, url, **request):
        status, body, headers = self._answer(url, request)
        response = requests.Response()
        response.status_code, response._content = status, body.encode()
        response.headers.update(headers)
        return response


@pytest.fixture
def net(monkeypatch):
    net = Net()
    monkeypatch.setattr(httpx, "get", net.httpx)
    monkeypatch.setattr(httpx, "post", net.httpx)
    monkeypatch.setattr(requests, "get", net.requests)
    monkeypatch.setattr(requests, "post", net.requests)
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "synthetic-key")
    return net


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=datetime.now(UTC).timestamp())
    monkeypatch.setattr(backoff, "time", SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    def _sleep(seconds):
        raise AssertionError(f"slept {seconds}s")
    monkeypatch.setattr("time.sleep", _sleep)


@pytest.fixture
def non_utc_host(monkeypatch):
    """Put the process zone east of UTC where ``tzset`` exists, so local time cannot pass for UTC."""
    if not hasattr(time, "tzset"):
        yield
        return
    with monkeypatch.context() as zone:
        zone.setenv("TZ", "XXX-05:30")
        time.tzset()
        yield
    time.tzset()


def configure(backend, *, only=None, **web):
    """Select *backend*; ``only`` pins every other ring vendor to its paid tier."""
    tiers = {v: "paid" for v in RING if only is not None and v not in only}
    path = get_hermes_home() / "config.yaml"
    path.write_text(json.dumps({"web": {"search_backend": backend, "provider_tier": tiers, **web}}), encoding="utf-8")


_queries = iter(range(10**6))


def search(query=None):
    """One search with a fresh query, so the result cache never answers."""
    return json.loads(web_search_tool(query or f"query {next(_queries)}", 5))


def access(vendor):
    return vendor if vendor == "brave-free" else f"keyless-{vendor}"


def iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def alone(vendor):
    configure(vendor, only=(vendor,), keyless_rescue=False)


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("vendor", ["brave-free", *RING])
def test_throttled_provider_is_not_called_before_its_deadline(net, clock, vendor, status):
    alone(vendor)
    net.reply(vendor, status, Retry_After="120")
    first = search()
    assert not first["success"] and str(status) in first["error"]
    assert first["retry_at"] in first["error"]
    net.replies.clear()

    clock.now += 119
    held = search()
    assert net.calls == [vendor]
    assert not held["success"] and held["retry_at"] in held["error"]

    clock.now += 1
    assert search()["data"]["web"][0]["url"] == f"https://{vendor}.example/"
    assert net.calls == [vendor, vendor]


@pytest.mark.parametrize("value", [None, "soon", "inf", "nan", "-inf"])
def test_unusable_retry_after_waits_thirty_seconds(net, clock, value):
    alone("brave-free")
    net.reply("brave-free", 429, **({} if value is None else {"Retry_After": value}))
    search()
    assert backoff.retry_at("brave-free") == clock.now + 30


def test_retry_after_date(net, clock):
    alone("brave-free")
    when = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=300)
    net.reply("brave-free", 429, Retry_After=format_datetime(when, usegmt=True))
    search()
    assert backoff.retry_at("brave-free") == pytest.approx(when.timestamp(), abs=20)


def test_one_second_is_a_wait(net, clock):
    backoff.record_throttle("brave-free", {"Retry-After": "1"})
    assert backoff.retry_at("brave-free") == clock.now + 1


@pytest.mark.parametrize("value", ["0", "Wed, 21 Oct 2015 07:28:00 GMT"])
def test_elapsed_retry_after_adds_no_wait(net, clock, value):
    alone("brave-free")
    net.reply("brave-free", 429, Retry_After=value)
    assert "retry_at" not in search()
    search()
    assert net.calls == ["brave-free"] * 2
    assert not (get_hermes_home() / "rate_limits").exists()


@pytest.mark.parametrize("waits", [("120", "10"), ("10", "120")])
def test_later_deadline_wins(clock, waits):
    for wait in waits:
        backoff.record_throttle("brave-free", {"Retry-After": wait})
    assert backoff.retry_at("brave-free") == clock.now + 120


@pytest.mark.parametrize("vendor", ["brave-free", *RING])
def test_a_success_does_not_clear_a_cooldown_recorded_while_it_was_in_flight(net, clock, vendor):
    alone(vendor)

    def throttled_elsewhere():
        backoff.record_throttle(access(vendor), {"Retry-After": "120"})
        return 200, _healthy(vendor), {}
    net.replies[vendor] = throttled_elsewhere
    assert search()["success"]
    clock.now += 119
    assert not search()["success"]
    assert net.calls == [vendor]


def test_exa_notice_in_a_200_is_a_throttle(net, clock):
    configure("exa", only=("exa", "parallel"))
    net.reply("exa", 200, _mcp(EXA_NOTICE), Retry_After="45")
    assert search(EXA_PHRASE_QUERY)["data"]["served_by"] == "parallel"
    assert backoff.retry_at("keyless-exa") == clock.now + 45
    search()
    assert net.calls == ["exa", "parallel", "parallel"]


@pytest.mark.parametrize("length, cools", [(799, True), (800, False)])
def test_only_a_short_standalone_exa_message_is_the_notice(net, clock, length, cools):
    alone("exa")
    net.reply("exa", 200, _mcp(f"{EXA_NOTICE} ".ljust(length, "x")))
    search()
    assert (backoff.retry_at("keyless-exa") is not None) is cools


@pytest.mark.parametrize("status, is_error, text, cools", [
    (200, True, EXA_NOTICE, True),
    (200, True, "Upstream index error: rate limit reached", False),
    (202, False, EXA_NOTICE, False),
    (202, True, EXA_NOTICE, False),
])
def test_exa_notice_counts_only_in_a_200_and_also_as_a_tool_error(net, clock, status, is_error, text, cools):
    alone("exa")
    net.reply("exa", status, _mcp(text, isError=is_error), Retry_After="120")
    search()
    assert backoff.retry_at("keyless-exa") == (clock.now + 120 if cools else None)
    search()
    assert net.calls == ["exa"] * (1 if cools else 2)


@pytest.mark.parametrize("query, quote, length", [
    ("q", "The free plan has a rate limit of ten requests.", 0),
    ("q", "What the free MCP rate limit means.", 0),
    (EXA_PHRASE_QUERY, EXA_NOTICE, 0),
    ("q", EXA_NOTICE, 800),
], ids=["other-limit", "phrase", "notice", "long-notice"])
def test_an_exa_result_that_quotes_a_rate_limit_is_a_result(net, clock, query, quote, length):
    alone("exa")
    text = f"Title: MCP servers and API rate limits\nURL: https://limits.example/\nHighlights:\n{quote} "
    net.reply("exa", 200, _mcp(text.ljust(length, "x")))
    result = search(query)
    assert result["success"], result["error"]
    assert result["data"]["web"][0]["url"] == "https://limits.example/"
    assert backoff.retry_at("keyless-exa") is None


@pytest.mark.parametrize("query, is_error", [
    (EXA_PHRASE_QUERY, False), (EXA_PHRASE_QUERY, True),
    ("You've hit Exa's free MCP rate limit.", False), (EXA_NOTICE, True),
], ids=["phrase", "phrase-error", "pasted-sentence", "pasted-notice-error"])
def test_an_exa_reply_that_echoes_the_query_is_not_the_notice(net, clock, query, is_error):
    alone("exa")
    net.reply("exa", 200, _mcp(f"No results found for query: {query}", isError=is_error))
    search(query)
    assert backoff.retry_at("keyless-exa") is None


def test_the_notice_from_another_vendor_or_an_exa_fetch_is_not_a_throttle(net, clock):
    alone("parallel")
    net.reply("parallel", 200, _mcp(json.dumps({"results": [{"title": EXA_NOTICE, "url": "https://p.example/"}]})))
    assert search()["success"]
    net.reply("exa", 200, _mcp(EXA_NOTICE))
    assert keyless_mcp.exa_extract_keyless(["https://page.example/"])[0]["content"] == EXA_NOTICE
    assert [v for v in RING if backoff.retry_at(access(v))] == []


@pytest.mark.parametrize("vendor", ["brave-free", *RING])
@pytest.mark.parametrize("status, body", [(402, "pay"), (500, "down"), (400, "bad query '429 slow down'")])
def test_other_failures_start_no_cooldown(net, clock, vendor, status, body):
    alone(vendor)
    net.reply(vendor, status, body, Retry_After="120")
    result = search()
    assert not result["success"] and "retry_at" not in result
    search()
    assert net.calls == [vendor, vendor]


@pytest.mark.parametrize("vendor", ["brave-free", *RING])
def test_a_connection_failure_starts_no_cooldown(net, clock, vendor):
    alone(vendor)

    def unreachable():
        error = httpx.ConnectError if vendor in ("brave-free", "firecrawl") else requests.ConnectionError
        raise error("connection refused")
    net.replies[vendor] = unreachable
    result = search()
    assert not result["success"] and "retry_at" not in result
    search()
    assert net.calls == [vendor, vendor]


@pytest.mark.parametrize("vendor, key, client", [
    ("exa", "EXA_API_KEY", "plugins.web.exa.provider._get_exa_client"),
    ("firecrawl", "FIRECRAWL_API_KEY", "plugins.web.firecrawl.provider._get_firecrawl_client"),
])
def test_keyed_route_ignores_the_keyless_cooldown(net, clock, monkeypatch, vendor, key, client):
    hit = SimpleNamespace(url="https://keyed.example/", title="keyed", highlights=[])
    rows = {"exa": SimpleNamespace(results=[hit]), "firecrawl": {"data": {"web": [{"url": hit.url, "title": hit.title}]}}}
    sent = []

    def keyed_search(*args, **kwargs):
        sent.append(kwargs.get("query") or args[0])
        return rows[vendor]
    monkeypatch.setenv(key, "fake-key")
    monkeypatch.setattr(client, lambda *_args: SimpleNamespace(search=keyed_search))
    configure(vendor)
    backoff.record_throttle(access(vendor), {"Retry-After": "120"})
    result = search("keyed query")
    assert sent == ["keyed query"] and net.calls == []
    assert result["data"]["web"][0]["url"] == hit.url


def test_extraction_neither_records_nor_obeys_a_cooldown(net, clock):
    net.reply("keenable", 429, json.dumps({"message": "Origin returned HTTP 429"}), Retry_After="120")
    keyless_mcp.keenable_extract_keyless(["https://page.example/"])
    net.reply("exa", 429, Retry_After="120")
    keyless_mcp.exa_extract_keyless(["https://page.example/"])
    assert [v for v in RING if backoff.retry_at(access(v))] == []

    configure("exa")
    backoff.record_throttle("keyless-exa", {"Retry-After": "120"})
    net.calls.clear()
    net.reply("exa", 200, _mcp("# Page\nbody"))
    assert keyless_mcp.extract_with_failover("exa", ["https://page.example/"])[0]["title"] == "Page"
    assert net.calls == ["exa"]


@pytest.mark.parametrize("backend", ["brave-free", *RING])
def test_healthy_search_calls_only_the_selected_provider(net, clock, backend):
    configure(backend)
    for vendor in ("brave-free", *RING):
        if vendor != backend:
            backoff.record_throttle(access(vendor), {"Retry-After": "120"})
    result = search()
    assert net.calls == [backend]
    assert result["data"]["web"][0]["url"] == f"https://{backend}.example/"
    assert set(result) == {"success", "data"} and set(result["data"]) == {"web"}


def test_ring_order_is_unchanged_without_cooldowns(net, clock):
    configure("exa")
    for vendor in RING[:-1]:
        net.reply(vendor, 402, "pay")
    assert search("the exact query")["data"]["served_by"] == "keenable"
    assert net.calls == list(RING)
    assert all("the exact query" in sent for sent in net.sent)
    assert not (get_hermes_home() / "rate_limits").exists()


def test_ring_starts_at_the_selected_vendor_and_a_bad_query_stops_it(net, clock):
    configure("firecrawl")
    net.reply("firecrawl", 402, "pay")
    net.reply("keenable", 400, "bad query")
    result = search()
    assert net.calls == ["firecrawl", "keenable"]
    assert "bad query" in result["error"] and "unavailable" not in result["error"]


def test_exhausted_ring_names_every_vendor(net, clock):
    configure("exa")
    for vendor in RING:
        net.reply(vendor, 402, "pay")
    assert search()["error"].endswith("reliable service. (all keyless vendors unavailable: exa, parallel, firecrawl, keenable)")


def test_every_route_cooling_fails_at_once_with_the_earliest_retry(net, clock, non_utc_host):
    clock.now = float(int(clock.now))
    configure("exa")
    for vendor, wait in zip(RING, ("120", "90", "60", "150")):
        backoff.record_throttle(access(vendor), {"Retry-After": wait})
    result = search()
    assert net.calls == []
    assert not result["success"]
    assert result["retry_at"] == iso(clock.now + 60)
    assert result["error"] == (
        "Every allowed keyless vendor asked for a pause, so no request was sent "
        f"(exa, parallel, firecrawl, keenable). Earliest retry: {iso(clock.now + 60)}.")


def test_mixed_failures_keep_every_reason_and_the_earliest_retry(net, clock):
    clock.now = float(int(clock.now))
    configure("exa")
    backoff.record_throttle("keyless-exa", {"Retry-After": "60"})
    backoff.record_throttle("keyless-firecrawl", {"Retry-After": "90"})
    net.reply("parallel", 402, "parallel wants money")
    net.reply("keenable", 400, "keenable dislikes the query")
    result = search()
    assert net.calls == ["parallel", "keenable"]
    parallel, keenable, rest = result["error"].split("; ")
    assert "parallel wants money" in parallel and "keenable dislikes the query" in keenable
    assert rest == f"asked for a pause: exa, firecrawl. Earliest retry: {iso(clock.now + 60)}."
    assert result["retry_at"] == iso(clock.now + 60)


@pytest.mark.parametrize("others", [
    {"parallel": (400, "parallel dislikes the query")},
    {"parallel": (402, "parallel wants money"), "keenable": (400, "keenable dislikes the query")},
    {"parallel": (402, "parallel wants money"), "keenable": (402, "keenable wants money")},
], ids=["stopped-at-once", "stopped-later", "exhausted"])
def test_vendor_throttled_by_this_search_keeps_every_reason_and_its_retry_time(net, clock, others):
    clock.now = float(int(clock.now))
    configure("exa", only=("exa", *others))
    net.reply("exa", 429, Retry_After="120")
    for vendor, (status, body) in others.items():
        net.reply(vendor, status, body)
    result = search()
    assert net.calls == ["exa", *others]
    assert [body for _status, body in others.values() if body not in result["error"]] == []
    assert result.get("retry_at") == iso(clock.now + 120)
    assert result["retry_at"] in result["error"]


def test_cooling_brave_is_rescued_by_the_ring(net, clock):
    clock.now = float(int(clock.now))
    configure("brave-free", only=("exa",))
    backoff.record_throttle("brave-free", {"Retry-After": "120"})
    result = search()
    assert net.calls == ["exa"]
    assert result["data"]["rescued_from"] == "brave-free"
    assert result["data"]["backend_error"].endswith(
        f"The next call after {iso(clock.now + 120)} will use 'brave-free' again.")


def test_rescue_without_a_cooldown_promises_the_next_call(net, clock):
    configure("brave-free", only=("exa",))
    net.reply("brave-free", 500, "down")
    assert search()["data"]["backend_error"].endswith("free tier. The next call will use 'brave-free' again.")


@pytest.mark.parametrize("off", [{"keyless_rescue": False}, {"keyless_fallback": False}])
def test_cooling_brave_without_rescue_fails_without_a_call(net, clock, off):
    clock.now = float(int(clock.now))
    configure("brave-free", **off)
    backoff.record_throttle("brave-free", {"Retry-After": "120"})
    result = search()
    assert net.calls == []
    assert not result["success"] and result["retry_at"] == iso(clock.now + 120)


@pytest.mark.parametrize("brave, exa", [("120", "60"), ("60", "120")])
def test_brave_and_the_ring_cooling_name_the_earlier_time(net, clock, brave, exa):
    clock.now = float(int(clock.now))
    configure("brave-free", only=("exa",))
    backoff.record_throttle("brave-free", {"Retry-After": brave})
    backoff.record_throttle("keyless-exa", {"Retry-After": exa})
    result = search()
    assert net.calls == []
    assert result["retry_at"] == iso(clock.now + 60)
    assert result["error"].startswith("Brave Search asked for a pause")
    assert result["error"].endswith(f"Earliest retry: {iso(clock.now + 60)}.")


def test_firecrawl_without_key_or_ring_shares_the_anonymous_cooldown(net, clock):
    configure("firecrawl", keyless_fallback=False)
    net.reply("firecrawl", 429, Retry_After="120")
    assert "retry_at" in search()
    assert "retry_at" in search()
    assert net.calls == ["firecrawl"]


def test_cached_result_is_served_while_cooling(net, clock):
    alone("brave-free")
    fresh = search("cached query")
    backoff.record_throttle("brave-free", {"Retry-After": "120"})
    assert search("cached query") == fresh
    assert net.calls == ["brave-free"]


@pytest.mark.parametrize("content", ["", "[]", "{}", "not json", '{"retry_at": "x"}', '{"retry_at": true}',
                                     '{"retry_at": Infinity}', '{"retry_at": NaN}'])
def test_corrupt_state_does_not_hold_a_search_and_is_replaced(net, clock, content):
    alone("brave-free")
    backoff.record_throttle("brave-free", {"Retry-After": "120"})
    [state] = (get_hermes_home() / "rate_limits").glob("*.json")
    state.write_text(content, encoding="utf-8")
    assert search()["success"]
    backoff.record_throttle("brave-free", {"Retry-After": "10"})
    assert backoff.retry_at("brave-free") == clock.now + 10


def test_unwritable_state_leaves_the_failure_and_the_next_search_alone(net, clock, caplog):
    alone("brave-free")
    (get_hermes_home() / "rate_limits").write_text("a file, not a directory", encoding="utf-8")
    net.reply("brave-free", 429, Retry_After="120")
    assert "429" in search()["error"]
    [message] = [r.getMessage() for r in caplog.records if r.name == backoff.__name__]
    assert message.startswith("Could not store the web search cooldown for brave-free: [Errno")
    net.replies.clear()
    assert search()["success"]


def test_retry_time_is_rounded_up_and_survives_an_absurd_deadline(clock):
    assert backoff.format_retry(0.2) == "1970-01-01T00:00:01Z"
    backoff.record_throttle("brave-free", {"Retry-After": "1e300"})
    assert backoff.add_retry_time({"error": "x"}, ["brave-free"])["retry_at"] == "9999-12-31T00:00:00Z"

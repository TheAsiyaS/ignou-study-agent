import json
from types import SimpleNamespace

import pytest

from ignou_agent.llm.base import BadOutput, Busy, DayLimit, QuotaUsedUp, Request
from ignou_agent.llm.client import Client
from ignou_agent.models import CitedAnswer
from tests.fakes import FakeModel

GOOD = json.dumps({"answer": "a", "section_ids": [], "found": True})


def make(store, script, **k):
    waits: list[float] = []
    m = FakeModel(script, **k)
    return Client([m], store, sleep=waits.append, day=lambda: "d1"), m, waits


def ask(c, text="hi", pdf=b""):
    return c.ask(Request("ask", "s", text, {}, pdf), CitedAnswer)


def test_same_request_is_paid_for_once(store):
    c, m, _ = make(store, lambda r, n: GOOD)
    ask(c), ask(c)
    assert len(m.calls) == 1
    ask(c, "other")
    assert len(m.calls) == 2


def test_bad_json_is_corrected_once(store):
    c, m, _ = make(store, lambda r, n: "oops" if n == 1 else f"```json\n{GOOD}\n```")
    assert ask(c).found
    assert "rejected" in m.calls[1].prompt


def test_bad_json_twice_fails_and_is_not_saved(store):
    c, m, _ = make(store, lambda r, n: "oops")
    with pytest.raises(BadOutput):
        ask(c)
    with pytest.raises(BadOutput):
        ask(c)
    assert len(m.calls) == 4


def test_waits_as_long_as_the_server_asks(store):
    def script(r, n):
        if n == 1:
            raise Busy("slow down", 37)
        return GOOD

    c, _, waits = make(store, script)
    assert ask(c).found and 37 <= waits[0] <= 38


def test_daily_limit_stops_before_calling(store):
    c, m, _ = make(store, lambda r, n: GOOD, rpd=2)
    ask(c, "1"), ask(c, "2")
    with pytest.raises(QuotaUsedUp):
        ask(c, "3")
    assert len(m.calls) == 2


def test_server_daily_limit_is_remembered(store):
    def script(r, n):
        raise DayLimit("used up")

    c, m, _ = make(store, script)
    for _ in range(3):
        with pytest.raises(QuotaUsedUp):
            ask(c)
    assert len(m.calls) == 1


def test_backup_is_used_for_text_but_never_for_pdfs(store):
    main, backup = FakeModel(lambda r, n: GOOD, rpd=0), FakeModel(lambda r, n: GOOD)
    backup.name, backup.reads_pdf = "backup", False
    c = Client([main, backup], store, sleep=lambda s: None)
    assert ask(c).found and len(backup.calls) == 1
    with pytest.raises(QuotaUsedUp):
        ask(c, "maths", b"%PDF")


def test_speed_limit(store):
    t = [0.0]

    def sleep(s):
        t[0] += s

    m = FakeModel(lambda r, n: GOOD, rpm=3)
    c = Client([m], store, sleep=sleep, clock=lambda: t[0])
    for i in range(7):
        ask(c, str(i))
    assert t[0] >= 120  # 3 calls a minute: calls 4 and 7 each wait for a new minute


def test_gemini_errors_are_understood(monkeypatch):
    from google.genai import errors

    from ignou_agent.llm.providers import Gemini

    g = Gemini("test-key", "m", 1, 1)

    def fail(code, text):
        def call(**k):
            raise errors.APIError(code, {"error": {"message": text, "status": "X", "code": code}})

        g.client = SimpleNamespace(models=SimpleNamespace(generate_content=call))

    r = Request("ask", "s", "p", {})
    fail(429, "Quota exceeded GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    with pytest.raises(DayLimit):
        g.generate(r)
    fail(429, "Please retry in 12.5s. GenerateRequestsPerMinute")
    with pytest.raises(Busy) as e:
        g.generate(r)
    assert e.value.wait == 12.5
    fail(503, "overloaded")
    with pytest.raises(Busy):
        g.generate(r)

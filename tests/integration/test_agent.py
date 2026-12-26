"""The whole agent against local copies of the two portals, with a real browser and real PDFs."""

import json

import pdfplumber
import pytest

from ignou_agent.config import Paper
from ignou_agent.llm.base import DayLimit
from ignou_agent.llm.client import Client
from ignou_agent.pipeline import Deps, UnitPipeline
from ignou_agent.portal.browser import LoginNeeded, Portal
from ignou_agent.service import Agent, AlreadyRunning, single_run
from tests.fakes import FakeIgnou, FakeModel


def sign_in(page):
    """What the student does by hand."""
    page.fill("[name=username]", FakeIgnou.USER)
    page.fill("[name=password]", FakeIgnou.PASSWORD)
    page.click("button")


@pytest.fixture
def portal(settings, ignou):
    with Portal(settings, sleep=lambda s: None) as p:
        yield p


@pytest.fixture
def signed_in(portal, settings):
    portal.login(f"{settings.lms_url}/login/index.php", 20, sign_in)
    portal.login(f"{settings.samarth_url}/site/login", 20, sign_in)
    return portal


@pytest.fixture
def agent(settings, store, inbox, client, fetch):
    return Agent(settings, store, inbox, client, fetch)


def pdf_text(path):
    with pdfplumber.open(path) as pdf:
        return "\n".join(p.extract_text(x_tolerance_ratio=0.13) or "" for p in pdf.pages), len(pdf.pages)


def test_from_login_to_finished_notes(agent, signed_in, store, ignou, model):
    assert agent.sync_units(signed_in) == []
    assert [u["id"] for u in store.units()] == ["BEVAE-181-B1-U1", "BEVAE-181-B1-U2", "BEVAE-181-B2-U1"]
    assert agent.make_notes() == {"ready": 3}, [store.issues(u["id"]) for u in store.units()]

    text, pages = pdf_text(store.unit("BEVAE-181-B1-U1")["note"])
    for expected in (
        "Water Cycle",
        "Soil Layers",
        "Energy Sources",
        "2 of 2 papers",
        "Two-minute revision",
        "Answer: (1)",
    ):
        assert expected in text
    assert pages >= 7
    # 3 of the 12 questions in each paper are taught in these units. The rest are never counted.
    assert sum(q["status"] == "verified" for q in store.questions("BEVAE-181")) == 6
    assert sum(q["status"] == "outside" for q in store.questions("BEVAE-181")) == 18
    # The site saw reading only. The two POSTs are the student's own logins.
    assert [p for m, p in ignou.requests if m == "POST"] == ["/login/index.php", "/index.php/site/login"]


def test_second_run_does_no_work_twice(agent, signed_in, store, ignou, model):
    agent.sync_units(signed_in)
    agent.make_notes()
    calls, files = len(model.calls), sum("pluginfile" in p for _, p in ignou.requests)
    assert agent.sync_units(signed_in) == []
    assert agent.make_notes() == {"done already": 3}
    assert len(model.calls) == calls
    assert sum("pluginfile" in p for _, p in ignou.requests) == files == 3
    assert len(list(agent.s.notes_dir.rglob("*.pdf"))) == 3


def test_session_is_kept_after_the_browser_closes(settings, ignou, agent):
    with Portal(settings, sleep=lambda s: None) as p:
        with pytest.raises(LoginNeeded):
            agent.sync_units(p)
        p.login(f"{settings.lms_url}/login/index.php", 20, sign_in)
    with Portal(settings, sleep=lambda s: None) as p:
        assert agent.sync_units(p) == []


def test_ended_login_is_reported_once_by_email(agent, portal, inbox, store):
    first = agent.daily(portal)
    assert any("login ended" in x for x in first)
    agent.daily(portal)
    assert [s for s, _ in inbox.sent].count("IGNOU agent needs attention") == 1
    assert any(c["name"] == "LMS" and c["error"] for c in store.checks())


def test_browser_cannot_submit_even_if_told_to(signed_in, settings, ignou):
    page = signed_in.open(f"{settings.lms_url}/mod/assign/view.php?id=9")
    page.evaluate("() => fetch('/mod/assign/view.php', {method: 'POST', body: 'x'}).catch(() => 0)")
    page.evaluate("() => { document.querySelector('#s').click() }")
    page.wait_for_timeout(300)
    assert len(signed_in.blocked) == 2
    assert not any(m == "POST" and "assign" in p for m, p in ignou.requests)


def test_daily_run_emails_news_once(agent, signed_in, inbox, store, ignou):
    ignou.exam_open = False
    assert agent.daily(signed_in) == []
    assert len(inbox.sent) == 1 and "2 new updates" in inbox.sent[0][0]
    agent.daily(signed_in)
    assert len(inbox.sent) == 1  # nothing new, no email
    ignou.exam_open, ignou.due = True, "Tuesday, 30 June 2099, 11:59 PM"
    agent.daily(signed_in)
    assert "Exam form is now: check now" in inbox.sent[1][1]
    assert "due date changed to 2099-06-30" in inbox.sent[1][1]


def test_course_missing_from_the_list_is_opened_by_its_number(agent, signed_in, store, monkeypatch):
    from ignou_agent.portal.lms import Lms

    monkeypatch.setattr(Lms, "courses", lambda self: {})
    assert agent.sync_units(signed_in) == ["BEVAE-181 is not on your LMS page."]
    agent.cat.courses[0].lms_id = 755
    assert agent.sync_units(signed_in) == [] and len(store.units()) == 3


def test_old_assignment_boxes_are_skipped(agent, signed_in, store, ignou):
    ignou.due = "Sunday, 31 May 2020, 11:59 PM"
    agent.sync_units(signed_in)
    assert store.deadlines() == [] and not any("assign" in p for _, p in ignou.requests)


def test_busy_website_is_tried_again(agent, signed_in, ignou):
    ignou.fail_next = 2
    assert agent.sync_units(signed_in) == []


def test_one_broken_file_does_not_stop_the_others(agent, signed_in, store, ignou):
    good = ignou.units[(1, 2)]
    ignou.units[(1, 2)] = (good[0], b"<html>not a pdf</html>")
    problems = agent.sync_units(signed_in)
    assert len(problems) == 1 and "did not return a PDF" in problems[0]
    assert agent.make_notes() == {"ready": 2}
    ignou.units[(1, 2)] = good  # fixed on the site: the next run picks it up
    assert agent.sync_units(signed_in) == []
    assert agent.make_notes()["ready"] >= 1
    assert store.unit("BEVAE-181-B1-U2")["status"] == "ready"


# ---------------------------------------------------------------- notes without the portals
@pytest.fixture
def saved(agent, unit_pdf, store):
    uid = store.add_unit("BEVAE-181", 1, 1, "Our World", "Part 1", "http://x")
    agent.save_unit(uid, unit_pdf)
    return uid


@pytest.mark.parametrize("step", ["write", "check", "render", "publish"])
def test_power_cut_at_any_step_continues_there(agent, saved, client, model, step, monkeypatch):
    class PowerCut(BaseException): ...

    def die(*a):
        raise PowerCut

    with monkeypatch.context() as m:
        m.setattr(UnitPipeline, f"_{step}", die)
        with pytest.raises(PowerCut):
            agent.make_notes()
    before = [r.task for r in model.calls]
    assert agent.make_notes() == {"ready": 1}
    tasks = [r.task for r in model.calls]
    assert tasks.count("notes") == 1, "a finished model call must not be paid for again"
    assert tasks.count("links") == before.count("links")


def test_bad_draft_is_repaired(settings, store, inbox, fetch, unit_pdf):
    def script(r, n):
        if r.task == "notes":
            d = FakeModel()._notes(r)
            d["pages"] = d["pages"][1:]  # one section forgotten
            d["pages"][0]["bullets"].append("Invented in 1812 by Imaginary Person.")
            return json.dumps(d)

    m = FakeModel(script)
    a = Agent(settings, store, inbox, Client([m], store, sleep=lambda s: None), fetch)
    a.save_unit(store.add_unit("BEVAE-181", 1, 1, "Our World", "", "u"), unit_pdf)
    assert a.make_notes() == {"ready": 1}
    fix = next(r for r in m.calls if r.task == "repair").prompt
    assert "Sections not taught" in fix and "1812" in fix and "Imaginary Person" in fix


def test_draft_that_cannot_be_repaired_is_marked_for_checking(settings, store, inbox, fetch, unit_pdf):
    def script(r, n):
        if r.task in ("notes", "repair"):
            d = FakeModel()._notes(r)
            d["pages"] = d["pages"][1:]
            return json.dumps(d)

    m = FakeModel(script)
    a = Agent(settings, store, inbox, Client([m], store, sleep=lambda s: None), fetch)
    uid = store.add_unit("BEVAE-181", 1, 1, "Our World", "", "u")
    a.save_unit(uid, unit_pdf)
    assert a.make_notes() == {"review": 1}
    # The second try would send the very same words, so it comes from the cache and costs nothing.
    assert [r.task for r in m.calls].count("repair") == 1
    assert "Sections not taught" in store.issues(uid)[0]


def test_free_limit_reached_then_next_day(settings, store, inbox, fetch, unit_pdf):
    day, out = ["d1"], [True]

    def script(r, n):
        if r.task == "notes" and out[0]:
            raise DayLimit("used up")

    a = Agent(
        settings, store, inbox, Client([FakeModel(script)], store, sleep=lambda s: None, day=lambda: day[0]), fetch
    )
    a.save_unit(store.add_unit("BEVAE-181", 1, 1, "Our World", "", "u"), unit_pdf)
    assert a.make_notes() == {"waiting for tomorrow's free calls": 1}
    day[0], out[0] = "d2", False
    assert a.make_notes() == {"ready": 1}


def test_question_without_proof_is_never_counted(settings, store, inbox, fetch, unit_pdf):
    def script(r, n):
        if r.task == "links":
            d = FakeModel()._links(r)
            for x in d["links"]:
                x["quote"] = "this sentence is not in the book at all"
            return json.dumps(d)

    a = Agent(settings, store, inbox, Client([FakeModel(script)], store, sleep=lambda s: None), fetch)
    uid = store.add_unit("BEVAE-181", 1, 1, "Our World", "", "u")
    a.save_unit(uid, unit_pdf)
    a.make_notes()
    assert {q["status"] for q in store.questions("BEVAE-181")} == {"unverified", "outside"}
    assert "0 of 2 papers" in pdf_text(store.unit(uid)["note"])[0]


def test_wrong_session_paper_is_not_counted(agent, saved, store):
    c = agent.cat.courses[0]
    good = agent.fetch
    agent.fetch = lambda url: good(url.replace("2025-12", "2025-06"))  # the site serves an old file
    agent.sync_papers(c)
    assert [(p["session"], p["status"]) for p in store.papers(c.code)] == [
        ("2025-06", "ok"),
        ("2025-12", "not counted"),
    ]


def test_new_paper_rebuilds_notes_in_the_same_file(agent, saved, store):
    agent.make_notes()
    note = store.unit(saved)["note"]
    agent.cat.courses[0].papers.append(Paper(session="2026-06", url="https://papers.test/2026-06"))
    assert agent.make_notes() == {"ready": 1}
    assert store.unit(saved)["note"] == note and "3 of 3 papers" in pdf_text(note)[0]
    assert len(list(agent.s.notes_dir.rglob("*.pdf"))) == 1


def test_drive_failure_keeps_notes_and_uploads_next_time(agent, saved, store, monkeypatch):
    down, sent = [True], []

    def upload(u, path):
        if down[0]:
            raise OSError("offline")
        sent.append(path.name)
        return "drive-1"

    monkeypatch.setattr(agent, "_uploader", lambda: upload)
    assert agent.make_notes() == {"ready": 1}
    down[0] = False
    agent.make_notes()
    agent.make_notes()
    assert len(sent) == 1 and store.unit(saved)["drive_id"] == "drive-1"


def test_two_runs_cannot_overlap(settings):
    with single_run(settings.data_dir), pytest.raises(AlreadyRunning), single_run(settings.data_dir):
        pass
    with single_run(settings.data_dir):
        pass


def test_unit_must_be_synced_first(agent, client):
    p = UnitPipeline(Deps(agent.s, agent.cat, agent.store, client))
    agent.store.add_unit("BEVAE-181", 1, 1, "x", "", "u")
    with pytest.raises(ValueError, match="sync"):
        p.run("BEVAE-181-B1-U1")
    p.close()

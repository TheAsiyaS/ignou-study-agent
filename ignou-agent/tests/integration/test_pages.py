"""Notes PDF, assignment guide, dashboard and command line."""

import io

import pdfplumber
import pytest
from fastapi.testclient import TestClient

from ignou_agent import __main__ as cli
from ignou_agent.helpers import ask, assignment_guide, check_assignment
from ignou_agent.models import NotePage, NotesDraft, Table, UnitDoc
from ignou_agent.notes.render import Notes, Paper, rich
from ignou_agent.service import Agent
from ignou_agent.web.app import create_app


def pages_of(path):
    with pdfplumber.open(path) as pdf:
        return [p.extract_text(x_tolerance_ratio=0.13) or "" for p in pdf.pages]


@pytest.fixture
def ready(settings, store, inbox, client, fetch, unit_pdf):
    a = Agent(settings, store, inbox, client, fetch)
    uid = store.add_unit("BEVAE-181", 1, 1, "Our World", "Part 1", "http://x")
    a.save_unit(uid, unit_pdf)
    a.make_notes()
    return uid


# ---------------------------------------------------------------- PDF
def test_model_text_can_never_become_html():
    assert rich("<script>x</script> **a<b** $\\frac{1}{2}$").startswith("&lt;script&gt;x&lt;/script&gt; <y>a&lt;b</y>")
    assert "<mfrac>" in rich("$\\frac{1}{2}$") and "<math" in rich("$x^2$")


@pytest.mark.parametrize(
    "bullets,table",
    [([f"**Point {i}** " + "many simple words in one long line " * 6 for i in range(30)], None),
     (["short"], Table(headers=["a", "b"], rows=[[f"row{i}x", "text " * 30] for i in range(40)]))],
)  # fmt: skip
def test_too_much_text_is_split_and_nothing_is_lost(tmp_path, settings, bullets, table):
    page = NotePage(title="Big", sections=[], bullets=bullets, table=table, watch_out="")
    n = Notes("C", "Unit", UnitDoc(title="T", pages=[], sections=[]), NotesDraft(pages=[page]), {}, {}, Paper([]))
    assert n.save(tmp_path / "a.pdf", settings.browser_path) == 0
    text = " ".join(pages_of(tmp_path / "a.pdf"))
    assert all((f"Point {i}" if not table else f"row{i}x") in text for i in range(30))


# ---------------------------------------------------------------- textbook questions and assignments
def test_answers_come_with_a_source(ready, store, client):
    r = ask("What is evaporation?", "", store, client)
    assert r["found"] and r["sources"][0].startswith("BEVAE-181 Block 1 Unit 1, 1.1")
    assert ask("zzz qqq", "", store, client) == {"found": False, "answer": "", "sources": []}


def test_answer_with_a_made_up_source_is_dropped(ready, store, client, model):
    model.script = lambda r, n: (
        '{"answer": "x", "section_ids": ["invented"], "found": true}' if r.task == "ask" else None
    )
    assert not ask("What is evaporation?", "", store, client)["found"]


@pytest.mark.parametrize(
    "text,result",
    [
        ("BEVAE-181 for January, 2027 session", "match"),
        ("BEVAE-181 for July, 2026 session", "Unverified: January 2027"),
        ("BCS-012 January 2027", "Unverified: BEVAE-181"),
    ],
)
def test_assignment_must_match_course_and_session(text, result):
    assert check_assignment(text, "BEVAE-181", "January 2027").startswith(result)


def test_assignment_guide(ready, settings, store, client, tmp_path):
    from reportlab.pdfgen import canvas

    b = io.BytesIO()
    c = canvas.Canvas(b)
    c.drawString(50, 700, "BEVAE-181 Assignment January 2027")
    c.drawString(50, 680, "1. Explain the water cycle.")
    c.save()
    (tmp_path / "q.pdf").write_bytes(b.getvalue())
    path, match = assignment_guide(
        tmp_path / "q.pdf", "BEVAE-181", "January 2027", settings, settings.catalogue(), store, client
    )
    text = "\n".join(pages_of(path))
    assert match == "match" and "by hand" in text and "Water Cycle (page 6)" in text
    assert "EXAM FREQUENCY" not in text and "past papers" not in text


# ---------------------------------------------------------------- dashboard
@pytest.fixture
def web(ready, settings, store, client):
    return TestClient(create_app(settings, store, lambda: client), follow_redirects=False)


def test_dashboard_shows_available_and_studied_separately(web, ready, store):
    page = web.get("/").text
    assert "1 of 1 notes ready, 0 studied" in page and "✓" in page
    assert web.post(f"/units/{ready}/studied", data={"value": 1}).status_code == 303
    assert "1 of 1 notes ready, 1 studied" in web.get("/").text
    r = web.get(f"/notes/{ready}")
    assert r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"


def test_dashboard_question(web):
    assert "Source: BEVAE-181" in web.post("/ask", data={"question": "What is evaporation?"}).text


def test_dashboard_security(web, ready, store):
    bad = {"origin": "https://evil.test"}
    assert web.post(f"/units/{ready}/studied", data={"value": 1}, headers=bad).status_code == 403
    assert web.get("/", headers={"host": "evil.test"}).status_code == 400
    store.add_notice("javascript:alert(1)", "<script>alert(1)</script> exam")
    page = web.get("/").text
    assert "<script>" not in page and 'href="javascript:' not in page
    assert "script-src" not in web.get("/").headers["content-security-policy"]  # default-src 'none' blocks scripts
    store.set_unit(ready, note="/etc/passwd")
    assert web.get(f"/notes/{ready}").status_code == 404
    assert web.post("/units/none/studied", data={"value": 1}).status_code == 404


# ---------------------------------------------------------------- command line
def test_commands(settings, monkeypatch, capsys, ready):
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["status"]) == 0
    assert "BEVAE-181-B1-U1    ready" in capsys.readouterr().out
    assert cli.main(["doctor"]) == 1  # no key yet
    out = capsys.readouterr().out
    assert "OK      Browser works" in out and "MISSING Gemini key" in out


def test_sync_without_login_says_what_to_do(settings, ignou, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["sync"]) == 3
    assert "ignou_agent login" in capsys.readouterr().out

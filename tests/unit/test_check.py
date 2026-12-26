import pytest

from ignou_agent.models import QA, NotePage, NotesDraft, PastAnswer, PastQuestion, Section, Table, UnitDoc
from ignou_agent.notes.check import check, proven_answers, tidy
from ignou_agent.textcheck import Search, has_quote

DOC = UnitDoc(
    title="Our World",
    pages=["5"],
    sections=[
        Section(
            number="1.1",
            title="Water",
            page="5",
            text="Evaporation turns water into vapour. Friedrich Ratzel wrote in 1992.",
        ),
        Section(number="1.2", title="Soil", page="6", text="Topsoil holds 80% of nutrients."),
        Section(number="1.3", title="Summary", page="7", text="Short form."),
    ],
    key_terms=["Evaporation", "Topsoil", "vapour"],
    self_check=1,
)
Q = PastQuestion(
    id="q1", course="C", session="2025-06", number="1", text="Which soil?", options=["Rock", "Topsoil", "Sand", "Clay"]
)


def draft(**k):
    pages = [
        NotePage(
            title="Water",
            sections=["1.1"],
            bullets=["**Evaporation** makes vapour. Friedrich Ratzel, 1992."],
            watch_out="",
        ),
        NotePage(title="Soil", sections=["1.2"], bullets=["**Topsoil** holds 80% of nutrients."], watch_out=""),
    ]
    return NotesDraft(**({"pages": pages, "self_check": [QA(question="SAQ", answer="Vapour")]} | k))


def issues(d, q=None):
    return " ".join(check(d, DOC, q or {}))


def test_good_notes_pass():
    assert check(draft(), DOC, {}) == []


def test_missing_section_is_found():
    d = draft()
    d.pages.pop()
    assert "1.2 Soil" in issues(d)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("It began in 1875.", "1875"),
        ("Albert Einstein said so.", "Albert Einstein"),
        ("മേഘങ്ങൾ are clouds.", "Malayalam"),
        ("बादल are clouds.", "Devanagari"),
    ],
)
def test_invented_facts_and_other_languages_are_found(text, expected):
    d = draft()
    d.pages[0].bullets.append(text)
    assert expected in issues(d)


def test_greek_letters_and_formulas_are_fine():
    d = draft()
    d.pages[0].bullets.append("Angle α, with $x^2 + 375$.")
    assert issues(d) == ""


def test_unanswered_self_check_is_found():
    assert "own questions" in issues(draft(self_check=[]))


def test_tidy_removes_made_up_ids_and_places_every_question_once():
    d = draft()
    d.pages[0].question_ids = ["q1", "ghost"]  # wrong page for q1
    d.pages[0].figure_id = "fig-9"
    d.pages[1].table = Table(headers=["a", "b"], rows=[["1"], ["1", "2", "3"]])
    d = tidy(d, DOC, {"1.2": [Q]})
    assert d.pages[0].question_ids == [] and d.pages[1].question_ids == ["q1"]
    assert d.pages[0].figure_id == ""
    assert d.pages[1].table.rows == [["1", ""], ["1", "2"]]


def test_answers_need_a_real_quote():
    ok = PastAnswer(question_id="q1", answer="(2)", quote="Topsoil holds 80% of nutrients")
    fake = PastAnswer(question_id="q1", answer="3", quote="Sand holds everything in soil")
    assert proven_answers(draft(past_answers=[ok]), DOC, {"1.2": [Q]}) == {"q1": "2"}
    assert proven_answers(draft(past_answers=[fake]), DOC, {"1.2": [Q]}) == {}


def test_quote_check_ignores_spacing_but_not_words():
    assert has_quote("holds  80 of nutrients", "Topsoil holds 80% of nutri-\nents.")
    assert not has_quote("holds 90 of nutrients", "Topsoil holds 80% of nutrients.")
    assert not has_quote("Topsoil", "Topsoil holds")


def test_search_finds_the_right_section():
    s = Search({"a": "oxymoron Herman Daly development", "b": "forest soil water", "c": "energy coal"})
    assert s.top("Who said sustainable development is an oxymoron?")[0][0] == "a"
    assert s.top("zebra") == []

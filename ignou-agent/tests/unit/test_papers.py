import pytest

from ignou_agent.config import Course
from ignou_agent.exams.papers import WrongPaper, check_paper, paper_text, parse_paper
from tests.fakes import QUESTIONS, make_paper_pdf

EVS = Course(code="BEVAE-181", title="EVS", credits=4)
HINDI = "fuEufyf[kr esa ls dkSu lk ekuo fufeZr i;kZoj.k gS"  # how old Hindi fonts extract

WRITTEN = """BCS-011/BCS-111 Term-End Examination June, 2026
Note : Question no. 1 is compulsory.
1. (a) Write short notes on the following : 5×2=10
(i) VPN (ii) Assembler
(b) What is a switch in networking? Give its advantage over a hub. 5
(c) Explain types of internet addresses. 6
2. (a) Explain twisted pair cable with a diagram. 6
(b) Explain the steps to start a computer. 4
3. Explain DNS and how it finds an address. 20
BCS-011/BCS-111 P. T. O."""

SECTIONS = """BEGLA-136 Term-End Examination December 2024
Section A
1. Write an application for the post of an editor. 10
2. Define a portfolio and explain its use. 10
Section B
1. Write a speech on gender and culture in the workplace. 20
2. Discuss the steps in a job interview. 20"""


def test_objective_paper_is_read_once_in_two_languages():
    eng = "\n".join(f"{i}. {q}\n(1) {o[0]} (2) {o[1]}\n(3) {o[2]} (4) {o[3]}" for i, (q, o) in enumerate(QUESTIONS, 1))
    hin = "\n".join(f"{i}. {HINDI} ?\n(1) ou (2) >hysa\n(3) e#LFky (4) [ksr" for i in range(1, 13))
    qs = parse_paper(f"BEVAE-181\nJune, 2026\n{eng}\n{hin}", "BEVAE-181", "2026-06")
    assert len(qs) == 12
    assert qs[1].text == "Which layer holds most nutrients in soil?"
    assert qs[1].options == ["Subsoil", "Topsoil", "Rock", "Sand"] and qs[1].marks == 1


def test_reads_a_real_pdf():
    text = paper_text(make_paper_pdf("BEVAE-181", "June, 2025", QUESTIONS))
    check_paper(text, EVS, "2025-06")
    assert len(parse_paper(text, "BEVAE-181", "2025-06")) == 12


def test_written_paper_parts_and_marks():
    qs = {q.number: q for q in parse_paper(WRITTEN, "BCS-111", "2026-06")}
    assert list(qs) == ["1a", "1b", "1c", "2a", "2b", "3"]
    assert [q.marks for q in qs.values()] == [10, 5, 6, 6, 4, 20]
    assert "VPN" in qs["1a"].text
    assert "switch in networking" in qs["1b"].text


def test_written_paper_with_sections():
    qs = parse_paper(SECTIONS, "BEGLA-136", "2024-12")
    assert [(q.number, q.marks) for q in qs] == [("A1", 10), ("A2", 10), ("B1", 20), ("B2", 20)]
    assert len({q.id for q in qs}) == 4


@pytest.mark.parametrize(
    "text,session,word",
    [
        ("BEVAE-181 June, 2025", "2025-12", "2025-06"),
        ("BCS-012 June, 2025", "2025-06", "BEVAE-181"),
        ("BEVAE-181", "2025-06", "no exam"),
    ],
)
def test_wrong_papers_are_refused(text, session, word):
    with pytest.raises(WrongPaper, match=word):
        check_paper(text, EVS, session)


def test_shared_paper_is_accepted_by_alias():
    check_paper(
        "BCS-011 Term-End Examination June, 2025",
        Course(code="BCS-111", title="x", credits=4, aliases=["BCS-011"]),
        "2025-06",
    )

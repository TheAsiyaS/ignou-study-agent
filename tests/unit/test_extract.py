import pytest

from ignou_agent.notes.extract import _follows, extract_unit, is_taught
from tests.fakes import make_unit_pdf


def test_reads_sections_pages_figures_and_terms(unit_pdf, tmp_path):
    d = extract_unit(unit_pdf, "Our World", tmp_path)
    assert [s.number for s in d.sections] == ["1.0", "1.1", "1.2", "1.3", "1.4", "1.5"]
    assert d.sections[1].title == "WATER CYCLE"
    assert d.sections[1].page == "6"  # the number printed in the book, not the PDF page
    assert "Evaporation is the change of water" in d.sections[1].text
    assert "Topsoil" not in d.sections[1].text
    assert [f.id for f in d.figures] == ["fig-1-1"]
    assert {"Evaporation", "Topsoil", "Coal"} <= set(d.key_terms)
    assert d.self_check == 3 and d.readable and not d.warnings


def test_units_that_start_at_point_one(tmp_path):
    d = extract_unit(make_unit_pdf(7, first=1), "x", tmp_path)
    assert d.sections[0].number == "7.1" and len(d.sections) == 6


def test_page_without_text_is_sent_as_images(tmp_path):
    import io

    from reportlab.pdfgen import canvas

    b = io.BytesIO()
    c = canvas.Canvas(b)
    c.rect(10, 10, 300, 300, fill=1)
    c.showPage()
    c.save()
    d = extract_unit(b.getvalue(), "Scan", tmp_path)
    assert not d.readable and len(d.sections) == 1


def test_broken_pdf_raises(tmp_path):
    with pytest.raises(Exception):  # noqa: B017
        extract_unit(b"not a pdf", "x", tmp_path)


@pytest.mark.parametrize(
    "a,b,ok",
    [("1.3", "1.3.1", True), ("1.3.3", "1.4", True), ("1.9", "1.10", True), ("1.3", "1.3.5", False),
     ("1.4", "1.3", False), ("1.4", "2.1", False), ("1.2", "1.7", False)],
)  # fmt: skip
def test_heading_order(a, b, ok):
    n = lambda x: tuple(map(int, x.split(".")))  # noqa: E731
    assert _follows(n(a), n(b)) is ok


@pytest.mark.parametrize("t,ok", [("Summary", False), ("ANSWERS", False), ("Let Us Sum Up", False), ("Objectives", False),
                                  ("Introduction", True), ("Object Oriented Programming", True)])  # fmt: skip
def test_only_teaching_sections_are_required(t, ok):
    assert is_taught(t) is ok

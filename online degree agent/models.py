"""Typed shapes shared by every step. LLM output must fit these or it is rejected."""

from __future__ import annotations

from pydantic import BaseModel, Field


# ---------- what we read ----------
class Section(BaseModel):
    number: str
    title: str
    page: str  # page number printed in the book
    text: str


class Figure(BaseModel):
    id: str
    caption: str
    page: str
    path: str


class UnitDoc(BaseModel):
    title: str
    pages: list[str]
    sections: list[Section]
    figures: list[Figure] = []
    key_terms: list[str] = []
    self_check: int = 0
    warnings: list[str] = []
    readable: bool = True

    @property
    def text(self) -> str:
        return "\n".join(f"{s.number} {s.title}\n{s.text}" for s in self.sections)


class PastQuestion(BaseModel):
    id: str
    course: str
    session: str
    number: str
    text: str
    options: list[str] = []
    marks: int | None = None


# ---------- what the model must return ----------
class QuestionLink(BaseModel):
    question_id: str
    section_id: str = Field(description="One of the candidate ids, or an empty string if none fits")
    quote: str = Field(description="6 to 25 words copied exactly from that section")


class QuestionLinks(BaseModel):
    links: list[QuestionLink]


class Table(BaseModel):
    headers: list[str]
    rows: list[list[str]]


class NotePage(BaseModel):
    title: str
    sections: list[str] = Field(description="Section numbers this page teaches")
    lead: str = ""
    bullets: list[str] = []
    table: Table | None = None
    figure_id: str = ""
    watch_out: str = Field("", description="A common mistake or trap, or empty")
    question_ids: list[str] = []


class QA(BaseModel):
    question: str
    answer: str


class PastAnswer(BaseModel):
    question_id: str
    answer: str = Field(description="For objective questions, the option number only, such as 3")
    quote: str = Field(description="Words copied exactly from the unit that prove the answer")


class NotesDraft(BaseModel):
    pages: list[NotePage]
    self_check: list[QA] = []
    past_answers: list[PastAnswer] = []
    revision: list[str] = []


class GuideItem(BaseModel):
    question: str
    asks_for: str
    section_ids: list[str]
    points: list[str]
    similar_example: str = ""


class AssignmentGuide(BaseModel):
    items: list[GuideItem]


class CitedAnswer(BaseModel):
    answer: str
    section_ids: list[str]
    found: bool

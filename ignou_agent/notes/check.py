"""Checks a draft against the textbook with plain code. The model never marks its own work."""

from __future__ import annotations

import re
import unicodedata

from ..models import NotePage, NotesDraft, PastQuestion, UnitDoc
from ..textcheck import has_quote, plain, words
from .prompts import required

NUMBER = re.compile(r"(?<![\w.$])\d[\d,]*(?:\.\d+)?%?")
NAME = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+(?:de\s+la\s+|von\s+)?[A-Z][a-z]{2,})+\b")
MAX_SHARE = 0.75


def _page_text(p: NotePage) -> str:
    cells = [c for r in (p.table.rows if p.table else []) for c in r]
    return "\n".join([p.title, p.lead, *p.bullets, *cells, p.watch_out])


def draft_text(d: NotesDraft) -> str:
    return "\n".join([*(_page_text(p) for p in d.pages), *(f"{q.question}\n{q.answer}" for q in d.self_check)])


def _other_script(text: str) -> str:
    for ch in text:
        if ch.isalpha() and ord(ch) > 0x24F:
            name = unicodedata.name(ch, "")
            if not name.startswith(("GREEK", "LATIN", "MATHEMATICAL", "MODIFIER", "SCRIPT", "DOUBLE-STRUCK")):
                return name.split()[0].title()
    return ""


def tidy(d: NotesDraft, doc: UnitDoc, questions: dict[str, list[PastQuestion]]) -> NotesDraft:
    """Fix what code can fix: unknown ids, repeated questions and questions left off a page."""
    d = d.model_copy(deep=True)
    figures = {f.id for f in doc.figures}
    numbers = {s.number for s in doc.sections}
    home = {q.id: n for n, qs in questions.items() for q in qs}
    placed: set[str] = set()
    for p in d.pages:
        p.sections = [n.strip().lstrip("§") for n in p.sections if n.strip().lstrip("§") in numbers]
        p.figure_id = p.figure_id if p.figure_id in figures else ""
        figures.discard(p.figure_id)
        keep = []
        for q in p.question_ids:
            if q in home and q not in placed and _teaches(p, home[q]):
                keep.append(q)
                placed.add(q)
        p.question_ids = keep
        if p.table:
            width = len(p.table.headers)
            p.table.rows = [(r + [""] * width)[:width] for r in p.table.rows]
            if not width or not p.table.rows:
                p.table = None
    for q, n in home.items():
        if q not in placed and (page := next((p for p in d.pages if _teaches(p, n)), None)):
            page.question_ids.append(q)
    return d


def _teaches(p: NotePage, number: str) -> bool:
    return any(number == n or number.startswith(n + ".") or n.startswith(number + ".") for n in p.sections)


def check(d: NotesDraft, doc: UnitDoc, questions: dict[str, list[PastQuestion]]) -> list[str]:
    issues = []
    notes, source = draft_text(d), doc.text
    # Coverage: every taught section needs its own page or a page for its parent.
    taught = {n for p in d.pages for n in p.sections}
    title = {s.number: s.title for s in doc.sections}
    missing = [n for n in required(doc) if n not in taught]
    if missing:
        issues.append("Sections not taught: " + "; ".join(f"{n} {title[n]}" for n in missing))
    if d.pages and any(not (p.bullets or p.table or p.lead) for p in d.pages):
        issues.append("A page has no content.")
    if doc.self_check and not d.self_check:
        issues.append("The unit's own questions are not answered.")

    if doc.readable:
        have = set(words(notes))
        lost = [t for t in doc.key_terms if (w := set(words(t))) and len(w & have) < 0.6 * len(w)]
        if len(lost) > max(1, 0.15 * len(doc.key_terms)):
            issues.append("Key terms missing: " + "; ".join(lost[:15]))
        asked = " ".join(f"{q.text} {' '.join(q.options)}" for qs in questions.values() for q in qs)
        known = f"{source} {asked} {doc.title}"
        nums = set(NUMBER.findall(known))
        digits = {n.replace(",", "").rstrip("%") for n in nums}
        plain_notes = re.sub(r"\$[^$]*\$", " ", notes)
        new = sorted({n for n in NUMBER.findall(plain_notes) if n.replace(",", "").rstrip("%") not in digits})
        new = [n for n in new if len(n.rstrip("%")) > 1]
        if new:
            issues.append("Numbers that are not in the unit: " + ", ".join(new[:12]))
        src = plain(known)
        names = sorted({n for n in NAME.findall(plain_notes) if not set(plain(n).split()) <= set(src.split())})
        if names:
            issues.append("Names that are not in the unit: " + ", ".join(names[:12]))
        share = len(notes.split()) / max(1, len(source.split()))
        if share > MAX_SHARE and len(source.split()) > 800:
            issues.append(f"The notes are too long: {share:.0%} of the unit. Aim for 40%.")
    if script := _other_script(notes + " ".join(d.revision)):
        issues.append(f"The notes must be in English only, but they contain {script} text.")
    return issues


def proven_answers(d: NotesDraft, doc: UnitDoc, questions: dict[str, list[PastQuestion]]) -> dict[str, str]:
    """Answers whose quote is really in the unit. All others are shown as not confirmed."""
    asked = {q.id: q for qs in questions.values() for q in qs}
    out = {}
    for a in d.past_answers:
        q = asked.get(a.question_id)
        if not q or not has_quote(a.quote, doc.text, 3):
            continue
        if q.options:
            m = re.fullmatch(r"\W*([1-4])\W*", a.answer)
            if m:
                out[q.id] = m[1]
        elif a.answer.strip():
            out[q.id] = a.answer.strip()
    return out

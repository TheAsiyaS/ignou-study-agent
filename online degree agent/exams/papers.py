"""Reads past question papers. The printed session and course code decide if a paper counts."""

from __future__ import annotations

import io
import re

import pdfplumber

from ..config import Course
from ..models import PastQuestion

SESSION = re.compile(r"\b(June|December)\s*,?\s*(20\d\d)\b", re.I)
TOP = re.compile(r"(?m)^\s*(\d{1,2})\s*\.\s+(?=\S)")
OPTION = re.compile(r"\(\s*([1-4])\s*\)")
PART = re.compile(r"(?m)(?:^|(?<=\s))\(\s*([a-j])\s*\)\s+")
MARKS = re.compile(r"(?<![\d.])(\d{1,2})\s*$")
FOOTER = re.compile(r"(?m)^\s*(?:\[?\s*\d{1,2}\s*\]?\s*)?(?:[A-Z]{3,5}[-–]\d{2,3}\s*/?\s*)+(?:P\.?\s*T\.?\s*O\.?)?\s*$")


class WrongPaper(ValueError):
    pass


def paper_text(pdf_bytes: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(p.extract_text(x_tolerance_ratio=0.13) or "" for p in pdf.pages)


def check_paper(text: str, course: Course, session: str) -> None:
    head = text[:2500]
    m = SESSION.search(head)
    if not m:
        raise WrongPaper("no exam session is printed on the paper")
    printed = f"{m[2]}-{'06' if m[1].lower() == 'june' else '12'}"
    if printed != session:
        raise WrongPaper(f"the paper is from {printed}, not {session}")
    squash = re.sub(r"[^A-Z0-9]", "", text[:4000].upper().replace("\u2013", ""))
    if not any(re.sub(r"\W", "", c) in squash for c in (course.code, *course.aliases)):
        raise WrongPaper(f"{course.code} is not printed on the paper")


def _readable(text: str) -> bool:
    """False for the Hindi half, including old fonts that extract as symbols."""
    letters = [c for c in text if not c.isspace()]
    if len(letters) < 4:
        return False
    odd = sum(1 for c in letters if ord(c) > 0x2FF and not (0x370 <= ord(c) < 0x400 or 0x2000 <= ord(c) < 0x2BFF))
    common = re.findall(r"\b(?:the|of|is|in|and|a|to|which|what|who|for|how|with|are|or|an|by|from)\b", text, re.I)
    return odd < 0.15 * len(letters) and (bool(common) or len(letters) < 60)


def _clean(text: str) -> str:
    text = re.sub(
        r"\(\s*\d{1,2}\s*\)\s*(?:P\.?\s*T\.?\s*O\.?)?|[A-Z]\s*[-–]\s*\d{3,5}\s*/\S*|P\.\s*T\.\s*O\.", " ", text
    )
    return re.sub(r"\s+", " ", text).strip()


def _in_order(marks: list[re.Match[str]], text: str) -> list[tuple[int, int, int]]:
    """Take 1, 2, 3 … in order, so the second language half is not read again."""
    out: list[tuple[int, int, int]] = []
    want = 1
    for m in marks:
        if int(m[1]) == want:
            if out:
                out[-1] = (*out[-1][:2], m.start())
            out.append((want, m.end(), len(text)))
            want += 1
    return out


def parse_paper(text: str, course: str, session: str) -> list[PastQuestion]:
    text = FOOTER.sub("", text)
    qs = _objective(text, course, session)
    return qs if len(qs) >= 10 else _written(text, course, session)


def _objective(text: str, course: str, session: str) -> list[PastQuestion]:
    out = []
    for n, a, b in _in_order(list(TOP.finditer(text)), text):
        body = text[a:b]
        opts: list[re.Match[str]] = []
        for m in OPTION.finditer(body):
            if int(m[1]) == len(opts) + 1:
                opts.append(m)
            if len(opts) == 4:
                break
        if len(opts) < 4:
            continue
        ends = [o.start() for o in opts[1:]] + [len(body)]
        choices = [_clean(body[o.end() : e]) for o, e in zip(opts, ends, strict=True)]
        stem = _clean(body[: opts[0].start()])
        if _readable(stem):
            choices[3] = re.split(r"\s{3,}", choices[3])[0][:200]
            out.append(
                PastQuestion(
                    id=f"{course}-{session}-{n}", course=course, session=session, number=str(n),
                    text=stem, options=choices, marks=1,
                )
            )  # fmt: skip
    return out


def _marks(text: str) -> tuple[str, int | None]:
    if m := re.search(r"\d{1,2}\s*[×xX*]\s*\d{1,2}\s*=\s*(\d{1,2})\b", text):  # "5×2=10", also before a list
        return _clean(text[: m.start()] + " " + text[m.end() :]), int(m[1])
    m = MARKS.search(text)
    if not m or not 1 <= int(m[1]) <= 40:
        return text, None
    return text[: m.start()].strip(), int(m[1])


def _written(text: str, course: str, session: str) -> list[PastQuestion]:
    out: list[PastQuestion] = []

    def add(number: str, body: str) -> None:
        q, marks = _marks(_clean(re.split(r"(?im)^\s*Section\s*[-–]?\s*[B-D]\b", body)[0]))
        if len(q) > 12 and _readable(q):
            out.append(
                PastQuestion(
                    id=f"{course}-{session}-{number}", course=course, session=session, number=number,
                    text=q, marks=marks,
                )
            )  # fmt: skip

    # Papers with sections restart at 1 in each section.
    sections = re.split(r"(?im)^\s*Section\s*[-–]?\s*([A-D])\b.*$", text)
    blocks = [("", sections[0])] if len(sections) == 1 else list(zip(sections[1::2], sections[2::2], strict=True))
    used: set[str] = set()
    for name, block in blocks:
        if name and name in used:
            continue
        used.add(name)
        for n, a, b in _in_order(list(TOP.finditer(block)), block):
            body, label = block[a:b], f"{name}{n}"
            parts: list[re.Match[str]] = []
            for m in PART.finditer(body):
                if ord(m[1]) == ord("a") + len(parts):
                    parts.append(m)
            if len(parts) < 2:
                add(label, body)
                continue
            for i, p in enumerate(parts):
                end = parts[i + 1].start() if i + 1 < len(parts) else len(body)
                add(f"{label}{p[1]}", body[p.end() : end])
    return out

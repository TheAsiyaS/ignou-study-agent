"""Turns a unit PDF into sections, figures and key terms. No model is used here.

IGNOU units share one layout: a "Structure" list, then numbered headings in bold.
"""

from __future__ import annotations

import io
import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

import pdfplumber

from ..models import Figure, Section, UnitDoc

log = logging.getLogger(__name__)
logging.getLogger("pdfminer").setLevel(logging.ERROR)

HEAD = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,2})\.?\s+(\S.*)$")
CONTENTS = re.compile(
    r"(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+([A-Z(].*?)(?=\s+\d{1,2}\.\d{1,2}(?:\.\d{1,2})?\s+[A-Z(]|\s*$)"
)
CAPTION = re.compile(r"^(Fig(?:ure)?\.?\s*\d+(?:\.\d+)?)\s*[:.\-–]?\s*(.*)$", re.I)
CHECK = re.compile(r"^(?:SAQ\s*\d+|Check\s+Your\s+Progress(?:\s*[-–]?\s*\d+)?|Terminal Questions)\b", re.I)
NOT_TAUGHT = re.compile(
    r"^(answers?|solutions?|summary|let us sum up|further reading|terminal questions|key ?words|"
    r"suggested reading|references|(expected )?(learning outcomes|objectives)|model answers|unit end)|"
    r"answers to|check your progress",
    re.I,
)
GAP = 0.13  # a gap wider than this share of the font size is a space


@dataclass
class Line:
    page: int
    text: str
    size: float
    bold: bool
    top: float
    bottom: float
    bold_runs: list[str]


def is_taught(title: str) -> bool:
    return not NOT_TAUGHT.search(title.strip())


def _number(n: str) -> tuple[int, ...]:
    return tuple(int(x) for x in n.split("."))


def _follows(prev: tuple[int, ...], new: tuple[int, ...]) -> bool:
    """1.3 may be followed by 1.3.1, 1.4 or 1.5, and 1.3.2 by 1.3.3 or 1.4."""
    if new[0] != prev[0] or new <= prev:
        return False
    if len(new) > len(prev):
        return new[: len(prev)] == prev and new[-1] <= 2
    step = new[len(new) - 1] - prev[len(new) - 1]
    return new[: len(new) - 1] == prev[: len(new) - 1] and 1 <= step <= 2


def _lines(page: Any, index: int) -> list[Line]:
    out = []
    for ln in page.extract_text_lines(return_chars=True, strip=True, x_tolerance_ratio=GAP):
        chars = [c for c in ln["chars"] if c["text"].strip()]
        if not chars or re.fullmatch(r"[.\s_\-–]{8,}", ln["text"]):
            continue
        heavy = [bool(re.search(r"bold|black|heavy|demi", c["fontname"], re.I)) for c in chars]
        runs, cur, last = [], "", 0.0
        for c, b in zip(chars, heavy, strict=True):
            if b:
                cur += (" " if cur and c["x0"] - last > GAP * c["size"] else "") + c["text"]
            else:
                runs.append(cur)
                cur = ""
            last = c["x1"]
        runs.append(cur)
        out.append(
            Line(
                index, ln["text"].strip(), median(c["size"] for c in chars), sum(heavy) > 0.7 * len(heavy),
                ln["top"], ln["bottom"], [r.strip() for r in runs if len(r.strip()) > 3],
            )
        )  # fmt: skip
    return out


def _drop_repeats(lines: list[Line], pages: int) -> list[Line]:
    """Remove running headers and footers: short lines repeated on many pages."""
    count = Counter((re.sub(r"\s+", " ", x.text), round(x.top / 12)) for x in lines)
    limit = max(3, pages * 0.3)
    return [x for x in lines if count[re.sub(r"\s+", " ", x.text), round(x.top / 12)] < limit]


def _page_labels(lines: list[Line], pages: int) -> list[str]:
    """Match PDF pages to the numbers printed in the book."""
    votes: Counter[int] = Counter()
    for x in lines:
        if re.fullmatch(r"\d{1,3}", x.text):
            votes[int(x.text) - x.page] += 1
        elif m := re.search(r"\s{2,}(\d{1,3})$|^(\d{1,3})\s{2,}", x.text):
            votes[int(m[1] or m[2]) - x.page] += 1
    if votes:
        shift, n = votes.most_common(1)[0]
        if n >= max(2, pages * 0.3):
            return [str(i + shift) for i in range(pages)]
    return [str(i + 1) for i in range(pages)]


def _headings(lines: list[Line], body_size: float) -> tuple[list[tuple[int, str, str]], dict[str, str]]:
    marks = [(i, m) for i, x in enumerate(lines) if (m := HEAD.match(x.text))]
    start = next((i for i, x in enumerate(lines) if x.text.lower().startswith("structure")), None)
    contents: dict[str, str] = {}
    first = 0
    if start is not None:
        first = start + 1
        for i in range(start + 1, min(start + 60, len(lines))):
            found = CONTENTS.findall(lines[i].text)
            if found and found[0][0] in contents:
                break  # the first number came back: the body has started
            contents.update({n: re.sub(r"\s+\d+$", "", t).strip() for n, t in found})
            first = i + 1
            if not found and contents and len(lines[i].text) > 90:
                break
    chosen: list[tuple[int, str, str]] = []
    prev: tuple[int, ...] | None = None
    unit = Counter(_number(m[1])[0] for _, m in marks).most_common(1)[0][0] if marks else 0
    for i, m in marks:
        x, n = lines[i], _number(m[1])
        strong = x.bold or x.size > body_size * 1.08 or m[2].isupper()
        if i < first and m[1] in contents and i != first - 1 or not strong or n[0] != unit:
            continue
        if prev is None and n[1] > 1 or prev is not None and not _follows(prev, n):
            continue
        title = m[2]
        if i + 1 < len(lines):  # headings can run on to a second line
            y = lines[i + 1]
            same = y.page == x.page and y.bold and abs(y.size - x.size) < 0.6 and y.top - x.bottom < x.size
            if same and x.size > body_size * 1.05 and not HEAD.match(y.text):
                title += " " + y.text
        chosen.append((i, m[1], re.sub(r"\s+", " ", title).strip()))
        prev = n
    return chosen, contents


def _figures(pdf: Any, lines: list[Line], labels: list[str], out: Path) -> list[Figure]:
    figures: list[Figure] = []
    for x in lines:
        m = CAPTION.match(x.text)
        if not m or not (x.bold or len(x.text) < 90):
            continue
        page = pdf.pages[x.page]
        area = page.width * page.height
        boxes = [
            o
            for kind in ("images", "curves", "rects")
            for o in getattr(page, kind)
            if (o["x1"] - o["x0"]) * (o["bottom"] - o["top"]) < 0.7 * area
            and o["bottom"] <= x.top + 4
            and o["top"] > 40
        ]
        # Walk up from the caption and keep parts that touch, so image strips are joined.
        top = x.top
        keep = []
        for o in sorted(boxes, key=lambda o: -o["bottom"]):
            if o["bottom"] >= top - 40:
                keep.append(o)
                top = min(top, o["top"])
        if not keep:
            continue
        x0, x1 = max(0, min(o["x0"] for o in keep)), min(page.width, max(o["x1"] for o in keep))
        if x1 - x0 < 70 or x.top - top < 40:
            continue
        fid = re.sub(r"\W+", "-", m[1].lower()).strip("-")
        if any(f.id == fid for f in figures):
            continue
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{fid}.png"
        page.crop((x0, max(0, top), x1, x.top)).to_image(resolution=170).save(path)
        figures.append(Figure(id=fid, caption=x.text, page=labels[x.page], path=str(path)))
    return figures


def _key_terms(lines: list[Line], heads: set[int], body_size: float) -> list[str]:
    seen: dict[str, None] = {}
    for i, x in enumerate(lines):
        if i in heads or x.size > body_size * 1.15 or CAPTION.match(x.text) or CHECK.match(x.text):
            continue
        for run in x.bold_runs:
            t = re.sub(r"^[\W\d]+|[\W]+$", "", run)
            if 4 <= len(t) <= 45 and len(t.split()) <= 5 and not t.isupper() and re.search(r"[a-z]{3}", t):
                if re.match(r"(Unit|Block|Table|Box|Fig|Example|Note)\b", t):
                    continue
                seen.setdefault(t)
    return list(seen)[:60]


def extract_unit(pdf_bytes: bytes, title: str, figure_dir: Path) -> UnitDoc:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = len(pdf.pages)
        raw = [x for i, p in enumerate(pdf.pages) for x in _lines(p, i)]
        labels = _page_labels(raw, pages)
        lines = [x for x in _drop_repeats(raw, pages) if not re.fullmatch(r"\d{1,3}", x.text)]
        text = "\n".join(x.text for x in lines)
        warnings = []
        bad = text.count("(cid:") * 6 + text.count("\ufffd")
        readable = len(text) > 250 * pages and bad < 0.02 * max(1, len(text))
        if not readable:
            warnings.append("The PDF text is poor, so the pages are sent as images.")
        if not lines:
            whole = Section(number="1", title=title, page=labels[0] if labels else "1", text="")
            return UnitDoc(title=title, pages=labels, sections=[whole], warnings=warnings, readable=False)

        body_size = Counter(round(x.size, 1) for x in lines for _ in range(len(x.text))).most_common(1)[0][0]
        heads, contents = _headings(lines, body_size)
        sections = []
        for k, (i, number, name) in enumerate(heads):
            end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
            body = lines[i + 1 : end]
            sections.append(
                Section(number=number, title=name, page=labels[lines[i].page], text="\n".join(x.text for x in body))
            )
        if len(sections) < 2:
            warnings.append("No numbered headings were found, so the unit is split by page.")
            sections = [
                Section(
                    number=str(p + 1),
                    title=f"{title}, page {labels[p]}",
                    page=labels[p],
                    text="\n".join(x.text for x in lines if x.page == p),
                )
                for p in range(pages)
            ]
        else:
            have = {s.number for s in sections}
            lost = [f"{n} {t}" for n, t in contents.items() if n not in have]
            if lost:
                warnings.append("Headings in the contents list but not found in the text: " + "; ".join(lost))
        return UnitDoc(
            title=title,
            pages=labels,
            sections=sections,
            figures=_figures(pdf, lines, labels, figure_dir),
            key_terms=_key_terms(lines, {h[0] for h in heads}, body_size),
            self_check=sum(1 for x in lines if CHECK.match(x.text) and x.size >= body_size),
            warnings=warnings,
            readable=readable,
        )

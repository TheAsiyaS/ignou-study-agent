"""Draws the notes: black page, pink title, white text, yellow key terms, exam frequency at the side.

The model only supplies words. All HTML is made here and every word is escaped.
"""

from __future__ import annotations

import base64
import html
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from latex2mathml.converter import convert as to_mathml
from playwright.sync_api import sync_playwright

from ..models import NotePage, NotesDraft, PastQuestion, UnitDoc

log = logging.getLogger(__name__)
MONTH = {"06": "June", "12": "Dec"}

CSS = (Path(__file__).parent / "notes.css").read_text(encoding="utf-8")
FIT = """() => [...document.querySelectorAll('section')].map(s => {
  const area = s.querySelector('.body'), limit = s.querySelector('footer').offsetTop - 6;
  const over = () => Math.max(...[...area.querySelectorAll('main, aside')]
    .map(e => e.offsetTop + e.scrollHeight)) > limit;
  let size = 18;
  while (over() && size > 12.5) { size -= 0.5; s.style.setProperty('--fs', size + 'pt'); }
  return !over();
})"""


@dataclass
class Paper:
    """What the exam history looks like for one course."""

    sessions: list[str]

    @property
    def total(self) -> int:
        return len(self.sessions)


def show_session(s: str) -> str:
    return f"{MONTH[s[5:]]} {s[:4]}"


def rich(text: str) -> str:
    """Escape everything, then allow only key terms and formulas."""
    out = []
    for i, part in enumerate(re.split(r"\$([^$\n]+)\$", text)):
        if i % 2:
            try:
                out.append(to_mathml(part))
            except Exception:  # a formula the converter cannot read is shown as typed
                out.append(f"<code>{html.escape(part)}</code>")
        else:
            safe = html.escape(part)
            out.append(re.sub(r"\*\*(.+?)\*\*", r"<y>\1</y>", safe).replace("**", ""))
    return "".join(out)


def _answer(q: PastQuestion, proven: dict[str, str]) -> str:
    a = proven.get(q.id)
    if not a:
        return "answer not confirmed"
    return q.options[int(a) - 1] if q.options else "see the notes on this page"


def _rail(p: NotePage, doc: UnitDoc, asked: dict[str, PastQuestion], proven: dict[str, str], paper: Paper) -> str:
    qs = [asked[i] for i in p.question_ids if i in asked]
    n = len({q.session for q in qs})
    level = "none" if not n else "high" if n / paper.total > 0.6 else "mid" if n / paper.total > 0.3 else "low"
    marks = sum(q.marks or 0 for q in qs)
    count = f"{len(qs)} question{'s' if len(qs) != 1 else ''}" + (f", {marks} marks" if marks else "")
    if paper.total:
        dots = "".join(f"<i{' class=on' if k < n else ''}></i>" for k in range(paper.total))
        box = (
            f'<div class="freq {level}"><small>EXAM FREQUENCY</small><b>{n} of {paper.total} papers</b>'
            f"<div>{dots}</div>{count if qs else 'Not asked in these papers'}</div>"
        )
    else:
        box = '<div class="freq none"><small>EXAM FREQUENCY</small>No past papers available</div>'
    items = "".join(
        f"<li>{show_session(q.session)}: {rich(q.text[:110] + ('…' if len(q.text) > 110 else ''))} "
        f"<b>{rich(_answer(q, proven))}</b></li>"
        for q in qs[:4]
    )
    if len(qs) > 4:
        items += f"<li>and {len(qs) - 4} more on the past question pages</li>"
    pages = list(dict.fromkeys(s.page for s in doc.sections if s.number in p.sections))
    where = f"Textbook page{'s' if len(pages) > 1 else ''} {', '.join(pages)}" if pages else ""
    return (
        "<aside>"
        + box
        + (f'<div class="box"><h4>Asked</h4><ul>{items}</ul></div>' if items else "")
        + (f'<div class="box trap"><h4>Watch out</h4><p>{rich(p.watch_out)}</p></div>' if p.watch_out else "")
        + f'<div class="where">{where}</div></aside>'
    )


def _table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th>{rich(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{rich(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def _image(path: str) -> str:
    return "data:image/png;base64," + base64.b64encode(Path(path).read_bytes()).decode()


def _content(p: NotePage, doc: UnitDoc) -> str:
    bullets = "<ul>" + "".join(f"<li>{rich(b)}</li>" for b in p.bullets) + "</ul>" if p.bullets else ""
    lead = f'<p class="lead">{rich(p.lead)}</p>' if p.lead else ""
    table = _table(p.table.headers, p.table.rows) if p.table else ""
    fig = next((f for f in doc.figures if f.id == p.figure_id), None)
    if not fig:
        return lead + table + bullets
    pic = f'<figure><img src="{_image(fig.path)}"><figcaption>{html.escape(fig.caption)}</figcaption></figure>'
    return f'{lead}<div class="two"><div>{bullets or table}</div>{pic}</div>{table if bullets else ""}'


def _overview(doc: UnitDoc, d: NotesDraft, asked: dict[str, PastQuestion], paper: Paper) -> list[str]:
    """The first page. A unit with many topics gets a second one."""
    rows = []
    for p in d.pages:
        per = Counter(asked[i].session for i in p.question_ids if i in asked)
        rows.append((len(per), sum(per.values()), p.title, per))
    order = sorted(rows, key=lambda r: (-r[0], -r[1]))
    head = ["Topic", *(show_session(s) for s in paper.sessions), "Papers"]
    body = [
        [
            t,
            *(str(per.get(s, "–")) for s in paper.sessions),
            f"**{n} of {paper.total}**" if n else f"0 of {paper.total}",
        ]
        for n, _, t, per in order
    ]
    total = len(asked)
    lead = (
        f"This unit gave **{total} question{'s' if total != 1 else ''}** in {paper.total} past papers. "
        "Study the topics at the top first."
        if paper.total
        else "No past papers are available for this course, so every topic has equal weight."
    )
    pages = []
    for i in range(0, max(1, len(body)), 12):
        some = "<ul>" + "".join(f"<li>{rich(p.title)}</li>" for p in d.pages[i : i + 12]) + "</ul>"
        pages.append(_table(head, body[i : i + 12]) if paper.total else some)
    pages[0] = f'<p class="lead">{rich(lead)}</p>{pages[0]}'
    pages[-1] += '<p class="note">Counts describe past papers. They do not predict the next one.</p>'
    return pages


def _split(p: NotePage) -> list[NotePage]:
    """A page that is still too full becomes two pages."""
    if p.table and (p.bullets or len(p.table.rows) > 1):
        if p.bullets:
            a, b = p.model_copy(deep=True), p.model_copy(deep=True)
            a.bullets, b.table, b.lead = [], None, ""
        else:
            half = len(p.table.rows) // 2
            a, b = p.model_copy(deep=True), p.model_copy(deep=True)
            assert a.table and b.table
            a.table.rows, b.table.rows, b.lead = p.table.rows[:half], p.table.rows[half:], ""
    elif len(p.bullets) > 1:
        half = (len(p.bullets) + 1) // 2
        a, b = p.model_copy(deep=True), p.model_copy(deep=True)
        a.bullets, b.bullets, b.lead = p.bullets[:half], p.bullets[half:], ""
    else:
        return [p]
    b.title, b.figure_id, b.watch_out, b.question_ids = f"{p.title} (continued)", "", "", []
    return [a, b]


def _chunks(items: list[str], size: int) -> list[str]:
    """Pack blocks into pages by length."""
    pages, cur, used = [], "", 0
    for it in items:
        n = len(re.sub(r"<[^>]+>", "", it)) + 90
        if cur and used + n > size:
            pages.append(cur)
            cur, used = "", 0
        cur, used = cur + it, used + n
    return [*pages, cur] if cur else pages


class Notes:
    def __init__(self, course: str, unit_label: str, doc: UnitDoc, draft: NotesDraft,
                 questions: dict[str, list[PastQuestion]], proven: dict[str, str], paper: Paper, exam_info: bool = True):  # fmt: skip
        self.course, self.label, self.doc, self.draft = course, unit_label, doc, draft
        self.asked = {q.id: q for qs in questions.values() for q in qs}
        self.proven, self.paper = proven, paper
        self.pages = draft.pages
        self.exam_info = exam_info  # off for assignment guides

    def html(self) -> str:
        parts: list[tuple[str, str, str]] = []
        if self.exam_info:
            overview = _overview(self.doc, self.draft, self.asked, self.paper)
            for i, body in enumerate(overview):
                parts.append((f"{self.label}: {self.doc.title}" + (" (continued)" if i else ""), body, ""))
        self.first = len(parts)  # where the topic pages start
        for p in self.pages:
            rail = _rail(p, self.doc, self.asked, self.proven, self.paper) if self.exam_info else ""
            parts.append((p.title, _content(p, self.doc), rail))
        qa = [
            f'<div class="qa"><p class="q">{rich(x.question)}</p><p>{rich(x.answer)}</p></div>'
            for x in self.draft.self_check
        ]
        for i, c in enumerate(_chunks(qa, 1250)):
            parts.append(("Textbook questions, answered" + (" (continued)" if i else ""), c, ""))
        past = []
        for q in sorted(self.asked.values(), key=lambda q: q.id):
            opts = " ".join(f"({k}) {o}" for k, o in enumerate(q.options, 1))
            a = self.proven.get(q.id, "not confirmed from the textbook")
            tail = f"Answer: {f'({a})' if q.options and a.isdigit() else a}"
            info = show_session(q.session) + (f", {q.marks} mark{'s' if q.marks != 1 else ''}" if q.marks else "")
            past.append(
                f'<div class="qa"><p class="q">{rich(q.text)} <em>{info}</em></p>'
                f'{f"<p>{rich(opts)}</p>" if opts else ""}<p class="ans">{rich(tail)}</p></div>'
            )
        for i, c in enumerate(_chunks(past, 1250)):
            parts.append(("Past questions from this unit" + (" (continued)" if i else ""), c, ""))
        if self.draft.revision:
            half = (len(self.draft.revision) + 1) // 2
            cols = [self.draft.revision[:half], self.draft.revision[half:]]
            lists = "".join("<ul>" + "".join(f"<li>{rich(b)}</li>" for b in c) + "</ul>" for c in cols)
            parts.append(("Two-minute revision", f'<div class="cols">{lists}</div>', ""))
        out = []
        for i, (title, body, rail) in enumerate(parts, 1):
            out.append(
                f'<section><h1>{rich(title)}</h1><div class="body{"" if rail else " wide"}"><main>{body}</main>{rail}</div>'
                f"<footer><span>{html.escape(self.course)} · {html.escape(self.label)}</span>"
                f"<span>{i} / {len(parts)}</span></footer></section>"
            )
        return (
            f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{html.escape(self.course)} '
            f"{html.escape(self.label)}</title><style>{CSS}</style><body>{''.join(out)}</body></html>"
        )

    def save(self, path: Path, browser_path: str = "", channel: str = "") -> int:
        """Write the PDF. Returns how many pages were still too full (0 is expected).

        It runs in its own thread because Playwright allows one browser session per thread.
        """
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(self._save, path, browser_path, channel).result()

    def _save(self, path: Path, browser_path: str, channel: str) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=browser_path or None, channel=channel or None)
            try:
                page = browser.new_page()
                page.route("**/*", lambda r: r.abort() if r.request.url.startswith("http") else r.continue_())
                for _ in range(4):
                    page.set_content(self.html(), wait_until="load")
                    page.emulate_media(media="print")
                    fits = page.evaluate(FIT)
                    first = self.first
                    full = {i - first for i, ok in enumerate(fits) if not ok and 0 <= i - first < len(self.pages)}
                    if not full:
                        break
                    new = [q for i, p in enumerate(self.pages) for q in (_split(p) if i in full else [p])]
                    if len(new) == len(self.pages):
                        break
                    self.pages = new
                tmp = path.with_suffix(".tmp")
                page.pdf(path=str(tmp), prefer_css_page_size=True, print_background=True)
                tmp.replace(path)  # readers never see a half-written file
                return fits.count(False)
            finally:
                browser.close()

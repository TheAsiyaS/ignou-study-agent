"""Stand-ins for the outside world: a model, a clock, and IGNOU's two websites."""

from __future__ import annotations

import io
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ignou_agent.llm.base import Request
from ignou_agent.models import UnitDoc


# ---------------------------------------------------------------- PDFs
def make_unit_pdf(
    unit: int = 1, title: str = "OUR WORLD", topics: list[tuple[str, str]] | None = None, first: int = 0
) -> bytes:
    """A unit laid out like IGNOU's: Structure list, bold numbered headings, figure, self-check."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    topics = topics or [
        ("WATER CYCLE", "Evaporation is the change of water into vapour. Condensation forms clouds in the sky."),
        ("SOIL LAYERS", "Topsoil holds most nutrients. Subsoil lies below it and stores minerals for roots."),
        ("ENERGY SOURCES", "Coal is a conventional source of energy. Solar power was adopted widely after 2010."),
    ]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    names = ["INTRODUCTION", *(t for t, _ in topics), "SUMMARY", "ANSWERS"]
    page = 5

    def foot() -> None:
        nonlocal page
        c.setFont("Times-Roman", 10)
        c.drawString(520, 30, str(page))
        c.showPage()
        page += 1

    c.setFont("Times-Bold", 18)
    c.drawString(60, 790, f"UNIT {unit}   {title}")
    c.setFont("Times-Bold", 12)
    c.drawString(60, 760, "Structure")
    c.setFont("Times-Roman", 12)
    for i, n in enumerate(names):
        c.drawString(60, 740 - 18 * i, f"{unit}.{i + first}")
        c.drawString(100, 740 - 18 * i, n.title())
    y = 580

    def heading(i: int, n: str) -> None:
        nonlocal y
        c.setFont("Times-Bold", 14)
        c.drawString(60, y, f"{unit}.{i + first}")
        c.drawString(100, y, n)
        y -= 24

    def para(text: str) -> None:
        nonlocal y
        line = ""
        for w in text.split():
            if len(line) + len(w) > 85:
                _draw(c, line, y)
                y -= 15
                line = ""
            line += w + " "
        _draw(c, line, y)
        y -= 24

    heading(0, names[0])
    para("This unit explains the natural world in simple words. " * 6)
    foot()
    for i, (n, body) in enumerate(topics, 1):
        y = 780
        heading(i, n)
        for _ in range(4):
            para(body + " Students should learn these ideas with everyday examples from their own home and town.")
        if i == 1:
            c.setFillColorRGB(0.2, 0.5, 0.9)
            c.rect(120, y - 150, 300, 140, fill=1)
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Times-Bold", 11)
            c.drawString(150, y - 168, f"Fig. {unit}.1: A simple picture")
            y -= 200
        c.setFont("Times-Bold", 12)
        c.drawString(60, y, f"SAQ {i}")
        y -= 20
        para(f"Explain {n.lower()} in your own words.")
        foot()
    y = 780
    heading(len(topics) + 1, "SUMMARY")
    para("We studied the main ideas of this unit in short form.")
    heading(len(topics) + 2, "ANSWERS")
    para("See the sections above for the answers to each question.")
    foot()
    c.save()
    return buf.getvalue()


def _draw(c, line: str, y: float) -> None:  # type: ignore[no-untyped-def]
    """The first word is bold, like key terms in the books."""
    word, _, rest = line.partition(" ")
    bold = word in ("Evaporation", "Topsoil", "Coal")
    c.setFont("Times-Bold" if bold else "Times-Roman", 11)
    c.drawString(60, y, word)
    x = 60 + c.stringWidth(word + " ", "Times-Bold" if bold else "Times-Roman", 11)
    c.setFont("Times-Roman", 11)
    c.drawString(x, y, rest)


def make_paper_pdf(code: str, session: str, questions: list[tuple[str, list[str]]]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Times-Roman", 12)
    c.drawString(60, 790, code)
    c.drawString(60, 770, "Term-End Examination")
    c.drawString(60, 750, session)
    c.showPage()
    c.setFont("Times-Roman", 11)
    y = 790
    for i, (q, opts) in enumerate(questions, 1):
        c.drawString(60, y, f"{i}.  {q}")
        c.drawString(80, y - 16, f"(1) {opts[0]}    (2) {opts[1]}")
        c.drawString(80, y - 32, f"(3) {opts[2]}    (4) {opts[3]}")
        y -= 56
        if y < 80:
            c.showPage()
            c.setFont("Times-Roman", 11)
            y = 790
    c.save()
    return buf.getvalue()


QUESTIONS = [
    ("What is the change of water into vapour called?", ["Evaporation", "Rain", "Snow", "Ice"]),
    ("Which layer holds most nutrients in soil?", ["Subsoil", "Topsoil", "Rock", "Sand"]),
    ("Which is a conventional source of energy?", ["Solar", "Wind", "Coal", "Tidal"]),
    ("Who wrote the national anthem of the country?", ["Tagore", "Nehru", "Bose", "Patel"]),
    *[(f"Which item belongs to the unrelated list number {i}?", ["Alpha", "Beta", "Gamma", "Delta"]) for i in range(8)],
]


# ---------------------------------------------------------------- model
class FakeModel:
    """Answers like a well-behaved model, using only what it was given. `script` can break it."""

    name, model, reads_pdf = "gemini", "fake", True

    def __init__(self, script=None, rpm: int = 10_000, rpd: int = 100_000):  # type: ignore[no-untyped-def]
        self.script, self.rpm, self.rpd = script, rpm, rpd
        self.calls: list[Request] = []

    def generate(self, r: Request) -> str:
        self.calls.append(r)
        if self.script:
            answer = self.script(r, len(self.calls))
            if answer is not None:
                return answer
        return json.dumps(getattr(self, f"_{r.task}")(r))

    def _links(self, r: Request) -> dict:
        links = []
        for q in r.facts["questions"]:
            answers = [o for o in q.options if o in ("Evaporation", "Topsoil", "Coal")]
            for key in r.facts["options"][q.id]:
                text = " ".join(r.facts["sections"][key].split())
                if answers and (m := re.search(rf"{answers[0]}[^.]+", text)):
                    links.append({"question_id": q.id, "section_id": key, "quote": m[0]})
                    break
        return {"links": links}

    def _notes(self, r: Request) -> dict:
        from ignou_agent.notes.prompts import required

        doc: UnitDoc = r.facts["doc"]
        by = {s.number: s for s in doc.sections}
        pages, past = [], []
        for n in required(doc):
            s = by[n]
            sentences = [x.strip() for x in re.split(r"(?<=\.)\s+", " ".join(s.text.split())) if len(x) > 20]
            pages.append(
                {
                    "title": s.title.title(),
                    "sections": [n],
                    "bullets": [re.sub(r"^(\w+)", r"**\1**", x) for x in dict.fromkeys(sentences[:3])],
                    "question_ids": [q.id for q in r.facts["questions"].get(n, [])],
                }
            )
            for q in r.facts["questions"].get(n, []):
                for i, o in enumerate(q.options, 1):
                    if m := re.search(rf"\b{re.escape(o)} (?:is|holds)[^.]+", " ".join(s.text.split())):
                        past.append({"question_id": q.id, "answer": str(i), "quote": m[0]})
        return {
            "pages": pages,
            "self_check": [{"question": "SAQ 1", "answer": "Water changes into vapour."}],
            "past_answers": past,
            "revision": ["Water becomes **vapour**"],
        }

    _repair = _notes

    def _ask(self, r: Request) -> dict:
        return {"answer": "Here is the answer.", "section_ids": r.facts["best"][:1], "found": True}

    def _assignment(self, r: Request) -> dict:
        return {
            "items": [
                {
                    "question": "Explain the water cycle.",
                    "asks_for": "The steps in order.",
                    "section_ids": r.facts["best"][:1],
                    "points": ["Start with evaporation", "Then condensation"],
                }
            ]
        }


# ---------------------------------------------------------------- websites
class FakeIgnou:
    """A small copy of the LMS (Moodle) and Samarth pages, using the same HTML classes."""

    USER, PASSWORD = "student", "test-password"

    def __init__(self, units: dict[tuple[int, int], tuple[str, bytes]] | None = None):
        self.units = units or {
            (1, 1): ("Our World", make_unit_pdf(1)),
            (1, 2): ("Our Town", make_unit_pdf(2, "OUR TOWN", first=1)),
            # Unit numbers restart in block 2, as they do in BCS-111.
            (2, 1): ("Our Home", make_unit_pdf(1, "OUR HOME")),
        }
        self.due = "Sunday, 31 May 2099, 11:59 PM"
        self.exam_open = False
        self.fail_next = 0
        self.requests: list[tuple[str, str]] = []
        self.lock = threading.Lock()
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: object) -> None: ...

            def do_GET(self) -> None:
                site.handle(self, "GET")

            def do_POST(self) -> None:
                site.handle(self, "POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        path = urlparse(h.path).path
        size = int(h.headers.get("Content-Length") or 0)
        form = parse_qs(h.rfile.read(size).decode()) if size else {}
        with self.lock:
            self.requests.append((method, path))
            if self.fail_next and "login" not in path:
                self.fail_next -= 1
                return self.reply(h, 503, "busy")
        site = "samarth" if path.startswith("/index.php") else "lms"
        signed = f"{site}=ok" in (h.headers.get("Cookie") or "")
        login = "/index.php/site/login" if site == "samarth" else "/login/index.php"
        if path == login:
            if method == "POST" and form.get("username") == [self.USER] and form.get("password") == [self.PASSWORD]:
                home = "/index.php/dashboard" if site == "samarth" else "/my/courses.php"
                return self.reply(h, 303, "", {"Location": home, "Set-Cookie": f"{site}=ok; Path=/; Max-Age=9999"})
            return self.reply(
                h, 200, '<form method="post"><input name="username"><input name="password" type="password"><button>Log in</button></form>'
            )  # fmt: skip
        if path == "/notices":
            return self.reply(h, 200, '<a href="/viewFile/n1.pdf">Last date extended for June 2099 exam form</a>')
        if not signed:
            return self.reply(h, 303, "", {"Location": login})
        body = self.samarth(path) if site == "samarth" else self.lms(path, h.path)
        if isinstance(body, bytes):
            return self.reply(h, 200, body, {"Content-Type": "application/pdf"})
        self.reply(h, 200 if body else 404, body)

    def reply(self, h: BaseHTTPRequestHandler, code: int, body: str | bytes, head: dict | None = None) -> None:
        data = body if isinstance(body, bytes) else f"<!doctype html><html><body>{body}</body></html>".encode()
        head = {"Content-Type": "text/html; charset=utf-8"} | (head or {})
        h.send_response(code)
        for k, v in head.items():
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def lms(self, path: str, full: str) -> str | bytes:
        if path == "/my/courses.php":  # the real page draws the list with a script
            return """<div id="c"></div><script>setTimeout(() => { document.getElementById('c').innerHTML =
              '<a href="/course/view.php?id=755"><span>Course name</span> BEVAE-181 Environmental Studies</a>' }, 50)</script>"""
        if path == "/course/view.php":
            blocks: dict[int, str] = {}
            for (b, u), (name, _) in self.units.items():
                blocks[b] = blocks.get(b, "") + (
                    f'<li class="activity activity-wrapper resource modtype_resource hasinfo"><a href="/mod/resource/view.php?id={b}{u:02}">'
                    f'<span class="instancename">Unit-{u} {name} <span class="accesshide"> File</span></span></a></li>'
                )
            out = "".join(
                f'<li class="section course-section main clearfix"><h3 class="sectionname">Block-{b} Part {b}</h3><ul>{x}</ul></li>'
                for b, x in blocks.items()
            )
            return out + (
                '<li class="section"><h3 class="sectionname">Archived Assignments</h3><ul>'
                '<li class="activity assign modtype_assign"><a href="/mod/assign/view.php?id=9"><span class="instancename">'
                'Assignment Submission for June-2099 Term End<span class="accesshide"> Assignment</span></span></a>'
                f"<div>Due: {self.due}</div></li></ul></li>"
            )
        if path == "/mod/resource/view.php":
            return f'<object data="/pluginfile.php/{full.split("id=")[1]}/mod_resource/content/1/Unit.pdf"></object>'
        if path.startswith("/pluginfile.php/"):
            n = path.split("/")[2]
            return self.units[(int(n[:-2]), int(n[-2:]))][1]
        if path == "/mod/assign/view.php":
            return '<div role="main">No submissions have been made yet <a id="s" href="?id=9&action=editsubmission">Add</a></div>'
        return ""

    def samarth(self, path: str) -> str:
        if path.endswith("/re-registration/history"):
            return "<table><tr><th>Session</th><th>Status</th></tr><tr><td>JANUARY 2099</td><td>SUBMITTED</td></tr></table>"
        if path.endswith("/information/index"):
            return "Fill the form" if self.exam_open else "Currently no examination session active."
        if path.endswith("/dashboard"):
            return '<a href="/x">• Exam form for June 2099 theory, click here!</a><a href="/index.php/site/logout">Logout</a>'
        return ""

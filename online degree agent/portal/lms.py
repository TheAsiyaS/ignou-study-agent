"""Reads the Moodle LMS: courses, units and assignment boxes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from .browser import Portal

CODE = re.compile(r"\b([A-Z]{2,5})[- ]?(\d{2,3})\b")
UNIT = re.compile(r"^\s*Unit\s*[-–:]?\s*(\d+)\s*[-–:.]?\s*(.*)$", re.I)
BLOCK = re.compile(r"\bBlock\s*[-–:]?\s*(\d+)\s*[-–:.]?\s*(.*)$", re.I)
DUE = re.compile(r"Due:\s*\w+,\s*(\d{1,2} \w+ \d{4}),\s*(\d{1,2}:\d{2}\s*[AP]M)", re.I)

READ_COURSE = """() => [...document.querySelectorAll('li.section')].map(s => ({
  name: (s.querySelector('.sectionname')?.textContent || '').trim(),
  items: [...s.querySelectorAll('li.activity')].map(a => {
    const n = a.querySelector('.instancename')?.cloneNode(true);
    n?.querySelectorAll('.accesshide').forEach(x => x.remove());
    return {
      kind: (a.className.match(/modtype_(\\w+)/) || [])[1] || '',
      name: (n?.textContent || '').trim().replace(/\\s+/g, ' '),
      url: a.querySelector('a[href*="/mod/"]')?.href || '',
      text: a.textContent.replace(/\\s+/g, ' ').trim()
    };
  })
}))"""


@dataclass(frozen=True)
class UnitLink:
    block: int
    block_title: str
    unit: int
    title: str
    url: str


@dataclass(frozen=True)
class AssignmentBox:
    title: str
    due: str  # ISO time with zone
    url: str
    submitted: bool


def course_code(text: str) -> str:
    m = CODE.search(text)
    return f"{m[1]}-{m[2]}" if m else ""


def parse_due(text: str, tz: str) -> str:
    m = DUE.search(text)
    if not m:
        return ""
    when = datetime.strptime(f"{m[1]} {m[2].replace(' ', '').upper()}", "%d %B %Y %I:%M%p")
    return when.replace(tzinfo=ZoneInfo(tz)).isoformat()


def units_from(sections: list[dict]) -> list[UnitLink]:
    out, block, block_title = [], 0, ""
    seen: set[tuple[int, int]] = set()
    for s in sections:
        m = BLOCK.search(s["name"])
        units = [
            (u, i["url"]) for i in s["items"] if i["kind"] == "resource" and i["url"] and (u := UNIT.match(i["name"]))
        ]
        if m:
            block, block_title = int(m[1]), m[2].strip()
        elif units:
            block, block_title = block + 1, s["name"]
        for u, url in units:
            key = (block, int(u[1]))
            if key not in seen:
                seen.add(key)
                out.append(UnitLink(block, block_title, int(u[1]), u[2].strip() or f"Unit {u[1]}", url))
    return out


class Lms:
    def __init__(self, portal: Portal):
        self.p, self.base, self.tz = portal, portal.s.lms_url, portal.s.timezone

    def courses(self) -> dict[str, str]:
        page = self.p.open(f"{self.base}/my/courses.php", 'a[href*="course/view.php"]')
        links = page.eval_on_selector_all('a[href*="course/view.php"]', "els => els.map(a => [a.textContent, a.href])")
        found: dict[str, str] = {}
        for text, href in links:
            if code := course_code(text):
                found.setdefault(code, href)
        return found

    def read_course(self, url: str) -> tuple[list[UnitLink], list[dict]]:
        sections = self.p.open(url, "li.section").evaluate(READ_COURSE)
        boxes = [i for s in sections for i in s["items"] if i["kind"] == "assign" and i["url"]]
        return units_from(sections), boxes

    def assignment(self, item: dict) -> AssignmentBox | None:
        due = parse_due(item["text"], self.tz)
        if not due or datetime.fromisoformat(due) < datetime.now(ZoneInfo(self.tz)):
            return None  # old boxes stay on the page for years, so do not open them every day
        text = self.p.open(item["url"], "[role=main]").inner_text("[role=main]")
        submitted = "No submissions have been made yet" not in text and bool(
            re.search(r"Submitted for grading|Submitted early|submitted \d", text, re.I)
        )
        return AssignmentBox(item["name"], due, item["url"], submitted)

    def unit_pdf(self, url: str) -> bytes:
        page = self.p.open(url)
        link = page.evaluate(
            """() => { const e = document.querySelector(
                 'object[data*="pluginfile"], iframe[src*="pluginfile"], a[href*="pluginfile"]');
                 return e ? (e.data || e.src || e.href) : ''; }"""
        )
        body = self.p.download(urljoin(page.url, link) if link else url)
        if not body.startswith(b"%PDF"):
            raise ValueError("the unit link did not return a PDF")
        return body

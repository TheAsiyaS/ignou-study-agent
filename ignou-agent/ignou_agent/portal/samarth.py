"""Reads the Samarth student portal: status pages and announcements. Never opens a form."""

from __future__ import annotations

import re

from .browser import Portal

LINKS = "els => els.map(a => [a.textContent.trim().replace(/\\s+/g, ' '), a.href])"
WORDS = re.compile(
    r"exam|assignment|regist|date.?sheet|hall|admit|result|practical|extend|extension|fee|term.?end", re.I
)


class Samarth:
    def __init__(self, portal: Portal):
        self.p, self.base = portal, portal.s.samarth_url

    def status(self) -> dict[str, str]:
        page = self.p.open(f"{self.base}/vidhyarthi/re-registration/history", "table, body")
        rows = page.eval_on_selector_all(
            "table tr", "els => els.map(r => [...r.children].map(c => c.textContent.trim()))"
        )
        facts = {}
        head = [h.lower() for h in rows[0]] if rows else []
        if "session" in head and "status" in head:
            for r in rows[1:]:
                if len(r) > max(head.index("session"), head.index("status")):
                    facts[f"Re-registration {r[head.index('session')]}"] = r[head.index("status")]
        text = self.p.open(f"{self.base}/examstudent/information/index", "body").inner_text("body")
        facts["Exam form"] = "not open" if "no examination session active" in text.lower() else "check now"
        return facts

    def announcements(self) -> list[tuple[str, str]]:
        page = self.p.open(f"{self.base}/dashboard", "body")
        links = page.eval_on_selector_all("a[href]", LINKS)
        # Menu links are single words. Announcements are sentences.
        return [(t.strip(" •"), u) for t, u in links if len(t) > 25 and WORDS.search(t)]


def public_notices(portal: Portal, url: str) -> list[tuple[str, str]]:
    page = portal.open(url)
    page.wait_for_load_state("load")
    links = page.eval_on_selector_all('a[href*="viewFile"], a[href*="notif"]', LINKS)
    return [(t, u) for t, u in links if 15 < len(t) < 300 and WORDS.search(t)]

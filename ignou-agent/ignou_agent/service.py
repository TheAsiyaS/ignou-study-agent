"""The agent's jobs: read the portals, link past papers, write notes, send emails."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx

from .config import Course, Settings
from .exams.match import link_questions
from .exams.papers import WrongPaper, check_paper, paper_text, parse_paper
from .llm.base import BadOutput, Busy, QuotaUsedUp
from .llm.client import Client
from .models import UnitDoc
from .notes.extract import extract_unit
from .notify import Notifier
from .pipeline import Deps, UnitPipeline
from .portal.browser import LoginNeeded, Portal
from .portal.lms import Lms
from .portal.samarth import Samarth, public_notices
from .reminders import send_reminders
from .store import Store

log = logging.getLogger(__name__)


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_run(folder: Path) -> Iterator[None]:
    """Stop two runs from working at the same time. The system frees the lock if a run crashes."""
    folder.mkdir(parents=True, exist_ok=True)
    f = open(folder / "run.lock", "a+")  # noqa: SIM115
    try:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise AlreadyRunning("another run is still working") from e
        yield
    finally:
        f.close()


class Agent:
    def __init__(self, s: Settings, store: Store, notifier: Notifier, client: Client | None = None,
                 fetch: Callable[[str], bytes] | None = None):  # fmt: skip
        self.s, self.store, self.notifier, self.client = s, store, notifier, client
        self.cat = s.catalogue()
        self.fetch = fetch or self._fetch

    @staticmethod
    def _fetch(url: str) -> bytes:
        r = httpx.get(url, timeout=60, follow_redirects=True)
        r.raise_for_status()
        return r.content

    # ---------- portals
    def sync_units(self, portal: Portal, courses: list[str] | None = None) -> list[str]:
        """Find and download units, and read assignment boxes. Returns problems."""
        problems: list[str] = []
        lms = Lms(portal)
        try:
            found = lms.courses()
            for c in self.cat.courses:
                if courses and c.code not in courses:
                    continue
                if c.code not in found and c.lms_id:
                    found[c.code] = f"{self.s.lms_url}/course/view.php?id={c.lms_id}"
                if c.code not in found:
                    problems.append(f"{c.code} is not on your LMS page.")
                    continue
                units, boxes = lms.read_course(found[c.code])
                if not units:
                    problems.append(f"{c.code}: no units were found. The LMS page may have changed.")
                for u in units:
                    uid = self.store.add_unit(c.code, u.block, u.unit, u.title, u.block_title, u.url)
                    row = self.store.unit(uid)
                    if row and row["doc"] and Path(row["pdf"]).exists():
                        continue
                    try:
                        self.save_unit(uid, lms.unit_pdf(u.url))
                    except LoginNeeded:
                        raise
                    except Exception as e:  # one bad unit must not stop the others
                        self.store.set_unit(uid, status="failed", issues=json.dumps([str(e)[:200]]))
                        problems.append(f"{uid}: {str(e)[:200]}")
                for item in boxes:
                    a = lms.assignment(item)
                    if a:
                        key = f"{c.code}:{a.title}"
                        title = f"{c.code} {a.title}"
                        change = self.store.set_deadline(key, title, a.due, a.url, a.submitted)
                        if change == "changed":
                            self.store.add_notice(a.url, f"{title}: the due date changed to {a.due[:10]}")
            self.store.check_ok("LMS")
        except Exception as e:
            self.store.check_failed("LMS", str(e))
            raise
        return problems

    def save_unit(self, uid: str, pdf: bytes) -> None:
        u = self.store.unit(uid)
        assert u
        folder = self.s.source_dir / u["course"] / f"B{u['block']}-U{u['unit']}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "unit.pdf"
        path.write_bytes(pdf)
        doc = extract_unit(pdf, u["title"], folder / "figures")
        self.store.set_unit(
            uid, sha=hashlib.sha256(pdf).hexdigest(), pdf=str(path), doc=doc.model_dump_json(), status="downloaded",
            issues=json.dumps(doc.warnings),
        )  # fmt: skip

    def sync_status(self, portal: Portal) -> None:
        sam = Samarth(portal)
        try:
            for k, v in sam.status().items():
                if self.store.set_fact(k, v):
                    self.store.add_notice(self.s.samarth_url, f"{k} is now: {v}")
            for title, url in sam.announcements():
                self.store.add_notice(url, title)
            self.store.check_ok("Samarth")
        except Exception as e:
            self.store.check_failed("Samarth", str(e))
            raise

    def sync_notices(self, portal: Portal) -> None:
        for url in self.s.notice_urls:
            try:
                for title, link in public_notices(portal, url):
                    self.store.add_notice(link, title)
                self.store.check_ok(f"Notices {url.rsplit('/', 1)[-1]}")
            except Exception as e:
                self.store.check_failed(f"Notices {url.rsplit('/', 1)[-1]}", str(e))
                log.warning("notice page failed: %s", e)

    # ---------- past papers
    def sync_papers(self, course: Course) -> None:
        have = {p["session"] for p in self.store.papers(course.code) if p["status"] == "ok"}
        for p in course.papers:
            if p.session in have:
                continue
            try:
                text = paper_text(self.fetch(p.url))
                check_paper(text, course, p.session)
                qs = parse_paper(text, course.code, p.session)
                if len(qs) < 4:
                    raise WrongPaper("the questions could not be read from this PDF")
                self.store.add_questions([(q.id, q.course, q.session, q.model_dump_json()) for q in qs])
                self.store.set_paper(course.code, p.session, p.url, "ok", f"{len(qs)} questions")
            except Exception as e:
                self.store.set_paper(course.code, p.session, p.url, "not counted", str(e)[:200])
                log.warning("%s %s is not counted: %s", course.code, p.session, e)

    # ---------- notes
    def make_notes(self, courses: list[str] | None = None, only: str = "", limit: int = 0) -> dict[str, int]:
        if not self.client:
            raise RuntimeError("No model is set up. Add GEMINI_API_KEY to .env.")
        result: dict[str, int] = {}
        pipe = UnitPipeline(Deps(self.s, self.cat, self.store, self.client, self._uploader()))
        made = 0
        try:
            for c in self.cat.courses:
                if courses and c.code not in courses:
                    continue
                units = [u for u in self.store.units(c.code) if u["doc"]]
                if not units:
                    continue
                self.sync_papers(c)
                docs = {u["id"]: UnitDoc.model_validate_json(u["doc"]) for u in units}
                books = hashlib.sha256("".join(sorted(u["id"] + u["sha"] for u in units)).encode()).hexdigest()
                self.store.relink_if_changed(c.code, books)
                try:
                    link_questions(c.code, docs, self.store, self.client)
                except (BadOutput, Busy) as e:  # without links the exam counts would be wrong, so wait
                    log.error("%s: past questions could not be matched, trying again next run: %s", c.code, e)
                    result["subjects waiting"] = result.get("subjects waiting", 0) + 1
                    continue
                for u in units:
                    if only and u["id"] != only or limit and made >= limit:
                        continue
                    try:
                        status = pipe.run(u["id"])
                    except QuotaUsedUp:
                        raise
                    except Exception as e:  # one bad unit must not stop the others
                        status = "failed"
                        self.store.set_unit(u["id"], status="failed", issues=json.dumps([str(e)[:300]]))
                        log.error("%s failed: %s", u["id"], e)
                    if status == "done already":
                        self._upload_missing(pipe, u["id"])
                    else:
                        made += 1
                    result[status] = result.get(status, 0) + 1
        except QuotaUsedUp as e:
            log.warning("%s", e)
            result["waiting for tomorrow's free calls"] = sum(
                1 for u in self.store.units() if u["doc"] and u["status"] not in ("ready", "review")
            )
        finally:
            pipe.close()
        return result

    def _uploader(self) -> Callable[[dict, Path], str] | None:
        if not self.s.drive_enabled:
            return None
        from .drive import Drive, connect

        try:
            return Drive(connect(self.s), self.s.drive_root, self.cat.semester).upload
        except Exception as e:
            self.store.check_failed("Google Drive", str(e))
            log.warning("Drive is not available, notes stay on this computer: %s", e)
            return None

    def _upload_missing(self, pipe: UnitPipeline, uid: str) -> None:
        u = self.store.unit(uid)
        if pipe.d.upload and u and not u["drive_id"] and u["note"]:
            try:
                self.store.set_unit(uid, drive_id=pipe.d.upload(u, Path(u["note"])))
            except Exception as e:
                log.warning("%s: Drive upload failed: %s", uid, e)

    # ---------- emails
    def send_updates(self) -> int:
        """One email with everything new, then deadline reminders."""
        news = self.store.notices(unsent=True)
        if news:
            body = "\n\n".join(f"{n['title']}\n{n['url']}" for n in news)
            self.notifier.send(f"IGNOU: {len(news)} new update{'s' if len(news) != 1 else ''}", body)
            self.store.notices_sent()
        return len(news) + send_reminders(self.store, self.notifier, self.s.timezone)

    def daily(self, portal: Portal) -> list[str]:
        """The scheduled run. Each part works even if another part fails."""
        problems: list[str] = []
        for name, job in (
            ("LMS", lambda: problems.extend(self.sync_units(portal))),
            ("Samarth", lambda: self.sync_status(portal)),
            ("Notices", lambda: self.sync_notices(portal)),
        ):
            try:
                job()
            except LoginNeeded:
                problems.append(f"{name}: your login ended. Run `python -m ignou_agent login`.")
            except Exception as e:
                log.exception("%s check failed", name)
                problems.append(f"{name}: {re.sub(r'\s+', ' ', str(e))[:200]}")
        self.send_updates()
        now = " | ".join(problems) or "none"
        before = next((f["value"] for f in self.store.facts() if f["key"] == "Problems"), "none")
        if problems and now != before:  # tell the student once, not every day
            self.notifier.send("IGNOU agent needs attention", "\n".join(problems))
        self.store.set_fact("Problems", now)
        return problems

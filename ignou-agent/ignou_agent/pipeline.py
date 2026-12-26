"""One unit, start to finish, as a LangGraph state machine.

    prepare -> write -> check --(problems, tries left)--> repair -> check
                          |
                          +--> render -> publish

Every finished step is saved in SQLite. If the laptop shuts down, the next run
continues after the last finished step. Steps can safely run twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from .config import Catalogue, Settings
from .exams.match import unit_questions
from .llm.base import Request
from .llm.client import Client
from .models import NotesDraft, PastQuestion, UnitDoc
from .notes import prompts
from .notes.check import check, proven_answers, tidy
from .notes.render import Notes, Paper
from .store import Store

log = logging.getLogger(__name__)


class State(TypedDict, total=False):
    unit: str
    draft: dict
    issues: list[str]
    repairs: int
    note: str
    status: str


@dataclass
class Deps:
    settings: Settings
    catalogue: Catalogue
    store: Store
    client: Client
    upload: Callable[[dict, Path], str] | None = None


def safe_name(text: str) -> str:
    return re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", text).strip())[:70] or "unit"


def counted_sessions(store: Store, course: str) -> list[str]:
    return [p["session"] for p in store.papers(course) if p["status"] == "ok"]


class UnitPipeline:
    def __init__(self, d: Deps):
        self.d = d
        path = d.settings.data_dir / "checkpoints.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        saver = SqliteSaver(self._conn)
        g = StateGraph(State)
        for name in ("prepare", "write", "check", "repair", "render", "publish"):
            g.add_node(name, getattr(self, f"_{name}"))
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "write")
        g.add_edge("write", "check")
        g.add_conditional_edges("check", self._after_check, ["repair", "render"])
        g.add_edge("repair", "check")
        g.add_edge("render", "publish")
        g.add_edge("publish", END)
        self.graph = g.compile(checkpointer=saver)

    def close(self) -> None:
        self._conn.close()

    # ---- helpers
    def _load(self, uid: str) -> tuple[dict, UnitDoc, dict[str, list[PastQuestion]]]:
        u = self.d.store.unit(uid)
        if not u or not u["doc"]:
            raise ValueError(f"{uid} is not downloaded yet. Run `sync` first.")
        return u, UnitDoc.model_validate_json(u["doc"]), unit_questions(u["course"], uid, self.d.store)

    def thread(self, uid: str) -> str:
        """A new textbook file, new exam links or a new prompt starts a new run."""
        u, _, qs = self._load(uid)
        links = json.dumps({k: [q.id for q in v] for k, v in qs.items()}, sort_keys=True)
        papers = ",".join(counted_sessions(self.d.store, u["course"]))
        h = hashlib.sha256(f"{u['sha']}|{links}|{papers}|{prompts.VERSION}".encode()).hexdigest()
        return f"{uid}:{h[:16]}"

    def _ask(self, task: str, uid: str, extra: tuple[NotesDraft, list[str]] | None = None) -> NotesDraft:
        u, doc, qs = self._load(uid)
        course = self.d.catalogue.course(u["course"])
        prompt = prompts.writer_prompt(course.code, course.credits, doc, qs)
        if extra:
            prompt = prompts.repair_prompt(prompt, *extra)
        pdf = Path(u["pdf"]).read_bytes() if course.vision or not doc.readable else b""
        req = Request(task, prompts.WRITER, prompt, {}, pdf, {"doc": doc, "questions": qs, "issues": extra})
        return tidy(self.d.client.ask(req, NotesDraft), doc, qs)

    # ---- steps
    def _prepare(self, s: State) -> State:
        self._load(s["unit"])
        self.d.store.set_unit(s["unit"], status="working")
        return {"repairs": 0, "issues": []}

    def _write(self, s: State) -> State:
        return {"draft": self._ask("notes", s["unit"]).model_dump()}

    def _check(self, s: State) -> State:
        _, doc, qs = self._load(s["unit"])
        return {"issues": check(NotesDraft.model_validate(s["draft"]), doc, qs)}

    def _after_check(self, s: State) -> str:
        return "repair" if s["issues"] and s["repairs"] < self.d.settings.max_repairs else "render"

    def _repair(self, s: State) -> State:
        log.info("%s: fixing %d problem(s)", s["unit"], len(s["issues"]))
        old = NotesDraft.model_validate(s["draft"])
        _, doc, qs = self._load(s["unit"])
        new = self._ask("repair", s["unit"], (old, s["issues"]))
        # A repair that makes things worse is thrown away.
        better = len(check(new, doc, qs)) <= len(s["issues"])
        return {"draft": (new if better else old).model_dump(), "repairs": s["repairs"] + 1}

    def _render(self, s: State) -> State:
        u, doc, qs = self._load(s["unit"])
        draft = NotesDraft.model_validate(s["draft"])
        cat = self.d.catalogue
        folder = self.d.settings.notes_dir / f"Semester-{cat.semester}" / u["course"] / f"Block-{u['block']}"
        # Keep the first file name, so a renamed unit replaces its notes and does not leave a second copy.
        path = Path(u["note"]) if u["note"] else folder / f"Unit-{u['unit']}-{safe_name(u['title'])}.pdf"
        notes = Notes(
            u["course"], f"Block {u['block']}, Unit {u['unit']}", doc, draft, qs,
            proven_answers(draft, doc, qs), Paper(counted_sessions(self.d.store, u["course"])),
        )  # fmt: skip
        full = notes.save(path, self.d.settings.browser_path, self.d.settings.browser_channel)
        issues = [*s["issues"], *doc.warnings]
        if full:
            issues.append(f"{full} page(s) have too much text to fit.")
        return {"note": str(path), "issues": issues}

    def _publish(self, s: State) -> State:
        u, _, _ = self._load(s["unit"])
        status = "review" if s["issues"] else "ready"
        drive_id = u["drive_id"]
        if self.d.upload:
            try:
                drive_id = self.d.upload(u, Path(s["note"]))
            except Exception as e:  # notes stay safe on disk, and the next `notes` run uploads again
                log.warning("%s: Drive upload failed: %s", s["unit"], e)
        self.d.store.set_unit(
            s["unit"], status=status, note=s["note"], issues=json.dumps(s["issues"]), drive_id=drive_id
        )
        return {"status": status}

    # ---- run
    def run(self, uid: str) -> str:
        """Make notes for one unit. Returns 'ready', 'review' or 'done already'."""
        cfg: RunnableConfig = {"configurable": {"thread_id": self.thread(uid)}}
        saved = self.graph.get_state(cfg)
        unit = self.d.store.unit(uid)
        assert unit
        if saved.values.get("status") and not saved.next and Path(unit["note"] or "?").exists():
            return "done already"
        t = time.monotonic()
        resume = bool(saved.next)
        start: State | None = None if resume else {"unit": uid}
        if resume:
            log.info("%s: continuing at step '%s'", uid, saved.next[0])
        out = self.graph.invoke(start, cfg)
        log.info("%s: %s in %.1f s", uid, out["status"], time.monotonic() - t)
        return out["status"]

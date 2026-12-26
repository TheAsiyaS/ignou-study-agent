"""A full semester with everything going wrong: 64 units, busy servers, broken answers, small quota, power cuts."""

import json
import os
import random
import threading
from pathlib import Path

import pytest
import yaml

from ignou_agent.config import Course
from ignou_agent.llm.base import Busy
from ignou_agent.llm.client import Client
from ignou_agent.models import NotesDraft
from ignou_agent.notes.render import Notes
from ignou_agent.service import Agent
from ignou_agent.store import Store
from tests.fakes import FakeModel, make_unit_pdf

pytestmark = pytest.mark.stress
SEMESTER = {"BEVAE-181": 14, "BEGLA-136": 16, "BCS-111": 12, "BCSL-013": 6, "BCS-012": 16}


class PowerCut(BaseException):
    pass


def test_full_semester_survives_failures(settings, inbox, fetch, monkeypatch):
    courses = [
        {
            "code": c,
            "title": c,
            "credits": 4,
            "papers": [{"session": "2025-06", "url": "https://p/2025-06"}] if c == "BEVAE-181" else [],
        }
        for c in SEMESTER
    ]
    settings.courses_file.write_text(yaml.safe_dump({"programme": "BCA_NEWOL", "semester": 1, "courses": courses}))
    store = Store(settings.db_path)
    rng = random.Random(7)
    hits = {"busy": 0, "bad json": 0, "power cut": 0, "days": 0}

    def script(r, n):
        x = rng.random()
        if x < 0.15:
            hits["busy"] += 1
            raise Busy("503", 1)
        if x < 0.25:
            hits["bad json"] += 1
            return '{"pages": [{"title": "cut off'
        if x < 0.30:
            hits["power cut"] += 1
            raise PowerCut
        return None

    # Drawing is checked in its own test. Here a marker file keeps the run short.
    def quick_save(self, path: Path, *a) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.html())
        return 0

    monkeypatch.setattr(Notes, "save", quick_save)
    model, day, waits = FakeModel(script, rpd=25), ["0"], []
    client = Client([model], store, sleep=waits.append, day=lambda: day[0])
    agent = Agent(settings, store, inbox, client, fetch)
    for code, n in SEMESTER.items():
        for i in range(n):
            uid = store.add_unit(code, i // 4 + 1, i % 4 + 1, f"Unit {i}", "Block", "u")
            agent.save_unit(uid, make_unit_pdf(i % 4 + 1, f"TOPIC {i}"))

    for _ in range(300):
        try:
            result = agent.make_notes()
        except PowerCut:
            continue  # the laptop starts again
        if "waiting for tomorrow's free calls" in result:
            day[0] = str(int(day[0]) + 1)
            hits["days"] += 1
        elif set(result) == {"done already"}:
            break
    units = store.units()
    print(f"\n64 units, {len(model.calls)} model calls, failures injected: {hits}")
    assert len(units) == 64 and {u["status"] for u in units} == {"ready"}
    assert len(list(settings.notes_dir.rglob("*.pdf"))) == 64
    assert all(hits.values())
    good = [r for r in model.calls if r.task == "notes"]
    assert len({r.prompt for r in good}) >= 64
    assert all(store.calls("gemini", str(d)) <= 25 for d in range(hits["days"] + 1)), "the daily limit was broken"


def test_long_unit(settings, store, inbox, fetch):
    """25 sections, 27 pages: more than the longest text-heavy unit found on the LMS."""
    topics = [
        (f"TOPIC NUMBER {i}", f"Evaporation is change number {i} of water. It matters for lakes and rivers.")
        for i in range(1, 26)
    ]
    a = Agent(settings, store, inbox, Client([FakeModel()], store, sleep=lambda s: None), fetch)
    uid = store.add_unit("BEVAE-181", 1, 1, "Long", "", "u")
    # The Structure list fits on one page only for short units, so numbering is checked through the headings.
    a.save_unit(uid, make_unit_pdf(1, "LONG", topics))
    doc = json.loads(store.unit(uid)["doc"])
    assert len(doc["sections"]) == 28
    a.make_notes()
    assert store.unit(uid)["status"] == "ready", store.issues(uid)


def test_many_readers_and_writers_share_one_database(store):
    store.add_unit("C", 1, 1, "t", "", "u")
    got, errors = [], []

    def work(n):
        try:
            for i in range(40):
                got.append(store.take_call("gemini", "d", 100))
                store.set_fact(f"k{n}", str(i))
                store.set_unit("C-B1-U1", studied=i % 2)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert sum(got) == 100  # 320 tries, and exactly the 100 allowed calls


@pytest.mark.real
@pytest.mark.skipif(not os.getenv("REAL_UNIT_PDF"), reason="set REAL_UNIT_PDF to a unit you downloaded")
def test_real_unit(tmp_path):
    from ignou_agent.notes.extract import extract_unit

    d = extract_unit(Path(os.environ["REAL_UNIT_PDF"]).read_bytes(), "Our Environment", tmp_path)
    assert len(d.sections) >= 5 and d.readable and not d.warnings and d.key_terms


def test_settings_types():
    assert Course(code="A", title="a", credits=2).papers == []
    assert NotesDraft(pages=[]).self_check == []

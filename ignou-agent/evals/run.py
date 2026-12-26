"""Measures quality on EVS Unit 1, where every right answer was checked by hand.

    python -m evals.run --pdf path/to/Unit-1.pdf          # search quality, no key needed
    python -m evals.run --pdf path/to/Unit-1.pdf --live   # also scores the real model, about 4 calls

The questions are shortened versions of four past papers, and wrong options were filled in where needed.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from ignou_agent.config import load_settings
from ignou_agent.exams.match import link_questions
from ignou_agent.llm.base import Request
from ignou_agent.llm.client import make_client
from ignou_agent.models import NotesDraft, PastQuestion
from ignou_agent.notes import prompts
from ignou_agent.notes.check import check, proven_answers, tidy
from ignou_agent.notes.extract import extract_unit, is_taught
from ignou_agent.store import Store
from ignou_agent.textcheck import Search

GOLD = json.loads((Path(__file__).parent / "golden_evs_unit1.json").read_text(encoding="utf-8"))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--pdf", type=Path, required=True)
    p.add_argument("--live", action="store_true")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        doc = extract_unit(args.pdf.read_bytes(), "Our Environment", Path(tmp) / "figures")
        search = Search({s.number: f"{s.title}\n{s.text}" for s in doc.sections if is_taught(s.title)})
        ranks = []
        for g in GOLD:
            best = [k for k, _ in search.top(f"{g['question']} {' '.join(g['options'])}", 4)]
            ranks.append(best.index(g["section"]) + 1 if g["section"] in best else 0)
            print(f"{g['id']:<9} right section {g['section']:<6} rank {ranks[-1] or 'not found'}   {best}")
        found = sum(r > 0 for r in ranks) / len(ranks)
        print(
            f"\nRight section in the 4 candidates: {found:.0%}. Right section first: {ranks.count(1) / len(ranks):.0%}"
        )
        if not args.live:
            return 0 if found >= 0.9 else 1

        store = Store(Path(tmp) / "eval.db")
        client = make_client(load_settings(), store)
        qs = [
            PastQuestion(
                id=g["id"], course="E", session="2025-06", number="1", text=g["question"], options=g["options"]
            )
            for g in GOLD
        ]
        store.add_questions([(q.id, "E", q.session, q.model_dump_json()) for q in qs])
        link_questions("E", {"E-B1-U1": doc}, store, client)
        got = {q["id"]: q["section_id"].split("#")[-1] for q in store.questions("E") if q["status"] == "verified"}
        right = sum(got.get(g["id"]) == g["section"] for g in GOLD)
        wrong = sum(g["id"] in got and got[g["id"]] != g["section"] for g in GOLD)
        print(f"Questions linked to the right section: {right}/{len(GOLD)}. Linked to a wrong section: {wrong}")

        linked: dict[str, list[PastQuestion]] = {}
        for g, q in zip(GOLD, qs, strict=True):
            linked.setdefault(g["section"], []).append(q)
        req = Request("notes", prompts.WRITER, prompts.writer_prompt("BEVAE-181", 4, doc, linked), {})
        draft = tidy(client.ask(req, NotesDraft), doc, linked)
        answers = proven_answers(draft, doc, linked)
        ok = sum(answers.get(g["id"]) == g["answer"] for g in GOLD)
        bad = sum(g["id"] in answers and answers[g["id"]] != g["answer"] for g in GOLD)
        print(f"Past answers right: {ok}/{len(GOLD)}. Wrong but shown as proven: {bad}")
        issues = check(draft, doc, linked)
        print("First draft problems: " + ("none" if not issues else "\n- " + "\n- ".join(issues)))
        return 0 if right >= 10 and not wrong and not bad else 1


if __name__ == "__main__":
    sys.exit(main())

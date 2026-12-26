"""All saved state, in one SQLite file. Every write is safe to repeat."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS units (
  id TEXT PRIMARY KEY, course TEXT NOT NULL, block INTEGER NOT NULL, unit INTEGER NOT NULL,
  title TEXT NOT NULL, block_title TEXT NOT NULL DEFAULT '', url TEXT NOT NULL,
  sha TEXT NOT NULL DEFAULT '', pdf TEXT NOT NULL DEFAULT '', doc TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'found',
  note TEXT NOT NULL DEFAULT '', issues TEXT NOT NULL DEFAULT '[]', drive_id TEXT NOT NULL DEFAULT '',
  studied INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS papers (
  course TEXT, session TEXT, url TEXT, status TEXT, detail TEXT, PRIMARY KEY (course, session));
CREATE TABLE IF NOT EXISTS questions (
  id TEXT PRIMARY KEY, course TEXT NOT NULL, session TEXT NOT NULL, data TEXT NOT NULL,
  section_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'new');
CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS llm_usage (
  provider TEXT, day TEXT, calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (provider, day));
CREATE TABLE IF NOT EXISTS deadlines (
  key TEXT PRIMARY KEY, title TEXT NOT NULL, due TEXT NOT NULL, url TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders (
  key TEXT, due TEXT, days INTEGER, sent TEXT NOT NULL, PRIMARY KEY (key, due, days));
CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notices (
  url TEXT, title TEXT, seen TEXT NOT NULL, emailed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (url, title));
CREATE TABLE IF NOT EXISTS checks (
  name TEXT PRIMARY KEY, last_ok TEXT NOT NULL DEFAULT '', last_try TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS q_course ON questions(course);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def unit_id(course: str, block: int, unit: int) -> str:
    # Unit numbers restart in each block for some courses, so the block is part of the id.
    return f"{course}-B{block}-U{unit}"


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self.db() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    def _run(self, sql: str, args: tuple = ()) -> int:
        with self.db() as c:
            return c.execute(sql, args).rowcount

    # units
    def add_unit(self, course: str, block: int, unit: int, title: str, block_title: str, url: str) -> str:
        uid = unit_id(course, block, unit)
        self._run(
            """INSERT INTO units (id,course,block,unit,title,block_title,url,updated) VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET title=excluded.title, block_title=excluded.block_title,
               url=excluded.url""",
            (uid, course, block, unit, title, block_title, url, now()),
        )
        return uid

    def set_unit(self, uid: str, **fields: Any) -> None:
        allowed = {"sha", "pdf", "doc", "status", "note", "issues", "drive_id", "studied"}
        if not fields.keys() <= allowed:
            raise ValueError(f"unknown unit fields: {fields.keys() - allowed}")
        fields["updated"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        if not self._run(f"UPDATE units SET {cols} WHERE id=?", (*fields.values(), uid)):
            raise KeyError(uid)

    def unit(self, uid: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM units WHERE id=?", (uid,))

    def units(self, course: str = "") -> list[dict[str, Any]]:
        where, args = ("WHERE course=?", (course,)) if course else ("", ())
        return self._all(f"SELECT * FROM units {where} ORDER BY course, block, unit", args)

    # papers and questions
    def set_paper(self, course: str, session: str, url: str, status: str, detail: str) -> None:
        self._run("INSERT OR REPLACE INTO papers VALUES (?,?,?,?,?)", (course, session, url, status, detail))

    def papers(self, course: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM papers WHERE course=? ORDER BY session", (course,))

    def add_questions(self, rows: list[tuple[str, str, str, str]]) -> None:
        with self.db() as c:
            c.executemany(
                """INSERT INTO questions (id,course,session,data) VALUES (?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET data=excluded.data""",
                rows,
            )

    def questions(self, course: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM questions WHERE course=? ORDER BY session, id", (course,))

    def link_question(self, qid: str, section_id: str, status: str) -> None:
        self._run("UPDATE questions SET section_id=?, status=? WHERE id=?", (section_id, status, qid))

    def relink_if_changed(self, course: str, books: str) -> None:
        """New or changed units can teach a question that had no match, so match the questions again."""
        if self.cache_get(f"linked:{course}") != books:
            self._run("UPDATE questions SET section_id='', status='new' WHERE course=?", (course,))
            self.cache_put(f"linked:{course}", books)

    # model cache and daily quota
    def cache_get(self, key: str) -> str | None:
        row = self._one("SELECT value FROM llm_cache WHERE key=?", (key,))
        return row["value"] if row else None

    def cache_put(self, key: str, value: str) -> None:
        self._run("INSERT OR REPLACE INTO llm_cache VALUES (?,?)", (key, value))

    def take_call(self, provider: str, day: str, limit: int) -> bool:
        """Reserve one call for today. False when the day's limit is used up."""
        with self.db() as c:
            c.execute("INSERT OR IGNORE INTO llm_usage VALUES (?,?,0)", (provider, day))
            return (
                c.execute(
                    "UPDATE llm_usage SET calls=calls+1 WHERE provider=? AND day=? AND calls<?",
                    (provider, day, limit),
                ).rowcount
                == 1
            )

    def calls(self, provider: str, day: str) -> int:
        row = self._one("SELECT calls FROM llm_usage WHERE provider=? AND day=?", (provider, day))
        return row["calls"] if row else 0

    def fill_day(self, provider: str, day: str, limit: int) -> None:
        self._run("INSERT OR REPLACE INTO llm_usage VALUES (?,?,?)", (provider, day, limit))

    # deadlines, reminders, notices
    def set_deadline(self, key: str, title: str, due: str, url: str, done: bool) -> str:
        """Returns 'new', 'changed' or 'same'. A tick made by the student is kept."""
        old = self._one("SELECT * FROM deadlines WHERE key=?", (key,))
        self._run(
            """INSERT INTO deadlines VALUES (?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
               title=excluded.title, due=excluded.due, url=excluded.url,
               done=max(deadlines.done, excluded.done), updated=excluded.updated""",
            (key, title, due, url, int(done), now()),
        )
        return "new" if not old else "changed" if old["due"] != due else "same"

    def deadlines(self, open_only: bool = False) -> list[dict[str, Any]]:
        return self._all(f"SELECT * FROM deadlines {'WHERE done=0' if open_only else ''} ORDER BY due")

    def finish_deadline(self, key: str, done: bool = True) -> bool:
        return self._run("UPDATE deadlines SET done=? WHERE key=?", (int(done), key)) > 0

    def reminded(self, key: str, due: str) -> set[int]:
        rows = self._all("SELECT days FROM reminders WHERE key=? AND due=?", (key, due))
        return {r["days"] for r in rows}

    def mark_reminded(self, key: str, due: str, days: list[int]) -> None:
        with self.db() as c:
            c.executemany("INSERT OR IGNORE INTO reminders VALUES (?,?,?,?)", [(key, due, d, now()) for d in days])

    def set_fact(self, key: str, value: str) -> bool:
        """Save a portal status. True when it changed since the last check."""
        old = self._one("SELECT value FROM facts WHERE key=?", (key,))
        self._run("INSERT OR REPLACE INTO facts VALUES (?,?,?)", (key, value, now()))
        return old is not None and old["value"] != value

    def facts(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM facts ORDER BY key")

    def add_notice(self, url: str, title: str) -> bool:
        url = url if url.startswith(("http://", "https://")) else ""  # never keep a script link
        return self._run("INSERT OR IGNORE INTO notices VALUES (?,?,?,0)", (url, title, now())) > 0

    def notices(self, unsent: bool = False) -> list[dict[str, Any]]:
        what = "WHERE emailed=0 ORDER BY seen DESC, title" if unsent else "ORDER BY seen DESC, title LIMIT 50"
        return self._all(f"SELECT * FROM notices {what}")

    def notices_sent(self) -> None:
        self._run("UPDATE notices SET emailed=1")

    # portal health
    def check_ok(self, name: str) -> None:
        self._run("INSERT OR REPLACE INTO checks VALUES (?,?,?,'')", (name, now(), now()))

    def check_failed(self, name: str, error: str) -> None:
        self._run(
            """INSERT INTO checks VALUES (?,'',?,?) ON CONFLICT(name) DO UPDATE SET
               last_try=excluded.last_try, error=excluded.error""",
            (name, now(), error[:300]),
        )

    def checks(self) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM checks ORDER BY name")

    def issues(self, uid: str) -> list[str]:
        u = self.unit(uid)
        return json.loads(u["issues"]) if u else []

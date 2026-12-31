"""The only door to a model: cache, daily limit, speed limit, retries, checked JSON.

A call that was paid for once is never paid for again. Answers are stored by a
hash of the full request, so a restart continues for free.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError

from ..config import Settings
from ..store import Store
from .base import BadOutput, Busy, DayLimit, Provider, QuotaUsedUp, Request

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
MAX_TRIES = 5


def quota_day() -> str:
    """Google resets free limits at midnight Pacific time."""
    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


class Client:
    def __init__(
        self,
        providers: list[Provider],
        store: Store,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        day: Callable[[], str] = quota_day,
    ):
        if not providers:
            raise ValueError("no model is set up: add GEMINI_API_KEY to .env")
        self.providers, self.store = providers, store
        self.sleep, self.clock, self.day = sleep, clock, day
        self._recent: dict[str, deque[float]] = {p.name: deque() for p in providers}
        self._lock = threading.Lock()

    def ask(self, req: Request, shape: type[T]) -> T:
        req.schema = shape.model_json_schema()
        key = self._key(req)
        if (hit := self.store.cache_get(key)) is not None:
            try:
                return shape.model_validate_json(hit)
            except ValidationError:
                log.info("an old cached answer no longer fits, asking again")
        raw = self._send(req)
        try:
            out = self._parse(raw, shape)
        except (ValidationError, ValueError) as e:
            log.warning("%s: the model returned invalid JSON, asking for a correction", req.task)
            fix = Request(
                req.task,
                req.system,
                f"{req.prompt}\n\nYour last answer was rejected: {str(e)[:800]}\nReturn the full corrected JSON.",
                req.schema,
                req.pdf,
                req.facts,
            )
            try:
                out = self._parse(self._send(fix), shape)
            except (ValidationError, ValueError) as e2:
                raise BadOutput(f"{req.task}: {str(e2)[:300]}") from e2
        self.store.cache_put(key, out.model_dump_json())
        return out

    def _key(self, r: Request) -> str:
        h = hashlib.sha256()
        main = self.providers[0].model
        for part in (main, r.task, r.system, r.prompt, json.dumps(r.schema, sort_keys=True)):
            h.update(part.encode() + b"\0")
        h.update(r.pdf)
        return h.hexdigest()

    @staticmethod
    def _parse(raw: str, shape: type[T]) -> T:
        text = re.sub(r"^\s*```(?:json)?|```\s*$", "", raw.strip())
        return shape.model_validate_json(text)

    def _send(self, r: Request) -> str:
        for p in self.providers:
            if r.pdf and not p.reads_pdf:
                continue
            try:
                return self._try(p, r)
            except DayLimit as e:
                log.warning("%s", e)
        raise QuotaUsedUp("Today's free model calls are used up. Run again tomorrow to continue.")

    def _try(self, p: Provider, r: Request) -> str:
        for i in range(MAX_TRIES):
            # Failed calls can count against the free limit too, so count before sending.
            if not self.store.take_call(p.name, self.day(), p.rpd):
                raise DayLimit(f"{p.name}: reached the daily limit of {p.rpd} calls")
            self._pace(p)
            try:
                return p.generate(r)
            except DayLimit:
                self.store.fill_day(p.name, self.day(), p.rpd)
                raise
            except Busy as e:
                if i == MAX_TRIES - 1:
                    raise
                wait = max(e.wait, min(60.0, 4.0 * 2**i)) + random.uniform(0, 1)
                log.warning("%s, waiting %.0f s", e, wait)
                self.sleep(wait)
        raise AssertionError("unreachable")

    def _pace(self, p: Provider) -> None:
        with self._lock:
            recent = self._recent[p.name]
            while True:
                t = self.clock()
                while recent and t - recent[0] >= 60:
                    recent.popleft()
                if len(recent) < p.rpm:
                    recent.append(t)
                    return
                self.sleep(60 - (t - recent[0]) + 0.05)


def make_client(s: Settings, store: Store) -> Client:
    from .providers import Gemini, OpenAICompatible

    providers: list[Provider] = []
    if s.gemini_api_key:
        providers.append(Gemini(s.gemini_api_key, s.gemini_model, s.gemini_rpm, s.gemini_rpd))
    if s.backup_api_key:
        providers.append(
            OpenAICompatible(s.backup_api_key, s.backup_base_url, s.backup_model, s.backup_rpm, s.backup_rpd)
        )
    return Client(providers, store)

"""JSON logs with secrets and student numbers removed."""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
from pathlib import Path

ENROLMENT = re.compile(r"(?<!\d)\d{9,10}(?!\d)")


class Redact(logging.Filter):
    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if len(s) >= 6]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for s in self.secrets:
            msg = msg.replace(s, "[secret]")
        record.msg, record.args = ENROLMENT.sub("[number]", msg), None
        return True


class JsonLine(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        row = {"time": self.formatTime(r), "level": r.levelname, "name": r.name, "msg": r.getMessage()}
        if r.exc_info:
            row["error"] = ENROLMENT.sub("[number]", self.formatException(r.exc_info))
        return json.dumps(row, ensure_ascii=False)


def setup(data_dir: Path, secrets: list[str]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()
    root.setLevel(logging.INFO)
    file = logging.handlers.RotatingFileHandler(
        data_dir / "agent.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file.setFormatter(JsonLine())
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    for h2 in (file, console):
        h2.addFilter(Redact(secrets))
        root.addHandler(h2)
    for noisy in ("httpx", "pdfminer", "googleapiclient", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

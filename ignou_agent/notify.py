"""Email, or a text file when email is not set up."""

from __future__ import annotations

import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from .config import Settings

log = logging.getLogger(__name__)


class Notifier(Protocol):
    def send(self, subject: str, body: str) -> None: ...


class Email:
    def __init__(self, s: Settings):
        self.s = s

    def send(self, subject: str, body: str) -> None:
        m = EmailMessage()
        m["Subject"] = " ".join(subject.split())
        m["From"], m["To"] = self.s.smtp_user, self.s.email_to
        m.set_content(body)
        with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(self.s.smtp_user, self.s.smtp_password)
            smtp.send_message(m)
        log.info("email sent: %s", subject)


class Outbox:
    def __init__(self, folder: Path):
        self.folder = folder

    def send(self, subject: str, body: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}.txt"
        path.write_text(f"Subject: {subject}\n\n{body}\n", encoding="utf-8")
        log.info("email is not set up, message saved to %s", path)


def get_notifier(s: Settings) -> Notifier:
    return Email(s) if s.smtp_user and s.smtp_password and s.email_to else Outbox(s.data_dir / "outbox")
